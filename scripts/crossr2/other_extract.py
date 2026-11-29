"""Code book, sales (Keeneland, Fasig-Tipton, OBS) and IFHA -> staging CSVs for CROSSR v2.

Usage:
    python -I scripts/crossr2/other_extract.py <repo root> data/crossr2_stage

Sources:
  data/equibase_hub/reference/equibase_parameters.xlsx   code book, tracks, training centers
  data/sales_lots.csv + sales_data/*.csv                 Keeneland and Fasig-Tipton lots: the
      cleaned lot list, enriched per (file, hip) with raw-file columns it dropped
      (session, consignor line, foaling date, covering sire, sold-as, ...)
  data/obs_undertack/                                    OBS lots and under-tack breezes
  data/graded_stakes.csv                                 IFHA graded / group stakes
"""
from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hub_extract import name_key  # noqa: E402

# ----------------------------------------------------------------------------- helpers

DATE_FORMATS = ("%m/%d/%Y", "%m/%d/%y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d %B %Y", "%m-%d-%Y",
                "%b %d, %Y", "%d-%b-%y", "%d-%b-%Y", "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M:%S %p")


def parse_date(v: str) -> str:
    v = (v or "").strip()
    for f in DATE_FORMATS:
        try:
            d = datetime.strptime(v, f)
        except ValueError:
            continue
        return d.strftime("%Y-%m-%d") if 1900 < d.year < 2100 else ""
    return ""


def flag(v: str) -> str:
    v = (v or "").strip().upper()
    return "t" if v in ("Y", "YES", "X", "TRUE", "1") else ("f" if v in ("N", "NO", "FALSE", "0") else "")


def num(v: str) -> str:
    v = re.sub(r"[$,\s]", "", v or "")
    try:
        return str(float(v))
    except ValueError:
        return ""


def year(v: str) -> str:
    m = re.search(r"\b(1[89]\d\d|20\d\d)\b", v or "")
    return m.group(1) if m else ""


SEX = {"FILLY": "F", "COLT": "C", "MARE": "M", "HORSE": "H", "GELDING": "G", "RIDGLING": "R", "STALLION": "H",
       "F": "F", "C": "C", "M": "M", "H": "H", "G": "G", "R": "R"}


def sex(v: str) -> str:
    return SEX.get((v or "").strip().upper(), "")


def hip_number(v: str) -> str:
    m = re.match(r"\s*0*(\d+)", v or "")
    return m.group(1) if m else ""


def category(title: str) -> str:
    s = title.lower()
    if "dispersal" in s:
        return "dispersal"
    if "yearling" in s:
        return "yearling"
    if re.search(r"two[- ]year[- ]olds?|2[- ]?yo|2-y-o", s):
        return "two_year_old"
    if "breeding stock" in s or "broodmare" in s:
        return "breeding_stock"
    if "racing age" in s:
        return "horses_of_racing_age"
    if re.search(r"mixed|all ages|january|november horses|winter|december", s):
        return "mixed"
    # Fasig-Tipton's named sales
    for k, v in (("florida sale", "two_year_old"), ("gulfstream sale", "two_year_old"),
                 ("calder sale", "two_year_old"), ("the july sale", "yearling"), ("the saratoga sale", "yearling"),
                 ("the october sale", "yearling"), ("the november sale", "breeding_stock"),
                 ("turf showcase", "horses_of_racing_age")):
        if k in s:
            return v
    return "other"


def clean_title(t: str) -> str:
    t = re.sub(r"\s*\(?\s*(19|20)\d{2}\s*\)?\s*$", "", t or "")
    return re.sub(r"[\s(]+$", "", t).strip()


