"""The rate limiter keys on the client address Railway's edge recorded in X-Real-IP.

Railway's edge overwrites X-Real-IP with the real client address. X-Forwarded-For can carry
client-supplied entries and Railway's own varying edge hops (100.64.0.0/10), so it is ignored:
keying on it either lets a client pick its own key or gives every request a new one.
"""
from types import SimpleNamespace


def _request(headers=None, host="10.0.0.5"):
    return SimpleNamespace(headers=headers or {}, client=SimpleNamespace(host=host))


def test_uses_the_edge_recorded_address():
    from crossr_api.app import _client_ip

    assert _client_ip(_request({"x-real-ip": " 203.0.113.9 "})) == "203.0.113.9"
    assert _client_ip(_request({"x-real-ip": "203.0.113.9",
                                "x-forwarded-for": "6.6.6.6, 203.0.113.9, 100.64.0.7"})) == "203.0.113.9"


def test_forwarded_for_is_never_trusted():
    from crossr_api.app import _client_ip

    assert _client_ip(_request({"x-forwarded-for": "6.6.6.6"})) == "10.0.0.5"
    assert _client_ip(_request()) == "10.0.0.5"
    assert _client_ip(_request({"x-real-ip": "  "})) == "10.0.0.5"


def test_varying_edge_hops_and_spoofed_forwarded_for_cannot_dodge_the_login_limit():
    from fastapi.testclient import TestClient
    from crossr_api import app as api

    api._rate_hits.clear()
    limit = api.RATE_LIMITS["/api/auth/login"][0]
    with TestClient(api.app) as client:
        codes = [client.post("/api/auth/login", json={"email": "x@example.com", "password": "nope"},
                             headers={"X-Real-IP": "198.51.100.7",
                                      "X-Forwarded-For": f"9.9.9.{i}, 198.51.100.7, 100.64.0.{i}"}).status_code
                 for i in range(limit + 1)]
    api._rate_hits.clear()
    assert codes[-1] == 429
