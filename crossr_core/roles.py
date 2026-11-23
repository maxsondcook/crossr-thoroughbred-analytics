"""Access roles for the preserved application and the portfolio demonstration.

ADMIN is only the owner (CROSSR_OWNER_EMAILS). Everyone else is DEMO: a session lasts
at most 24 hours, and data routes serve the synthetic catalog instead of the
historical database. See crossr_api.app and crossr_core/demo_catalog.py.
"""

from __future__ import annotations

ADMIN = "admin"
DEMO = "demo"
DEMO_MAX_SECONDS = 24 * 3600
ADMIN_MAX_SECONDS = 30 * 86400


def is_admin_email(email: str | None) -> bool:
    from crossr_core import access

    return access.is_owner(email)


def role_for_email(email: str | None) -> str:
    return ADMIN if is_admin_email(email) else DEMO


def session_lifetime(email: str | None) -> int:
    """Cookie and database lifetime. Demo sessions cannot be longer than 24 hours."""
    return ADMIN_MAX_SECONDS if is_admin_email(email) else DEMO_MAX_SECONDS


def session_still_valid(email: str | None, created_at: int, expires_at: int, now: int) -> bool:
    """A demo session dies 24 hours after it was created, even if expires_at is later."""
    if now >= int(expires_at):
        return False
    if not is_admin_email(email) and now >= int(created_at) + DEMO_MAX_SECONDS:
        return False
    return True


def access_deadline(email: str | None, created_at: int, expires_at: int) -> int:
    if is_admin_email(email):
        return int(expires_at)
    return min(int(expires_at), int(created_at) + DEMO_MAX_SECONDS)
