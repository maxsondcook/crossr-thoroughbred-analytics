"""Score every catalogued lot, 2008-2026, the way the final model would have before each sale.

    CROSSR_LICENSED_ONLY=1 ../.venv/bin/python score_lots.py

For each sale year Y the model is retrained on years before Y only (rolling_price.py's saved
settings: half-life, within-sale and sire updates, ranges by tier x age), then every lot of Y
is scored, sold or unsold (RNA). For sold lots this reproduces rolling_price.py's out-of-time
predictions, so the published held-out scores describe exactly what the app shows.

Unsold lots get the same prediction, but their RNA price is only an upper bound, so it never
feeds the bias shift, the updates or the ranges.

Writes artifacts_licensed/lot_predictions.csv.gz (one row per lot, keyed by catalog file + hip)
and lot_predictions.meta.json (model, settings, scores), which crossr_core/price_predictions.py
serves to the API.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess

import joblib
import numpy as np
import pandas as pd

import features as F
import rolling_price as R
import stepup_price as S

FIRST, LAST = R.FIRST_YEAR, 2026
FORMAT_VERSION = 1


def raw_year(s: pd.DataFrame, y: int, half_life, params: dict, n_per_row: float) -> pd.DataFrame:
    """rolling_price.one_year, but scoring every lot of year y (sold and RNA)."""
    past = s[s["sale_year"] < y]
    now = s[s["sale_year"] == y]
    w = R.weights(past["sale_year"], y, half_life)
    n = int(n_per_row * len(past))
    m = R.fit_censored(past, w, params, n)
    out = now[["sale_year", "sale_level", "age", "sale", "source_file", "session", "is_obs", "sire_n", "log_price",
               "rna"]].assign(raw=m.predict(now[R.GB_X]), month=now["sale"].astype(str).map(S.MG.sale_month))
    sold = past["rna"].to_numpy() == 0
    for a, col in ((0.10, "q10"), (0.90, "q90")):
        q = R.V.lgbm(objective="quantile", alpha=a, n_estimators=n, **params).fit(
            past[sold][R.GB_X], past[sold]["log_price"], sample_weight=w[sold])
        out[col] = q.predict(now[R.GB_X])
    return out


def finish_all(p: pd.DataFrame, cuts, k, ks, scope: str) -> pd.DataFrame:
    """rolling_price.finish without the position correction (not chosen), sold-aware: only sold
    prices feed the shift, the within-sale and sire updates and the range widening."""
    p = p.copy()
    sold = p["rna"] == 0
    y_obs = p["log_price"].where(sold)
    p["tier"] = np.digitize(p["sale_level"], cuts)
    shift = {}
    for y in sorted(p["sale_year"].unique()):
        prev3 = sold & p["sale_year"].between(y - 3, y - 1)
        shift[y] = float((y_obs - p["raw"])[prev3].mean()) if prev3.any() else 0.0
    p["shift"] = p["sale_year"].map(shift)
    p["base"] = p["raw"] + p["shift"]
    q = p.assign(log_price=y_obs)  # NaN for RNAs: skipped by the sums and counts below
    p["adj"] = R.within_sale(q, k)
    p["sire_adj"] = 0.0
    if ks is not None:
        sums = R.sire_earlier(q, y_obs - p["base"] - p["adj"], scope)
        p["sire_adj"] = sums["sum"] / (sums["count"] + ks)
    p["pred"] = p["base"] + p["adj"] + p["sire_adj"]
    move = p["adj"] + p["sire_adj"]
    p["q10a"], p["q90a"] = p["q10"] + move, p["q90"] + move
    p["lo"], p["hi"] = np.nan, np.nan
    p["grp"] = R.group(p)
    for y in sorted(p["sale_year"].unique()):
        prev5 = p[sold & p["sale_year"].between(y - 5, y - 1)]
        if not len(prev5):
            continue
        for g in sorted(p.loc[p["sale_year"] == y, "grp"].unique()):
            cm = (p["sale_year"] == y) & (p["grp"] == g)
            wl, wh = R.widen(prev5, g)
            p.loc[cm, "lo"] = np.minimum(p.loc[cm, "q10a"] - wl, p.loc[cm, "pred"])
            p.loc[cm, "hi"] = np.maximum(p.loc[cm, "q90a"] + wh, p.loc[cm, "pred"])
    return p


def git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                              cwd=F.HERE, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def main() -> None:
    if not F.c.licensed_only():
        raise SystemExit("run with CROSSR_LICENSED_ONLY=1: the app only serves licensed-data predictions")
    saved = joblib.load(F.ART / "price_rolling_obs.joblib")
    v3 = joblib.load(F.ART / "price_v3.joblib")
    if saved.get("position_correction"):
        raise SystemExit("the saved model uses the position correction, which finish_all doesn't implement")
    S.LAST_YEAR = LAST
    s = R.frame(obs=True)
    n_tr = len(s[s["sale_year"].between(*S.TRAIN)])
    n_per_row = 262 / n_tr  # as in rolling_price.main
    parts = []
    for y in range(FIRST, LAST + 1):
        parts.append(raw_year(s, y, saved["half_life"], saved["params"], n_per_row))
        print(f"  {y} scored ({(s['sale_year'] == y).sum():,} lots)", flush=True)
    p = finish_all(pd.concat(parts), np.array(v3["tier_cuts"]), saved["within_sale_k"], saved["sire_k"],
                   saved["sire_scope"] or "all")

    lots = s.loc[p.index]
    out = pd.DataFrame({
        "source_file": lots["source_file"], "hip": lots["hip"].astype(str), "catalog_title": lots["catalog_title"],
        "sale_year": lots["sale_year"].astype(int), "age": lots["age"].astype(int), "name": lots["name"],
        "sire": lots["sire"], "dam": lots["dam"], "sex": lots["sex_letter"], "sold": (lots["rna"] == 0).astype(int),
        "price": lots["price"].round(0), "pred_price": np.exp(p["pred"]).round(-2),
        "low_80": np.exp(p["lo"]).round(-2), "high_80": np.exp(p["hi"]).round(-2),
        "trained_through": lots["sale_year"].astype(int) - 1,
    })
    path = F.ART / "lot_predictions.csv.gz"
    out.to_csv(path, index=False, compression="gzip")

    te = p[(p["rna"] == 0) & p["sale_year"].between(2021, 2025)]
    kf = te[te["is_obs"] == 0]
    scores = {"all_sold_2021_2025": S.score(te["log_price"], te["pred"], te["lo"], te["hi"]),
              "keeneland_fasig_sold_2021_2025": S.score(kf["log_price"], kf["pred"], kf["lo"], kf["hi"])}
    t26 = p[(p["rna"] == 0) & (p["sale_year"] == 2026)]
    if len(t26):
        scores["sold_2026"] = S.score(t26["log_price"], t26["pred"], t26["lo"], t26["hi"]) | {"lots": len(t26)}
    meta = {"format_version": FORMAT_VERSION, "model": "price_rolling_obs (licensed data only)",
            "created": dt.date.today().isoformat(), "code_commit": git_commit(), "years": [FIRST, LAST],
            "lots": len(out), "sold_lots": int(out["sold"].sum()),
            "settings": {k: saved[k] for k in ("half_life", "within_sale_k", "sire_k", "sire_scope", "params")},
            "scores": scores,
            "note": "Each lot is predicted by a model trained only on earlier sale years. Unsold (RNA) lots "
                    "are predicted the same way; their price column is the RNA bid, an upper bound."}
    (F.ART / "lot_predictions.meta.json").write_text(json.dumps(meta, indent=2, default=float))
    print(json.dumps(scores, indent=2, default=float))
    print(f"wrote {path} ({len(out):,} lots, {int(out['sold'].sum()):,} sold)")


if __name__ == "__main__":
    main()
