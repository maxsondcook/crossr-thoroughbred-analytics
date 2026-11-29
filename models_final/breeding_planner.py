"""Breeding planner: for one mare, rank stallions by the chance her foal sells above a target price.

    CROSSR_LICENSED_ONLY=1 ../.venv/bin/python breeding_planner.py "MARE NAME" "HER SIRE" --target 100000

Steps (OPTIMIZER.md explains each one):
1. Candidates: stallions on the Jockey Club's Report of Mares Bred for the season before the sale
   year (still at stud) with at least MIN_LOTS sold lots.
2. Filters: an optional price-level cap (the median price of his foals born in the last three
   years, a stand-in for a stud-fee budget: there is no licensed stud-fee source), an optional
   surface or distance preference (he has sired a graded winner of that kind), and the
   inbreeding limit (pedigree_utils.compute_inbreeding on the hypothetical foal's five-generation tree).
3. Each hypothetical foal (stallion x mare) is priced by the final price model
   (predict.sale_price_rolling) as a yearling at a reference sale, once as a colt and once as a filly.
4. From the model's middle price and 80% range (colt and filly, 50/50), exact formulas give the
   expected price, the 10th-percentile price and the chance of selling above the target.

The no-leakage rule: planning for sale year Y uses only lots sold in years before Y.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd
from scipy.optimize import brentq
from scipy.stats import norm

import features as F
import obs_lots as OL
import stepup_price as S
from features import c

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # pedigree_utils.py (compute_inbreeding) and hypomating_engine.py live there

SALE = "KEENELAND SEPTEMBER YEARLING SALE"   # the reference sale every hypothetical foal is priced at
MIN_LOTS = 10        # sold lots a stallion needs before his family premium means much
RECENT_YEARS = 3     # price level: the median price of his foals born in the last three years
Z90 = 1.2815515655446004  # standard normal 90th percentile: the 80% range is mid +- 1.28 sd
PEDIGREE_BUILD = ROOT / "pedigree_build"


# ------------------------------------------------------------------ data
@dataclass
class PlannerData:
    history: pd.DataFrame      # every lot aged 0-2 (sold and unsold) with family keys and `rel`
    frame: pd.DataFrame        # the price model's feature table (one row per lot)
    sire_halves: dict          # stallion -> his side of a foal's pedigree {"": him, "_sire": ..., ...}
    dam_halves: dict           # "MARE|HER SIRE" -> her side of a foal's pedigree
    winners: pd.DataFrame      # IFHA graded wins: horse, fy, sire_n, dam_key, year, grade, surface, metres
    mares_bred: pd.DataFrame   # Report of Mares Bred: breeding_year, stallion (one row per stallion and season)
    predict: Callable          # rows of model inputs -> DataFrame of log mid, lo, hi
    default_year: int | None = None


def add_keys(h: pd.DataFrame) -> pd.DataFrame:
    """Family keys and `rel` (log price minus its sale's sold average, by sale, year and age),
    exactly as stepup_price.add_family_effects defines them."""
    h = h.copy()
    sold = h["rna"] == 0
    avg = h[sold].groupby(["sale", "sale_year", "age"])["log_price"].transform("mean")
    h["rel"] = (h["log_price"] - avg).reindex(h.index)
    h["dam"] = np.where(h["damsire_n"] != "", h["dam_n"] + "|" + h["damsire_n"], None)
    h["sire"] = h["sire_n"].replace("", None)
    h["damsire"] = h["damsire_n"].replace("", None)
    h["nick"] = np.where((h["sire_n"] != "") & (h["damsire_n"] != ""), h["sire_n"] + "x" + h["damsire_n"], None)
    return h


def sale_history() -> pd.DataFrame:
    """All Keeneland, Fasig-Tipton and OBS lots aged 0-2 (cached; delete the file to rebuild)."""
    path = F.ART / "planner_history.pkl"
    if path.exists():
        return pd.read_pickle(path)
    a = S.auction_table(OL.as_sales_lots())
    h = add_keys(a[["sale", "sale_year", "age", "birth_year", "rna", "log_price", "sire_n", "dam_n", "damsire_n"]])
    h.to_pickle(path)
    return h


def _strip_year(label) -> str:
    return c.norm(re.sub(r"\s*\(\d{4}\)\s*$", "", label)) if isinstance(label, str) else ""


def pedigree_halves() -> tuple[dict, dict]:
    """Each stallion's and mare's side of a foal pedigree, from the licensed sale pedigrees
    (pedigree_build/sales_<year>.json: hand-typed, Equibase Data Hub and sale-lot links).
    For each stallion (mare) the most complete side among his (her) foals is kept."""
    path = F.ART / "planner_pedigrees.pkl"
    if path.exists():
        return pd.read_pickle(path)
    sires, dams = {}, {}
    for f in sorted(PEDIGREE_BUILD.glob("sales_*.json")):
        for r in json.loads(f.read_text())["pedigrees"]:
            x = r["fields"]
            sire = _strip_year(x.get("sire"))
            dam, damsire = _strip_year(x.get("dam")), _strip_year(x.get("dam_sire"))
            s_half = {k[4:]: v for k, v in x.items() if k.startswith("sire") and v}
            d_half = {k[3:]: v for k, v in x.items() if k.startswith("dam") and v}
            if sire and len(s_half) > len(sires.get(sire, {})):
                sires[sire] = s_half
            if dam and damsire and len(d_half) > len(dams.get(f"{dam}|{damsire}", {})):
                dams[f"{dam}|{damsire}"] = d_half
    pd.to_pickle((sires, dams), path)
    return sires, dams


def graded_winners() -> pd.DataFrame:
    """One row per IFHA graded win, with the winner's sire and dam from the licensed pedigrees."""
    import v3_price as V

    path = F.ART / "planner_winners.pkl"
    if path.exists():
        return pd.read_pickle(path)
    g = c.read_csv("graded_stakes.csv", low_memory=False)
    g = g[(g["Place"] == 1) & g["Grade"].isin(["G1", "G2", "G3"])].copy()
    g["k"] = g["Horse Name"].map(c.norm)
    g["fy"] = pd.to_numeric(g["Foaling Year"].fillna(g["Year Foaled"]), errors="coerce")
    g["year"] = pd.to_datetime(g["Date (ISO)"], errors="coerce").dt.year
    dist = g["Distance"].astype(str).str.upper()
    g["surface"] = np.select([dist.str.contains(r"\(D\)"), dist.str.contains(r"\(T\)")], ["dirt", "turf"], "other")
    g["metres"] = pd.to_numeric(g["Distance (Metres)"].astype(str).str.replace(",", ""), errors="coerce")
    w = g.dropna(subset=["fy", "year"]).merge(V.pedigrees(), on=["k", "fy"], how="inner")
    w = w.rename(columns={"k": "horse", "Grade": "grade"})[["horse", "fy", "sire_n", "dam_key", "year", "grade",
                                                             "surface", "metres"]]
    w.to_pickle(path)
    return w


def mares_bred() -> pd.DataFrame:
    """The Jockey Club's Report of Mares Bred: every stallion that covered mares in each North
    American breeding season (data/breeding_seasons.csv, from live_foal_statistics/)."""
    b = c.read_csv("breeding_seasons.csv", usecols=["breeding_year", "stallion"])
    b["breeding_year"] = pd.to_numeric(b["breeding_year"], errors="coerce")
    b["stallion"] = b["stallion"].map(c.norm)
    return b[b["stallion"] != ""].dropna().drop_duplicates()


def model_predict(rows: pd.DataFrame) -> pd.DataFrame:
    """The final price model (predict.sale_price_rolling), one hypothetical foal at a time."""
    import predict as P

    out = []
    for r in rows.to_dict("records"):
        p = P.sale_price_rolling(r)
        out.append((np.log(p["price"]), np.log(p["low_80"]), np.log(p["high_80"])))
    return pd.DataFrame(out, columns=["mid", "lo", "hi"], index=rows.index)


def load_data() -> PlannerData:
    if not c.licensed_only():
        raise SystemExit("run with CROSSR_LICENSED_ONLY=1: the planner only uses licensed data")
    import joblib

    model = F.ART / "price_rolling_obs.joblib"
    frame = F.ART / "v4_frame_obs.pkl"
    for f in (model, frame):
        if not f.exists():
            raise SystemExit(f"{f.name} is missing: run rolling_price.py --obs with CROSSR_LICENSED_ONLY=1 first")
    sires, dams = pedigree_halves()
    return PlannerData(history=sale_history(), frame=pd.read_pickle(frame), sire_halves=sires, dam_halves=dams,
                       winners=graded_winners(), mares_bred=mares_bred(), predict=model_predict,
                       default_year=int(joblib.load(model)["trained_through"]) + 1)


# ------------------------------------------------------------------ the hypothetical foal
def family(past: pd.DataFrame, key: str, names, year: int) -> pd.DataFrame:
    """A family's record before `year`, as the price model sees it: premium shrunk toward 0
    (sum of rel / (lots + k)), lots, last year's average rel and how long ago that was."""
    k = S.SHRINK[key]
    r = past.dropna(subset=["rel"])
    r = r[r[key].isin(set(names))]
    tot = r.groupby(key)["rel"].agg(["sum", "count"])
    last = r.groupby([key, "sale_year"])["rel"].mean().reset_index().sort_values("sale_year").groupby(key).last()
    out = pd.DataFrame(index=pd.Index(pd.unique(pd.Series(list(names))), name=key))
    out["cnt"] = tot["count"].reindex(out.index).fillna(0)
    out["eff"] = tot["sum"].reindex(out.index).fillna(0) / (out["cnt"] + k)
    out["last"] = last["rel"].reindex(out.index)
    out["gap"] = year - last["sale_year"].reindex(out.index)
    return out


def latest_before(frame: pd.DataFrame, year: int, key: str, cols: list) -> pd.DataFrame:
    """Each horse's most recent row in the feature table from a sale year before `year`."""
    past = frame[frame["sale_year"] < year].dropna(subset=[key])
    return past.sort_values("sale_year").groupby(key)[cols + ["birth_year"]].last()


DAM_COLS = ["dam_bt", "dam_gsw", "dam_g12w", "dam_g1w", "dam_mg1w", "dam_produce_class", "dam_race_class",
            "dam_age", "dam_produce_years"]
SIRE_COLS = ["sire_log_gsw_ifha", "sire_log_g1w_ifha"]


def foal_inputs(pairs: pd.DataFrame, year: int, data: PlannerData, sale: str = SALE, filly: int = 0) -> pd.DataFrame:
    """Price-model inputs for hypothetical yearlings (one per row of `pairs`: dam, sire_n) sold at
    `sale` in `year`. Uses only sales before `year`."""
    past = data.history[data.history["sale_year"] < year]
    p = pairs[["dam", "sire_n"]].copy()
    p["damsire"] = p["dam"].str.split("|").str[1]
    p["nick"] = p["sire_n"] + "x" + p["damsire"]
    x = pd.DataFrame(index=p.index)
    for key, col in (("sire", "sire_n"), ("dam", "dam"), ("damsire", "damsire"), ("nick", "nick")):
        fam = family(past, key, p[col], year).reindex(p[col])
        x[f"{key}_eff"] = fam["eff"].to_numpy()
        x[f"log_{key}_n"] = np.log1p(fam["cnt"].to_numpy())
        if key == "sire":
            x["sire_last"] = fam["last"].to_numpy()
            x["sire_last_gap"] = fam["gap"].to_numpy()

    # the foal: a yearling born the year before the sale, with no earlier sale of its own
    birth_year = year - 1
    x["filly"], x["weanling"], x["two_yo"], x["age"] = filly, 0, 0, 1
    x["prev_rel"] = x["prev_log_price"] = x["prev_rna"] = np.nan
    x["has_prev"] = 0
    x["log_fee"] = x["fee_change"] = np.nan   # no licensed stud fees: the model was trained without them
    x["fee_known"] = 0

    # stallion: graded-winner counts as of his latest earlier row; crop number from his first foals
    sire_rows = latest_before(data.frame, year, "sire_n", SIRE_COLS).reindex(p["sire_n"])
    for col in SIRE_COLS:
        x[col] = sire_rows[col].fillna(0).to_numpy()
    fpast = data.frame[data.frame["sale_year"] < year]
    first = p["sire_n"].map(fpast.groupby("sire_n")["birth_year"].min())
    crop = (birth_year - first + 1).where(first > 2003)
    x["sire_crop"] = crop.to_numpy()
    x["first_crop"] = (crop == 1).astype(int).to_numpy()
    x["early_crops"] = crop.between(1, 3).astype(int).to_numpy()

    # mare: black type and age as of her latest earlier row (her age moved on to this foal)
    dam_rows = latest_before(data.frame, year, "dam", DAM_COLS).reindex(p["dam"])
    for col in DAM_COLS[:7]:
        x[col] = dam_rows[col].fillna(0).to_numpy()
    moved = birth_year - dam_rows["birth_year"]
    x["dam_age"] = (dam_rows["dam_age"] + moved).to_numpy()
    x["dam_produce_years"] = (dam_rows["dam_produce_years"] + moved).to_numpy()
    x["dam_age_known"] = x["dam_age"].notna().astype(int)

    # the sale: last year's level at this sale, and a typical lot's place in it
    h_last = past[(past["sale"] == sale) & (past["sale_year"] == year - 1)]
    f_last = fpast[(fpast["sale"] == sale) & (fpast["sale_year"] == year - 1)]
    sold = h_last[(h_last["rna"] == 0) & (h_last["age"] == 1)]
    if sold.empty:
        raise ValueError(f"no yearlings sold at {sale} in {year - 1}: pick another reference sale")
    x["sale_level"] = sold["log_price"].mean()
    x["sale_rna_rate_last"] = h_last["rna"].mean()
    x["growth_fc"] = 0.0                       # no forecast of the market: last year's level holds
    x["sale_cat"] = sale
    x["hip_pct"] = 0.5                         # the middle of the catalog
    x["cons_eff"], x["consignor_known"], x["consignor_cat"] = 0.0, 1, "OTHER"   # an average consignor
    x["log_cons_n"] = f_last["log_cons_n"].median()
    x["state_cat"], x["kentucky_bred"], x["state_known"] = "KENTUCKY", 1, 1
    x["foal_doy"] = f_last.loc[f_last["age"] == 1, "foal_doy"].median()
    x["dob_known"] = int(pd.notna(x["foal_doy"].iloc[0])) if len(x) else 1
    return x


# ------------------------------------------------------------------ candidates and filters
def candidates(history: pd.DataFrame, bred: pd.DataFrame, year: int, min_lots: int = MIN_LOTS) -> pd.DataFrame:
    """Stallions at stud: on the Report of Mares Bred for season `year` - 1, with at least
    `min_lots` lots sold before `year` (the price model needs his family premium). The price level
    is the median price of his foals born in the last RECENT_YEARS years (NaN if none have sold)."""
    active = set(bred.loc[bred["breeding_year"] == year - 1, "stallion"])
    sold = history[(history["sale_year"] < year) & (history["rna"] == 0) & (history["sire_n"] != "")]
    recent = sold[sold["birth_year"] >= year - RECENT_YEARS]
    out = pd.DataFrame({"lots": sold.groupby("sire_n").size()})
    out["recent_median_price"] = np.exp(recent.groupby("sire_n")["log_price"].median())
    return out[out.index.isin(active) & (out["lots"] >= min_lots)]


def sires_of_winners(winners: pd.DataFrame, year: int, surface: str | None, distance: str | None) -> set:
    """Stallions with a graded winner before `year` on that surface / at that distance
    (sprint: under 1,600 m; route: 1,600 m and up)."""
    w = winners[winners["year"] < year]
    if surface:
        w = w[w["surface"] == surface]
    if distance == "sprint":
        w = w[w["metres"] < 1600]
    elif distance == "route":
        w = w[w["metres"] >= 1600]
    return set(w["sire_n"])


def _main():
    """pedigree_utils.py loads the app's pedigree map from the database when it is imported. The planner hands
    compute_inbreeding its own licensed trees, so pedigree_utils is imported with no database configured."""
    if "pedigree_utils" not in sys.modules:
        saved = os.environ.pop("DATABASE_URL", None)
        try:
            import pedigree_utils  # noqa: F401
        finally:
            if saved is not None:
                os.environ["DATABASE_URL"] = saved
    return sys.modules["pedigree_utils"]


def foal_tree(sire_half: dict, dam_half: dict) -> dict:
    """The hypothetical foal's five-generation tree in pedigree_utils.py's layout ({"Horse", "Sire", "Dam"})."""
    fields = {"sire" + k: v for k, v in sire_half.items()} | {"dam" + k: v for k, v in dam_half.items()}

    def node(path):
        if not fields.get(path):
            return None
        return {"Horse": fields[path], "Sire": node(path + "_sire"), "Dam": node(path + "_dam")}

    return {"Horse": "HYPOTHETICAL FOAL", "Sire": node("sire"), "Dam": node("dam")}


def inbreeding(sire_half: dict, dam_half: dict) -> tuple[float, int]:
    """(coefficient in %, ancestors known out of 62) from pedigree_utils.compute_inbreeding.
    pedigree_db={} keeps it to this tree: nothing is looked up in the app's database."""
    report = _main().compute_inbreeding(foal_tree(sire_half, dam_half), pedigree_db={})
    return float(report["coefficient_pct"]), len(sire_half) + len(dam_half)


# ------------------------------------------------------------------ price summary
def chance_below(log_x: float, mid: float, lo: float, hi: float) -> float:
    """Chance one foal's price is below exp(log_x). Its log price is a normal curve around the model's
    middle prediction, with a different spread on each side, set so 10% falls below the low end of
    the 80% range and 10% above the high end."""
    spread = (mid - lo) if log_x < mid else (hi - mid)
    return float(norm.cdf((log_x - mid) * Z90 / spread))


def expected_price(mid: float, lo: float, hi: float) -> float:
    """Average price over that shape (the lower and upper halves of the curve added together)."""
    low, high = (mid - lo) / Z90, (hi - mid) / Z90
    return float(np.exp(mid) * (np.exp(low ** 2 / 2) * norm.cdf(-low) + np.exp(high ** 2 / 2) * norm.cdf(high)))


def price_summary(colt: tuple, filly: tuple, target: float) -> dict:
    """The foal is a colt or a filly, 50/50. colt / filly: (mid, lo, hi) on the log scale."""
    def below(log_x):
        return (chance_below(log_x, *colt) + chance_below(log_x, *filly)) / 2

    def price_at(q):  # the price with chance q of selling below it
        return float(np.exp(brentq(lambda u: below(u) - q, min(colt[1], filly[1]) - 10, max(colt[2], filly[2]) + 10)))

    return {"expected_price": (expected_price(*colt) + expected_price(*filly)) / 2, "median_price": price_at(0.5),
            "p10_price": price_at(0.10), "p_above_target": 1 - below(np.log(target))}


# ------------------------------------------------------------------ the planner
def plan(mare: str, target: float, max_inbreeding_pct: float, year: int | None = None, sale: str = SALE,
         price_cap: float | None = None, surface: str | None = None, distance: str | None = None,
         min_lots: int = MIN_LOTS, data: PlannerData | None = None) -> pd.DataFrame:
    """Stallions for `mare` ("MARE NAME|HER SIRE", normalised) ranked by the chance the foal sells
    above `target`, then by expected price."""
    data = data or load_data()
    year = year or data.default_year
    if mare not in data.dam_halves:
        raise ValueError(f"no licensed pedigree for {mare}: the inbreeding limit can't be checked")
    cand = candidates(data.history, data.mares_bred, year, min_lots)
    removed = {}
    keep = pd.Series(True, index=cand.index)

    has_ped = cand.index.isin(list(data.sire_halves))
    removed["no_pedigree"] = int((~has_ped).sum())
    keep &= has_ped
    if price_cap is not None:
        over = ~(cand["recent_median_price"] <= price_cap)   # unknown level (no recent foals): can't check
        removed["price_cap"] = int(over.sum())
        keep &= ~over
    if surface or distance:
        fits = cand.index.isin(list(sires_of_winners(data.winners, year, surface, distance)))
        removed["surface_or_distance"] = int((~fits).sum())
        keep &= fits
    ib = pd.DataFrame([inbreeding(data.sire_halves[s], data.dam_halves[mare]) if ok else (np.nan, 0)
                       for s, ok in zip(cand.index, has_ped)], index=cand.index,
                      columns=["inbreeding_pct", "ancestors_known"])
    too_close = ib["inbreeding_pct"] > max_inbreeding_pct
    removed["inbreeding"] = int(too_close.sum())
    keep &= ~too_close

    chosen = cand[keep].join(ib)
    pairs = pd.DataFrame({"dam": mare, "sire_n": chosen.index})
    colt = data.predict(foal_inputs(pairs, year, data, sale, filly=0))
    fil = data.predict(foal_inputs(pairs, year, data, sale, filly=1))
    rows = []
    for i, s in enumerate(chosen.index):
        sim = price_summary(tuple(colt.iloc[i]), tuple(fil.iloc[i]), target)
        rows.append({"stallion": s, **chosen.loc[s, ["recent_median_price", "lots", "inbreeding_pct",
                                                      "ancestors_known"]].to_dict(), **sim})
    cols = ["stallion", "recent_median_price", "lots", "inbreeding_pct", "ancestors_known", "expected_price",
            "median_price", "p10_price", "p_above_target"]
    out = pd.DataFrame(rows, columns=cols).sort_values(["p_above_target", "expected_price", "stallion"],
                                                       ascending=[False, False, True]).reset_index(drop=True)
    out.insert(0, "rank", range(1, len(out) + 1))
    out.attrs.update(removed=removed, year=year, sale=sale, target=target)
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("mare")
    ap.add_argument("mare_sire")
    ap.add_argument("--target", type=float, required=True, help="price the foal should beat ($)")
    ap.add_argument("--max-inbreeding", type=float, default=6.25, help="inbreeding limit, %% (default 6.25)")
    ap.add_argument("--price-cap", type=float, help="highest median price of a stallion's recent lots ($)")
    ap.add_argument("--surface", choices=["dirt", "turf"])
    ap.add_argument("--distance", choices=["sprint", "route"])
    ap.add_argument("--sale", default=SALE)
    ap.add_argument("--top", type=int, default=20)
    a = ap.parse_args(argv)
    mare = f"{c.norm(a.mare)}|{c.norm(a.mare_sire)}"
    res = plan(mare, a.target, a.max_inbreeding, sale=a.sale, price_cap=a.price_cap, surface=a.surface,
               distance=a.distance)
    print(f"{mare.replace('|', ' (by ')}), sale year {res.attrs['year']} at {res.attrs['sale']}; "
          f"target ${a.target:,.0f}; removed: {res.attrs['removed']}")
    show = res.head(a.top).copy()
    for col in ("recent_median_price", "expected_price", "median_price", "p10_price"):
        show[col] = show[col].map("${:,.0f}".format)
    show["p_above_target"] = show["p_above_target"].map("{:.0%}".format)
    show["inbreeding_pct"] = show["inbreeding_pct"].map("{:.2f}%".format)
    show[["lots", "ancestors_known"]] = show[["lots", "ancestors_known"]].astype(int)
    print(show.to_string(index=False))


if __name__ == "__main__":
    main()
