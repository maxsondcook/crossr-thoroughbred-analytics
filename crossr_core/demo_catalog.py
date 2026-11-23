"""Synthetic portfolio catalog.

Every horse, fee, race, cross, and sale in this module is invented for the
demonstration. Names are not aliases for real Thoroughbreds. Nothing here is
read from Postgres, and a miss returns an empty result rather than falling
through to the historical database.

The mating ranker and the inbreeding report call the same pure functions the
private app uses (crossr_core.roles is unrelated; main.compute_inbreeding),
but only on these trees.
"""

from __future__ import annotations

import math
import re
from typing import Any

DISCLOSURE = (
    "Synthetic portfolio catalog. These records were written for the demonstration. "
    "They are not the historical database and they are not facts about real horses."
)

# Interval width matches the published held-out noise in docs/sales-model.md
# (an 80% range of about 3.8x). The center is not a fitted forecast.
_Z80 = 1.2815515655446004
_SIGMA = math.log(3.8) / _Z80

UPCOMING_ID = "northwind-november-2026"
UPCOMING_TITLE = "Northwind November Breeding Stock Sale (2026)"
PAST_ID = 9001
PAST_TITLE = "Northwind September Yearling Sale (2025)"


def _raw(name: str, year: int, sire: dict | None = None, dam: dict | None = None) -> dict:
    return {"Horse": f"{name} ({year})", "Sire": sire, "Dam": dam}


def _leaf(name: str, year: int) -> dict:
    return _raw(name, year)


def _trim(node: dict | None, depth: int = 0, max_depth: int = 5) -> dict | None:
    if not node or depth > max_depth:
        return None
    horse = str(node.get("Horse") or "")
    match = re.match(r"^(.*)\s+\((\d{4})\)$", horse)
    name, year = (match.group(1), match.group(2)) if match else (horse, "")
    return {
        "name": name,
        "year": year,
        "display": horse,
        "key": re.sub(r"[^A-Z0-9 ]", "", name.upper()),
        "sire": _trim(node.get("Sire"), depth + 1, max_depth) if depth < max_depth else None,
        "dam": _trim(node.get("Dam"), depth + 1, max_depth) if depth < max_depth else None,
    }


def _clean(name: str) -> str:
    text = re.sub(r"\(.*?\)", "", name or "")
    text = text.replace(".", "").replace("'", "").replace(",", "")
    return " ".join(text.split()).upper()


def _year_in(name: str) -> str:
    match = re.search(r"\((\d{4})\)", name or "")
    return match.group(1) if match else ""


# Shared ancestors. Lumen Code appears on both sides of Key of Virginia so
# compute_inbreeding reports a real coefficient on a synthetic tree.
_LUMEN = _raw(
    "Lumen Code", 2001,
    _raw("Glass Hill", 1991, _leaf("Northwind Bell", 1981), _leaf("Hill Chorus", 1983)),
    _raw("Code Review", 1993, _leaf("Paper Lantern", 1982), _leaf("Review Copy", 1984)),
)
_CEDAR = _raw("Cedar Banner", 2008, _LUMEN, _raw("Banner Day", 1998, _leaf("Day Book", 1988), _leaf("Red Ribbon", 1990)))
_LANTERN = _raw(
    "Lantern Code", 2004,
    _raw("Bell Foundry", 1994, _leaf("Foundry Bell", 1984), _leaf("Iron Page", 1986)),
    _raw("Lantern Song", 1996, _leaf("Song Book", 1986), _leaf("Soft Light", 1988)),
)
_HARBOR = _raw("Harbor Mischief", 2014, _LANTERN, _raw("Harbor Belle", 2006, _leaf("Belle Harbor", 1996), _leaf("Quiet Cove", 1998)))
_IRON = _raw("Iron Lantern", 2016, _HARBOR, _raw("Iron Chorus", 2008, _leaf("Chorus Bell", 1998), _leaf("Iron Maple", 1999)))
_PAPER = _raw(
    "Paper Trail", 1999,
    _raw("Trail Marker", 1989, _leaf("Marker Stone", 1979), _leaf("Trail Note", 1981)),
    _raw("Paper Chorus", 1991, _leaf("Chorus Note", 1981), _leaf("Blank Page", 1983)),
)
_VIRGINIA_DAM = _raw("Virginia Chorus", 2006, _LUMEN, _raw("Virginia Page", 1996, _leaf("Page Note", 1986), _leaf("Bay Chorus", 1988)))
_KEY = _raw("Key of Virginia", 2016, _CEDAR, _VIRGINIA_DAM)
_ZENITH = _raw("Zenith Star", 2009, _PAPER, _raw("Star Chorus", 2000, _leaf("Chorus Star", 1990), _leaf("Night Page", 1992)))
_MAPLE = _raw("Maple Chorus", 2015, _CEDAR, _raw("Maple Page", 2005, _leaf("Page Maple", 1995), _leaf("Red Maple", 1997)))
_LANTERN_KEY = _raw("Lantern Key", 2017, _IRON, _KEY)
_COLT = _raw("Northwind Colt", 2025, _HARBOR, _MAPLE)
_LEDGER_SIRE = _raw("Ledger Book", 1992, _leaf("Book End", 1982), _leaf("Double Note", 1984))
_LEDGER_OLD = _raw("Double Ledger", 2002, _LEDGER_SIRE, _raw("Old Margin", 1994, _leaf("Margin Note", 1984), _leaf("First Copy", 1986)))
_LEDGER_YOUNG = _raw("Double Ledger", 2023, _HARBOR, _raw("Young Margin", 2014, _leaf("Margin Star", 2004), _leaf("Second Copy", 2006)))
_CHORUS_KEY = _raw("Chorus Key", 2019, _HARBOR, _raw("Lumen Daughter", 2010, _LUMEN, _leaf("Daughter Song", 2000)))


