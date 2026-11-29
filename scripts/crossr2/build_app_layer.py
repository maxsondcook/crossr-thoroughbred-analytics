"""Make the v2 database servable by the app: build its runtime tables from licensed v2 data and
copy the app's own state (accounts, guest links, saved catalogs) from the old database.

Usage:
    python -I scripts/crossr2/build_app_layer.py            # runtime tables + pedigrees + app state
    python -I scripts/crossr2/build_app_layer.py --no-copy  # skip copying from the old database

Steps:
  1. Create the app's tables in v2 (crossr_core.railway_db.ensure_schema and the modules that
     own their tables).
  2. db/crossr2_app_layer.sql fills sales_lots, race_horses, race_seasons, race_starts and
     graded_stakes from the v2 schemas; breeding_seasons from data/breeding_seasons.csv (Jockey Club
     mares-bred report); stallion_rankings stays empty.
  3. pedigrees <- pedigree_build/manual.json + equibase.json (scripts/pedigrees/build_pedigrees.py),
     reshaped into the app's nested {"Horse", "Sire", "Dam"} trees.
  4. App state is copied from the old database (service "Postgres"): APP_STATE below. Nothing
     computed from unlicensed data is copied (fee bands, the old sales model, cached hip reports,
     weekly reports); the app rebuilds what it needs.
  5. Table versions are bumped and the sales hub index is rebuilt.

The old database is only read. Connection: $CROSSR2_DATABASE_URL or the Railway CLI (load.url).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))
import load  # noqa: E402

SQL = ROOT / "db" / "crossr2_app_layer.sql"
PEDIGREE_BUILD = ROOT / "pedigree_build"
RUNTIME = ("sales_lots", "race_horses", "race_seasons", "race_starts", "graded_stakes",
           "breeding_seasons", "stallion_rankings")
# The app's own records: created by people using the site, not derived from race data.
APP_STATE = ("users", "sessions", "preferences", "accounts", "clients", "client_preferences",
             "industry_roles", "notes", "guest_passes", "access_requests", "hypofoals",
             "upcoming_catalogs", "upcoming_catalog_rows", "upcoming_lot_marks",
             "upcoming_catalog_status", "upcoming_hip_status", "stallion_status_overrides")


def app_source_file(path: str, known: dict[str, str]) -> str:
    """v2 sale file -> the catalog file name the app and the price predictions use.
    'sales_data/Fasig-Tipton_The Florida Sale (2011).csv' -> 'Fasig-Tipton_The_Florida_Sale(2011).csv'
    (whatever spelling data/sales_lots.csv has); 'data/obs_undertack/sale_124.csv' -> 'obs_sale_124'."""
    base = path.rsplit("/", 1)[-1]
    m = re.fullmatch(r"sale_(\d+)\.csv", base)
    if "obs_undertack" in path and m:
        return f"obs_sale_{m.group(1)}"
    return known.get(re.sub(r"[^a-z0-9]", "", base.lower()), base)


def known_catalog_files() -> dict[str, str]:
    import csv
    f = ROOT / "data" / "sales_lots.csv"
    if not f.exists():
        return {}
    with f.open(newline="") as fh:
        names = {r["source_file"] for r in csv.DictReader(fh)}
    return {re.sub(r"[^a-z0-9]", "", n.lower()): n for n in names}


# --------------------------------------------------------------------------------- pedigrees

def app_key(name: str) -> str:
    """crossr_core.sample_db.name_key"""
    s = re.sub(r"\(.*?\)", "", name or "")
    s = s.replace(".", "").replace("'", "").replace(",", "").replace("’", "")
    return " ".join(s.split()).upper()


def nest(fields: dict) -> dict | None:
    """Flat build fields (horse, sire, dam, sire_dam, ...) -> {"Horse", "Sire", "Dam"} tree."""
    def node(path: str):
        label = fields.get(path)
        if not label:
            return None
        out = {"Horse": label}
        for side, part in (("Sire", "sire"), ("Dam", "dam")):
            child = node(part if path == "horse" else f"{path}_{part}")
            if child:
                out[side] = child
        return out
    return node("horse")


def build_pedigrees() -> dict[str, dict]:
    """manual first, then Equibase; one tree per (name, year). Key 'NAME', or 'NAME (YYYY)'
    when two horses share a name."""
    by_horse: dict[tuple, dict] = {}
    for f in ("manual.json", "equibase.json"):
        for r in json.loads((PEDIGREE_BUILD / f).read_text())["pedigrees"]:
            k = (app_key(r["name"]), r.get("year"))
            if k[0] and k not in by_horse:
                tree = nest(r["fields"])
                if tree:
                    by_horse[k] = tree
    names: dict[str, int] = {}
    for name, _ in by_horse:
        names[name] = names.get(name, 0) + 1
    out = {}
    for (name, year), tree in by_horse.items():
        key = f"{name} ({year})" if names[name] > 1 and year else name
        out.setdefault(key, tree)
    return out


# ---------------------------------------------------------------------------- old database

def old_connect() -> psycopg.Connection:
    v = json.loads(subprocess.check_output([str(load.RAILWAY), "variables", "-s", "Postgres", "--json"],
                                           cwd=ROOT))
    return psycopg.connect(host=v["RAILWAY_TCP_PROXY_DOMAIN"], port=int(v["RAILWAY_TCP_PROXY_PORT"]),
                           user=v["PGUSER"], password=v["PGPASSWORD"], dbname=v["PGDATABASE"],
                           connect_timeout=30, **load.KEEPALIVE)


def columns(conn, table: str) -> list[tuple[str, str]]:
    return conn.execute(
        "SELECT column_name, format_type(a.atttypid, a.atttypmod) FROM information_schema.columns c "
        "JOIN pg_attribute a ON a.attrelid = ('public.' || quote_ident(c.table_name))::regclass "
        " AND a.attname = c.column_name "
        "WHERE c.table_schema = 'public' AND c.table_name = %s ORDER BY c.ordinal_position",
        (table,)).fetchall()


def copy_app_state(old, new) -> dict[str, int]:
    q = lambda n: '"' + n.replace('"', '""') + '"'
    counts = {}
    for table in APP_STATE:
        src = columns(old, table)
        if not src:
            continue
        dst = columns(new, table)
        if not dst:  # a table its module creates lazily: same columns and types as the old one
            new.execute(f"CREATE TABLE {q(table)} (" + ", ".join(f"{q(c)} {t}" for c, t in src) + ")")
            dst = src
        cols = [c for c, _ in src if c in {d for d, _ in dst}]
        collist = ", ".join(q(c) for c in cols)
        new.execute(f"DELETE FROM {q(table)}")
        n = 0
        with old.cursor().copy(f"COPY (SELECT {collist} FROM {q(table)}) TO STDOUT") as out, \
                new.cursor().copy(f"COPY {q(table)} ({collist}) FROM STDIN") as into:
            for block in out:
                into.write(block)
        n = new.execute(f"SELECT count(*) FROM {q(table)}").fetchone()[0]
        counts[table] = n
    return counts


# ------------------------------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-copy", action="store_true", help="do not copy app state from the old database")
    args = ap.parse_args()

    os.environ["DATABASE_URL"] = load.url()  # crossr_core modules below now write to v2
    from crossr_core import access, guest_pass, hip_cache, railway_db

    t0 = time.time()
    print("creating app tables", flush=True)
    railway_db.ensure_schema()
    hip_cache.ensure_schema()
    with railway_db.connect() as conn:
        access.ensure_schema(conn)
        guest_pass._ensure(conn)

    conn = load.connect()
    known = known_catalog_files()
    files = conn.execute(
        "SELECT DISTINCT f.source_file_id, f.path FROM sales.lot l JOIN ref.source_file f USING (source_file_id)"
    ).fetchall()
    conn.execute("CREATE TEMP TABLE app_sale_file (source_file_id int PRIMARY KEY, app_source_file text NOT NULL)")
    with conn.cursor().copy("COPY app_sale_file FROM STDIN") as cp:
        for fid, path in files:
            cp.write_row((fid, app_source_file(path, known)))

    print("filling runtime tables", flush=True)
    conn.execute(SQL.read_text())
    from load_breeding_seasons import load_breeding_seasons, read_rows
    load_breeding_seasons(conn, read_rows())
    counts = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in RUNTIME}
    conn.commit()
    for t, n in counts.items():
        print(f"  {t}: {n}")

    print("pedigrees", flush=True)
    trees = build_pedigrees()
    railway_db.replace_pedigrees(trees)
    print(f"  pedigrees: {len(trees)}")

    if not args.no_copy:
        print("copying app state from the old database (read only)", flush=True)
        old = old_connect()
        old.read_only = True
        copied = copy_app_state(old, conn)
        conn.commit()
        old.close()
        for t, n in copied.items():
            print(f"  {t}: {n}")

    print("table versions and sales index", flush=True)
    with railway_db.connect() as c2:
        for t in RUNTIME:
            railway_db._bump(c2, t, counts[t])
    railway_db.ensure_sales_index()
    conn.close()
    print(f"done ({time.time() - t0:.0f}s)")


if __name__ == "__main__":
    main()
