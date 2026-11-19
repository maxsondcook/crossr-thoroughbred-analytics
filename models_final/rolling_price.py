"""Sale-price model retrained every year, with recent years weighted more (v3 inputs, LightGBM).

    ../.venv/bin/python rolling_price.py

Owner's choice (2026-11-18): test the model the way it would be used. Before each year's sales,
retrain on every earlier year, giving year t a weight of 0.5 ** ((Y - 1 - t) / half_life).
The half-life is picked on 2019-2020; 2021-2025 is the test.

Everything for year Y is learned from years before Y only:
- the model itself (censored LightGBM, v3 inputs and settings);
- a bias shift = average out-of-time miss over the three previous years;
- the 80% range: 10%/90% quantile models, widened per sale tier and per side so the previous
  five years' out-of-time ranges would have held 80%.
The Tobit half of v3's blend is dropped: it added nothing on the test years (R2 0.555 either way).
"""
from __future__ import annotations

import json
import sys
import warnings

import joblib
import numpy as np
import pandas as pd
from scipy import stats

import features as F
import stepup_price as S
import v3_price as V

warnings.filterwarnings("ignore")
GB_X = V.GB_X
CACHE = F.ART / "v3_frame.pkl"
FIRST_YEAR = 2008      # first out-of-time year (needs a few training years before it)
HALF_LIVES = [None, 12, 8, 5, 3]


def frame() -> pd.DataFrame:
    if CACHE.exists():
        return pd.read_pickle(CACHE)
    s = V.add_v3_inputs(S.add_family_effects(S.auction_table()))
    s.to_pickle(CACHE)
    return s


def weights(years: pd.Series, y: int, half_life) -> np.ndarray:
    if half_life is None:
        return np.ones(len(years))
    return 0.5 ** ((y - 1 - years.to_numpy()) / half_life)


def fit_censored(d: pd.DataFrame, w: np.ndarray, params: dict, n: int, rounds: int = 3):
    """V.fit_censored_lgbm with sample weights."""
    y = d["log_price"].to_numpy().copy()
    up = d["rna"].to_numpy() == 1
    cap = y.copy()
    y[up] = cap[up] - 0.5
    for _ in range(rounds):
        m = V.lgbm(n_estimators=n, **params).fit(d[GB_X], y, sample_weight=w)
        mu = m.predict(d[GB_X])
        sig = float(np.sqrt(np.average((cap - mu)[~up] ** 2, weights=w[~up])))
        a = (cap[up] - mu[up]) / sig
        y[up] = mu[up] - sig * np.exp(stats.norm.logpdf(a) - stats.norm.logcdf(a))
    return m


def one_year(s: pd.DataFrame, y: int, half_life, params: dict, n_per_row: float, ranges: bool) -> pd.DataFrame:
    """Train on years < y, predict year y's sold lots. Returns raw prediction (+ raw quantiles)."""
    past = s[s["sale_year"] < y]
    now = s[(s["sale_year"] == y) & (s["rna"] == 0)]
    w = weights(past["sale_year"], y, half_life)
    n = int(n_per_row * len(past))
    m = fit_censored(past, w, params, n)
    out = now[["sale_year", "sale_level", "age", "sale", "log_price"]].assign(raw=m.predict(now[GB_X]))
    if ranges:
        sold = past["rna"].to_numpy() == 0
        ps, ws = past[sold], w[sold]
        for a, col in ((0.10, "q10"), (0.90, "q90")):
            q = V.lgbm(objective="quantile", alpha=a, n_estimators=n, **params).fit(ps[GB_X], ps["log_price"], sample_weight=ws)
            out[col] = q.predict(now[GB_X])
    return out


def finish(p: pd.DataFrame, cuts) -> pd.DataFrame:
    """Bias shift and range widening for year Y from earlier years' out-of-time results only."""
    p = p.copy()
    p["tier"] = np.digitize(p["sale_level"], cuts)
    rows = []
    for y in sorted(p["sale_year"].unique()):
        cur = p[p["sale_year"] == y].copy()
        prev3 = p[p["sale_year"].between(y - 3, y - 1)]
        shift = float((prev3["log_price"] - prev3["raw"]).mean()) if len(prev3) else 0.0
        cur["pred"] = cur["raw"] + shift
        cur["shift"] = shift
        if "q10" in p:
            prev5 = p[p["sale_year"].between(y - 5, y - 1)]
            cur["lo"], cur["hi"] = np.nan, np.nan
            for t in range(3):
                pm, cm = prev5["tier"] == t, cur["tier"] == t
                if not len(prev5[pm]):
                    continue
                lev = 0.90 * (1 + 1 / pm.sum())
                wl = np.quantile((prev5["q10"] - prev5["log_price"])[pm], lev)
                wh = np.quantile((prev5["log_price"] - prev5["q90"])[pm], lev)
                cur.loc[cm, "lo"] = np.minimum(cur.loc[cm, "q10"] - wl, cur.loc[cm, "pred"])
                cur.loc[cm, "hi"] = np.maximum(cur.loc[cm, "q90"] + wh, cur.loc[cm, "pred"])
        rows.append(cur)
    return pd.concat(rows)