def _horse(
    tree: dict,
    *,
    sex: str,
    profile_type: str,
    stallion: dict | None = None,
    race_starts: list | None = None,
    family: list | None = None,
    progeny: list | None = None,
) -> dict:
    label = tree["Horse"]
    match = re.match(r"^(.*)\s+\((\d{4})\)$", label)
    name, year = match.group(1), match.group(2)
    starts = race_starts or []
    totals = {"starts": 0, "firsts": 0, "seconds": 0, "thirds": 0, "earnings": 0}
    seasons: dict[str, dict] = {}
    for start in starts:
        season = start["race_date"][:4]
        bucket = seasons.setdefault(season, {
            "season": int(season), "age": "", "starts": 0, "firsts": 0, "seconds": 0, "thirds": 0,
            "earnings": 0, "earnings_display": "$0", "accomplishments": "Synthetic portfolio start",
        })
        place = str(start.get("place") or "")
        earned = int(start.get("earnings") or 0)
        bucket["starts"] += 1
        bucket["earnings"] += earned
        totals["starts"] += 1
        totals["earnings"] += earned
        if place == "1":
            bucket["firsts"] += 1
            totals["firsts"] += 1
        elif place == "2":
            bucket["seconds"] += 1
            totals["seconds"] += 1
        elif place == "3":
            bucket["thirds"] += 1
            totals["thirds"] += 1
    for bucket in seasons.values():
        bucket["earnings_display"] = f"${bucket['earnings']:,}"
    return {
        "name": name,
        "year": year,
        "display": label,
        "key": f"{_clean(name)} ({year})",
        "clean": _clean(name),
        "sex": sex,
        "profile_type": profile_type,
        "tree": tree,
        "stallion": stallion,
        "race_starts": starts,
        "race_record": list(seasons.values()),
        "race_totals": totals,
        "family": family or [],
        "progeny": progeny or [],
    }


def _stallion_card(**kwargs) -> dict:
    base = {
        "surface": "Dirt",
        "status": "active",
        "height": "16.1",
        "conformation": "Synthetic catalog description. Not a measurement of a real horse.",
        "major_wins": "Synthetic portfolio stakes",
        "career_highlight": "Demonstration record only.",
        "broodmare_rank": None,
        "mares_bred_2025": kwargs.get("mares_bred_2026"),
        "live_foal_2025": "78%",
        "live_foal_2024": "76%",
        "progeny_stats": {},
        "legacy_progeny": {},
    }
    base.update(kwargs)
    fee = base.get("stud_fee_num") or 0
    base["stud_fee"] = f"${fee:,}" if fee else "Private / N/A"
    base["badge"] = "Pensioned" if base.get("status") == "pensioned" else "Active"
    return base


_ZENITH_STARTS = [
    {"race_date": "2012-06-09", "track": "Northwind Park", "race_name": "Portfolio Oaks", "place": "1", "grade": "1", "class": "G1", "earnings": 240000},
    {"race_date": "2012-11-03", "track": "Northwind Park", "race_name": "Portfolio Classic", "place": "1", "grade": "1", "class": "G1", "earnings": 400000},
    {"race_date": "2013-08-17", "track": "Red Maple", "race_name": "Synthetic Distaff", "place": "2", "grade": "1", "class": "G1", "earnings": 80000},
]

