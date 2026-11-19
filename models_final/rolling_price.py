"""Sale-price model retrained every year, with recent years weighted more (v3 inputs, LightGBM).

    ../.venv/bin/python rolling_price.py              # tunes the half-life, sessions on, no OBS
    ../.venv/bin/python rolling_price.py --obs --hl 8 # adds the OBS sales; fixed half-life

Owner's choice (2026-11-18): test the model the way it would be used. Before each year's sales,
retrain on every earlier year, giving year t a weight of 0.5 ** ((Y - 1 - t) / half_life).
The half-life is picked on 2019-2020; 2021-2025 is the test.

Everything for year Y is learned from years before Y only:
- the model itself (censored LightGBM, v3 inputs and settings);
- a bias shift = average out-of-time miss over the three previous years;
- the 80% range: 10%/90% quantile models, widened per sale tier and per side so the previous
  five years' out-of-time ranges would have held 80%.
The Tobit half of v3's blend is dropped: it added nothing on the test years (R2 0.555 either way).

Added 2026-11-19 (owner's choice, "do 1-3"):
- session inputs (sessions.py): tried, and they hurt (hip position already carries them), so
  sessions are used only for the within-sale update below;
- within-sale update: once a sale's earlier sessions have sold, a lot's prediction moves by
  the average miss on them, shrunk toward 0 (n / (n + k)); k is picked on 2019-2020. The
  80% range moves with it. Nothing from the lot's own session or later is used;
- --obs: OBS's sales (obs_lots.py) added as ordinary lots.
"""
from __future__ import annotations

import argparse
import json
import warnings

import joblib
import numpy as np
import pandas as pd
from scipy import stats

import features as F
import obs_lots as OL
import sessions as SS
import stepup_price as S
import v3_price as V

warnings.filterwarnings("ignore")
SESSION_X = ["session", "session_pct", "session_known"]
GB_X = V.GB_X  # session as an input was tried and hurt (R2 0.583 vs 0.592); --session-x adds it
FIRST_YEAR = 2008      # first out-of-time year (needs a few training years before it)
HALF_LIVES = [None, 12, 8, 5, 3]
SHRINK_K = [None, 1000, 300, 100, 30, 10]  # None = no within-sale update


def frame(obs: bool) -> pd.DataFrame:
    cache = F.ART / ("v3_frame_obs.pkl" if obs else "v3_frame.pkl")
    if cache.exists():
        s = pd.read_pickle(cache)
    else:
        s = V.add_v3_inputs(S.add_family_effects(S.auction_table(OL.as_sales_lots() if obs else None)))
        s.to_pickle(cache)
    s = SS.add_sessions(s)
    if "obs_session" in s:
        o = s["obs_session"].notna()
        n = s[o].groupby("source_file")["obs_session"].transform("max")
        s.loc[o, "session"] = s.loc[o, "obs_session"]
        s.loc[o, "session_pct"] = np.where(n > 1, (s.loc[o, "obs_session"] - 1) / (n - 1), 0.0)
        s.loc[o, "session_known"] = 1
    s["is_obs"] = s["source_file"].astype(str).str.startswith("obs_sale_").astype(int)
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
    out = now[["sale_year", "sale_level", "age", "sale", "source_file", "session", "is_obs", "log_price"]].assign(
        raw=m.predict(now[GB_X]))
    if ranges:
        sold = past["rna"].to_numpy() == 0
        ps, ws = past[sold], w[sold]
        for a, col in ((0.10, "q10"), (0.90, "q90")):
            q = V.lgbm(objective="quantile", alpha=a, n_estimators=n, **params).fit(ps[GB_X], ps["log_price"], sample_weight=ws)
            out[col] = q.predict(now[GB_X])
    return out


def within_sale(p: pd.DataFrame, k) -> pd.Series:
    """For each lot: the shrunk average miss (after the yearly shift) on its sale's earlier sessions."""
    if k is None:
        return pd.Series(0.0, index=p.index)
    r = p.assign(res=p["log_price"] - p["raw"] - p["shift"]).dropna(subset=["session"])
    per = r.groupby(["source_file", "session"])["res"].agg(["sum", "count"]).reset_index().sort_values(["source_file", "session"])
    g = per.groupby("source_file")
    per["cs"] = g["sum"].cumsum() - per["sum"]
    per["cn"] = g["count"].cumsum() - per["count"]
    per["adj"] = per["cs"] / (per["cn"] + k)
    adj = p[["source_file", "session"]].reset_index().merge(per[["source_file", "session", "adj"]], how="left",
                                                             on=["source_file", "session"]).set_index("index")["adj"]
    return adj.reindex(p.index).fillna(0.0)


