"""Use the saved price models on a new lot. Run rolling_price.py (and obs_2yo.py) first.

All inputs are things known before the sale; blanks (None) are allowed where the model was
trained with missing values. The final model is sale_price_rolling.
"""
from __future__ import annotations

import math

import joblib
import numpy as np
import pandas as pd

import features as F

_cache: dict = {}


def _load(name: str):
    if name not in _cache:
        _cache[name] = joblib.load(F.ART / f"{name}.joblib")
    return _cache[name]


def sale_price_stepup(lot: dict) -> dict:
    """Step-up model (stepup_price.py): any age 0-2, with family effects. `lot` holds the
    columns in stepup_price.GB_X and LIN_X (build them with stepup_price.add_family_effects)."""
    import stepup_price as S

    art = _load("price_stepup")
    d = pd.DataFrame([lot])
    gb =float(art["gb"].predict(d[art["gb_features"]])[0]) + art["gb_shift"]
    d["sale_rna_rate_last"] = d["sale_rna_rate_last"].fillna(0.11)  # typical share of unsold lots
    lin = float((S.linear_frame(d) @ art["tobit_beta"])[0]) + art["tobit_shift"]
    mid = art["weight"] * gb + (1 - art["weight"]) * lin
    lo = float(art["q10"].predict(d[art["gb_features"]])[0]) - art["widen"]
    hi = float(art["q90"].predict(d[art["gb_features"]])[0]) + art["widen"]
    return {"price": math.exp(mid), "low_80": math.exp(min(lo, mid)), "high_80": math.exp(max(hi, mid))}


def market_growth(*, earlier_sales_change=None, last_year_market_change=0.0, catalog_fee_change=0.0,
                  catalog_size_change=0.0) -> float:
    """Forecast change in a sale's average log price vs last year (market_growth.py).

    earlier_sales_change: how much this year's earlier sales moved vs their last year (log);
                          None when none have been held yet.
    last_year_market_change: the whole market's move last year (log).
    catalog_fee_change: change in the catalog's average log sire fee vs last year.
    catalog_size_change: log(lots catalogued this year / last year).
    Pass the result as lot["growth_fc"] to sale_price_stepup.
    """
    import market_growth as MG

    art = _load("price_stepup")
    row = pd.DataFrame([{"so_far": earlier_sales_change or 0.0, "has_so_far": int(earlier_sales_change is not None),
                         "last_market": last_year_market_change, "catalog_fee": catalog_fee_change,
                         "catalog_size": catalog_size_change}])
    return float(MG.predict(art["growth_beta"], row)[0])


def sale_price_v3(lot: dict) -> dict:
    """v3 model (v3_price.py, LightGBM): any age 0-2, with hip position, consignor, earlier sale,
    black-type class (IFHA), dam age, sire's crop and state bred. Build `lot` with
    v3_price.add_v3_inputs(stepup_price.add_family_effects(stepup_price.auction_table()))."""
    import v3_price as V

    art = _load("price_v3")
    d = pd.DataFrame([lot])
    for col, cats in art["categories"].items():  # unseen consignors/states/sales fall back to OTHER
        v = d[col].astype(str).where(d[col].astype(str).isin(cats), "OTHER")
        d[col] = pd.Categorical(v, categories=cats)
    d["sale_rna_rate_last"] = d["sale_rna_rate_last"].fillna(0.11)
    x = d[art["features"]]
    gb = float(art["gb"].predict(x)[0]) + art["gb_shift"]
    lin = float((V.linear_frame(d) @ art["tobit_beta"])[0]) + art["tobit_shift"]
    mid = art["weight"] * gb + (1 - art["weight"]) * lin
    t = int(np.digitize(d["sale_level"].iloc[0], art["tier_cuts"]))  # cheap / middle / dear sale
    lo = float(art["q10"].predict(x)[0]) - art["widen_low_by_tier"][t]
    hi = float(art["q90"].predict(x)[0]) + art["widen_high_by_tier"][t]
    return {"price": math.exp(mid), "low_80": math.exp(min(lo, mid)), "high_80": math.exp(max(hi, mid))}


def sale_price_rolling(lot: dict, *, earlier_sessions_miss: float | None = None, earlier_sessions_n: int = 0,
                       sire_earlier_miss: float | None = None, sire_earlier_n: int = 0, with_obs: bool = True) -> dict:
    """Yearly-retrained model (rolling_price.py): v3's inputs plus foaling date, LightGBM weighted
    toward recent years, a bias shift from the last three years' out-of-time misses, and two
    optional updates from lots already sold this year. Build `lot` with
    rolling_price.frame(obs=True) (v3 inputs + raw-file consignor and foaling date).
    Retrain after each year's last sale.

    earlier_sessions_miss / _n: average (log price - prediction) over the lots already sold in
        this sale's earlier sessions, and how many.
    sire_earlier_miss / _n: the same for this sire's lots sold earlier this year (earlier-month
        sales, or earlier sessions of this sale), measured after the within-sale update.
    """
    art = _load("price_rolling_obs" if with_obs and (F.ART / "price_rolling_obs.joblib").exists() else "price_rolling")
    adj = 0.0
    if earlier_sessions_miss is not None and art.get("within_sale_k") is not None:
        adj += earlier_sessions_miss * earlier_sessions_n / (earlier_sessions_n + art["within_sale_k"])
    if sire_earlier_miss is not None and art.get("sire_k") is not None:
        adj += sire_earlier_miss * sire_earlier_n / (sire_earlier_n + art["sire_k"])
    d = pd.DataFrame([lot])
    for col, cats in art["categories"].items():
        v = d[col].astype(str).where(d[col].astype(str).isin(cats), "OTHER")
        d[col] = pd.Categorical(v, categories=cats)
    x = d[art["features"]]
    mid = float(art["gb"].predict(x)[0]) + art["shift"] + adj
    g = int(np.digitize(d["sale_level"].iloc[0], art["tier_cuts"])) * 3 + min(max(int(d["age"].iloc[0]), 0), 2)
    lo = float(art["q10"].predict(x)[0]) + adj - art["widen_low_by_group"][g]
    hi = float(art["q90"].predict(x)[0]) + adj + art["widen_high_by_group"][g]
    return {"price": math.exp(mid), "low_80": math.exp(min(lo, mid)), "high_80": math.exp(max(hi, mid))}


def sale_price_2yo_breeze(lot: dict) -> dict:
    """OBS 2-year-old with a breeze time (obs_2yo.py). Build `lot` with
    obs_2yo.add_inputs(obs_2yo.obs_lots(), frame); use sale_price_rolling for untimed horses."""
    art = _load("obs_2yo")
    d = pd.DataFrame([lot])
    d["sale_cat"] = pd.Categorical(d["sale"].astype(str), categories=art["sale_categories"])
    return {"price": math.exp(float(art["gb"].predict(d[art["features"]])[0]))}