HORSES: list[dict] = [
    _horse(_HARBOR, sex="H", profile_type="stallion", progeny=[
        {"name": "Chorus Key", "year": "2019", "sex": "F", "status": "G1W", "damsire": "Lumen Code", "earnings": 640000},
        {"name": "Northwind Colt", "year": "2025", "sex": "C", "status": "", "damsire": "Cedar Banner", "earnings": 0},
    ], stallion=_stallion_card(
        farm="Northwind Stud", year_foaled=2014, entered_stud=2018, stud_fee_num=25000, rank=1,
        mares_bred_2026=96, crop="Mature stallion", surface="Dirt", sire="Lantern Code", dam="Harbor Belle",
        progeny_racing={"Crops": 6, "Foals": 180, "Starters": 120, "Blacktype Winners": 14, "Graded Blacktype Winners": 4, "Starters %": "67%"},
        progeny_earnings={"Earnings": 9200000, "Avg Earnings Index": 1.48},
    )),
    _horse(_CEDAR, sex="H", profile_type="stallion", stallion=_stallion_card(
        farm="Red Maple Farm", year_foaled=2008, entered_stud=2012, stud_fee_num=15000, rank=2,
        mares_bred_2026=74, crop="Mature stallion", surface="Turf", sire="Lumen Code", dam="Banner Day",
        progeny_racing={"Crops": 10, "Foals": 310, "Starters": 210, "Blacktype Winners": 18, "Graded Blacktype Winners": 5},
        progeny_earnings={"Earnings": 12100000, "Avg Earnings Index": 1.31},
    )),
    _horse(_LUMEN, sex="H", profile_type="stallion", stallion=_stallion_card(
        farm="Glass Hill", year_foaled=2001, entered_stud=2005, stud_fee_num=40000, rank=3,
        mares_bred_2026=110, crop="Mature stallion", surface="Both", sire="Glass Hill", dam="Code Review",
        progeny_racing={"Crops": 16, "Foals": 900, "Starters": 640, "Blacktype Winners": 52, "Graded Blacktype Winners": 16},
        progeny_earnings={"Earnings": 41000000, "Avg Earnings Index": 1.72},
    )),
    _horse(_IRON, sex="H", profile_type="stallion", stallion=_stallion_card(
        farm="Northwind Stud", year_foaled=2016, entered_stud=2020, stud_fee_num=8500, rank=4,
        mares_bred_2026=48, crop="Young stallion", surface="Dirt", sire="Harbor Mischief", dam="Iron Chorus",
        progeny_racing={"Crops": 3, "Foals": 70, "Starters": 28, "Blacktype Winners": 2, "Graded Blacktype Winners": 0},
        progeny_earnings={"Earnings": 1400000, "Avg Earnings Index": 1.05},
    )),
    _horse(_PAPER, sex="H", profile_type="stallion", stallion=_stallion_card(
        farm="Quiet Pages", year_foaled=1999, entered_stud=2003, stud_fee_num=0, rank=5,
        mares_bred_2026=0, crop="Pensioned", surface="Dirt", status="pensioned",
        sire="Trail Marker", dam="Paper Chorus",
        progeny_racing={"Crops": 18, "Foals": 700, "Starters": 500, "Blacktype Winners": 22, "Graded Blacktype Winners": 6},
        progeny_earnings={"Earnings": 18000000, "Avg Earnings Index": 1.11},
    )),
    _horse(_KEY, sex="M", profile_type="broodmare", family=[{
        "ordinal": "1st dam", "name": "Virginia Chorus", "year": "2006", "sire": "Lumen Code", "status": "SW",
        "racing": ["Synthetic allowance winner"],
        "produce": [
            {"name": "Key of Virginia", "year": "2016", "sex": "F", "sire": "Cedar Banner", "status": "SW", "is_subject": True, "races": ["Portfolio Oaks"]},
            {"name": "Second Key", "year": "2018", "sex": "F", "sire": "Harbor Mischief", "status": "", "races": []},
        ],
    }]),
    _horse(_ZENITH, sex="M", profile_type="racing_female", race_starts=_ZENITH_STARTS, family=[{
        "ordinal": "1st dam", "name": "Star Chorus", "year": "2000", "sire": "Chorus Star", "status": "",
        "racing": ["Unplaced in the synthetic catalog"],
        "produce": [{"name": "Zenith Star", "year": "2009", "sex": "F", "sire": "Paper Trail", "status": "G1W", "is_subject": True, "races": ["Portfolio Classic"]}],
    }]),
    _horse(_MAPLE, sex="M", profile_type="broodmare"),
    _horse(_LANTERN_KEY, sex="M", profile_type="broodmare"),
    _horse(_COLT, sex="C", profile_type="racing_male"),
    _horse(_CHORUS_KEY, sex="F", profile_type="racing_female", race_starts=[
        {"race_date": "2022-05-14", "track": "Northwind Park", "race_name": "Synthetic Oaks", "place": "1", "grade": "1", "class": "G1", "earnings": 300000},
    ]),
    _horse(_LEDGER_OLD, sex="H", profile_type="stallion", stallion=_stallion_card(
        farm="Quiet Pages", year_foaled=2002, entered_stud=2006, stud_fee_num=0, rank=9,
        mares_bred_2026=0, status="inactive", surface="Dirt", sire="Ledger Book", dam="Old Margin",
        badge="Historical",
    )),
    _horse(_LEDGER_YOUNG, sex="C", profile_type="racing_male"),
]


def _by_clean() -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for horse in HORSES:
        grouped.setdefault(horse["clean"], []).append(horse)
    return grouped


def _find(query: str) -> tuple[dict | None, dict | None]:
    """Return (horse, ambiguous_payload)."""
    cleaned = _clean(query)
    year = _year_in(query)
    matches = list(_by_clean().get(cleaned, []))
    if year:
        matches = [horse for horse in matches if horse["year"] == year]
    if not matches:
        return None, None
    if len(matches) > 1 and not year:
        return None, {
            "ambiguous": True,
            "key": cleaned,
            "name": matches[0]["name"],
            "years": sorted(horse["year"] for horse in matches),
            "display": matches[0]["name"],
            "synthetic": True,
            "disclosure": DISCLOSURE,
        }
    return matches[0], None


def _scope(payload: dict) -> dict:
    payload["synthetic"] = True
    payload["data_scope"] = "synthetic_portfolio"
    payload["disclosure"] = DISCLOSURE
    return payload


def _ancestors(node: dict | None, found: set[str] | None = None) -> set[str]:
    found = found if found is not None else set()
    if not node:
        return found
    horse = str(node.get("Horse") or "")
    name = re.sub(r"\s*\(\d{4}\)$", "", horse).strip().upper()
    if name:
        found.add(name)
    _ancestors(node.get("Sire"), found)
    _ancestors(node.get("Dam"), found)
    return found