def write(out: Path, name: str, header: list[str], rows) -> int:
    n = 0
    with open(out / f"{name}.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in rows:
            w.writerow(r)
            n += 1
    print(f"{name}: {n:,}", flush=True)
    return n


# ----------------------------------------------------------------------------- code book


def codebook(root: Path, out: Path) -> None:
    import openpyxl
    wb = openpyxl.load_workbook(root / "data/equibase_hub/reference/equibase_parameters.xlsx", read_only=True)
    codes, element = {}, None
    for r in wb["Parameters"].iter_rows(values_only=True):
        r = [("" if c is None else str(c).strip()) for c in r] + [""] * 7
        if r[6]:
            element = r[6]
            continue
        if element and r[1] and r[2]:
            code = "" if r[1].lower() == "space" else r[1]
            codes.setdefault((element, code), r[2])
    write(out, "code", ["element", "code", "description"], ((e, c, d) for (e, c), d in codes.items()))
    tracks = {}
    for sheet, tc in (("Track codes", "f"), ("Training centers", "t")):
        rows = list(wb[sheet].iter_rows(values_only=True))[1:]
        for r in rows:
            r = [("" if c is None else str(c).strip()) for c in r] + [""] * 4
            if sheet == "Track codes":
                country, tid, name, st = r[0], r[1], r[2], r[3]
            else:
                country, tid, name, st = r[0], r[1], r[2], r[3]
            if country and tid and name:
                tracks.setdefault((country, tid), (country, tid, name, st, tc))
    write(out, "track", ["country", "track_id", "name", "state_province", "is_training_center"], tracks.values())


# ----------------------------------------------------------------------------- Keeneland / Fasig-Tipton

RAW_ALIASES = {
    "session": ["session"],
    "hip": ["hip", "hip number"],
    "property_line": ["propertyline1", "property line"],
    "consignor_name": ["consignor name", "consignor"],
    "foaling_date": ["dob", "foal date"],
    "foaling_area": ["foaled", "st/ctry foaled", "state foaled"],
    "sire_yob": ["sire yob"],
    "dam_yob": ["dam yob"],
    "bc_nominated": ["nom to breeders cup"],
    "first_foal": ["first foal"],
    "second_foal": ["second foal"],
    "covering_sire": ["coveringsire", "covering sire", "cover"],
    "cover_date": ["cover date", "lastservice"],
    "pregnancy_status": ["pregnancy", "preg.status", "pregnant"],
    "sold_as_code": ["sold as code"],
    "sold_as_description": ["sold as description", "soldas", "sold as"],
    "private_sale": ["private sale"],
    "virtual_inspection": ["virtual inspection"],
    "barn": ["barn"],
}
RAW_FIELDS = list(RAW_ALIASES)


def read_raw(path: Path) -> tuple[dict, Counter]:
    """{hip number: {field: value}} for one raw sale file, plus which fields it had."""
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(text.splitlines()))
    hi = next((i for i, r in enumerate(rows[:5]) if any(c.strip().lower() in ("hip", "hip number") for c in r)), None)
    if hi is None:
        return {}, Counter()
    head = [c.strip().lower().lstrip("﻿").strip('"') for c in rows[hi]]
    col = {}
    for field, names in RAW_ALIASES.items():
        for n in names:
            if n in head:
                col[field] = head.index(n)
                break
    out = {}
    for r in rows[hi + 1:]:
        if len(r) < len(head) - 2:
            continue
        rec = {f: (r[i].strip() if i < len(r) else "") for f, i in col.items()}
        h = hip_number(rec.get("hip", ""))
        if h:
            out.setdefault(h, rec)
    # sessions given as dates -> 1, 2, 3 in date order
    sess = {rec.get("session", "") for rec in out.values()} - {""}
    dated = {s: parse_date(s) for s in sess}
    if sess and all(dated.values()):
        order = {d: i for i, d in enumerate(sorted(set(dated.values())), 1)}
        for rec in out.values():
            s = rec.get("session", "")
            rec["session_date"] = dated.get(s, "")
            rec["session"] = str(order[dated[s]]) if s in dated else ""
    return out, Counter(col.keys())


SALE_COLS = ["house", "title", "year", "category", "start_date", "house_sale_code"]
LOT_COLS = ["house", "title", "year", "hip", "hip_number", "session", "horse_name", "name_key", "sex", "color",
            "year_of_birth", "foaling_date", "foaling_area", "sire_name", "sire_key", "sire_yob", "dam_name",
            "dam_key", "dam_yob", "damsire_name", "damsire_key", "bc_nominated", "first_foal", "second_foal",
            "covering_sire", "cover_date", "pregnancy_status", "sold_as_code", "sold_as_description",
            "property_line", "consignor", "purchaser", "barn", "status", "post_sale", "price_raw", "price_usd",
            "virtual_inspection", "source_path"]
BREEZE_COLS = ["house", "title", "year", "hip", "distance_text", "distance_furlongs", "time_s", "actual_date",
               "expected_date", "set_number", "group_number", "is_bullet"]


