"""Tests for the breeding planner (breeding_planner.py) and its backtest (planner_backtest.py).

    .venv/bin/python -m pytest models_final/tests/test_breeding_planner.py -q

Everything runs on a small hand-made data set, so no data files or database are needed.
The fake price model is simple on purpose: a foal's middle price is 10 + the sire's and dam's
family premiums, with an 80% range one log unit either side.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import breeding_planner as BP
import planner_backtest as PB

YEAR = 2020
SALE = "SEPT"
MARE = "GOOD MARE|SHARED SIRE"


# ------------------------------------------------------------------ toy data
def half(top: str, sire: str = "", dam: str = "") -> dict:
    """One side of a pedigree: the horse, his/her sire and dam (deeper ancestors unknown)."""
    h = {"": top}
    if sire:
        h["_sire"] = sire
    if dam:
        h["_dam"] = dam
    return h


def toy_history(seed: int = 0) -> pd.DataFrame:
    """Lots at one sale, 2014-2021. Sires A-E; E only starts selling in 2021 (after YEAR).
    P (pensioned after 2017) sells through 2021; Q's foals sold only in 2014-2015."""
    rng = np.random.default_rng(seed)
    level = {"A": 11.5, "B": 11.0, "C": 10.5, "D": 10.0, "E": 12.0, "P": 11.2, "Q": 10.8}
    rows = []
    for y in range(2014, 2022):
        for sire, lv in level.items():
            if (sire == "E" and y < 2021) or (sire == "Q" and y > 2015):
                continue
            for i in range(4):
                dam, damsire = (("GOOD MARE", "SHARED SIRE") if (i == 0 and sire in "AB" and y in (2016, 2018))
                                else (f"MARE {sire}{y}{i}", f"DS{i % 2}"))
                rows.append({"sale": SALE, "sale_year": y, "age": 1, "birth_year": y - 1,
                             "sire_n": sire, "dam_n": dam, "damsire_n": damsire,
                             "rna": int(i == 3 and y % 2 == 0), "log_price": lv + rng.normal(0, 0.5)})
    h = pd.DataFrame(rows)
    return BP.add_keys(h)


def toy_bred() -> pd.DataFrame:
    """The mares-bred list: A-D and Q stood every season 2012-2021, E from 2018, P until 2017."""
    rows = [(y, s) for y in range(2012, 2022) for s in "ABCDQ"]
    rows += [(y, "E") for y in range(2018, 2022)] + [(y, "P") for y in range(2012, 2018)]
    return pd.DataFrame(rows, columns=["breeding_year", "stallion"])


def toy_frame(history: pd.DataFrame) -> pd.DataFrame:
    """The model's feature table: the same lots with the inputs read from 'the latest earlier row'."""
    f = history.copy()
    for col in ("dam_bt", "dam_gsw", "dam_g12w", "dam_g1w", "dam_mg1w", "dam_produce_class", "dam_race_class"):
        f[col] = 0
    f.loc[f["dam"] == MARE, "dam_bt"] = 1
    f["dam_age"] = 8.0
    f["dam_produce_years"] = 3.0
    f["dam_age_known"] = 1
    f["sire_log_gsw_ifha"] = np.log1p(f["sale_year"] - 2010)
    f["sire_log_g1w_ifha"] = 0.0
    f["log_cons_n"] = 3.0
    f["foal_doy"] = 80.0
    return f


def fake_predict(rows: pd.DataFrame) -> pd.DataFrame:
    mid = 10 + rows["sire_eff"] + rows["dam_eff"] + 0.1 * rows["filly"]
    return pd.DataFrame({"mid": mid, "lo": mid - 1, "hi": mid + 1}, index=rows.index)