def search(query: str, limit: int = 15) -> dict:
    cleaned = _clean(query)
    if len(cleaned) < 2:
        return _scope({"results": []})
    scored = []
    seen = set()
    for horse in HORSES:
        if horse["key"] in seen:
            continue
        name = horse["clean"]
        if name == cleaned:
            rank = 0
        elif name.startswith(cleaned):
            rank = 1
        elif cleaned in name:
            rank = 2
        else:
            continue
        seen.add(horse["key"])
        scored.append((rank, horse["name"], horse))
    scored.sort(key=lambda item: (item[0], item[1], item[2]["year"]))
    results = [{
        "key": horse["key"],
        "name": horse["name"],
        "year": horse["year"],
        "display": horse["display"],
        "has_pedigree": True,
        "has_profile": True,
        "farm": (horse.get("stallion") or {}).get("farm"),
        "synthetic": True,
    } for _, _, horse in scored[:limit]]
    return _scope({"results": results})


def stallion_rows() -> list[dict]:
    rows = []
    for horse in HORSES:
        card = horse.get("stallion")
        if not card or card.get("status") == "inactive":
            continue
        rows.append({
            "key": horse["key"],
            "name": horse["name"],
            "sire": card.get("sire"),
            "dam": card.get("dam"),
            "stud_fee": card.get("stud_fee"),
            "stud_fee_num": card.get("stud_fee_num") or 0,
            "farm": card.get("farm"),
            "mares_bred_2026": card.get("mares_bred_2026"),
            "entered_stud": card.get("entered_stud"),
            "crop": card.get("crop"),
            "badge": card.get("badge"),
            "rank": card.get("rank") or 999,
            "surface": card.get("surface"),
            "synthetic": True,
        })
    rows.sort(key=lambda row: (row["rank"], row["name"]))
    return rows


def stallions(**filters) -> dict:
    rows = stallion_rows()
    query = _clean(filters.get("q") or "")
    farm = (filters.get("farm") or "").replace("_", " ").strip().lower()
    kept = []
    for row in rows:
        if query and query not in _clean(row["name"]) and query not in _clean(row["key"]):
            continue
        if farm and farm not in (row.get("farm") or "").lower():
            continue
        fee = row.get("stud_fee_num") or 0
        if filters.get("min_fee") is not None and fee < int(filters["min_fee"]):
            continue
        if filters.get("max_fee") is not None and fee > int(filters["max_fee"]):
            continue
        kept.append(row)
    return _scope({"stallions": kept, "total": len(kept), "source": "synthetic_portfolio", "ms": 0})


def farms() -> dict:
    names = sorted({row["farm"] for row in stallion_rows() if row.get("farm")})
    return _scope({"farms": names})


def regions() -> dict:
    return _scope({"regions": [
        {"region": "Kentucky", "count": 4},
        {"region": "New York", "count": 1},
    ]})


def profile(name: str) -> dict | None:
    horse, ambiguous = _find(name)
    if ambiguous:
        return ambiguous
    if not horse:
        return None
    card = dict(horse["stallion"]) if horse.get("stallion") else None
    if card:
        card["sire"] = card.get("sire")
        card["dam"] = card.get("dam")
    classification = {
        "profile_type": horse["profile_type"],
        "is_stallion": horse["profile_type"] == "stallion",
        "stallion_status": (card or {}).get("status"),
        "sex": {"H": "Horse", "M": "Mare", "F": "Filly", "C": "Colt"}.get(horse["sex"], horse["sex"]),
    }
    rankings = {"lists": [], "rows": {}, "columns": {}}
    if card and card.get("status") != "pensioned":
        rankings = {
            "lists": [{"id": "synthetic_general", "label": "Synthetic general sire list", "group": "portfolio"}],
            "columns": {"synthetic_general": [
                {"key": "year", "label": "Year", "type": "number"},
                {"key": "rank", "label": "Rank", "type": "number"},
            ]},
            "rows": {"synthetic_general": [{"year": 2025, "rank": card.get("rank"), "earnings": None}]},
        }
    inbreeding = _inbreeding(horse["tree"])
    payload = {
        "key": horse["clean"],
        "name": horse["name"],
        "year": horse["year"],
        "display": horse["display"],
        "has_profile": True,
        "has_pedigree": True,
        "stallion": card,
        "race_record": horse["race_record"],
        "race_totals": horse["race_totals"],
        "race_wins": [start for start in horse["race_starts"] if str(start.get("place")) == "1"],
        "race_starts": horse["race_starts"],
        "pedigree": _trim(horse["tree"]),
        "inbreeding": inbreeding,
        "top_progeny": [
            {"name": row["name"], "year": row["year"], "status": row.get("status") or "", "earnings": row.get("earnings") or 0}
            for row in horse.get("progeny") or []
        ],
        "bms_crosses": [],
        "stud_book": _stud_book(card),
        "broodmare_sire": [],
        "sire_rankings": rankings,
        "female_family": horse["family"],
        "ambiguous": False,
        "years": [horse["year"]],
        "classification": classification,
        "identity_note": None,
    }
    return _scope(payload)


def _stud_book(card: dict | None) -> list[dict]:
    if not card or not card.get("entered_stud"):
        return []
    year = int(card["entered_stud"])
    fee = card.get("stud_fee") or "Private / N/A"
    mares = card.get("mares_bred_2026") or 0
    return [
        {"year": year, "stud_fee": fee, "mares_bred": max(mares - 10, 0), "live_foal_pct": "74%"},
        {"year": 2025, "stud_fee": fee, "mares_bred": card.get("mares_bred_2025") or mares, "live_foal_pct": card.get("live_foal_2025")},
        {"year": 2026, "stud_fee": fee, "mares_bred": mares, "live_foal_pct": None},
    ]


