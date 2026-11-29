"""Monthly sale import: CSVs downloaded by hand from Keeneland and Fasig-Tipton -> the app.

Nothing here touches either website. Once a month:

  1. On each site, open the sales that finished (results) or are coming up (catalog), use the
     page's CSV export, and save the files into "Sales Inbox/".
       - Fasig-Tipton exports carry the sale title, so any file name works.
       - Keeneland exports don't: name the file after the sale and year, e.g.
         "Keeneland November Breeding Stock Sale (2026).csv". For a catalog, switch on the
         Book, Session, Color, Dam Sire, DOB, Cover, Pregnant and Sold As columns first.
  2. Run:   .venv/bin/python scripts/monthly_sales_import.py --dry-run   (shows the plan)
            .venv/bin/python scripts/monthly_sales_import.py

What it does with each file:
  results  (any lot has a price) -> sales_data/ under the usual name, its lots replace that file's
           rows in data/sales_lots.csv (backed up first), and the sale goes into the v2 database's
           sales tables (only these sales: db/crossr2_transform.sql's sales section, re-run). An
           upcoming catalog for the same sale is retired.
  upcoming (no prices yet)       -> "Upcoming Sales/<Sale title> (<year>).csv" in the app's
           catalog layout.
Then the app's runtime tables are rebuilt (scripts/crossr2/build_app_layer.py --no-copy) and
the upcoming catalogs written for loading, on the v2 database.
Imported files move to "Sales Inbox/imported/<date>/".

New lots get no model estimate until the price model is refit.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INBOX = ROOT / "Sales Inbox"
SALES_DIR = ROOT / "sales_data"
UPCOMING_DIR = ROOT / "Upcoming Sales"
SALES_LOTS = ROOT / "data" / "sales_lots.csv"
TRANSFORM = ROOT / "db" / "crossr2_transform.sql"
LOT_NAMES = ROOT / "db" / "crossr2_lot_names.sql"
PY = sys.executable

# The app's catalog layout (crossr_core/upcoming.py reads these columns).
CATALOG_COLUMNS = [
    "SALE TITLE", "BOOK", "SESSION", "HIP", "COLOR", "NAME", "SEX", "SIRE", "DAM",
    "SIRE OF DAM", "PROPERTY LINE", "PURCHASER", "PRICE", "RNA", "PRIVATE SALE",
    "YEAR OF BIRTH", "FOALED", "BARN", "COVERING SIRE", "COVER DATE", "PREGNANT",
    "SOLD AS CODE", "SOLD AS DESCRIPTION", "OUT", "SUPPLEMENT",
    "BREEDERS CUP ELIGIBLE", "PEDIGREE PDF", "VIRTUAL INSPECTION", "STARRED",
]
# app catalog column <- Keeneland export column(s), first one present wins
KEENELAND_MAP = {
    "HIP": ("Hip Number", "Hip"),
    "NAME": ("Horse", "Name"),
    "SEX": ("Sex",),
    "SIRE": ("Sire",),
    "DAM": ("Dam",),
    "SIRE OF DAM": ("Dam Sire", "Broodmare Sire"),
    "PROPERTY LINE": ("Consignor",),
    "BARN": ("Barn",),
    "FOALED": ("State Foaled",),
    "BOOK": ("Book",),
    "SESSION": ("Session",),
    "COLOR": ("Color",),
    "YEAR OF BIRTH": ("DOB", "Foaling Date"),
    "COVERING SIRE": ("Cover", "Covering Sire"),
    "PREGNANT": ("Pregnant",),
    "SOLD AS DESCRIPTION": ("Sold As",),
    "PURCHASER": ("Buyer",),
    "PRICE": ("Sale Price",),
}
YEAR = re.compile(r"(19|20)\d{2}")


class UnknownFile(ValueError):
    """Neither a Keeneland nor a Fasig-Tipton export."""


class NeedsRename(ValueError):
    """A Keeneland export whose file name doesn't say which sale it is."""


@dataclass
class SaleFile:
    path: Path
    house: str          # "Keeneland" or "Fasig-Tipton"
    layout: str         # "keeneland" (Keeneland's own export) or "catalog" (SALE TITLE layout)
    kind: str           # "results" or "upcoming"
    title: str          # "California Fall Yearlings (2026)"
    year: str
    header: list[str] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)


def _read(path: Path) -> tuple[list[str], list[dict]]:
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(text.splitlines())
    header = [h.strip() for h in (reader.fieldnames or [])]
    # extra cells past the header (Fasig's exports end rows with "[object Object]") are dropped
    rows = [{k.strip(): (v or "").strip() for k, v in r.items() if k is not None and isinstance(v, (str, type(None)))}
            for r in reader]
    return header, rows


def _money(v: str) -> float:
    try:
        return float(re.sub(r"[^\d.]", "", v or "") or 0)
    except ValueError:
        return 0.0


def _titled(name: str, year: str) -> str:
    base = " ".join(YEAR.sub("", name).replace("()", "").replace("_", " ").split())
    return f"{base} ({year})"