def toy_data(seed: int = 0) -> BP.PlannerData:
    h = toy_history(seed)
    sire_halves = {
        "A": half("A", sire="SHARED SIRE"),      # A's sire is also the mare's sire: close inbreeding
        "B": half("B", sire="OTHER SIRE"),
        "C": half("C", sire="THIRD SIRE"),
        "D": half("D", sire="FOURTH SIRE"),
        "E": half("E", sire="FIFTH SIRE"),
        "P": half("P", sire="SIXTH SIRE"),
        "Q": half("Q", sire="SEVENTH SIRE"),
    }
    dam_halves = {MARE: half("GOOD MARE", sire="SHARED SIRE", dam="HER DAM")}
    # the mare's foal by B won a graded race in 2019; A sired a graded winner out of a mare by SHARED SIRE in 2017
    winners = pd.DataFrame([
        {"horse": "B FOAL", "fy": 2015, "sire_n": "B", "dam_key": MARE, "year": 2019, "grade": "G2", "surface": "dirt", "metres": 1800},
        {"horse": "A CROSS", "fy": 2014, "sire_n": "A", "dam_key": "SOME MARE|SHARED SIRE", "year": 2017, "grade": "G1",
         "surface": "turf", "metres": 1600},
        {"horse": "C LATE", "fy": 2017, "sire_n": "C", "dam_key": "X MARE|SHARED SIRE", "year": 2021, "grade": "G1",
         "surface": "dirt", "metres": 2000},  # after YEAR: must not count
    ])
    return BP.PlannerData(history=h, frame=toy_frame(h), sire_halves=sire_halves, dam_halves=dam_halves,
                          winners=winners, mares_bred=toy_bred(), predict=fake_predict)


def plan(data=None, **kw):
    args = dict(mare=MARE, target=40_000, max_inbreeding_pct=100.0, year=YEAR, sale=SALE,
                min_lots=5, data=data or toy_data())
    args.update(kw)
    return BP.plan(**args)


# ------------------------------------------------------------------ limits
def test_every_recommendation_respects_the_price_cap_and_inbreeding_limit():
    full = plan()
    assert {"A", "B", "C", "D"} <= set(full["stallion"])   # nothing removed when the limits are loose
    cap = float(full.loc[full["stallion"] == "B", "recent_median_price"].iloc[0]) + 1
    res = plan(price_cap=cap, max_inbreeding_pct=3.0)
    assert len(res) > 0
    assert (res["recent_median_price"] <= cap).all()
    assert (res["inbreeding_pct"] <= 3.0).all()
    assert "A" not in set(res["stallion"])   # dearest sire, and half-brother to the mare: removed
    assert res.attrs["removed"]["price_cap"] >= 1 and res.attrs["removed"]["inbreeding"] >= 1


def test_inbreeding_uses_pedigree_utils(monkeypatch):
    """The check uses pedigree_utils.compute_inbreeding, on the foal's tree only (no database expansion)."""
    import pedigree_utils

    calls = []
    real = pedigree_utils.compute_inbreeding

    def spy(tree, pedigree_db=None):
        calls.append((tree, pedigree_db))
        return real(tree, pedigree_db)

    monkeypatch.setattr(pedigree_utils, "compute_inbreeding", spy)
    res = plan()
    assert len(calls) == len(res)
    assert all(db == {} for _, db in calls)
    a = res.set_index("stallion").loc["A", "inbreeding_pct"]
    assert a == pytest.approx(6.25)   # shared sire 2 generations back on both sides: 0.5 ** (2 + 2)


def test_stallions_without_a_known_pedigree_are_left_out():
    data = toy_data()
    del data.sire_halves["C"]
    res = plan(data=data)
    assert "C" not in set(res["stallion"])
    assert res.attrs["removed"]["no_pedigree"] == 1


def test_candidates_need_lots_sold_before_the_year():
    res = plan()
    assert "E" not in set(res["stallion"])  # on the list, but his first lots sold in 2021


def test_candidates_are_on_last_seasons_mares_bred_list():
    """Active = on the Report of Mares Bred for the season before the sale year."""
    res = plan()
    assert "P" not in set(res["stallion"])   # foals still selling, but not on the 2019 list
    assert "Q" in set(res["stallion"])       # on the 2019 list, foals sold long ago
    data = toy_data()
    data.mares_bred = data.mares_bred[~((data.mares_bred["stallion"] == "B")
                                        & (data.mares_bred["breeding_year"] == YEAR - 1))]
    assert "B" not in set(plan(data=data)["stallion"])