def _inbreeding(tree: dict) -> dict:
    try:
        import main
        # Empty map: do not expand a leaf from the historical pedigree cache.
        return main.compute_inbreeding(tree, pedigree_db={})
    except Exception:
        return {"cross_inbreeding": [], "sire_side_linebreeding": [], "dam_side_linebreeding": [], "coefficient": 0, "coefficient_pct": 0}


def breeding(name: str, limit: int = 10) -> dict:
    horse, ambiguous = _find(name)
    if ambiguous:
        return _scope({"kind": "none", "reason": "ambiguous", "years": ambiguous.get("years") or [], "rows": []})
    if not horse:
        return _scope({"kind": "none", "rows": [], "reason": "not_found"})
    if horse["profile_type"] in ("broodmare", "racing_female"):
        rows = []
        for stallion in stallion_rows():
            if stallion["name"] == horse["name"] or (stallion.get("stud_fee_num") or 0) <= 0:
                continue
            if _clean(stallion["name"]) in _ancestors(horse["tree"]):
                continue
            rows.append({
                "name": stallion["name"],
                "location": stallion.get("farm"),
                "stud_fee": stallion.get("stud_fee"),
                "evidence": "Synthetic graded cross" if stallion["name"] == "Harbor Mischief" else "Catalog alternative",
            })
        return _scope({"kind": "suggested_stallions", "rows": rows[:limit]})
    rows = []
    for stallion in stallion_rows():
        if stallion["name"] == horse["name"]:
            continue
        rows.append({
            "name": stallion["name"],
            "location": stallion.get("farm"),
            "stud_fee": stallion.get("stud_fee"),
            "similarity": 36 if stallion["name"] != "Harbor Mischief" else 52,
        })
    return _scope({"kind": "similar_stallions", "rows": rows[:limit]})


def similarity(a: str, b: str) -> dict | None:
    left, left_amb = _find(a)
    right, right_amb = _find(b)
    if left_amb or right_amb or not left or not right:
        return None
    shared = sorted(_ancestors(left["tree"]) & _ancestors(right["tree"]))
    left_n = max(len(_ancestors(left["tree"])), 1)
    percent = round(100 * len(shared) / left_n, 1)
    label = "Same horse" if left["key"] == right["key"] else "Shared ancestors"
    return _scope({"percent": percent, "label": label, "shared_ancestors": shared[:12]})


def _suggestion(stallion: dict, mare: dict) -> dict:
    cross = None
    if stallion["name"] == "Harbor Mischief":
        cross = {
            "name": "Chorus Key",
            "foal_name": "Chorus Key",
            "status": "G1W",
            "sex": "F",
            "sire": "Harbor Mischief",
            "dam": "Lumen Daughter",
            "damsire": "Lumen Code",
            "wins": ["Synthetic Oaks"],
            "similarity": 28,
        }
    return {
        "name": stallion["name"],
        "rank": stallion.get("rank"),
        "stud_fee": stallion.get("stud_fee"),
        "stud_fee_num": stallion.get("stud_fee_num") or 0,
        "surface": stallion.get("surface"),
        "has_lineage": stallion["name"] == "Harbor Mischief",
        "crosses": [cross] if cross else [],
        "cross_meta": [cross] if cross else [],
        "reasons_by_tier": {
            "Cross": [
                "Synthetic graded-stakes cross: daughters of Lumen Code have one portfolio G1 winner by Harbor Mischief."
            ] if cross else ["No synthetic graded cross on file. Ranked as a fee and surface alternative."],
            "Constraint": ["Stallions already in the mare's three-generation pedigree are excluded."],
        },
    }


def suggest(mare: str, surface: str = "neither", min_fee: int | None = None, max_fee: int | None = None, region: str | None = None) -> dict:
    horse, ambiguous = _find(mare)
    if ambiguous:
        return {"error": "ambiguous_year", "mare": ambiguous["name"], "years": ambiguous["years"]}
    if not horse:
        return {"error": "not_found"}
    present = _ancestors(horse["tree"])
    suggestions = []
    for stallion in stallion_rows():
        fee = stallion.get("stud_fee_num") or 0
        if fee <= 0 or stallion.get("badge") == "Pensioned":
            continue
        if _clean(stallion["name"]) in present:
            continue
        if min_fee is not None and fee < int(min_fee):
            continue
        if max_fee is not None and fee > int(max_fee):
            continue
        if region and region.lower().startswith("new") and stallion["farm"] != "Quiet Pages":
            continue
        if surface == "turf" and stallion.get("surface") == "Dirt":
            continue
        if surface == "dirt" and stallion.get("surface") == "Turf":
            continue
        suggestions.append(_suggestion(stallion, horse))
    suggestions.sort(key=lambda row: (0 if row["crosses"] else 1, row.get("rank") or 99))
    damsire = None
    dam = horse["tree"].get("Dam") or {}
    sire = dam.get("Sire") or {}
    if sire.get("Horse"):
        damsire = re.sub(r"\s*\(\d{4}\)$", "", sire["Horse"]).strip()
    return _scope({
        "mare": horse["name"],
        "mare_key": horse["clean"],
        "damsire": damsire,
        "surface": surface,
        "suggestions": suggestions,
        "lineage_groups": [{
            "anchor": "Harbor Mischief",
            "over_budget": bool(max_fee is not None and 25000 > int(max_fee)),
        }] if any(row["name"] == "Harbor Mischief" for row in suggestions) or (max_fee and int(max_fee) < 25000) else [],
        "broodmare": {
            "mare": horse["name"],
            "pedigree": _trim(horse["tree"]),
            "female_family": horse["family"],
            "race_record": horse["race_record"],
            "race_totals": horse["race_totals"],
            "inbreeding": _inbreeding(horse["tree"]),
        },
        "method": (
            "Rule-based ranker on the synthetic catalog: graded-stakes cross first, "
            "then stud fee, surface, and a kinship exclusion for ancestors already in the mare."
        ),
    })


