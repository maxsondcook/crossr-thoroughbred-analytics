"""Backtest: did the stallions each method ranked highest sire yearlings that sold for more?

    CROSSR_LICENSED_ONLY=1 ../.venv/bin/python planner_backtest.py

For each test year Y (2021-2025, the price model's test years), every method ranks the candidate
stallions (breeding_planner.candidates) for each mare using sales before Y only:
- planner:     the price model's middle prediction for the hypothetical foal (colt and filly
               averaged), with the model retrained on years before Y (as rolling_price.py does);
- cross score: hypomating_engine.suggest_matings' scoring rule: +10,000 if the stallion already
               sired a graded winner out of this mare, plus points (G1W 400, MGSW 300, ...) for
               each graded winner he sired out of a mare from her sire line. Graded winners
               (IFHA) count only from races before Y. The engine's stud-fee and ranking filters
               are left out (no licensed fees; the ranking list is from sire-list);
- sire record: the stallion's earlier-yearling premium alone (sire_eff), a simple yardstick.

Then, for every yearling sold in Y by a candidate stallion: where did each method rank its
actual sire among all candidates for its dam (0 = bottom, 1 = top)? If a method works, yearlings
whose sire it ranked high should have sold for more relative to their sale's average (`rel`).
"""
from __future__ import annotations

import itertools
import json

import joblib
import numpy as np
import pandas as pd
from scipy import stats

import breeding_planner as BP
import features as F
import rolling_price as R
import stepup_price as S
import v3_price as V
from features import c

YEARS = range(2021, 2026)
STATUS_WEIGHTS = {"MG1W": 500, "G1W": 400, "MGSW": 300, "G2W": 250, "G3W": 200, "MSW": 150, "SW": 100}  # hypomating_engine
DIRECT = 10_000  # hypomating_engine: the stallion already sired a graded winner out of this mare
METHODS = ["planner", "cross_score", "sire_record"]
BOOT = 1000


# ------------------------------------------------------------------ the three rankings
def train_model(frame: pd.DataFrame, year: int, art: dict, trees_per_row: float):
    """The price model retrained on years before `year`, with the saved model's settings."""
    past = frame[frame["sale_year"] < year]
    w = R.weights(past["sale_year"], year, art["half_life"])
    return R.fit_censored(past, w, art["params"], max(int(trees_per_row * len(past)), 1))


def winner_table(year: int, data: BP.PlannerData) -> pd.DataFrame:
    """Graded winners known before `year`, with hypomating_engine's status (MG1W, G1W, ...)."""
    import hypomating_engine as H

    BP._main()  # imports main (which hypomating_engine needs) without the app's database
    w = data.winners[data.winners["year"] < year]
    label = w["horse"] + " (" + w["fy"].astype(int).astype(str) + ")"
    records = [{"Horse Name": n, "Place": 1, "Grade": g, "Race Year": int(y), "Foaling Year": "", "Distance": ""}
               for n, g, y in zip(label, w["grade"], w["year"])]
    summaries = H._build_horse_summaries(records)
    t = w.assign(label=label).drop_duplicates("label")[["label", "sire_n", "dam_key"]].copy()
    t["status"] = t["label"].map(lambda n: summaries[n]["status"] if n in summaries else None)
    t["weight"] = t["status"].map(STATUS_WEIGHTS).fillna(0)
    t["damsire"] = t["dam_key"].str.split("|").str[1].fillna("")
    return t


def male_line(mare: str, data: BP.PlannerData) -> set:
    """Her sire and his sire line from her pedigree (the engine's get_sire_line_ancestry, from licensed trees)."""
    half = data.dam_halves.get(mare, {})
    line = {mare.split("|")[1]}
    for depth in range(1, 5):
        name = BP._strip_year(half.get("_sire" * depth))
        if name:
            line.add(name)
    return line


def cross_scores(mare: str, sires, year: int, data: BP.PlannerData, table: pd.DataFrame | None = None) -> pd.Series:
    t = winner_table(year, data) if table is None else table
    direct = t[t["dam_key"] == mare]
    cross = t[(t["dam_key"] != mare) & t["damsire"].isin(male_line(mare, data))]
    idx = pd.Index(list(sires), name="sire_n")
    score = cross.groupby("sire_n")["weight"].sum().reindex(idx).fillna(0.0)
    return (score + DIRECT * idx.isin(set(direct["sire_n"]))).astype(float)


def percentile(scores: pd.Series, sire: str) -> float:
    """Where `sire` ranks among all candidates: 0 = lowest score, 1 = highest (ties share a rank)."""
    r = scores.rank(method="average")
    return float((r[sire] - 1) / (len(scores) - 1))


def model_input(rows: pd.DataFrame, frame: pd.DataFrame) -> pd.DataFrame:
    x = rows[R.GB_X].copy()
    for col in V.CATS:
        cats = frame[col].cat.categories
        x[col] = pd.Categorical(x[col].astype(str).where(x[col].astype(str).isin(cats), "OTHER"), categories=cats)
    return x


