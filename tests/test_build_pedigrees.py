"""The pedigree builder's matching rules (scripts/pedigrees/build_pedigrees.py), on small
hand-made graphs. No data files needed."""
import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "pedigrees"))
import build_pedigrees as B  # noqa: E402


@pytest.fixture(autouse=True)
def no_rulings():
    B.set_rulings({})
    yield
    B.set_rulings({})


def horse(g, name, year, sex="", sire=None, dam=None, src="M"):
    i = g.add(name, year, src, sex)
    g.set_parents(i, sire, dam, src)
    return i


# ------------------------------------------------------------------ layout
def test_63_positions_in_generation_order():
    assert len(B.POS) == 63
    assert B.POS[:7] == ["", "S", "D", "SS", "SD", "DS", "DD"]
    assert B.FIELD["DS"] == "dam_sire" and B.FIELD["SDD"] == "sire_dam_dam"
    assert B.FIELD[B.POS[-1]] == "dam_dam_dam_dam_dam"


def test_expand_sources_string():
    g = B.Graph()
    s = horse(g, "Storm Cat", 1983, "M")
    d = horse(g, "Mare A", 1990, "F")
    foal = g.add("Foal", 2000, "S")
    g.set_parents(foal, s, d, "E")
    nodes, src = B.expand(g, foal)
    assert len(src) == 63 and nodes[0] == foal
    assert src[:3] == "SEE"           # the foal's own record from a sale, its parents from Equibase
    assert set(src[3:]) == {"-"}      # nothing known further back


# ------------------------------------------------------------------ parents named in a sale
def test_parent_matched_when_year_fits():
    g = B.Graph()
    im = horse(g, "Into Mischief", 2005, "M")
    assert g.resolve("INTO MISCHIEF", 2020, "M", "S") == im


def test_parent_not_matched_outside_2_to_30_years():
    g = B.Graph()
    old = horse(g, "Into Mischief", 1960, "M")
    assert g.resolve("Into Mischief", 2020, "M", "S") != old  # 60 years older: another horse


def test_parent_needs_matching_sex_and_country():
    g = B.Graph()
    mare = horse(g, "Iolani", 1995, "F")
    gb = horse(g, "Iolani (GB)", 1995, "M")
    assert g.resolve("Iolani", 2005, "M", "S") not in (mare, gb)


def test_same_name_mares_with_different_sires_stay_apart():
    g = B.Graph()
    a_sire = horse(g, "Alpha", 1980, "M")
    silver = horse(g, "Silver Beauty", 1990, "F", sire=a_sire)
    other = g.resolve("Silver Beauty", 2000, "F", "S", sire_hint=B.name_key("Beta"))
    assert other != silver
    assert g.split and g.split[0]["told_apart_by"] == "own sire"


def test_either_or_sire_left_blank():
    g = B.Graph()
    horse(g, "Theatrical (IRE)", 1982, "M")
    horse(g, "Nureyev", 1977, "M")
    assert g.resolve("Theatrical (IRE) or Nureyev", 2000, "M", "S") is None
    assert g.dual == [{"name": "Theatrical (IRE) or Nureyev", "child_year": 2000}]


def test_unknown_parent_is_blank():
    g = B.Graph()
    assert g.resolve("Unknown", 2000, "M", "S") is None
    assert g.resolve("", 2000, "M", "S") is None


# ------------------------------------------------------------------ disagreements
def test_hand_typed_beats_sale():
    g = B.Graph()
    foal = g.add("Foal", 2000, "S")
    sale_sire = horse(g, "Wrong Sire", 1985, "M")
    typed_sire = horse(g, "Right Sire", 1985, "M")
    g.set_parents(foal, sale_sire, None, "S")
    g.set_parents(foal, typed_sire, None, "M")
    assert g.sire[foal] == typed_sire
    assert g.conflicts[0]["kept"] == "Right Sire (1985)" and g.conflicts[0]["kept_source"] == "M"


def test_sale_does_not_override_hand_typed():
    g = B.Graph()
    foal = g.add("Foal", 2000, "M")
    typed_sire = horse(g, "Right Sire", 1985, "M")
    g.set_parents(foal, typed_sire, None, "M")
    g.set_parents(foal, horse(g, "Wrong Sire", 1985, "M"), None, "S")
    assert g.sire[foal] == typed_sire and g.conflicts[0]["other_source"] == "S"