def lineage(stallion: str, max_fee: int | None = None) -> dict:
    options = []
    for row in stallion_rows():
        if row["name"] == "Iron Lantern" and _clean(stallion) == _clean("Harbor Mischief"):
            if max_fee is not None and (row.get("stud_fee_num") or 0) > int(max_fee):
                continue
            options.append({"name": row["name"], "rank": row["rank"], "stud_fee": row["stud_fee"], "relation": "Son"})
    return _scope({"stallion": stallion, "options": options})


def crosses(stallion: str, limit: int = 20) -> dict:
    if _clean(stallion) != _clean("Harbor Mischief"):
        return _scope({"stallion": stallion, "crosses": []})
    return _scope({"stallion": "Harbor Mischief", "crosses": [{
        "broodmare_sire": "Lumen Code",
        "rank": 3,
        "winners": [{"name": "Chorus Key", "status": "G1W", "dam": "Lumen Daughter"}],
    }][:limit]})


def report(sire: str, dam: str) -> dict:
    sire_horse, sire_amb = _find(sire)
    dam_horse, dam_amb = _find(dam)
    if sire_amb or dam_amb:
        amb = sire_amb or dam_amb
        return {"error": "ambiguous_year", "mare": amb["name"], "years": amb["years"]}
    if not sire_horse or not dam_horse:
        return {"error": "not_found"}
    foal = _raw(
        f"{sire_horse['name']} x {dam_horse['name']}",
        2027,
        sire_horse["tree"],
        dam_horse["tree"],
    )
    inbreeding = _inbreeding(foal)
    return _scope({
        "foal_name": f"Hypothetical {sire_horse['name']} filly",
        "sire": sire_horse["name"],
        "dam": dam_horse["name"],
        "pedigree": _trim(foal),
        "female_family": dam_horse["family"],
        "inbreeding": inbreeding,
        "similar_crosses": [{
            "name": "Chorus Key",
            "status": "G1W",
            "relation": "Synthetic graded winner on the Harbor Mischief x Lumen Code cross",
            "source": "sire_cross",
            "similarity": 28,
            "similarity_label": "Shared ancestors",
        }],
        "auction_history": [{
            "name": "Northwind Colt",
            "sale": PAST_TITLE,
            "price_raw": "$180,000",
            "price_num": 180000,
            "relation": "Synthetic yearling by the same sire",
        }],
        "similar_stallions": [
            {"name": "Iron Lantern", "similarity": 62, "similarity_label": "Son of the sire"},
        ],
        "method": "Pedigree is the sire tree over the dam tree. Inbreeding is main.compute_inbreeding on that tree.",
    })


def _price_band(median: int) -> dict:
    return {
        "median": median,
        "low": round(median / math.exp(0.67448975 * _SIGMA)),
        "high": round(median * math.exp(0.67448975 * _SIGMA)),
        "p10": round(median / 3.8),
        "p90": round(median * 3.8),
        "boom_pct": 1.8,
        "in_sample": False,
        "illustrative": True,
        "note": (
            "Illustrative interval on a synthetic lot. The 80% width matches the published "
            "held-out noise level in docs/sales-model.md. This center was not fit on historical sales, "
            "and the published R² and AUC figures were not reproduced in this run."
        ),
    }


_YEARLING_BAND = _price_band(75000)

LOTS = {
    UPCOMING_ID: [
        {
            "hip": "1",
            "id": "nw-2026-1",
            "name": "Lantern Key",
            "year": "2017",
            "sex": "M",
            "sex_letter": "M",
            "sire": "Iron Lantern",
            "dam": "Key of Virginia",
            "damsire": "Cedar Banner",
            "color": "B",
            "consignor": "Northwind Stud",
            "book": "1",
            "session": "1",
            "covering_sire": "Harbor Mischief",
            "pregnant": "PR",
            "sold_as": "Broodmare",
            "sold_as_kind": "Broodmare",
            "catalog_title": UPCOMING_TITLE,
            "birth_year": 2017,
            "filter_price": None,
            "filter_price_source": "unknown",
        },
        {
            "hip": "2",
            "id": "nw-2026-2",
            "name": "Northwind Colt",
            "year": "2025",
            "sex": "C",
            "sex_letter": "C",
            "sire": "Harbor Mischief",
            "dam": "Maple Chorus",
            "damsire": "Cedar Banner",
            "color": "CH",
            "consignor": "Northwind Stud",
            "book": "1",
            "session": "1",
            "sold_as": "Yearling",
            "sold_as_kind": "Yearling",
            "catalog_title": UPCOMING_TITLE,
            "birth_year": 2025,
            "hip_pct": 0.05,
            "filter_price": _YEARLING_BAND["median"],
            "filter_price_source": "expected_market_mid",
            "filter_price_low": _YEARLING_BAND["low"],
            "filter_price_high": _YEARLING_BAND["high"],
        },
    ],
}