def main() -> None:
    s = frame()
    v3 = joblib.load(F.ART / "price_v3.joblib")
    params = v3["params"]
    n_tr = len(s[s["sale_year"].between(*S.TRAIN)])
    n_per_row = 262 / n_tr  # v3's tree count (early-stopped on 2019-2020) scaled to the training size
    cuts = np.array(v3["tier_cuts"])
    print(f"lots {len(s):,}; settings {params}; tree count {n_per_row * n_tr:.0f} per {n_tr:,} lots", flush=True)

    # 1. pick the half-life on 2019-2020 (raw predictions + shift from 2016-2018)
    tune = {}
    for hl in HALF_LIVES:
        p = pd.concat([one_year(s, y, hl, params, n_per_row, ranges=False) for y in range(2016, 2021)])
        f = finish(p, cuts)
        f = f[f["sale_year"] >= 2019]
        tune[str(hl)] = S.score(f["log_price"], f["pred"])
        print(f"half-life {hl}: 2019-2020 {tune[str(hl)]}", flush=True)
    best_hl = max(HALF_LIVES, key=lambda h: tune[str(h)]["R2"])
    print(f"chosen half-life: {best_hl}", flush=True)

    # 2. out-of-time predictions for every year from FIRST_YEAR, then test on 2021-2025
    parts = []
    for y in range(FIRST_YEAR, 2026):
        parts.append(one_year(s, y, best_hl, params, n_per_row, ranges=True))
        print(f"  {y} done", flush=True)
    p = finish(pd.concat(parts), cuts)
    p.to_pickle(F.ART / "rolling_preds.pkl")
    te = p[p["sale_year"] >= 2021]
    res = {"rolling, weighted (saved)": S.score(te["log_price"], te["pred"], te["lo"], te["hi"]),
           "rolling, no shift": S.score(te["log_price"], te["raw"])}
    res["v3 trained once (for comparison)"] = json.loads((F.ART / "price_v3_results.json").read_text())["test_all_ages"]["v3 blend (saved)"]
    print("\nHeld-out 2021-2025, sold lots, all ages:")
    print(pd.DataFrame(res).T.round(3).to_string())
    by_year = te.groupby("sale_year").apply(lambda d: pd.Series({
        "lots": len(d), **S.score(d["log_price"], d["pred"], d["lo"], d["hi"]), "shift": d["shift"].iloc[0]}), include_groups=False)
    print("\nby year:\n" + by_year.round(3).to_string())
    by_age = te.groupby("age").apply(lambda d: pd.Series({"lots": len(d), **S.score(d["log_price"], d["pred"], d["lo"], d["hi"])}),
                                     include_groups=False)
    print("\nby age:\n" + by_age.round(3).to_string())
    cov_t = te.groupby("tier").apply(lambda d: ((d["log_price"] >= d["lo"]) & (d["log_price"] <= d["hi"])).mean(), include_groups=False)
    print("coverage by tier (cheap, middle, dear): " + ", ".join(f"{v:.1%}" for v in cov_t))
    print(f"below range {(te['log_price'] < te['lo']).mean():.1%}, above {(te['log_price'] > te['hi']).mean():.1%}")

    (F.ART / "price_rolling_results.json").write_text(json.dumps(
        {"half_life": best_hl, "tune": tune, "test": res, "by_year": by_year.to_dict(orient="index"),
         "by_age": by_age.to_dict(orient="index"), "coverage_by_tier": cov_t.tolist()}, indent=2, default=float))

    # 3. the model to use for 2026+: trained on every year, weighted toward the latest
    if "--no-final" not in sys.argv:
        y = int(s["sale_year"].max()) + 1
        w = weights(s["sale_year"], y, best_hl)
        n = int(n_per_row * len(s))
        sold = s["rna"].to_numpy() == 0
        last5 = p[p["sale_year"].between(y - 5, y - 1)]
        widen = {"low": [], "high": []}
        for t in range(3):
            m = last5["tier"] == t
            lev = 0.90 * (1 + 1 / m.sum())
            widen["low"].append(float(np.quantile((last5["q10"] - last5["log_price"])[m], lev)))
            widen["high"].append(float(np.quantile((last5["log_price"] - last5["q90"])[m], lev)))
        prev3 = p[p["sale_year"].between(y - 3, y - 1)]
        joblib.dump({"gb": fit_censored(s, w, params, n),
                     "q10": V.lgbm(objective="quantile", alpha=0.10, n_estimators=n, **params).fit(s[sold][GB_X], s[sold]["log_price"], sample_weight=w[sold]),
                     "q90": V.lgbm(objective="quantile", alpha=0.90, n_estimators=n, **params).fit(s[sold][GB_X], s[sold]["log_price"], sample_weight=w[sold]),
                     "shift": float((prev3["log_price"] - prev3["raw"]).mean()), "widen_low_by_tier": widen["low"],
                     "widen_high_by_tier": widen["high"], "tier_cuts": cuts.tolist(), "features": GB_X, "half_life": best_hl,
                     "categories": v3["categories"], "params": params, "trained_through": y - 1},
                    F.ART / "price_rolling.joblib")
        print(f"\nsaved artifacts/price_rolling.joblib (for {y} sales)")


if __name__ == "__main__":
    main()
