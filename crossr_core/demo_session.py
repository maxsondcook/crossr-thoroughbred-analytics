"""In-memory portfolio sessions for a local demonstration with no historical database.

Enabled only when CROSSR_PORTFOLIO_DEMO=1 and CROSSR_DEMO_PASSWORD is set.
These sessions never read or write Postgres. They expire after 24 hours and
cannot be refreshed in place. Production leaves both variables unset, so
POST /api/auth/demo-login does not exist there.
"""

from __future__ import annotations

import os
import secrets
import threading
import time

from crossr_core.roles import DEMO_MAX_SECONDS

_LOCK = threading.Lock()
_SESSIONS: dict[str, dict] = {}
PORTFOLIO_EMAIL = "reviewer@demo.invalid"


def portfolio_mode() -> bool:
    return os.environ.get("CROSSR_PORTFOLIO_DEMO", "").strip().lower() in ("1", "true", "yes", "on")


def issue(password: str) -> tuple[dict | None, str | None]:
    if not portfolio_mode():
        return None, "not-enabled"
    expected = os.environ.get("CROSSR_DEMO_PASSWORD", "")
    if not expected or not secrets.compare_digest(password or "", expected):
        return None, "The portfolio demonstration is not available."
    now = int(time.time())
    token = secrets.token_urlsafe(32)
    user = {
        "id": 0,
        "email": PORTFOLIO_EMAIL,
        "username": "portfolio_demo",
        "is_owner": False,
        "role": "demo",
        "portfolio_demo": True,
        "access_expires_at": now + DEMO_MAX_SECONDS,
    }
    with _LOCK:
        _SESSIONS[token] = {"user": user, "created_at": now, "expires_at": now + DEMO_MAX_SECONDS}
    return {"token": token, "user": dict(user), "max_age": DEMO_MAX_SECONDS, "preferences": _empty_prefs()}, None


def lookup(token: str | None) -> dict | None:
    if not token:
        return None
    now = int(time.time())
    with _LOCK:
        row = _SESSIONS.get(token)
        if not row:
            return None
        if now >= row["expires_at"] or now >= row["created_at"] + DEMO_MAX_SECONDS:
            _SESSIONS.pop(token, None)
            return None
        user = dict(row["user"])
        user["access_expires_at"] = row["expires_at"]
        return user


def revoke(token: str | None) -> None:
    if not token:
        return
    with _LOCK:
        _SESSIONS.pop(token, None)


def _empty_prefs() -> dict:
    return {
        "starred": [],
        "hypofoals": [],
        "favorites": [],
        "analyzed": [],
        "notifications": {"email": False, "entries": True, "results": True},
    }