def test_price_cap_removes_stallions_whose_level_is_unknown():
    """Q has no foals born in the last three years, so his price level can't be checked."""
    assert np.isnan(plan().set_index("stallion").loc["Q", "recent_median_price"])
    assert "Q" not in set(plan(price_cap=1e9)["stallion"])


def test_surface_preference_keeps_sires_of_winners_on_that_surface():
    assert set(plan(surface="turf")["stallion"]) == {"A"}
    assert set(plan(surface="dirt")["stallion"]) == {"B"}  # C's dirt winner is from 2021, after YEAR


# ------------------------------------------------------------------ price summary (exact, no simulation)
def test_summary_matches_the_80_percent_range():
    """With colt = filly: 10% chance below the low end, 10% above the high end, median at the middle."""
    mid, lo, hi = 11.0, 10.2, 12.5
    foal = (mid, lo, hi)
    assert BP.price_summary(foal, foal, np.exp(lo))["p_above_target"] == pytest.approx(0.90)
    assert BP.price_summary(foal, foal, np.exp(hi))["p_above_target"] == pytest.approx(0.10)
    s = BP.price_summary(foal, foal, np.exp(mid))
    assert s["p_above_target"] == pytest.approx(0.5)
    assert s["p10_price"] == pytest.approx(np.exp(lo))
    assert s["median_price"] == pytest.approx(np.exp(mid))


def test_colt_filly_chance_is_the_average_of_the_two():
    colt, filly = (11.0, 10.0, 12.0), (10.5, 9.6, 11.4)
    target = 60_000
    both = BP.price_summary(colt, filly, target)["p_above_target"]
    alone = [BP.price_summary(f, f, target)["p_above_target"] for f in (colt, filly)]
    assert both == pytest.approx(sum(alone) / 2)


def test_expected_price_formula_matches_integration():
    """The closed-form expected price equals the average price integrated over the price shape."""
    from scipy import integrate, stats

    mid, lo, hi = 11.0, 10.2, 12.5
    spread = lambda z: ((mid - lo) if z < 0 else (hi - mid)) / BP.Z90
    exact = sum(integrate.quad(lambda z: np.exp(mid + spread(z) * z) * stats.norm.pdf(z), a, b)[0]
                for a, b in ((-40, 0), (0, 40)))
    assert BP.price_summary((mid, lo, hi), (mid, lo, hi), 1.0)["expected_price"] == pytest.approx(exact, rel=1e-9)


def test_same_inputs_same_plan():
    pd.testing.assert_frame_equal(plan(), plan())


# ------------------------------------------------------------------ no leakage
def scramble_from(data: BP.PlannerData, year: int, seed: int = 99) -> BP.PlannerData:
    """Change every sale result and input dated `year` or later, and add a new sire then."""
    rng = np.random.default_rng(seed)
    h = data.history.copy()
    late = h["sale_year"] >= year
    h.loc[late, "log_price"] = rng.normal(13, 2, late.sum())
    h.loc[late, "rna"] = rng.integers(0, 2, late.sum())
    extra = h[late].head(8).assign(sire_n="NEW", dam_n="GOOD MARE", damsire_n="SHARED SIRE")
    h = BP.add_keys(pd.concat([h, extra], ignore_index=True))
    f = toy_frame(h)
    fl = f["sale_year"] >= year
    f.loc[fl, ["dam_bt", "dam_g1w"]] = 5
    f.loc[fl, "sire_log_gsw_ifha"] = 9.0
    w = pd.concat([data.winners, pd.DataFrame([{"horse": "LATE STAR", "fy": 2018, "sire_n": "D", "dam_key": MARE,
                                                 "year": year, "grade": "G1", "surface": "dirt", "metres": 2000}])])
    halves = dict(data.sire_halves, NEW=half("NEW", sire="X"))
    b = data.mares_bred
    b = pd.concat([b[~((b["breeding_year"] >= year) & (b["stallion"] == "A"))],   # A "retires" in the scored year
                   pd.DataFrame({"breeding_year": [year, year], "stallion": ["NEW", "P"]})])  # NEW and P "stand"
    return BP.PlannerData(history=h, frame=f, sire_halves=halves, dam_halves=data.dam_halves, winners=w,
                          mares_bred=b, predict=data.predict)