def kf_sales(root: Path, only: set[str] | None = None):
    """Keeneland and Fasig-Tipton sales and lots. `only`: just these source files (the monthly
    import adds new sales without re-extracting everything)."""
    raw_dir = root / "sales_data"
    raw_files = {p.name: p for p in raw_dir.glob("*.csv")}
    raw_cache, coverage = {}, Counter()
    sales, lots, seen = {}, [], set()
    missing_raw = set()
    for r in csv.DictReader(open(root / "data/sales_lots.csv", encoding="utf-8")):
        house = "Keeneland" if r["catalog_title"].lower().startswith("keeneland") else "Fasig-Tipton"
        title, yr = clean_title(r["catalog_title"]), r["catalog_year"]
        sf = r["source_file"]
        if only is not None and sf not in only:
            continue
        if sf not in raw_cache:
            p = raw_files.get(sf) or next((v for k, v in raw_files.items() if k.lower() == sf.lower()), None)
            raw_cache[sf], cov = read_raw(p) if p else ({}, Counter())
            coverage.update(cov)
            if p is None:
                missing_raw.add(sf)
        hip = r["hip"].strip()
        if not hip or hip.upper() == "N/A":
            continue
        key = (house, title, yr, hip)
        if key in seen:
            continue
        seen.add(key)
        raw = raw_cache[sf].get(hip_number(hip), {})
        skey = (house, title, yr)
        s = sales.setdefault(skey, [house, title, yr, category(title), "", ""])
        if raw.get("session_date") and (not s[4] or raw["session_date"] < s[4]):
            s[4] = raw["session_date"]
        if r["is_out"] == "1":
            status = "out"
        elif r["is_rna"] == "1":
            status = "rna"
        elif flag(raw.get("private_sale", "")) == "t":
            status = "private"
        elif num(r["price_num"]) and float(r["price_num"]) > 0:
            status = "sold"
        else:
            status = "unknown"
        price = r["price_num"] if num(r["price_num"]) and float(r["price_num"]) > 0 else ""
        name = r["name"].strip()
        unnamed = bool(re.search(r"\sx\s|'\d\d$", name.lower())) or not name
        lots.append([house, title, yr, hip, hip_number(hip), raw.get("session", ""),
                     "" if unnamed else name, "" if unnamed else name_key(name), sex(r["sex"]), r["color"],
                     r["birth_year"], parse_date(raw.get("foaling_date", "")),
                     r["foaled_location"] or raw.get("foaling_area", ""),
                     r["sire"], name_key(r["sire"]), year(raw.get("sire_yob", "")), r["dam"], name_key(r["dam"]),
                     year(raw.get("dam_yob", "")), r["damsire"], name_key(r["damsire"]),
                     flag(raw.get("bc_nominated", "")), flag(raw.get("first_foal", "")),
                     flag(raw.get("second_foal", "")), raw.get("covering_sire", ""),
                     parse_date(raw.get("cover_date", "")), raw.get("pregnancy_status", ""),
                     raw.get("sold_as_code", ""), raw.get("sold_as_description", ""),
                     raw.get("property_line", ""), r["consignor"] or raw.get("consignor_name", "") or raw.get("property_line", ""),
                     r["purchaser"], r["barn"] or raw.get("barn", ""), status, "", r["price_raw"], price,
                     raw.get("virtual_inspection", ""), "sales_data/" + sf])
    print("raw-file columns found (files):", dict(coverage), flush=True)
    print("sales_lots files with no raw file:", sorted(missing_raw), flush=True)
    if only is not None:
        return sales, lots
    print("raw files not in sales_lots:", sorted(set(raw_files) - set(raw_cache)
                                                  - {k for k in raw_files if k.lower() in {s.lower() for s in raw_cache}}),
          flush=True)
    return sales, lots


# ----------------------------------------------------------------------------- OBS

OBS_SKIP = {"121"}  # "Test 2019": a test catalog, not a sale


