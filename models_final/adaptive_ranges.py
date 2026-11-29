"""Adaptive conformal widening of the sale-price model's 80% range (an experiment on top of
rolling_price.py; the saved model is not changed).

    ../.venv/bin/python adaptive_ranges.py          # needs CROSSR_LICENSED_ONLY=1 for the licensed numbers

Why: rolling_price.py widens each year's 10%/90% quantile range by price tier x age so the
previous five years' out-of-time ranges would have held 80% (split conformal, per group and
per side). That holds 80.2% over 2021-2025, but a year's widening is fixed before its first
sale, so when the market moves during the year (2021's rebound, 2025's top end) the
range runs too narrow or too wide until next year.

What this adds (adaptive conformal inference, one learner per tier and
side): sales are taken in the order they happen. After each sale closes, each side's extra
widening moves by

    delta <- delta + gamma * w * (miss rate on that side - 10%),   w = n / (n + N_HALF)

where n is the tier's lot count in that sale. A side that missed more than 10% of the
time widens for the next sale; one that missed less narrows. Each year starts again at 0,
because the year's static widening has already absorbed last year's misses. A lot's range
only ever uses sales that closed before its own sale started (tests check this).

gamma is picked on 2016-2020 out-of-time years; 2021-2025 is the test.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

SIDE_TARGET = 0.10           # each side should miss 10% of the time -> 80% range
N_HALF = 30                  # a tier's update counts half when it had this many lots in the sale
GAMMAS = [0.0, 0.1, 0.4, 1.0, 2.0, 4.0, 8.0]
TUNE, TEST = (2016, 2020), (2021, 2025)


def sale_order(d: pd.DataFrame) -> list[tuple]:
    """Sales in the order they happen: year, month, then file name (ties are rare)."""
    keys = d[["sale_year", "month", "source_file"]].drop_duplicates()
    return [tuple(r) for r in keys.sort_values(["sale_year", "month", "source_file"]).itertuples(index=False)]


def adapt(d: pd.DataFrame, gamma: float) -> pd.DataFrame:
    """Add lo_ad / hi_ad: the static range [lo, hi] widened by each tier's running delta."""
    out = d.copy()
    out["lo_ad"], out["hi_ad"] = out["lo"].astype(float), out["hi"].astype(float)
    year, delta = None, {}
    for y, m, f in sale_order(out):
        if y != year:
            year, delta = y, {}
        sale = (out["sale_year"] == y) & (out["month"] == m) & (out["source_file"] == f)
        for t in out.loc[sale, "tier"].unique():
            cur = sale & (out["tier"] == t)
            dl, dh = delta.get(t, (0.0, 0.0))
            out.loc[cur, "lo_ad"] = out.loc[cur, "lo"] - dl
            out.loc[cur, "hi_ad"] = out.loc[cur, "hi"] + dh
            if "pred" in out:
                out.loc[cur, "lo_ad"] = np.minimum(out.loc[cur, "lo_ad"], out.loc[cur, "pred"])
                out.loc[cur, "hi_ad"] = np.maximum(out.loc[cur, "hi_ad"], out.loc[cur, "pred"])
            # the sale has closed: learn from its misses for the next sale
            yv = out.loc[cur, "log_price"]
            n = len(yv)
            w = n / (n + N_HALF)
            miss_lo = float((yv < out.loc[cur, "lo_ad"]).mean())
            miss_hi = float((yv > out.loc[cur, "hi_ad"]).mean())
            delta[t] = (dl + gamma * w * (miss_lo - SIDE_TARGET), dh + gamma * w * (miss_hi - SIDE_TARGET))
    return out


def coverage(d: pd.DataFrame, lo: str, hi: str) -> float:
    return float(((d["log_price"] >= d[lo]) & (d["log_price"] <= d[hi])).mean())