def classify(path: Path) -> SaleFile:
    header, rows = _read(path)
    cols = {h.lower() for h in header}
    if "sale title" in cols and "hip" in cols:
        raw = next((r["SALE TITLE"] for r in rows if r.get("SALE TITLE")), "")
        m = YEAR.search(raw) or YEAR.search(path.stem)
        if not raw or not m:
            raise NeedsRename(f"{path.name}: no sale title with a year in the file")
        title = _titled(raw, m.group(0))
        house = "Keeneland" if title.lower().startswith("keeneland") else "Fasig-Tipton"
        sold = any(_money(r.get("PRICE", "")) > 0 for r in rows)
        return SaleFile(path, house, "catalog", "results" if sold else "upcoming", title, m.group(0), header, rows)
    # Keeneland's export: "Hip Number" today; older ones have "Hip" with "Horse Name"/"PropertyLine1"
    if "hip number" in cols or ("hip" in cols and cols & {"consignor", "horse name", "propertyline1"}):
        m = YEAR.search(path.stem)
        words = YEAR.sub("", path.stem)
        if not m or not re.search(r"[A-Za-z]{3,}", words.replace("Keeneland", "")):
            raise NeedsRename(
                f'{path.name}: name Keeneland files after the sale, e.g. '
                f'"Keeneland November Breeding Stock Sale (2026).csv"')
        name = words if words.strip().lower().startswith("keeneland") else "Keeneland " + words
        title = _titled(name, m.group(0))
        sold = any(_money(r.get("Sale Price") or r.get("Price1") or r.get("Price") or "") > 0
                   or r.get("Buyer") or r.get("Purchaser") for r in rows)
        return SaleFile(path, "Keeneland", "keeneland", "results" if sold else "upcoming", title, m.group(0),
                        header, rows)
    raise UnknownFile(f"{path.name}: not a Keeneland or Fasig-Tipton sale export")


def results_name(f: SaleFile) -> str:
    """The sales_data/ file name, in the style already there."""
    if f.house == "Keeneland":
        words = re.sub(r"^keeneland\s+", "", f.title[: -len(f" ({f.year})")], flags=re.I)
        slug = re.sub(r"[^a-z0-9]+", "_", words.lower()).strip("_")
        return f"keeneland_{f.year}_{slug}.csv"
    return f"Fasig-Tipton_{f.title}.csv"


def upcoming_name(f: SaleFile) -> str:
    return f"{f.title}.csv"


def catalog_rows(f: SaleFile) -> tuple[list[str], list[dict]]:
    """Rows in the app's catalog layout."""
    if f.layout == "catalog":
        return f.header, f.rows
    out = []
    for r in f.rows:
        row = dict.fromkeys(CATALOG_COLUMNS, "")
        row["SALE TITLE"] = f.title
        for target, sources in KEENELAND_MAP.items():
            row[target] = next((r[s] for s in sources if r.get(s)), "")
        if re.fullmatch(r"hip\s*\d+", row["NAME"], re.I):  # unnamed: Keeneland prints "Hip 0001"
            row["NAME"] = ""
        out.append(row)
    return CATALOG_COLUMNS, out


def sales_sql() -> str:
    """The v2 transform's helpers and sales section, for staged new sales only. A sale that is
    already loaded has its lots replaced."""
    text = TRANSFORM.read_text()

    def section(start: str, end: str) -> str:
        a = re.search(r"^-- -+ " + start + r"\s*$", text, re.M)
        b = re.search(r"^-- -+ " + end + r"\s*$", text, re.M)
        if not a or not b:
            raise RuntimeError(f"{TRANSFORM.name}: section markers '{start}'/'{end}' not found")
        return text[a.start():b.start()]

    return "\n".join([
        section("helpers", "ref"),
        "INSERT INTO ref.source_file (source, path)\n"
        "SELECT DISTINCT CASE WHEN source_path ILIKE 'sales_data/keeneland%' THEN 'keeneland' "
        "ELSE 'fasig_tipton' END, source_path FROM stage.lot ON CONFLICT (path) DO NOTHING;",
        "DELETE FROM sales.lot l USING sales.sale s, stage.sale x\n"
        "WHERE l.sale_id = s.sale_id AND (s.house, s.title, s.year) = (x.house, x.title, stage.i(x.year));",
        section("sales", "IFHA"),
    ])


# ----------------------------------------------------------------------------- steps