def obs_sales(root: Path):
    d = root / "data/obs_undertack"
    meta = {str(m["sale_id"]): m for m in json.loads((d / "sales_1_160.json").read_text())}
    sales, lots, breezes = {}, [], []
    for p in sorted(d.glob("sale_*.csv")):
        for r in csv.DictReader(open(p, encoding="utf-8")):
            sid = r["sale_id"]
            if sid in OBS_SKIP or sid not in meta:
                continue
            m = meta[sid]
            yr = m["sale_starts"][:4]
            title = "OBS " + re.sub(r"\s+", " ", re.sub(r"\b(19|20)\d{2}\b|^OBS\s+", "", m["sale_name"])).strip()
            cat = {"2yo": "two_year_old", "yearling": "yearling", "mixed": "mixed"}.get(m["sale_category"], "other")
            sales.setdefault(("OBS", title, yr), ["OBS", title, yr, cat, m["sale_starts"][:10], sid])
            hp, rp = num(r["hammer_price"]), num(r["sale_price_rna"])
            if r["in_out_status"] == "O":
                status, price = "out", ""
            elif r["rna_summary_indicator"] == "Y":
                status = "rna"
                price = rp if rp and float(rp) > 0 else (str(abs(float(hp))) if hp else "")
            elif hp and float(hp) > 0:
                status, price = "sold", hp
            else:
                status, price = "unknown", ""
            hip = r["hip_number"].strip()
            name = r["horse_name"].strip()
            lots.append(["OBS", title, yr, hip, hip_number(hip), r["session_number"], name, name_key(name),
                         sex(r["sex"]), r["color"], r["foaling_year"], parse_date(r["foaling_date"]),
                         r["foaling_area"].strip(), r["sire_name"], name_key(r["sire_name"]), "", r["dam_name"],
                         name_key(r["dam_name"]), "", r["dam_sire"], name_key(r["dam_sire"]), "", "", "", "", "", "",
                         "", "", r["consignor_name"], r["consignor_name"],
                         "" if r["buyer_name"] in ("RNA", "OUT") else r["buyer_name"], "", status,
                         flag(r["post_sale_indicator"]), r["hammer_price"], price, "",
                         "data/obs_undertack/" + p.name])
            dist = r["ut_distance"].strip()
            if dist or r["ut_time"].strip():
                fur = {"1/8": "1", "1/4": "2", "3/8": "3"}.get(dist, "")
                breezes.append(["OBS", title, yr, hip, dist, fur, num(r["ut_time"]), parse_date(r["ut_actual_date"]),
                                parse_date(r["ut_expected_date"]), r["ut_set"], r["ut_group"],
                                flag(r["is_bt"])])
    return sales, lots, breezes


# ----------------------------------------------------------------------------- IFHA


def ifha(root: Path, out: Path) -> None:
    races, placings = {}, []
    for r in csv.DictReader(open(root / "data/graded_stakes.csv", encoding="utf-8")):
        rid = r["race_id"]
        races.setdefault(rid, [rid, r["Race Name"], r["Country"], r["Track"], r["Date (ISO)"], r["Race Year"],
                               r["Grade"] or r["Group"], r["Distance"], num(r["Distance (Metres)"]).split(".")[0],
                               r["Age"], r["Race Conditions"], num(r["Purse"]), num(r["Purse (Local)"]),
                               r["Purse Currency"], r["Purse Source"]])
        name = re.sub(r"\s*\([A-Z]{2,4}\)\s*$", "", r["Horse Name"]).strip()
        sfx = r["Horse Country Suffix"] if r["Horse Country Suffix"] not in ("N/A", "") else ""
        placings.append([rid, r["Place"] if r["Place"].isdigit() else "", name, name_key(name), sfx,
                         year(r["Foaling Year"] or r["Year Foaled"]), sex(r["Sex"]), r["Colour"], r["Jockey"]])
    write(out, "ifha_race", ["ifha_race_id", "race_name", "country", "track", "race_date", "race_year", "grade",
                             "distance_text", "distance_m", "age", "conditions", "purse_usd", "purse_local",
                             "purse_currency", "purse_source"], races.values())
    write(out, "ifha_placing", ["ifha_race_id", "place", "horse_name", "name_key", "country_suffix",
                                "year_foaled", "sex", "colour", "jockey"], placings)


def main(root: str, out_dir: str) -> None:
    root, out = Path(root), Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    codebook(root, out)
    s1, l1 = kf_sales(root)
    s2, l2, b = obs_sales(root)
    write(out, "sale", SALE_COLS, [*s1.values(), *s2.values()])
    write(out, "lot", LOT_COLS, [*l1, *l2])
    write(out, "breeze", BREEZE_COLS, b)
    status = Counter(x[LOT_COLS.index("status")] for x in [*l1, *l2])
    print("lot status:", dict(status), flush=True)
    ifha(root, out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
