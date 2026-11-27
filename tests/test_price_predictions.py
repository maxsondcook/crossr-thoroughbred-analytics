"""Final-model price predictions served by the API (crossr_core/price_predictions.py).

Uses a small predictions file written to a temp folder; no database and no model libraries.
"""
import csv
import gzip
import json

import pytest
from fastapi.testclient import TestClient

from crossr_core import price_predictions as pp

ROWS = [
    {"source_file": "Keeneland_September_Yearling(2023).csv", "hip": "0201", "sold": "1", "price": "250000",
     "pred_price": "180000", "low_80": "90000", "high_80": "400000", "trained_through": "2022"},
    {"source_file": "Keeneland_September_Yearling(2023).csv", "hip": "12A", "sold": "0", "price": "40000",
     "pred_price": "60000", "low_80": "25000", "high_80": "130000", "trained_through": "2022"},
]


def write(folder, rows=ROWS, fmt=1):
    path = folder / "lot_predictions.csv.gz"
    cols = ["source_file", "hip", "sold", "price", "pred_price", "low_80", "high_80", "trained_through"]
    with gzip.open(path, "wt", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    (folder / "lot_predictions.meta.json").write_text(json.dumps(
        {"format_version": fmt, "model": "test model", "created": "2026-11-23", "years": [2008, 2026],
         "scores": {"all_sold_2021_2025": {"R2": 0.59}}}))
    return path


@pytest.fixture
def predictions(tmp_path, monkeypatch):
    monkeypatch.setenv("CROSSR_PREDICTIONS", str(write(tmp_path)))
    pp.reset()
    yield
    pp.reset()


def test_hip_and_file_keys():
    assert pp.hip_key("0201") == pp.hip_key(" 201 ") == "201"
    assert pp.hip_key("12a") == "12A"
    assert pp.hip_key("0") == "0"
    assert pp.file_key("sales_data/Keeneland_X(2023).csv") == pp.file_key("KEENELAND_X(2023).CSV")


def test_sold_lot(predictions):
    p = pp.for_lot("sales_data/Keeneland_September_Yearling(2023).csv", "201")
    assert p["price"] == 180000 and p["low_80"] <= p["price"] <= p["high_80"]
    assert p["actual_price"] == 250000 and p["sold"] is True
    assert p["trained_through"] == 2022


def test_unsold_lot_has_no_actual_price(predictions):
    p = pp.for_lot("Keeneland_September_Yearling(2023).csv", "12a")
    assert p["sold"] is False and p["actual_price"] is None  # an RNA bid is not a price


def test_unknown_lot(predictions):
    assert pp.for_lot("Keeneland_September_Yearling(2023).csv", "999") is None
    assert pp.for_lot("Other(2023).csv", "201") is None


def test_missing_file_is_reported_not_raised(tmp_path, monkeypatch):
    monkeypatch.setenv("CROSSR_PREDICTIONS", str(tmp_path / "nothing.csv.gz"))
    pp.reset()
    assert pp.for_lot("x.csv", "1") is None
    assert pp.status()["available"] is False
    pp.reset()


def test_unsupported_format_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("CROSSR_PREDICTIONS", str(write(tmp_path, fmt=99)))
    pp.reset()
    assert pp.for_lot("Keeneland_September_Yearling(2023).csv", "201") is None
    assert "unsupported" in pp.status()["error"]
    pp.reset()


def test_attach(predictions):
    lots = [{"hip": "0201"}, {"hip": "7"}]
    pp.attach(lots, "Keeneland_September_Yearling(2023).csv")
    assert lots[0]["model_price"]["price"] == 180000 and lots[1]["model_price"] is None


# ---------------------------------------------------------------- API
@pytest.fixture
def client(predictions, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("CROSSR_OWNER_EMAILS", "owner@example.com")
    monkeypatch.setenv("CROSSR_LOCK", "1")
    monkeypatch.setenv("CROSSR_PORTFOLIO_DEMO", "1")
    monkeypatch.setenv("CROSSR_DEMO_PASSWORD", "portfolio-demo")
    monkeypatch.setenv("CROSSR_SERVICE_TOKEN", "service-token-for-tests")
    from crossr_api.app import app

    with TestClient(app) as c:
        yield c


OWNER = {"x-crossr-service-token": "service-token-for-tests"}
LOT = {"source_file": "Keeneland_September_Yearling(2023).csv", "hip": "201"}


def test_api_returns_prediction_with_range(client):
    r = client.get("/api/predict/sale-price", params=LOT, headers=OWNER)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["low_80"] <= body["price"] <= body["high_80"]
    assert client.get("/api/predict/status", headers=OWNER).json()["available"] is True


def test_api_unknown_lot_is_404(client):
    r = client.get("/api/predict/sale-price", params={**LOT, "hip": "999"}, headers=OWNER)
    assert r.status_code == 404


def test_api_rejects_bad_input(client):
    for bad in ({"source_file": LOT["source_file"], "hip": "1; DROP"}, {"hip": "201"}, {**LOT, "hip": ""}):
        assert client.get("/api/predict/sale-price", params=bad, headers=OWNER).status_code == 422


def test_api_hidden_when_logged_out(client):
    assert client.get("/api/predict/sale-price", params=LOT).status_code == 404  # locked site: not found


def test_api_demo_gets_illustrative_numbers_only(client):
    assert client.post("/api/auth/demo-login", json={"password": "portfolio-demo"}).status_code == 200
    r = client.get("/api/predict/sale-price", params={**LOT, "hip": "12"})
    assert r.status_code == 200 and r.json()["illustrative"] is True
    assert client.get("/api/predict/sale-price", params=LOT).status_code == 404  # no real lots for demo


def test_falls_back_to_the_database_copy(tmp_path, monkeypatch):
    """A deployed API has no file; it reads the bytes upload() stored."""
    src = write(tmp_path)
    data, meta = src.read_bytes(), json.loads((src.parent / "lot_predictions.meta.json").read_text())
    monkeypatch.setenv("CROSSR_PREDICTIONS", str(tmp_path / "missing" / "lot_predictions.csv.gz"))
    monkeypatch.setattr(pp, "_from_database", lambda: (data, meta))
    pp.reset()
    try:
        assert pp.status()["available"] and pp.status()["source"] == "database"
        assert pp.for_lot("Keeneland_September_Yearling(2023).csv", "201")["price"] == 180000
    finally:
        pp.reset()


def test_no_file_and_no_database(tmp_path, monkeypatch):
    monkeypatch.setenv("CROSSR_PREDICTIONS", str(tmp_path / "lot_predictions.csv.gz"))
    monkeypatch.setattr(pp, "_from_database", lambda: None)
    pp.reset()
    try:
        st = pp.status()
        assert not st["available"] and "none in the database" in st["error"]
        assert pp.for_lot("x.csv", "1") is None
    finally:
        pp.reset()
