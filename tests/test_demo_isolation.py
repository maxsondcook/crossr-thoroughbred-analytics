"""Demo sessions cannot reach historical query code, and collection stays off."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("CROSSR_OWNER_EMAILS", "owner@example.com")
    monkeypatch.setenv("CROSSR_LOCK", "1")
    monkeypatch.setenv("CROSSR_PORTFOLIO_DEMO", "1")
    monkeypatch.setenv("CROSSR_DEMO_PASSWORD", "portfolio-demo")
    monkeypatch.setenv("CROSSR_SERVICE_TOKEN", "service-token-for-tests")

    def boom(*_args, **_kwargs):
        raise AssertionError("historical database was opened")

    monkeypatch.setattr("crossr_core.railway_db.connect", boom)
    monkeypatch.setattr("crossr_core.horses.search_horses", boom)
    monkeypatch.setattr("crossr_core.horses.get_horse_profile", boom)
    monkeypatch.setattr("crossr_core.sales.list_years", boom)

    from crossr_api.app import app

    with TestClient(app) as test_client:
        yield test_client


def _demo(client):
    response = client.post("/api/auth/demo-login", json={"password": "portfolio-demo"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["role"] == "demo"
    assert body["user"]["is_owner"] is False
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["role"] == "demo"
    return body


def test_demo_login_is_hidden_when_the_flag_is_off(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("CROSSR_OWNER_EMAILS", "owner@example.com")
    monkeypatch.setenv("CROSSR_LOCK", "1")
    monkeypatch.delenv("CROSSR_PORTFOLIO_DEMO", raising=False)
    from crossr_api.app import app

    with TestClient(app) as client:
        response = client.post("/api/auth/demo-login", json={"password": "portfolio-demo"})
    assert response.status_code == 404


def test_demo_search_does_not_touch_history(client):
    _demo(client)
    found = client.get("/api/search", params={"q": "harbor"})
    assert found.status_code == 200
    assert found.json()["results"][0]["name"] == "Harbor Mischief"
    assert found.json()["data_scope"] == "synthetic_portfolio"
    missing = client.get("/api/search", params={"q": "Into Mischief"})
    assert missing.json()["results"] == []
    profile = client.get("/api/horses/Zenyatta")
    assert profile.status_code == 404
    sales = client.get("/api/sales/years")
    assert sales.status_code == 200
    assert sales.json()["years"] == [2026, 2025]
    assert "private" in sales.headers["cache-control"]


def test_anonymous_api_stays_hidden(client):
    assert client.get("/api/search", params={"q": "harbor"}).status_code == 404
    assert client.get("/api/stallions").status_code == 404


def test_wrong_demo_password_does_not_sign_in(client):
    response = client.post("/api/auth/demo-login", json={"password": "nope"})
    assert response.status_code == 401


def test_demo_session_cannot_be_extended(client):
    from crossr_core import demo_session

    _demo(client)
    token = client.cookies.get("crossr_session")
    row = demo_session._SESSIONS[token]
    row["created_at"] -= demo_session.DEMO_MAX_SECONDS
    row["expires_at"] -= demo_session.DEMO_MAX_SECONDS
    assert client.get("/api/search", params={"q": "harbor"}).status_code == 404
