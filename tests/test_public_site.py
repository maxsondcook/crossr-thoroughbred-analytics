"""With the lock off (CROSSR_LOCK=0) the site is public: every visitor, signed in or not, is
served the licensed database, not the invented demo catalog. With the lock on, only the owner
(and internal jobs) see it; see test_demo_isolation.py."""
from types import SimpleNamespace


def _req(user=None, service=False):
    return SimpleNamespace(state=SimpleNamespace(crossr_user=user, crossr_service=service))


def test_public_site_serves_real_data_to_everyone(monkeypatch):
    from crossr_api.app import _historical

    monkeypatch.setenv("CROSSR_OWNER_EMAILS", "owner@example.com")
    monkeypatch.setenv("CROSSR_LOCK", "0")
    assert _historical(_req())
    assert _historical(_req({"email": "someone@example.com"}))
    assert _historical(_req({"email": "owner@example.com"}))


def test_locked_site_keeps_real_data_for_the_owner(monkeypatch):
    from crossr_api.app import _historical

    monkeypatch.setenv("CROSSR_OWNER_EMAILS", "owner@example.com")
    monkeypatch.setenv("CROSSR_LOCK", "1")
    assert not _historical(_req())
    assert not _historical(_req({"email": "someone@example.com"}))
    assert _historical(_req({"email": "owner@example.com"}))
    assert _historical(_req(service=True))