def summary(d: pd.DataFrame, lo: str, hi: str) -> dict:
    """Coverage overall, by tier, by year, how much it varies sale to sale, and the average width."""
    inside = (d["log_price"] >= d[lo]) & (d["log_price"] <= d[hi])
    per_sale = inside.groupby([d["sale_year"], d["source_file"]]).agg(["mean", "size"])
    big = per_sale[per_sale["size"] >= 100]["mean"]
    return {"coverage": float(inside.mean()),
            "by_tier": {int(k): float(v) for k, v in inside.groupby(d["tier"]).mean().items()},
            "by_year": {int(k): float(v) for k, v in inside.groupby(d["sale_year"]).mean().items()},
            "sales_100plus": int(len(big)),
            "sale_coverage_sd": float(big.std()),
            "sales_outside_70_90": int(((big < 0.70) | (big > 0.90)).sum()),
            "mean_width_log": float((d[hi] - d[lo]).mean()),
            "width_x": float(np.exp((d[hi] - d[lo]).mean() / 2))}


def carryover(d: pd.DataFrame, lo: str, hi: str) -> float:
    """Correlation between one sale's coverage error (vs 80%) and the next sale's, within a year,
    for sales with 100+ lots. Adaptive widening can only help if this is clearly positive."""
    inside = (d["log_price"] >= d[lo]) & (d["log_price"] <= d[hi])
    g = d.assign(i=inside).groupby(["sale_year", "month", "source_file"])["i"].agg(["mean", "size"])
    g = g[g["size"] >= 100].reset_index()
    err = g["mean"] - 0.8
    nxt = err.shift(-1).where(g["sale_year"].shift(-1) == g["sale_year"])
    return float(err.corr(nxt))


def main() -> None:
    import features as F

    p = pd.read_pickle(F.ART / "rolling_preds.pkl")
    p = p[(p["is_obs"] == 0) & p["lo"].notna()]
    tune = {}
    for g in GAMMAS:
        a = adapt(p[p["sale_year"].between(*TUNE)], g)
        s = summary(a, "lo_ad", "hi_ad")
        # choose on how close each sale's coverage stays to 80% (the static range already gets the overall rate)
        tune[g] = {"coverage": s["coverage"], "sale_coverage_rmse": float(np.sqrt(
            ((a.assign(i=(a["log_price"] >= a["lo_ad"]) & (a["log_price"] <= a["hi_ad"]))
              .groupby(["sale_year", "source_file"])["i"].mean() - 0.8) ** 2).mean())), "width_x": s["width_x"]}
        print(f"gamma {g:<5} 2016-2020: coverage {s['coverage']:.1%}  sale-level RMSE vs 80% "
              f"{tune[g]['sale_coverage_rmse']:.3f}  width x{s['width_x']:.2f}", flush=True)
    best = min(GAMMAS, key=lambda g: tune[g]["sale_coverage_rmse"])
    te = p[p["sale_year"].between(*TEST)]
    static, adaptive = summary(te, "lo", "hi"), summary(adapt(te, best), "lo_ad", "hi_ad")
    lag = carryover(te, "lo", "hi")
    print(f"\nsale-to-sale carry-over of the static range's coverage error, 2021-2025: r = {lag:+.2f}")
    print(f"chosen gamma {best}\n2021-2025 test ({len(te):,} lots):")
    for name, s in (("static (saved model)", static), (f"adaptive, gamma {best}", adaptive)):
        print(f"  {name:<24} coverage {s['coverage']:.1%}  tiers " + "/".join(f"{v:.1%}" for v in s["by_tier"].values())
              + f"  sale sd {s['sale_coverage_sd']:.3f}  sales outside 70-90%: {s['sales_outside_70_90']}"
              f"/{s['sales_100plus']}  width x{s['width_x']:.2f}")
        print("    by year: " + ", ".join(f"{y} {v:.1%}" for y, v in s["by_year"].items()))
    (F.ART / "adaptive_ranges_results.json").write_text(json.dumps(
        {"gamma": best, "carryover_r": lag, "tune": {str(k): v for k, v in tune.items()}, "static": static, "adaptive": adaptive}, indent=2))


if __name__ == "__main__":
    main()
