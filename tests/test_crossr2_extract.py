"""Unit conversions and parsing helpers used by the CROSSR v2 loader."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "crossr2"))

from hub_extract import date, furlongs, ml_decimal, name_key, post_time, race_time, scaled, suffix, yn  # noqa: E402
from other_extract import category, clean_title, hip_number, parse_date, sex  # noqa: E402


def test_dates_and_flags():
    assert date("2023-01-01+00:00") == "2023-01-01"
    assert yn("Y") == "t" and yn("N") == "f" and yn("") == ""


def test_scaling():
    assert scaled("4820", 100) == "48.2"
    assert scaled("0", 100, zero_null=True) == ""
    assert scaled("720", 10) == "72.0"
    # Thoroughbred (furlongs) in hundredths, Quarter Horse (yards) in thousandths
    assert race_time("10978", "F") == "109.78"
    assert race_time("53827", "Y") == "53.827"
    assert race_time("0", "F") == ""


def test_distance():
    assert furlongs("700", "F") == "7.0"
    assert furlongs("832", "F") == "8.32"  # 1m 70y
    assert furlongs("440", "Y") == "2.0"
    assert furlongs("1000", "M") == "4.971"


def test_names():
    assert name_key("Accessories (GB)") == "ACCESSORIES"
    assert name_key("A Bit O'Gold") == "ABITOGOLD"
    assert suffix("Accessories (GB)") == "GB" and suffix("Totsie") == ""


def test_odds_and_times():
    assert ml_decimal("20/1") == "20.0" and ml_decimal("9/5") == "1.8" and ml_decimal("") == ""
    assert post_time("12:10PM") == "12:10" and post_time("1:05PM") == "13:05" and post_time("11:45AM") == "11:45"


def test_sales_helpers():
    assert sex("FILLY") == "F" and sex("Unknown") == ""
    assert hip_number("0201") == "201" and hip_number("12A") == "12"
    assert parse_date("04/02/2019") == "2019-04-02" and parse_date("25 January 2003") == "2003-01-25"
    assert clean_title("Fasig Tipton Calder Selected Two Year Olds In Training(") == \
        "Fasig Tipton Calder Selected Two Year Olds In Training"
    assert category("Keeneland September Yearling Sale") == "yearling"
    assert category("Fasig Tipton The November Sale") == "breeding_stock"
    assert category("Keeneland April Two Year Olds In Training") == "two_year_old"
