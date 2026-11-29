"""Monthly import of sale CSVs downloaded by hand from Keeneland and Fasig-Tipton."""
import csv
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import monthly_sales_import as msi  # noqa: E402

FT_HEADER = ["SALE TITLE", "SESSION", "HIP", "COLOR", "NAME", "SEX", "SIRE", "DAM", "SIRE OF DAM",
             "PROPERTY LINE", "PURCHASER", "PRICE", "PRIVATE SALE", "YEAR OF BIRTH", "FOALED"]
KEE_HEADER = ["Hip Number", "Horse", "Sale Price", "Buyer", "Sale Status", "Sex", "State Foaled",
              "Sire", "Dam", "Consignor", "Barn"]


def _csv(path: Path, header, rows, encoding="utf-8-sig"):
    with path.open("w", newline="", encoding=encoding) as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


def test_fasig_results_use_the_sale_title_column(tmp_path):
    p = _csv(tmp_path / "export (3).csv", FT_HEADER, [
        ["California Fall Yearlings (2026)", "2026-09-30", "1", "B", "SOVIET BALLET", "F", "HALLADAY",
         "QUEEN OF POMPEII", "TEMPLE CITY", "X AGENT", "J & S RACING", "55000", "", "03/03/2025", "CA"]])
    f = msi.classify(p)
    assert (f.house, f.kind, f.title) == ("Fasig-Tipton", "results", "California Fall Yearlings (2026)")
    assert msi.results_name(f) == "Fasig-Tipton_California Fall Yearlings (2026).csv"
    assert msi.upcoming_name(f) == "California Fall Yearlings (2026).csv"


def test_fasig_catalog_without_prices_is_upcoming(tmp_path):
    p = _csv(tmp_path / "x.csv", FT_HEADER, [
        ["Eastern Fall Yearlings (2027)", "2027-10-27", "1", "B", "2026-RAVER", "C", "JACKIE'S WARRIOR",
         "RAVER", "TIZNOW", "GRACIE AGENT", "NO STATUS", "", "", "04/28/2026", "KY"]])
    assert msi.classify(p).kind == "upcoming"


def test_keeneland_title_comes_from_the_file_name(tmp_path):
    p = _csv(tmp_path / "Keeneland November Breeding Stock Sale (2026).csv", KEE_HEADER, [
        ["0001", "Hip 0001", "700000.00", "Someone", "N", "C", "KY", "Quality Road", "Racing", "Taylor Made", "3"],
        ["0002", "Hip 0002", "", "R.N.A. (385,000)", "Y", "F", "KY", "Practical Joke", "Razor", "Eaton", "1"]])
    f = msi.classify(p)
    assert (f.house, f.kind, f.title) == ("Keeneland", "results", "Keeneland November Breeding Stock Sale (2026)")
    assert msi.results_name(f) == "keeneland_2026_november_breeding_stock_sale.csv"


def test_keeneland_file_without_a_year_is_refused(tmp_path):
    p = _csv(tmp_path / "catalog-table.csv", KEE_HEADER, [["0001", "Hip 0001", "", "", "N", "C", "KY", "A", "B", "C", "1"]])
    with pytest.raises(msi.NeedsRename):
        msi.classify(p)


def test_unknown_layout_is_refused(tmp_path):
    p = _csv(tmp_path / "Something (2026).csv", ["a", "b"], [["1", "2"]])
    with pytest.raises(msi.UnknownFile):
        msi.classify(p)


def test_keeneland_catalog_becomes_the_app_catalog_layout(tmp_path):
    header = KEE_HEADER + ["Book", "Session", "Color", "Dam Sire", "DOB", "Cover", "Pregnant", "Sold As"]
    p = _csv(tmp_path / "Keeneland January Horses Of All Ages Sale (2027).csv", header, [
        ["0007", "Hip 0007", "", "", "N", "F", "KY", "Gun Runner", "Lady", "Lane's End", "4",
         "1", "2", "Bay", "Tapit", "02/01/2026", "Curlin", "Y", "Weanling"]])
    f = msi.classify(p)
    assert f.kind == "upcoming"
    columns, rows = msi.catalog_rows(f)
    assert columns[0] == "SALE TITLE" and "HIP" in columns
    r = rows[0]
    assert r["SALE TITLE"] == "Keeneland January Horses Of All Ages Sale (2027)"
    assert (r["HIP"], r["NAME"], r["SIRE"], r["SIRE OF DAM"], r["PROPERTY LINE"]) == ("0007", "", "Gun Runner", "Tapit", "Lane's End")
    assert (r["BOOK"], r["SESSION"], r["COVERING SIRE"], r["SOLD AS DESCRIPTION"]) == ("1", "2", "Curlin", "Weanling")


def test_sales_sql_has_the_transform_sections():
    sql = msi.sales_sql()
    assert "CREATE OR REPLACE FUNCTION stage.i" in sql
    assert "INSERT INTO sales.lot" in sql and "match_method = 'dam+yob+sire'" in sql
    assert "ifha." not in sql and "racing." not in sql
    assert "DELETE FROM sales.lot" in sql  # a re-imported sale replaces its lots


def test_kf_sales_can_extract_only_some_files(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts" / "crossr2"))
    import other_extract

    (tmp_path / "data").mkdir()
    (tmp_path / "sales_data").mkdir()
    cols = ["catalog_year", "catalog_title", "source_file", "hip", "name", "sex", "color", "birth_year",
            "foaled_location", "sire", "dam", "damsire", "consignor", "purchaser", "barn", "price_raw",
            "price_num", "is_rna", "is_out"]
    base = dict.fromkeys(cols, "")
    rows = [dict(base, catalog_year="2026", catalog_title="Old Sale", source_file="old.csv", hip="1",
                 is_rna="0", is_out="0", price_num="0"),
            dict(base, catalog_year="2027", catalog_title="New Sale", source_file="new.csv", hip="1",
                 is_rna="0", is_out="0", price_num="5000")]
    _csv(tmp_path / "data" / "sales_lots.csv", cols, [[r[c] for c in cols] for r in rows], encoding="utf-8")
    sales, lots = other_extract.kf_sales(tmp_path, only={"new.csv"})
    assert [s[1] for s in sales.values()] == ["New Sale"]
    assert len(lots) == 1 and lots[0][-1] == "sales_data/new.csv"


def test_older_keeneland_export_layout(tmp_path):
    header = ["Session", "Hip", "PropertyLine1", "PropertyLine2", "Description", "DOB", "Color", "Sex",
              "Horse Name", "Sire", "Dam", "CoveringSire", "LastService", "Pregnancy", "SoldAs", "Purchaser", "Price1"]
    p = _csv(tmp_path / "Keeneland September Yearling Sale (2013).csv", header, [
        ["1", "0001", "Lane's End, Agent", "", "Chocks Away", "", "CH", "Colt", "Chocks Away", "Pulpit",
         "Fairy Princess", "", "", "", "", "Castleton Lyons", "1000000"]])
    f = msi.classify(p)
    assert (f.house, f.kind) == ("Keeneland", "results")
    assert msi.results_name(f) == "keeneland_2013_september_yearling_sale.csv"
