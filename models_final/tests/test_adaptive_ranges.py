"""Tests for adaptive_ranges.py (adaptive conformal widening of the 80% price range).

    .venv/bin/python -m pytest models_final/tests/test_adaptive_ranges.py -q

Hand-made data only: no files, no database.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import adaptive_ranges as AR


def lots(n_sales: int, per_sale: int, offset: float, tier: int = 0, year: int = 2021) -> pd.DataFrame:
    """n_sales sales in month order. Every lot's static range is [-1, 1]; prices are
    offset + standard normal noise, so a positive offset makes the static range miss high."""
    rng = np.random.default_rng(0)
    rows = []
    for s in range(n_sales):
        y = offset + rng.standard_normal(per_sale)
        rows.append(pd.DataFrame({"sale_year": year, "month": 1 + s % 12, "source_file": f"s{s:02d}",
                                  "session": 1, "tier": tier, "log_price": y, "lo": -1.0, "hi": 1.0}))
    return pd.concat(rows, ignore_index=True)


def test_sale_order_is_by_month_then_file():
    d = pd.DataFrame({"sale_year": [2021] * 3, "month": [9, 1, 9], "source_file": ["b", "z", "a"]})
    assert AR.sale_order(d) == [(2021, 1, "z"), (2021, 9, "a"), (2021, 9, "b")]


def test_gamma_zero_changes_nothing():
    d = lots(10, 50, offset=1.5)
    out = AR.adapt(d, gamma=0.0)
    assert np.allclose(out["lo_ad"], d["lo"]) and np.allclose(out["hi_ad"], d["hi"])


def test_first_sale_uses_static_range_and_never_sees_its_own_prices():
    d = lots(5, 40, offset=3.0)
    out = AR.adapt(d, gamma=0.5)
    first = out["source_file"] == "s00"
    assert np.allclose(out.loc[first, "lo_ad"], -1.0) and np.allclose(out.loc[first, "hi_ad"], 1.0)
    # changing the last sale's prices must not move any range (it is never seen before it is scored)
    d2 = d.copy()
    d2.loc[d2["source_file"] == "s04", "log_price"] += 100
    out2 = AR.adapt(d2, gamma=0.5)
    assert np.allclose(out["lo_ad"], out2["lo_ad"]) and np.allclose(out["hi_ad"], out2["hi_ad"])


def test_adapting_pulls_coverage_toward_80_when_static_range_is_off():
    d = lots(40, 60, offset=1.2)   # static coverage is far below 80%
    static = AR.coverage(d, "lo", "hi")
    out = AR.adapt(d, gamma=0.05)
    later = out["source_file"] >= "s10"
    adaptive = AR.coverage(out[later], "lo_ad", "hi_ad")
    assert static < 0.6
    assert abs(adaptive - 0.8) < abs(static - 0.8)


def test_each_side_moves_on_its_own_misses():
    d = lots(30, 60, offset=1.2)   # misses are all on the high side
    out = AR.adapt(d, gamma=0.05)
    last = out["source_file"] == "s29"
    assert (out.loc[last, "hi_ad"] > 1.0).all()            # high end widened
    assert (out.loc[last, "lo_ad"] >= -1.0 - 1e-9).all()   # low end did not widen


def test_tiers_adapt_separately_and_year_resets():
    a = lots(20, 60, offset=1.2, tier=0)
    b = lots(20, 60, offset=0.0, tier=1)
    b["source_file"] = "t" + b["source_file"]
    nxt = lots(1, 60, offset=1.2, tier=0, year=2022)
    out = AR.adapt(pd.concat([a, b, nxt], ignore_index=True), gamma=0.05)
    hi0 = out[(out["tier"] == 0) & (out["sale_year"] == 2021)]["hi_ad"].max()
    hi1 = out[(out["tier"] == 1)]["hi_ad"].max()
    assert hi0 > hi1
    # a new year starts from the static range again (its widening already learned last year's misses)
    assert np.allclose(out.loc[out["sale_year"] == 2022, "hi_ad"], 1.0)


def test_range_always_contains_the_prediction():
    d = lots(10, 30, offset=-2.0).assign(pred=0.0)
    out = AR.adapt(d, gamma=0.5)
    assert ((out["lo_ad"] <= out["pred"]) & (out["hi_ad"] >= out["pred"])).all()
