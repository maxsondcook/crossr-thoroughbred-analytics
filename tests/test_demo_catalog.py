"""The synthetic catalog never contains the historical subjects, and it does score."""

from crossr_core import demo_catalog as demo


def test_real_subjects_are_absent():
    for name in ("Into Mischief", "Zenyatta", "Virginia Key", "American Pharoah"):
        assert demo.search(name)["results"] == []
        assert demo.profile(name) is None


def test_search_and_entity_resolution():
    hits = demo.search("harbor")["results"]
    assert hits and hits[0]["name"] == "Harbor Mischief"
    assert hits[0]["synthetic"] is True
    ambiguous = demo.profile("Double Ledger")
    assert ambiguous["ambiguous"] is True
    assert ambiguous["years"] == ["2002", "2023"]
    one = demo.profile("Double Ledger (2023)")
    assert one["name"] == "Double Ledger" and one["year"] == "2023"
    assert one["stallion"] is None


def test_inbreeding_uses_the_real_function_on_a_synthetic_tree():
    profile = demo.profile("Key of Virginia")
    assert profile["inbreeding"]["coefficient"] > 0
    assert any("LUMEN CODE" in row for row in profile["inbreeding"]["cross_inbreeding"])


def test_synthetic_inbreeding_does_not_expand_a_historical_leaf(monkeypatch):
    import main

    monkeypatch.setattr(main, "PEDIGREE_DATABASE", {
        "NORTHWIND BELL": {
            "Horse": "Northwind Bell (1981)",
            "Sire": {"Horse": "Secret Sire (1970)", "Sire": None, "Dam": None},
            "Dam": {"Horse": "Secret Dam (1972)", "Sire": None, "Dam": None},
        },
    })
    profile = demo.profile("Key of Virginia")
    blob = str(profile["inbreeding"]).upper()
    assert "SECRET SIRE" not in blob
    assert "SECRET DAM" not in blob
    assert profile["inbreeding"]["coefficient_pct"] == 6.25


def test_mating_excludes_ancestors_and_ranks_the_cross():
    result = demo.suggest("Key of Virginia", surface="dirt")
    names = [row["name"] for row in result["suggestions"]]
    assert names[0] == "Harbor Mischief"
    assert "Cedar Banner" not in names
    assert "Lumen Code" not in names
    cheap = demo.suggest("Key of Virginia", surface="dirt", max_fee=10000)
    assert [row["name"] for row in cheap["suggestions"]] == ["Iron Lantern"]


def test_sale_hip_is_synthetic_and_labeled():
    catalogs = demo.upcoming()["catalogs"]
    assert catalogs[0]["title"] == "Northwind November Breeding Stock Sale (2026)"
    hip = demo.upcoming_lot(demo.UPCOMING_ID, "1")
    assert hip["lot"]["name"] == "Lantern Key"
    assert hip["lot"]["covering_sire"] == "Harbor Mischief"
    assert "not a record" in hip["disclosure"].lower() or "not the historical" in hip["disclosure"].lower()
    yearling = demo.upcoming_lot(demo.UPCOMING_ID, "2")
    assert yearling["market_prediction"]["illustrative"] is True
    assert yearling["market_prediction"]["p90"] > yearling["market_prediction"]["p10"]


def test_one_character_search_does_not_dump_the_catalog():
    assert demo.search("h")["results"] == []