# ------------------------------------------------------------------ one test year
def evaluate_year(year: int, data: BP.PlannerData, model, chunk: int = 300) -> pd.DataFrame:
    cand = BP.candidates(data.history, data.mares_bred, year)
    sires = list(cand.index)
    f = data.frame
    foals = f[(f["sale_year"] == year) & (f["rna"] == 0) & (f["age"] == 1) & f["sire_n"].isin(sires)
              & f["dam"].notna()][["dam", "sire_n", "rel"]]
    table = winner_table(year, data)
    record = BP.family(data.history[data.history["sale_year"] < year], "sire", sires, year)["eff"]
    mares = list(foals["dam"].unique())
    rows = []
    for i in range(0, len(mares), chunk):
        pairs = pd.DataFrame(list(itertools.product(mares[i:i + chunk], sires)), columns=["dam", "sire_n"])
        mid = sum(model.predict(model_input(BP.foal_inputs(pairs, year, data, BP.SALE, filly=s), f))
                  for s in (0, 1)) / 2
        for mare, grp in pairs.assign(mid=mid).groupby("dam"):
            plan = pd.Series(grp["mid"].to_numpy(), index=grp["sire_n"])
            cross = cross_scores(mare, sires, year, data, table)
            for sire, rel in foals.loc[foals["dam"] == mare, ["sire_n", "rel"]].itertuples(index=False):
                rows.append({"year": year, "dam": mare, "sire": sire, "rel": rel,
                             "planner": percentile(plan, sire), "cross_score": percentile(cross, sire),
                             "sire_record": percentile(record, sire), "cross_nonzero": bool(cross[sire] > 0)})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ scores
def scores(res: pd.DataFrame) -> dict:
    """Spearman correlation between a method's rank of the actual sire and how the yearling sold,
    and the price ratio of yearlings whose sire it put in its top fifth vs its bottom fifth."""
    out = {}
    for m in METHODS:
        top, bottom = res[res[m] >= 0.8], res[res[m] <= 0.2]
        out[m] = {"spearman": float(stats.spearmanr(res[m], res["rel"]).statistic),
                  "top_fifth_n": len(top), "bottom_fifth_n": len(bottom),
                  "top_vs_bottom_price_ratio": float(np.exp(top["rel"].mean() - bottom["rel"].mean()))}
    return out


def bootstrap(res: pd.DataFrame, n: int = BOOT, seed: int = 0) -> dict:
    """95% intervals, resampling mares (a mare's foals stay together)."""
    rng = np.random.default_rng(seed)
    groups = [g.index.to_numpy() for _, g in res.groupby("dam")]
    draws = {m: [] for m in METHODS}
    for _ in range(n):
        idx = np.concatenate([groups[j] for j in rng.integers(0, len(groups), len(groups))])
        r = res.loc[idx]
        for m in METHODS:
            draws[m].append(stats.spearmanr(r[m], r["rel"]).statistic)
    d = {m: np.array(v) for m, v in draws.items()}
    ci = lambda a: [float(np.quantile(a, 0.025)), float(np.quantile(a, 0.975))]  # noqa: E731
    return {**{f"{m}_spearman": ci(d[m]) for m in METHODS},
            "planner_minus_cross_score": ci(d["planner"] - d["cross_score"]),
            "planner_minus_sire_record": ci(d["planner"] - d["sire_record"])}


def main(argv=None) -> None:
    if not c.licensed_only():
        raise SystemExit("run with CROSSR_LICENSED_ONLY=1: the backtest only uses licensed data")
    data = BP.load_data()
    art = joblib.load(F.ART / "price_rolling_obs.joblib")
    n_tr = len(data.frame[data.frame["sale_year"].between(*S.TRAIN)])
    trees_per_row = 262 / n_tr  # as rolling_price.py: v3's tree count scaled to the training size
    saved = pd.read_pickle(F.ART / "rolling_preds_obs.pkl")
    parts = []
    for y in YEARS:
        model = train_model(data.frame, y, art, trees_per_row)
        # check: the retrained model reproduces rolling_price's saved out-of-time predictions
        now = data.frame[(data.frame["sale_year"] == y) & (data.frame["rna"] == 0)]
        ours = model.predict(model_input(now, data.frame))
        theirs = saved.loc[saved["sale_year"] == y, "raw"].to_numpy()
        check = float(np.corrcoef(ours, theirs)[0, 1]) if len(ours) == len(theirs) else float("nan")
        part = evaluate_year(y, data, model)
        print(f"{y}: {len(part):,} yearlings, {part['dam'].nunique():,} mares, "
              f"{BP.candidates(data.history, data.mares_bred, y).shape[0]} candidate stallions; "
              f"model vs saved predictions r = {check:.4f}", flush=True)
        parts.append(part)
    res = pd.concat(parts, ignore_index=True)
    res.to_pickle(F.ART / "planner_backtest_foals.pkl")
    summary = {"years": list(YEARS), "yearlings": len(res), "mares": int(res["dam"].nunique()),
               "cross_score_nonzero_share": float(res["cross_nonzero"].mean()),
               "all_years": scores(res), "by_year": {int(y): scores(g) for y, g in res.groupby("year")},
               "bootstrap_95": bootstrap(res)}
    (F.ART / "planner_backtest.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
