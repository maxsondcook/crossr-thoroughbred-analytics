"""The rate limiter keys on the client address that the nearest proxy (Railway's edge) recorded.

A client can put anything in X-Forwarded-For, and the proxy appends the real address after it,
so only the right-most entry can be trusted. Next's /api rewrite passes the header through.
"""
from types import SimpleNamespace


def _request(xff=None, host="10.0.0.5"):
    headers = {"x-forwarded-for": xff} if xff is not None else {}
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=host))


def test_spoofed_left_entries_are_ignored():
    from crossr_api.app import _client_ip

    assert _client_ip(_request("6.6.6.6, 203.0.113.9")) == "203.0.113.9"
    assert _client_ip(_request("1.1.1.1, 2.2.2.2,203.0.113.9 ")) == "203.0.113.9"


def test_single_entry_and_no_header():
    from crossr_api.app import _client_ip

    assert _client_ip(_request("203.0.113.9")) == "203.0.113.9"
    assert _client_ip(_request()) == "10.0.0.5"
    assert _client_ip(_request(" , ")) == "10.0.0.5"


def test_rotating_spoofed_header_cannot_dodge_the_login_limit():
    from fastapi.testclient import TestClient
    from crossr_api import app as api

    api._rate_hits.clear()
    limit = api.RATE_LIMITS["/api/auth/login"][0]
    with TestClient(api.app) as client:
        codes = [client.post("/api/auth/login", json={"email": "x@example.com", "password": "nope"},
                             headers={"X-Forwarded-For": f"9.9.9.{i}, 198.51.100.7"}).status_code
                 for i in range(limit + 1)]
    api._rate_hits.clear()
    assert codes[-1] == 429
