"""scripts/crossr2/build_app_layer.py: pedigree reshaping, keys and sale-file names (no database)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "crossr2"))
import build_app_layer as b  # noqa: E402


def test_nest_builds_sire_and_dam_branches():
    tree = b.nest({"horse": "FOAL (2020)", "sire": "SIRE (2010)", "dam": "DAM (2012)",
                   "sire_sire": "GRANDSIRE (2000)", "dam_dam": "", "dam_sire": None})
    assert tree == {"Horse": "FOAL (2020)",
                    "Sire": {"Horse": "SIRE (2010)", "Sire": {"Horse": "GRANDSIRE (2000)"}},
                    "Dam": {"Horse": "DAM (2012)"}}


def test_nest_without_horse_is_none():
    assert b.nest({"horse": "", "sire": "SIRE (2010)"}) is None


def test_app_key_matches_sample_db():
    from crossr_core import sample_db
    for name in ("Unbridled's Song", "A.P. Indy (1989)", "Galileo (IRE)", "  two   spaces ", "Curly’s"):
        assert b.app_key(name) == sample_db.name_key(name)


def test_app_source_file():
    known = {"fasigtiptonthefloridasale2011csv": "Fasig-Tipton_The Florida Sale (2011).csv"}
    assert b.app_source_file("sales_data/Fasig-Tipton_The Florida Sale (2011).csv", known) == \
        "Fasig-Tipton_The Florida Sale (2011).csv"
    assert b.app_source_file("data/obs_undertack/sale_124.csv", known) == "obs_sale_124"
    assert b.app_source_file("sales_data/new_file.csv", known) == "new_file.csv"