_MARKS: dict[tuple, dict] = {}


def _mark(catalog_id: str, hip: str) -> dict:
    return _MARKS.get((str(catalog_id), str(hip)), {})


def sales_years() -> dict:
    return _scope({"years": [2026, 2025]})


def sales_catalogs(year: int | None = None) -> dict:
    catalogs = []
    if year in (None, 2025):
        catalogs.append({"id": PAST_ID, "title": PAST_TITLE, "year": 2025, "synthetic": True})
    return _scope({"catalogs": catalogs})


def _past_lots() -> list[dict]:
    return [{
        "id": 9001001,
        "hip": "12",
        "name": "Sample Yearling",
        "sex": "C",
        "sex_letter": "C",
        "sire": "Harbor Mischief",
        "dam": "Maple Chorus",
        "damsire": "Cedar Banner",
        "price_num": 180000,
        "price_raw": "$180,000",
        "is_rna": False,
        "is_out": False,
        "catalog_title": PAST_TITLE,
        "year": 2025,
        "birth_year": 2024,
        "sold_as": "Yearling",
        "type": "Yearling",
        "status": "sold",
        "synthetic": True,
        "model_price": DEMO_MODEL_PRICE,
    }]


# The layout of a final-model prediction (crossr_core/price_predictions.py), with invented
# numbers: the real model only scores the private sale records.
DEMO_MODEL_PRICE = {
    "price": 150000.0,
    "low_80": 70000.0,
    "high_80": 320000.0,
    "actual_price": 180000.0,
    "sold": True,
    "trained_through": 2024,
    "model": "illustrative (synthetic demo)",
    "illustrative": True,
    "note": "Invented numbers that show the layout. The real model scores only the private sale records.",
}


def catalog_nav(catalog_id: int) -> dict | None:
    if int(catalog_id) != PAST_ID:
        return None
    lots = _past_lots()
    return _scope({"catalog": {"id": PAST_ID, "title": PAST_TITLE, "year": 2025}, "lots": lots, "title": PAST_TITLE})


def catalog_lots(catalog_id: int, limit: int = 80, offset: int = 0, **_ignored) -> dict:
    nav = catalog_nav(catalog_id)
    if not nav:
        return _scope({"lots": [], "total": 0})
    lots = nav["lots"]
    return _scope({"lots": lots[offset:offset + limit], "total": len(lots)})


def lot_detail(lot_id: int) -> dict | None:
    lot = next((row for row in _past_lots() if row["id"] == int(lot_id)), None)
    if not lot:
        return None
    horse, _ = _find(lot["sire"])
    return _scope({
        "lot": lot,
        "catalog": {"id": PAST_ID, "title": PAST_TITLE, "year": 2025},
        "pedigree": _trim(horse["tree"]) if horse else None,
        "female_family": [],
        "similar_crosses": [],
        "auction_history": [],
        "expected_market": {
            "label": "$75,000",
            "show_projected_price": True,
            "show_projected_value": False,
            "sold_as": "Yearling",
            "sales_model": {"in_sample": False, "illustrative": True, "note": _YEARLING_BAND["note"]},
        },
        "market_prediction": {"boom_pct": _YEARLING_BAND["boom_pct"], "median": 180000, "illustrative": True},
    })


def upcoming() -> dict:
    return _scope({"catalogs": [{
        "id": UPCOMING_ID,
        "title": UPCOMING_TITLE,
        "year": 2026,
        "hips": len(LOTS[UPCOMING_ID]),
        "source": "upcoming",
        "synthetic": True,
    }]})


def upcoming_lots(catalog_id: str) -> list[dict] | None:
    rows = LOTS.get(str(catalog_id))
    if rows is None:
        return None
    out = []
    for lot in rows:
        copy = dict(lot)
        copy.update(_mark(catalog_id, lot["hip"]))
        out.append(copy)
    return out


def upcoming_lot(catalog_id: str, hip: str) -> dict | None:
    rows = upcoming_lots(catalog_id)
    if rows is None:
        return None
    hip_key = str(hip).lstrip("0") or "0"
    lot = next((row for row in rows if str(row["hip"]).lstrip("0") == hip_key), None)
    if not lot:
        return None
    subject, _ = _find(lot["name"])
    yearling = lot.get("sold_as_kind") == "Yearling"
    band = _YEARLING_BAND if yearling else None
    payload = {
        "lot": lot,
        "pedigree": _trim(subject["tree"]) if subject else None,
        "female_family": subject["family"] if subject else [],
        "similar_crosses": [{
            "name": "Chorus Key",
            "status": "G1W",
            "source": "sire_cross",
            "relation": "Synthetic graded winner by Harbor Mischief out of a Lumen Code mare",
            "similarity": 22,
        }] if yearling else [],
        "auction_history": [{
            "name": "Sample Yearling",
            "sale": PAST_TITLE,
            "price_raw": "$180,000",
            "price_num": 180000,
        }] if yearling else [],
        "expected_market": {
            "label": f"${band['median']:,}" if band else "Broodmare catalog — price model is for yearlings and weanlings",
            "show_projected_price": bool(band),
            "show_projected_value": bool(band),
            "sold_as": lot.get("sold_as_kind"),
            "sales_model": {"in_sample": False, "illustrative": True, "note": (band or _YEARLING_BAND)["note"]},
            "low": None if not band else band["low"],
            "high": None if not band else band["high"],
        },
        "market_prediction": None if not band else {
            "boom_pct": band["boom_pct"],
            "median": band["median"],
            "p25": band["low"],
            "p75": band["high"],
            "p10": band["p10"],
            "p90": band["p90"],
            "illustrative": True,
        },
    }
    return _scope(payload)