def write_catalog(f: SaleFile, dest: Path) -> None:
    columns, rows = catalog_rows(f)
    with dest.open("w", newline="", encoding="utf-8") as out:
        w = csv.DictWriter(out, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def update_sales_lots(names: list[str]) -> int:
    """Replace these files' rows in data/sales_lots.csv with a fresh parse. Returns rows added."""
    import pandas as pd

    sys.path[:0] = [str(ROOT), str(ROOT / "scripts" / "pipeline")]
    import run

    backup = SALES_LOTS.with_name(f"sales_lots.backup-{datetime.date.today()}.csv")
    if not backup.exists():
        shutil.copy2(SALES_LOTS, backup)
    old = pd.read_csv(SALES_LOTS, dtype=str, keep_default_na=False)
    lower = {n.lower() for n in names}
    old = old[~old["source_file"].str.lower().isin(lower)]
    new = []
    for n in names:
        new += run.sales_rows(SALES_DIR / n)
    add = pd.DataFrame(new).astype(str).replace({"None": "", "nan": ""})
    for c in ("is_rna", "is_out", "is_fasig"):
        if c in add:
            add[c] = add[c].replace({"True": "1", "False": "0"})
    pd.concat([old, add.reindex(columns=old.columns, fill_value="")]).to_csv(SALES_LOTS, index=False)
    return len(add)


def load_sales_to_v2(names: list[str]) -> None:
    """Stage just these sales and run the transform's sales section on the v2 database."""
    sys.path[:0] = [str(ROOT / "scripts" / "crossr2")]
    import load
    import other_extract as ox

    sales, lots = ox.kf_sales(ROOT, only=set(names))
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        ox.write(t, "sale", ox.SALE_COLS, sales.values())
        ox.write(t, "lot", ox.LOT_COLS, lots)
        ox.write(t, "breeze", ox.BREEZE_COLS, [])
        conn = load.connect()
        try:
            conn.execute("DROP SCHEMA IF EXISTS stage CASCADE")
            conn.execute("CREATE SCHEMA stage")
            conn.commit()
            for name in ("sale", "lot", "breeze"):
                load._stage_one(conn, t / f"{name}.csv", name)
            conn.execute(sales_sql())
            conn.execute(LOT_NAMES.read_text())
            n = conn.execute("SELECT count(*) FROM sales.lot l JOIN sales.sale s USING (sale_id) "
                             "JOIN stage.sale x ON (s.house, s.title, s.year) = (x.house, x.title, x.year::int)"
                             ).fetchone()[0]
            conn.execute("DROP SCHEMA stage CASCADE")
            conn.commit()
            print(f"  v2: {len(sales)} sale(s), {n:,} lots loaded")
        finally:
            conn.close()


def v2_env() -> dict:
    sys.path[:0] = [str(ROOT / "scripts" / "crossr2")]
    import load

    return {**os.environ, "DATABASE_URL": load.url()}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="show what would happen; change nothing")
    ap.add_argument("--inbox", default=str(INBOX))
    a = ap.parse_args(argv)
    inbox = Path(a.inbox)
    inbox.mkdir(exist_ok=True)

    files, problems = [], []
    for p in sorted(inbox.glob("*.csv")):
        try:
            files.append(classify(p))
        except (UnknownFile, NeedsRename) as e:
            problems.append(str(e))
    for msg in problems:
        print("SKIPPED", msg)
    if not files:
        print(f"Nothing to import in {inbox}.")
        return 1 if problems else 0

    results = [f for f in files if f.kind == "results"]
    upcoming = [f for f in files if f.kind == "upcoming"]
    for f in results:
        retire = UPCOMING_DIR / upcoming_name(f)
        print(f"results   {f.title:<55} {len(f.rows):>5} lots -> sales_data/{results_name(f)}"
              + ("  (retires its upcoming catalog)" if retire.exists() else ""))
    for f in upcoming:
        print(f"upcoming  {f.title:<55} {len(f.rows):>5} hips -> Upcoming Sales/{upcoming_name(f)}")
    if a.dry_run:
        print("dry run: nothing changed")
        return 0

    done = inbox / "imported" / str(datetime.date.today())
    done.mkdir(parents=True, exist_ok=True)
    names = []
    for f in results:
        shutil.copy2(f.path, SALES_DIR / results_name(f))
        names.append(results_name(f))
        retire = UPCOMING_DIR / upcoming_name(f)
        if retire.exists():
            shutil.move(str(retire), done / f"{retire.stem} (upcoming catalog).csv")
    for f in upcoming:
        write_catalog(f, UPCOMING_DIR / upcoming_name(f))

    if names:
        print(f"data/sales_lots.csv: {update_sales_lots(names):,} lots from {len(names)} file(s)")
        load_sales_to_v2(names)
        print("rebuilding the app's runtime tables (v2)", flush=True)
        subprocess.run([PY, str(ROOT / "scripts/crossr2/build_app_layer.py"), "--no-copy"], check=True)
    loader = ROOT / "scripts/load_railway.py"  # the catalog loader isn't in the public release
    if upcoming and loader.exists():
        print("reloading upcoming catalogs (v2)", flush=True)
        subprocess.run([PY, str(loader), "--only", "catalogs"], check=True, env=v2_env())
    elif upcoming:
        print(f"upcoming catalogs written to {UPCOMING_DIR}; load them with your own catalog loader")

    for f in files:
        shutil.move(str(f.path), done / f.path.name)
    print(f"done; imported files are in {done}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
