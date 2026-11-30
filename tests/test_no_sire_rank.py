"""Sire rank came from unlicensed leading-sire lists, so the app must never output one."""

import hypomating_engine
from crossr_core import horses


def test_no_hard_coded_ranking_list():
    assert not hasattr(hypomating_engine, "RAW_RANKING_ORDER")
    assert not hasattr(horses, "_stud_rank")


def test_profile_meta_has_no_rank():
    meta = hypomating_engine.get_profile_meta("Into Mischief", {"Into Mischief": {"Stud Fee": 0}})
    assert "rank" not in meta


def test_badges_never_claim_a_rank():
    for crop in ("Established", "First-crop sire", None):
        badge = horses.stallion_badge({"crop": crop, "major_wins": "", "rank": 1}) or ""
        assert "Leading Sire" not in badge and "Rank" not in badge