def finish(p: pd.DataFrame, cuts, k=None) -> pd.DataFrame:
    """Bias shift, within-sale update and range widening, each from earlier information only."""
    p = p.copy()
    p["tier"] = np.digitize(p["sale_level"], cuts)
    p["shift"] = 0.0
    for y in sorted(p["sale_year"].unique()):
        prev3 = p[p["sale_year"].between(y - 3, y - 1)]
        p.loc[p["sale_year"] == y, "shift"] = float((prev3["log_price"] - prev3["raw"]).mean()) if len(prev3) else 0.0
    p["adj"] = within_sale(p, k)
    p["pred"] = p["raw"] + p["shift"] + p["adj"]
    if "q10" in p:
        p["q10a"], p["q90a"] = p["q10"] + p["adj"], p["q90"] + p["adj"]
        p["lo"], p["hi"] = np.nan, np.nan
        for y in sorted(p["sale_year"].unique()):
            prev5 = p[p["sale_year"].between(y - 5, y - 1)]
            for t in range(3):
                pm, cm = prev5["tier"] == t, (p["sale_year"] == y) & (p["tier"] == t)
                if not pm.any():
                    continue
                lev = min(0.90 * (1 + 1 / pm.sum()), 1.0)
                wl = np.quantile((prev5["q10a"] - prev5["log_price"])[pm], lev)
                wh = np.quantile((prev5["log_price"] - prev5["q90a"])[pm], lev)
                p.loc[cm, "lo"] = np.minimum(p.loc[cm, "q10a"] - wl, p.loc[cm, "pred"])
                p.loc[cm, "hi"] = np.maximum(p.loc[cm, "q90a"] + wh, p.loc[cm, "pred"])
    return p