@pytest.mark.parametrize("kw", [{}, {"surface": "dirt"}, {"distance": "route"}, {"price_cap": 1e9}])
def test_plan_ignores_every_sale_from_the_scored_year_on(kw):
    before = plan(**kw)
    after = plan(data=scramble_from(toy_data(), YEAR), **kw)
    pd.testing.assert_frame_equal(before, after)


def test_plan_does_use_earlier_sales():
    """The check above isn't vacuous: changing one earlier result does move the plan."""
    data = toy_data()
    early = data.history.index[(data.history["sale_year"] == YEAR - 1) & (data.history["sire_n"] == "D")
                               & (data.history["rna"] == 0)]
    data.history.loc[early, "log_price"] += 3
    data.history = BP.add_keys(data.history)
    assert not plan(data=data).equals(plan())


def test_foal_inputs_ignore_the_scored_year():
    data = toy_data()
    pairs = pd.DataFrame({"dam": [MARE] * 4, "sire_n": list("ABCD")})
    a = BP.foal_inputs(pairs, YEAR, data, sale=SALE)
    b = BP.foal_inputs(pairs, YEAR, scramble_from(data, YEAR), sale=SALE)
    pd.testing.assert_frame_equal(a, b)


def test_cross_score_ignores_the_scored_year():
    data = toy_data()
    sires = ["A", "B", "C", "D"]
    a = PB.cross_scores(MARE, sires, YEAR, data)
    b = PB.cross_scores(MARE, sires, YEAR, scramble_from(data, YEAR))
    pd.testing.assert_series_equal(a, b)


def test_backtest_model_is_trained_on_earlier_years_only(monkeypatch):
    seen = {}

    def fake_fit(d, w, params, n, rounds=3):
        seen["max_year"] = int(d["sale_year"].max())
        seen["n_weights"] = len(w)
        return "model"

    monkeypatch.setattr(PB.R, "fit_censored", fake_fit)
    frame = toy_frame(toy_history())
    art = {"params": {}, "half_life": 8}
    assert PB.train_model(frame, YEAR, art, trees_per_row=0.01) == "model"
    assert seen["max_year"] == YEAR - 1
    assert seen["n_weights"] == (frame["sale_year"] < YEAR).sum()


# ------------------------------------------------------------------ baseline and scoring helpers
def test_cross_score_follows_hypomating_engine_rule():
    """B sired a graded winner out of this mare (+10,000 + nothing else); A sired a G1 winner out of a
    mare by the mare's sire (her male line): +400 (G1W). C's winner came too late; D has none."""
    s = PB.cross_scores(MARE, ["A", "B", "C", "D"], YEAR, toy_data())
    assert s.to_dict() == {"A": 400.0, "B": 10_000.0, "C": 0.0, "D": 0.0}


def test_within_mare_percentile_handles_ties():
    scores = pd.Series({"A": 3.0, "B": 1.0, "C": 1.0, "D": 0.0})
    assert PB.percentile(scores, "A") == 1.0
    assert PB.percentile(scores, "D") == 0.0
    assert PB.percentile(scores, "B") == pytest.approx(0.5)   # tied for 2nd/3rd of 4


# ------------------------------------------------------------------ licensed data only
def test_planner_refuses_to_load_without_licensed_only(monkeypatch):
    monkeypatch.delenv("CROSSR_LICENSED_ONLY", raising=False)
    with pytest.raises(SystemExit, match="CROSSR_LICENSED_ONLY=1"):
        BP.load_data()
    with pytest.raises(SystemExit, match="CROSSR_LICENSED_ONLY=1"):
        PB.main([])