def update_lot(catalog_id: str, hip: str, starred: bool | None = None, notes: str | None = None) -> dict | None:
    current = upcoming_lot(catalog_id, hip)
    if not current:
        return None
    slot = _MARKS.setdefault((str(catalog_id), str(current["lot"]["hip"])), {})
    if starred is not None:
        slot["starred"] = bool(starred)
    if notes is not None:
        slot["notes"] = str(notes)[:2000]
    refreshed = upcoming_lot(catalog_id, hip)
    return refreshed["lot"] if refreshed else None


def sire_summary(name: str) -> dict:
    horse, _ = _find(name)
    label = horse["name"] if horse else name
    by_year = [
        {"year": 2023, "yearlings_sold": 2, "yearlings_avg": 60000, "weanlings_sold": 1, "weanlings_avg": 25000, "all_sold": 3, "all_avg": 48000},
        {"year": 2024, "yearlings_sold": 3, "yearlings_avg": 90000, "weanlings_sold": 1, "weanlings_avg": 30000, "all_sold": 4, "all_avg": 75000},
        {"year": 2025, "yearlings_sold": 2, "yearlings_avg": 180000, "weanlings_sold": 0, "weanlings_avg": None, "all_sold": 2, "all_avg": 180000},
    ]
    if not horse or not horse.get("stallion"):
        by_year = []
    summary = {}
    for cat in ("yearlings", "weanlings", "all"):
        summary[cat] = {
            "current": {"sold": 0, "average": None},
            "latest": {"sold": by_year[-1][f"{cat}_sold"] if by_year else 0, "average": by_year[-1][f"{cat}_avg"] if by_year else None},
            "last3": {"sold": sum(row[f"{cat}_sold"] for row in by_year), "average": None},
            "lifetime": {"sold": sum(row[f"{cat}_sold"] for row in by_year), "average": None},
        }
        sold = summary[cat]["lifetime"]["sold"]
        if sold:
            gross = sum((row[f"{cat}_avg"] or 0) * row[f"{cat}_sold"] for row in by_year)
            summary[cat]["last3"]["average"] = gross / sold
            summary[cat]["lifetime"]["average"] = gross / sold
    lots = _past_lots() if horse and _clean(label) == _clean("Harbor Mischief") else []
    return _scope({
        "sire": label,
        "lots_total": len(lots),
        "current_year": 2026,
        "latest_completed_year": 2025,
        "summary": summary,
        "by_year": by_year,
        "by_damsire": [{
            "damsire": "Cedar Banner",
            "yearlings": {"sold": 2, "offered": 2, "average": 180000},
            "weanlings": {"sold": 0, "offered": 0, "average": None},
            "all": {"sold": 2, "offered": 2, "average": 180000},
        }] if lots else [],
        "sales": [{
            "catalog_id": PAST_ID,
            "year": 2025,
            "title": PAST_TITLE,
            "progeny": len(lots),
            "sold": len(lots),
        }] if lots else [],
        "selected_catalog_id": PAST_ID if lots else None,
        "sale_stats": {"yearlings": {"offered": len(lots), "sold": len(lots), "average": 180000, "high": 180000}, "weanlings": {"offered": 0}, "all": {"offered": len(lots), "sold": len(lots), "average": 180000, "high": 180000}} if lots else {},
        "sale_lots": [{
            "id": row["id"], "hip": row["hip"], "name": row["name"], "type": "Yearling",
            "sex": "C", "damsire": row["damsire"], "status": "sold", "price": row["price_num"], "price_raw": row["price_raw"],
        } for row in lots],
    })


def sire_lots(name: str, limit: int = 80, offset: int = 0, **_ignored) -> dict:
    summary = sire_summary(name)
    lots = summary["sale_lots"]
    return _scope({"lots": lots[offset:offset + limit], "total": len(lots)})


def horse_lots(name: str = "", limit: int = 80, offset: int = 0, **_ignored) -> dict:
    horse, _ = _find(name) if name else (None, None)
    lots = []
    if horse and horse["name"] == "Sample Yearling":
        lots = _past_lots()
    if horse and horse["name"] == "Northwind Colt":
        lots = LOTS[UPCOMING_ID][1:2]
    return _scope({"lots": lots[offset:offset + limit], "total": len(lots)})


def weekly(kind: str) -> dict:
    return _scope({"kind": kind, "week_start": None, "rows": [], "row_count": 0})


def known_names() -> set[str]:
    return {horse["clean"] for horse in HORSES}


def illustrates_price_model() -> dict[str, Any]:
    """The numbers the sale page shows, with the disclosure attached."""
    return dict(_YEARLING_BAND)