def report(te: pd.DataFrame, label: str) -> dict:
    sc = S.score(te["log_price"], te["pred"], te["lo"], te["hi"])
    print(f"  {label:<44} lots {len(te):>6,}  R2 {sc['R2']:.3f}  miss x{sc['typical_miss_x']:.2f}  "
          f"bias {sc['bias']:+.3f}  80% range {sc['coverage_80']:.1%}")
    return sc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--obs", action="store_true")
    ap.add_argument("--hl", type=float, default=None, help="fixed half-life (skips the search)")
    ap.add_argument("--no-final", action="store_true")
    ap.add_argument("--session-x", action="store_true", help="also use session as a model input (tried: worse)")
    a = ap.parse_args()
    global GB_X
    if a.session_x:
        GB_X = V.GB_X + SESSION_X
    tag = ("_obs" if a.obs else "") + ("_sx" if a.session_x else "")
    s = frame(a.obs)
    v3 = joblib.load(F.ART / "price_v3.joblib")
    params = v3["params"]
    n_tr = len(s[s["sale_year"].between(*S.TRAIN)])
    n_per_row = 262 / n_tr  # v3's tree count (early-stopped on 2019-2020) scaled to the training size
    cuts = np.array(v3["tier_cuts"])
    print(f"lots {len(s):,} (OBS {s['is_obs'].sum():,}); session known {s['session_known'].mean():.0%}; settings {params}",
          flush=True)

    # 1. half-life on 2019-2020 (raw predictions + shift from 2016-2018)
    tune = {}
    if a.hl is None:
        for hl in HALF_LIVES:
            p = pd.concat([one_year(s, y, hl, params, n_per_row, ranges=False) for y in range(2016, 2021)])
            f = finish(p, cuts)
            f = f[f["sale_year"] >= 2019]
            tune[str(hl)] = S.score(f["log_price"], f["pred"])
            print(f"half-life {hl}: 2019-2020 R2 {tune[str(hl)]['R2']:.4f}", flush=True)
        best_hl = max(HALF_LIVES, key=lambda h: tune[str(h)]["R2"])
    else:
        best_hl = a.hl
    print(f"half-life: {best_hl}", flush=True)

    # 2. out-of-time predictions for every year from FIRST_YEAR
    parts = []
    for y in range(FIRST_YEAR, 2026):
        parts.append(one_year(s, y, best_hl, params, n_per_row, ranges=True))
        print(f"  {y} done", flush=True)
    raw = pd.concat(parts)

    # 3. within-sale shrinkage k, picked on 2019-2020
    ktune = {}
    for k in SHRINK_K:
        f = finish(raw, cuts, k)
        f = f[f["sale_year"].between(2019, 2020)]
        ktune[str(k)] = S.score(f["log_price"], f["pred"])["R2"]
    best_k = max(SHRINK_K, key=lambda k: ktune[str(k)])
    print("within-sale update, 2019-2020 R2 by k: " + ", ".join(f"{k} {v:.4f}" for k, v in ktune.items())
          + f" -> k = {best_k}", flush=True)

    p_no, p = finish(raw, cuts, None), finish(raw, cuts, best_k)
    p.to_pickle(F.ART / f"rolling_preds{tag}.pkl")
    te, te_no = p[p["sale_year"] >= 2021], p_no[p_no["sale_year"] >= 2021]
    base = pd.read_pickle(F.ART / "rolling_preds_base.pkl")
    base = base[base["sale_year"] >= 2021]
    print("\nHeld-out 2021-2025, sold lots:")
    res = {"base (yearly retrain, 2026-11-18)": report(base, "before: yearly retrain (Keeneland + Fasig)"),
           "this run, no within-sale update": report(te_no[te_no["is_obs"] == 0], "this run, no within-sale update"),
           "this run + within-sale update": report(te[te["is_obs"] == 0], "this run + within-sale update")}
    if a.obs:
        res["all lots incl. OBS"] = report(te, "all lots incl. OBS")
        res["OBS lots only"] = report(te[te["is_obs"] == 1], "OBS lots only")
        res["OBS lots only, no within-sale update"] = report(te_no[te_no["is_obs"] == 1], "OBS lots only, no within-sale update")
    by_year = te.groupby("sale_year").apply(lambda d: pd.Series({
        "lots": len(d), **S.score(d["log_price"], d["pred"], d["lo"], d["hi"])}), include_groups=False)
    print("\nby year:\n" + by_year.round(3).to_string())
    by_age = te.groupby("age").apply(lambda d: pd.Series({"lots": len(d), **S.score(d["log_price"], d["pred"], d["lo"], d["hi"])}),
                                     include_groups=False)
    print("\nby age:\n" + by_age.round(3).to_string())
    by_ses = te[te["sale"] == "KEENELAND SEPTEMBER YEARLING SALE"].assign(
        part=lambda d: pd.cut(d["session"], [0, 1, 3, 6, 20], labels=["session 1", "2-3", "4-6", "7+"]))
    print("\nKeeneland September by session (no update -> with update):")
    for part, g in by_ses.groupby("part", observed=True):
        g0 = te_no.loc[g.index]
        print(f"  {part:<10} R2 {S.score(g0['log_price'], g0['pred'])['R2']:.3f} -> {S.score(g['log_price'], g['pred'])['R2']:.3f}, "
              f"bias {S.score(g0['log_price'], g0['pred'])['bias']:+.3f} -> {S.score(g['log_price'], g['pred'])['bias']:+.3f}")
    cov_t = te.groupby("tier").apply(lambda d: ((d["log_price"] >= d["lo"]) & (d["log_price"] <= d["hi"])).mean(), include_groups=False)
    print("coverage by tier (cheap, middle, dear): " + ", ".join(f"{v:.1%}" for v in cov_t))

    (F.ART / f"price_rolling{tag}_results.json").write_text(json.dumps(
        {"half_life": best_hl, "tune": tune, "within_sale_k": best_k, "k_tune": ktune, "test": res,
         "by_year": by_year.to_dict(orient="index"), "by_age": by_age.to_dict(orient="index"),
         "coverage_by_tier": cov_t.tolist()}, indent=2, default=float))

    # 4. the model to use for 2026+: trained on every year, weighted toward the latest
    if not a.no_final:
        y = int(s["sale_year"].max()) + 1
        w = weights(s["sale_year"], y, best_hl)
        n = int(n_per_row * len(s))
        sold = s["rna"].to_numpy() == 0
        last5 = p[p["sale_year"].between(y - 5, y - 1)]
        widen = {"low": [], "high": []}
        for t in range(3):
            m = last5["tier"] == t
            lev = min(0.90 * (1 + 1 / m.sum()), 1.0)
            widen["low"].append(float(np.quantile((last5["q10a"] - last5["log_price"])[m], lev)))
            widen["high"].append(float(np.quantile((last5["log_price"] - last5["q90a"])[m], lev)))
        prev3 = p[p["sale_year"].between(y - 3, y - 1)]
        joblib.dump({"gb": fit_censored(s, w, params, n),
                     "q10": V.lgbm(objective="quantile", alpha=0.10, n_estimators=n, **params).fit(s[sold][GB_X], s[sold]["log_price"], sample_weight=w[sold]),
                     "q90": V.lgbm(objective="quantile", alpha=0.90, n_estimators=n, **params).fit(s[sold][GB_X], s[sold]["log_price"], sample_weight=w[sold]),
                     "shift": float((prev3["log_price"] - prev3["raw"]).mean()), "within_sale_k": best_k,
                     "widen_low_by_tier": widen["low"], "widen_high_by_tier": widen["high"], "tier_cuts": cuts.tolist(),
                     "features": GB_X, "half_life": best_hl, "params": params, "trained_through": y - 1,
                     "categories": {k: list(s[k].cat.categories) for k in V.CATS}},
                    F.ART / f"price_rolling{tag}.joblib")
        print(f"\nsaved artifacts/price_rolling{tag}.joblib (for {y} sales)")


if __name__ == "__main__":
    main()
