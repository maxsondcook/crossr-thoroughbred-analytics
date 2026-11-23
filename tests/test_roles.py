"""Role and 24-hour session rules. No database."""

from crossr_core.roles import (
    ADMIN_MAX_SECONDS,
    DEMO_MAX_SECONDS,
    access_deadline,
    role_for_email,
    session_lifetime,
    session_still_valid,
)


def test_only_the_owner_is_admin(monkeypatch):
    monkeypatch.setenv("CROSSR_OWNER_EMAILS", "Owner@Example.com")
    assert role_for_email("owner@example.com") == "admin"
    assert role_for_email("reviewer@example.com") == "demo"
    assert session_lifetime("owner@example.com") == ADMIN_MAX_SECONDS
    assert session_lifetime("reviewer@example.com") == DEMO_MAX_SECONDS


def test_demo_session_dies_after_24_hours_even_if_the_row_says_later(monkeypatch):
    monkeypatch.setenv("CROSSR_OWNER_EMAILS", "owner@example.com")
    created = 1_000_000
    expires = created + 30 * 86400
    assert session_still_valid("guest@example.com", created, expires, created + DEMO_MAX_SECONDS - 1)
    assert not session_still_valid("guest@example.com", created, expires, created + DEMO_MAX_SECONDS)
    assert session_still_valid("owner@example.com", created, expires, created + DEMO_MAX_SECONDS + 10)
    assert access_deadline("guest@example.com", created, expires) == created + DEMO_MAX_SECONDS


def test_expired_cookie_is_refused():
    created = 1_000_000
    expires = created + 3600
    assert not session_still_valid("guest@example.com", created, expires, expires)
