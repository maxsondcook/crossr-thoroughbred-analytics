"""The stallion list: any horse that bred mares this season or last (Jockey Club mares-bred report).

"""
import datetime

import pytest

from crossr_core import identity, sample_db

THIS_YEAR = datetime.date.today().year


def _bred(year, stallion, state="KY", mares="40"):
    return {"breeding_year": str(year), "stallion": stallion, "mares_bred": mares,
            "reports_received": "", "live_foals": "", "live_foal_pct": "", "state": state, "source": "t"}


@pytest.fixture
def tables(monkeypatch):
    data = {
        "stallion_rankings": [],
        "race_horses": [],
        "breeding_seasons": [
            _bred(THIS_YEAR, "Current Sire"),
            _bred(THIS_YEAR - 1, "Last Year Sire", state="FL"),
            _bred(THIS_YEAR - 1, "Both Years"), _bred(THIS_YEAR, "Both Years", mares="99"),
            _bred(THIS_YEAR - 2, "Gone Sire"),
            _bred(THIS_YEAR - 2, "Comeback"), _bred(THIS_YEAR - 1, "Comeback"),
        ],
    }
    monkeypatch.setattr(sample_db, "load_table", lambda t, refresh=False: list(data.get(t, [])))
    monkeypatch.setattr(sample_db, "table_version", lambda t: id(data))
    monkeypatch.setattr(sample_db, "_foal_years_for", lambda names: {})
    monkeypatch.setattr(identity, "card_foal_year", lambda name, first_season=None: 0)
    sample_db._ROSTER_CACHE.clear()
    yield data
    sample_db._ROSTER_CACHE.clear()


def test_cards_come_from_mares_bred(tables):
    cards = sample_db.stallion_roster()
    assert {"Current Sire", "Last Year Sire", "Both Years", "Gone Sire", "Comeback"} <= set(cards)
    assert cards["Last Year Sire"]["Latest Season"] == THIS_YEAR - 1
    assert cards["Last Year Sire"]["Farm"] == "FL"
    assert cards["Both Years"]["Latest Season"] == THIS_YEAR
    assert cards["Comeback"]["Stud Duty Year"] == THIS_YEAR - 2


def test_standing_means_bred_mares_this_or_last_season(tables):
    import hypomating_engine as he

    cards = sample_db.stallion_roster()
    active = {n for n in cards if he.get_profile_meta(n, cards)["is_active"]}
    assert active == {"Current Sire", "Last Year Sire", "Both Years", "Comeback"}


def test_registry_lists_this_and_last_season(tables):
    from crossr_core import horses

    keys = {r["key"] for r in horses._load_recent_mares_bred()}
    assert keys == {"CURRENT SIRE", "LAST YEAR SIRE", "BOTH YEARS", "COMEBACK"}
    both = [r for r in horses._load_recent_mares_bred() if r["key"] == "BOTH YEARS"]
    assert len(both) == 1 and both[0]["mares_bred"] == 99  # latest season's report wins


def test_state_only_farm_stays_upper_case():
    from crossr_core import horses

    assert horses._title("KY") == "KY"
    assert horses._title("lane's end, ky") == "Lane's End, KY"