def test_priority_order():
    assert B.PRIORITY["R"] > B.PRIORITY["M"] > B.PRIORITY["E"] > B.PRIORITY["S"]


def test_spelling_variant_is_an_alias_not_a_conflict():
    g = B.Graph()
    foal = g.add("Foal", 2000, "M")
    g.set_parents(foal, horse(g, "Arctic Tern", 1973, "M"), None, "M")
    g.set_parents(foal, horse(g, "Artic Tern", 1973, "M", src="S"), None, "S")
    assert not g.conflicts and g.aliases[0]["variant"] == "Artic Tern (1973)"


# ------------------------------------------------------------------ the owner's rulings
def test_rename_ruling_applies():
    B.set_rulings({"renames": {"ARTIC TERN": "Arctic Tern", "_note": "ignored"}})
    assert B.clean("Artic Tern") == "Arctic Tern"
    assert B.clean("Tale of the Cat/You and I") == "Tale of the Cat"


def test_parent_ruling_forces_the_chosen_sire():
    g = B.Graph()
    foal = g.add("Disputed", 2001, "S")
    g.set_parents(foal, horse(g, "Sire One", 1990, "M"), None, "S")
    chosen = horse(g, "Sire Two", 1990, "M")
    B.set_rulings({"parents": [{"horse": "Disputed", "year": 2001, "sire": "Sire Two"}]})
    assert B.apply_rulings(g) == 1
    assert g.sire[foal] == chosen and g.psrc[foal] == "R"


# ------------------------------------------------------------------ loaders, end to end
LOT_COLS = ["house", "title", "year", "hip", "hip_number", "horse_name", "sex", "year_of_birth",
            "sire_name", "dam_name", "damsire_name"]


def write_lots(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LOT_COLS)
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in LOT_COLS})


def test_sale_foal_inherits_the_known_sires_tree(tmp_path):
    manual = {"pedigrees": {"im": {"Horse": "INTO MISCHIEF (2005)", "Sire": {"Horse": "HARLAN'S HOLIDAY (1999)"},
                                   "Dam": {"Horse": "LEAVEMEALONE (1997)"}}}}
    (tmp_path / "manual.json").write_text(json.dumps(manual))
    write_lots(tmp_path / "lot.csv", [{"house": "Keeneland", "title": "September", "year": "2021", "hip": "0001",
                                       "hip_number": "1", "horse_name": "", "sex": "C", "year_of_birth": "2020",
                                       "sire_name": "Into Mischief", "dam_name": "Some Mare",
                                       "damsire_name": "Some Damsire"}])
    g = B.Graph()
    B.load_manual(g, tmp_path / "manual.json")
    subjects = B.load_sales(g, tmp_path / "lot.csv")
    (foal,) = subjects
    nodes, src = B.expand(g, foal)
    named = {B.FIELD[p]: g.label(n) for p, n in zip(B.POS, nodes) if n is not None}
    assert named["sire"] == "INTO MISCHIEF (2005)"
    assert named["sire_sire"] == "HARLAN'S HOLIDAY (1999)"   # autofilled from the hand-typed tree
    assert named["dam_sire"] == "Some Damsire"
    assert src[B.POS.index("SS")] == "M" and src[B.POS.index("D")] == "S"


def test_wrong_name_lot_ruling_drops_the_catalog_name(tmp_path):
    write_lots(tmp_path / "lot.csv", [{"house": "Keeneland", "title": "September", "year": "2021", "hip": "0007",
                                       "hip_number": "7", "horse_name": "Mislabelled", "year_of_birth": "2020",
                                       "sire_name": "Sire X", "dam_name": "Dam Y"}])
    B.set_rulings({"wrong_name_lots": [{"house": "Keeneland", "sale_year": 2021, "hip": 7}]})
    g = B.Graph()
    subjects = B.load_sales(g, tmp_path / "lot.csv")
    assert [g.name[i] for i in subjects] == ["Dam Y 2020 foal"]


def test_import_reads_no_files():
    assert B.DECISIONS["renames"] == {} and B.RENAME == {}
