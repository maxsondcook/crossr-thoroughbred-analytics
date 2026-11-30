"""hypomating_engine.suggest_matings on a tiny hand-built stud book (no database)."""

import pytest

import hypomating_engine as he
import pedigree_utils
from crossr_core import stallion_status


def _tree(name, sire=None, dam=None, damsire=None):
    node = {"Horse": name}
    if sire:
        node["Sire"] = {"Horse": sire}
    if dam:
        node["Dam"] = {"Horse": dam, **({"Sire": {"Horse": damsire}} if damsire else {})}
    return node


@pytest.fixture
def book(monkeypatch):
    db = {
        "MY MARE": _tree("My Mare", sire="Street Cry", dam="Some Dam", damsire="Nobody"),
        "STREET CRY": _tree("Street Cry", sire="Machiavellian"),
        "ALPHA": _tree("Alpha", sire="Distant Sire"),
        "BRAVO": _tree("Bravo", sire="Other Sire"),
        "CHARLIE": _tree("Charlie", sire="Street Cry"),  # shares the mare's sire: inbred, never suggested
        # stakes winners by Alpha / Bravo / Charlie out of Street Cry mares
        "WIN A1": _tree("Win A1", sire="Alpha", dam="Mare 1", damsire="Street Cry"),
        "WIN A2": _tree("Win A2", sire="Alpha", dam="Mare 2", damsire="Street Cry"),
        "WIN B1": _tree("Win B1", sire="Bravo", dam="Mare 3", damsire="Street Cry"),
        "WIN C1": _tree("Win C1", sire="Charlie", dam="Mare 4", damsire="Street Cry"),
        "OWN FOAL": _tree("Own Foal", sire="Bravo", dam="My Mare", damsire="Street Cry"),
    }
    records = [
        {"Horse Name": "Win A1", "Place": 1, "Grade": "G1", "Race Name": "R1", "Race Year": "2020", "Distance": "8f (D)"},
        {"Horse Name": "Win A2", "Place": 1, "Grade": "G3", "Race Name": "R2", "Race Year": "2021", "Distance": "8f (D)"},
        {"Horse Name": "Win B1", "Place": 1, "Grade": "G2", "Race Name": "R3", "Race Year": "2021", "Distance": "9f (T)"},
        {"Horse Name": "Win C1", "Place": 1, "Grade": "G1", "Race Name": "R4", "Race Year": "2021", "Distance": "8f (D)"},
        {"Horse Name": "Own Foal", "Place": 1, "Grade": "Stakes", "Race Name": "R5", "Race Year": "2022", "Distance": "7f"},
    ]
    card = {"Stud Fee": 0, "Farm": "Lane's End, KY", "Latest Bred Season": 2026}
    profiles = {"Alpha": dict(card), "Bravo": dict(card), "Charlie": dict(card)}
    monkeypatch.setattr(he, "load_stakes_data", lambda *a, **k: records)
    monkeypatch.setattr(pedigree_utils, "PEDIGREE_DATABASE", db)
    monkeypatch.setattr(stallion_status, "overrides", lambda: {})
    return db, profiles


def test_ranks_proven_cross_then_damsire_line_crosses(book):
    db, profiles = book
    out = he.suggest_matings(db, profiles, "My Mare")
    names = [s["name"] for s in out["suggestions"]]
    assert names == ["Bravo", "Alpha"]  # Bravo sired her own stakes winner (+10000)
    bravo, alpha = out["suggestions"]
    assert bravo["score"] == 10000 + 250 and bravo["cross_meta"][0]["foal_name"] == "Own Foal"
    assert alpha["score"] == 400 + 200 and {c["name"] for c in alpha["crosses"]} == {"Win A1", "Win A2"}


def test_inbred_stallion_is_left_out(book):
    db, profiles = book
    out = he.suggest_matings(db, profiles, "My Mare")
    assert "Charlie" not in [s["name"] for s in out["suggestions"]]
    assert "Charlie" not in [g["anchor"] for g in out["lineage_groups"]]


def test_same_answer_on_a_repeat_call(book):
    db, profiles = book
    assert he.suggest_matings(db, profiles, "My Mare") == he.suggest_matings(db, profiles, "My Mare")


def test_unknown_mare(book):
    db, profiles = book
    assert he.suggest_matings(db, profiles, "Nobody Here")["error"] == "not_found"
