"""Crossr FastAPI — JSON only. Never serves sales_data/ or stakes CSVs."""
import datetime
import os
import threading
import time
from collections import defaultdict, deque
from threading import Lock
from typing import Optional

from fastapi import Cookie, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

# Keep pedigree trees as compact JSON in memory (see crossr_core.pedigree_store).
os.environ.setdefault("CROSSR_COMPACT_PEDIGREES", "1")

import main
from crossr_core import timing
from crossr_core import access as access_svc
from crossr_core import guest_pass as guest_pass_svc
from starlette.concurrency import run_in_threadpool
import hypomating_engine
from crossr_core import horses as horse_svc
from crossr_core import sales as sales_svc
from crossr_core import upcoming as upcoming_svc
from crossr_core import auth as auth_svc

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(ROOT)

app = FastAPI(title="Crossr", version="1.0.0", docs_url=None, redoc_url=None)

_frontend = os.environ.get("CROSSR_FRONTEND_ORIGIN", "http://localhost:3000")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip()
        for origin in os.environ.get("CROSSR_FRONTEND_ORIGIN", "http://localhost:3000,http://127.0.0.1:3000").split(",")
        if origin.strip()
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

_PROFILES = None
_rate_lock = Lock()
_rate_hits = defaultdict(deque)
RATE_LIMITS = {
    "/api/search": (30, 60),
    "/api/stallions": (40, 60),
    "/api/hypomating/suggest": (8, 60),
    "/api/hypomating/report": (12, 60),
    "/api/auth/register": (8, 60),
    "/api/auth/login": (12, 60),
    "/api/access/request": (5, 300),
    "/api/access/guest/redeem": (10, 300),
    "/api/auth/demo-login": (8, 300),
    "/api/predict": (60, 60),
}

BLOCKED_PATH_BITS = (
    "sales_data",
    "graded_stakes_winners",
    "live_foal_statistics",
    "Going_to_delete",
    "stallion_rankings_data",
    "equibase_results",
    "stud_fee_database",
    ".csv",
    ".db",
    "pedigrees_database",
    "stallion_profiles",
    "stallion_stats",
)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@app.middleware("http")
async def protect_and_rate_limit(request: Request, call_next):
    path = request.url.path.lower()
    if any(bit in path for bit in BLOCKED_PATH_BITS):
        return JSONResponse({"detail": "Not found"}, status_code=404)

    for prefix, (max_hits, window) in RATE_LIMITS.items():
        if path.startswith(prefix):
            ip = _client_ip(request)
            key = f"{ip}:{prefix}"
            now = time.time()
            with _rate_lock:
                bucket = _rate_hits[key]
                while bucket and now - bucket[0] > window:
                    bucket.popleft()
                if len(bucket) >= max_hits:
                    return JSONResponse({"detail": "Too many requests. Please wait a moment."}, status_code=429)
                bucket.append(now)
            break
    # Private app: every API call needs an approved, signed-in account (or the jobs' service token).
    request.state.crossr_service = access_svc.service_token_ok(request.headers.get("x-crossr-service-token"))
    request.state.crossr_user = None
    if request.method != "OPTIONS" and request.cookies.get(COOKIE_NAME):
        request.state.crossr_user = await run_in_threadpool(
            access_svc.user_for_request, request.cookies.get(COOKIE_NAME), auth_svc.user_from_session)
    if (access_svc.lock_enabled() and request.method != "OPTIONS" and not access_svc.api_path_is_open(path)
            and not request.state.crossr_service and not request.state.crossr_user):
        # hidden, not "forbidden": the same answer as a page that doesn't exist
        return JSONResponse({"detail": "Not Found"}, status_code=404, headers={"X-Robots-Tag": "noindex, nofollow"})
    timing.start()
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Cookie"
    if path.startswith("/api/"):
        response.headers["Server-Timing"] = timing.header(timing.collected(), (time.perf_counter() - started) * 1000)
    return response


# Step timings for the slow paths (hypomating report, hip pages, profiles): see crossr_core/timing.py.
timing.instrument(
    horse_svc, "similar_cross_rows", "similar_active_stallions", "breeding_panel", "enrich_hypofoal_report",
    "_nick_auctions", "_add_nick_reasons", "_same_dam_stakes_rows", "catalog_pedigree", "sale_workspace",
    "female_family", "get_horse_profile", "top_progeny_for_sire", "career_earnings", "race_results_for",
    "resolve_pedigree_tree", "build_stallion_roster",
)
timing.instrument(hypomating_engine, "build_hypo_report", "suggest_matings", "top_crosses_payload",
                  "build_horse_summaries")
timing.instrument(horse_svc, "stud_book_history", "stallion_ranking_history", "broodmare_sire_history",
                  "progeny_stats_from_rankings", "load_book_stats",
                  "dam_produce_index", "_career_earnings_table", "_active_stallions")
timing.instrument(main, "compute_inbreeding", "lookup_pedigree")
from crossr_core import identity as _identity  # noqa: E402

timing.instrument(_identity, "horse_facts", "card_matches", "classify", "card_identities")


@app.on_event("startup")
def startup():
    global _PROFILES
    _PROFILES = main.load_master_profiles()
    horse_svc.build_search_index(_PROFILES)
    # No DATABASE_URL: the portfolio demonstration still serves the synthetic catalog.
    # Do not open Postgres just to boot.
    if os.environ.get("DATABASE_URL"):
        try:
            auth_svc.init_db()
        except Exception:
            pass
        try:
            from crossr_core import projections as proj_svc

            proj_svc.warm_price_model()
        except Exception:
            pass
        # Build the big per-table caches in the background: startup must stay fast for
        # Railway's health check, and otherwise the first visitor waits 10-25s.
        threading.Thread(target=_warm_caches, name="warm-caches", daemon=True).start()


def _warm_stallion_ancestors():
    """3-generation ancestor sets for every stud card (hypomating's inbreeding check)."""
    for name in list(profiles()):
        clean = main.clean_horse_name(name)
        hypomating_engine.ancestor_set(main.PEDIGREE_DATABASE.get(clean, {"Horse": name}))


def _warm_caches():
    steps = (
        lambda: hypomating_engine.winner_parents(
            main.PEDIGREE_DATABASE, hypomating_engine.build_horse_summaries(hypomating_engine.load_stakes_data())
        ),
        horse_svc.load_stakes_index,
        horse_svc._progeny_earnings_lookup,
        lambda: horse_svc.build_stallion_roster(profiles()),
        lambda: __import__("ValueProjector").sales_by_dam(""),  # sale-price index for lot pages
        _warm_stallion_ancestors,
        horse_svc._cross_index,  # similar crosses: (sire, damsire) -> stakes winners
        lambda: horse_svc._standing_sons("", profiles()),
        # breeding / racing value tables (master prompt Phases 10-11)
        lambda: __import__("crossr_core.breeding_value", fromlist=["x"]).sons_at_stud(),
        lambda: __import__("crossr_core.breeding_value", fromlist=["x"]).added_value_tables(),
        lambda: __import__("crossr_core.breeding_value", fromlist=["x"]).bms_fee_relationship(),
        # first-hip / first-profile costs that used to land on a visitor (female family, earnings, parents)
        horse_svc.dam_produce_index,
        horse_svc._career_earnings_table,
        horse_svc._parent_lookup,
        horse_svc._race_horse_progeny,
        lambda: horse_svc._active_stallions(profiles()),
        lambda: [upcoming_svc._base_lots(c["id"]) for c in upcoming_svc.list_catalogs() or []],
    )
    for step in steps:
        try:
            step()
        except Exception:
            pass


def profiles():
    return _PROFILES if _PROFILES is not None else main.load_master_profiles()


class SuggestBody(BaseModel):
    mare: str
    surface: str = "neither"
    min_fee: Optional[int] = None
    max_fee: Optional[int] = None
    region: Optional[str] = None


class ReportBody(BaseModel):
    sire: str
    dam: str


class RegisterBody(BaseModel):
    email: str
    username: str
    password: str
    preferences: Optional[dict] = None


class LoginBody(BaseModel):
    identifier: str
    password: str
    preferences: Optional[dict] = None


class PreferencesBody(BaseModel):
    starred: Optional[list] = None
    hypofoals: Optional[list] = None
    favorites: Optional[list] = None
    analyzed: Optional[list] = None
    notifications: Optional[dict] = None


class UpcomingLotBody(BaseModel):
    starred: Optional[bool] = None
    notes: Optional[str] = None


COOKIE_NAME = "crossr_session"


def _set_session(response: Response, token: str, max_age: int = 30 * 86400):
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=os.environ.get("CROSSR_SECURE_COOKIES") == "1",
        max_age=max_age,
        path="/",
    )


def _clear_session(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")


def _historical(request: Request) -> bool:
    """Historical Postgres only for the owner or an internal job.

    With no owner configured (local development) the existing routes stay as they
    are. Once CROSSR_OWNER_EMAILS is set, every other caller — including an
    approved reviewer — is served crossr_core.demo_catalog and cannot fall through.
    """
    if getattr(request.state, "crossr_service", False):
        return True
    if not access_svc.owner_emails():
        return True
    user = getattr(request.state, "crossr_user", None) or {}
    return bool(user) and access_svc.is_owner(user.get("email"))


def _demo_miss():
    raise HTTPException(status_code=404, detail="Not found in the portfolio catalog")


@app.get("/api/health")
def health():
    from crossr_core import sample_db

    return {"ok": True, "backend": sample_db.backend(), "sales_index": sales_svc.index_ready()}


@app.post("/api/auth/register")
def auth_register(body: RegisterBody, response: Response):
    result, err = auth_svc.create_user(body.email, body.username, body.password, body.preferences)
    if err:
        raise HTTPException(status_code=400, detail=err)
    _set_session(response, result["token"], max_age=result.get("max_age") or 30 * 86400)
    return {"user": result["user"], "preferences": result["preferences"]}


@app.post("/api/auth/login")
def auth_login(body: LoginBody, response: Response):
    result, err = auth_svc.login(body.identifier, body.password, body.preferences)
    if err:
        raise HTTPException(status_code=401, detail=err)
    _set_session(response, result["token"], max_age=result.get("max_age") or 30 * 86400)
    return {"user": result["user"], "preferences": result["preferences"]}


class DemoLoginBody(BaseModel):
    password: str = ""


@app.post("/api/auth/demo-login")
def demo_login(body: DemoLoginBody, response: Response):
    """Local portfolio sign-in. Absent unless CROSSR_PORTFOLIO_DEMO=1."""
    from crossr_core import demo_session

    if not demo_session.portfolio_mode():
        raise HTTPException(status_code=404, detail="Not Found")
    result, err = demo_session.issue(body.password)
    if err == "not-enabled" or result is None:
        raise HTTPException(status_code=401, detail=err or "The portfolio demonstration is not available.")
    _set_session(response, result["token"], max_age=result["max_age"])
    return {"user": result["user"], "preferences": result["preferences"], "hours": 24}


@app.post("/api/auth/logout")
def auth_logout(response: Response, crossr_session: Optional[str] = Cookie(None)):
    auth_svc.logout(crossr_session)
    _clear_session(response)
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(crossr_session: Optional[str] = Cookie(None)):
    user = auth_svc.user_from_session(crossr_session)
    if user and user.get("portfolio_demo"):
        return {"user": user, "preferences": auth_svc.empty_prefs()}
    if user and access_svc.lock_enabled() and not access_svc.is_allowed(user.get("email")):
        user = None  # access withdrawn: treat as signed out
    if not user and access_svc.lock_enabled():
        raise HTTPException(status_code=404, detail="Not Found")  # nothing to see without an approved session
    if not user:
        return {"user": None, "preferences": None}
    if user.get("portfolio_demo") or not os.environ.get("DATABASE_URL"):
        return {"user": user, "preferences": auth_svc.empty_prefs()}
    try:
        preferences = auth_svc.get_preferences(user["id"])
    except Exception:
        preferences = auth_svc.empty_prefs()
    return {"user": user, "preferences": preferences}


@app.post("/api/auth/preferences")
def auth_preferences(body: PreferencesBody, crossr_session: Optional[str] = Cookie(None)):
    user = auth_svc.user_from_session(crossr_session)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required")
    prefs = auth_svc.save_preferences(user["id"], body.model_dump())
    return {"preferences": prefs}


class AccessRequestBody(BaseModel):
    email: str
    name: Optional[str] = ""
    reason: Optional[str] = ""


class AccessDecisionBody(BaseModel):
    email: str
    status: str  # approved | denied | revoked | pending


def _owner(crossr_session: Optional[str]):
    user = auth_svc.user_from_session(crossr_session)
    if not user or not access_svc.is_owner(user.get("email")):
        raise HTTPException(status_code=403, detail="Only the owner can manage access.")
    return user


@app.post("/api/access/request")
def access_request(body: AccessRequestBody):
    """A visitor asks for access; the owner decides on the admin page."""
    status, err = access_svc.request_access(body.email, body.name or "", body.reason or "")
    if err:
        raise HTTPException(status_code=400, detail=err)
    return {"status": status}


@app.get("/api/access/requests")
def access_requests(crossr_session: Optional[str] = Cookie(None)):
    _owner(crossr_session)
    return {"requests": access_svc.list_requests(), "lock": access_svc.lock_enabled()}


@app.post("/api/access/decide")
def access_decide(body: AccessDecisionBody, crossr_session: Optional[str] = Cookie(None)):
    owner = _owner(crossr_session)
    ok, err = access_svc.decide(body.email, body.status, owner["email"])
    if not ok:
        raise HTTPException(status_code=400, detail=err)
    return {"requests": access_svc.list_requests()}


class GuestRedeemBody(BaseModel):
    token: str


class GuestPassBody(BaseModel):
    label: Optional[str] = ""


@app.post("/api/access/guest/redeem")
def guest_redeem(body: GuestRedeemBody, response: Response):
    """Open a one-time guest link: the first caller gets a 24-hour session, later callers get 410."""
    result, err = guest_pass_svc.redeem(body.token)
    if err:
        raise HTTPException(status_code=410, detail=err)
    _set_session(response, result["session_token"], max_age=result["max_age"])
    return {"ok": True, "hours": result["max_age"] // 3600}


@app.get("/api/access/guest-passes")
def guest_passes(crossr_session: Optional[str] = Cookie(None)):
    _owner(crossr_session)
    return {"passes": guest_pass_svc.list_passes()}


@app.post("/api/access/guest-passes")
def guest_pass_create(body: GuestPassBody, crossr_session: Optional[str] = Cookie(None)):
    owner = _owner(crossr_session)
    made = guest_pass_svc.create(body.label or "", owner["email"])
    return {"pass": made, "passes": guest_pass_svc.list_passes()}


@app.post("/api/access/guest-passes/{pass_id}/revoke")
def guest_pass_revoke(pass_id: int, crossr_session: Optional[str] = Cookie(None)):
    _owner(crossr_session)
    if not guest_pass_svc.revoke(pass_id):
        raise HTTPException(status_code=404, detail="No such guest link.")
    return {"passes": guest_pass_svc.list_passes()}


@app.get("/api/weekly/{kind}")
def weekly_report(kind: str, request: Request, week: Optional[str] = None):
    """Stored weekly entries / results list (built by the Monday job); latest week by default."""
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.weekly(kind)
    if kind not in ("entries", "results"):
        raise HTTPException(status_code=404, detail="Unknown report")
    if week:
        try:
            week = datetime.date.fromisoformat(week).isoformat()
        except ValueError:
            raise HTTPException(status_code=400, detail="week must be YYYY-MM-DD")
    from crossr_core import railway_db

    with railway_db.connect() as conn:
        if conn.execute("SELECT to_regclass('weekly_reports')").fetchone()[0] is None:
            return {"kind": kind, "week_start": week, "rows": []}  # the Monday job has not run yet
        row = conn.execute(
            "SELECT week_start::text, generated_at::text, row_count, payload FROM weekly_reports "
            "WHERE kind = %s AND (%s::date IS NULL OR week_start = %s::date) ORDER BY week_start DESC LIMIT 1",
            (kind, week, week),
        ).fetchone()
    if not row:
        return {"kind": kind, "week_start": week, "rows": []}
    return {"kind": kind, "week_start": row[0], "generated_at": row[1], "row_count": row[2], "rows": row[3]}


@app.get("/api/search")
def search(request: Request, q: str = Query("", min_length=1), limit: int = Query(15, ge=1, le=40)):
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.search(q, limit=limit)
    return {"results": horse_svc.search_horses(q, limit=limit, profiles=profiles())}


@app.get("/api/stallions")
def stallions(
    q: str = "",
    sort: str = "rank",
    farm: str = "",
    min_fee: Optional[int] = None,
    max_fee: Optional[int] = None,
    stud_year_min: Optional[int] = None,
    stud_year_max: Optional[int] = None,
    crop: str = "",
    request: Request = None,
):
    """Cheap list: 2026 mares-bred roster. Pedigree is loaded only on horse profile select."""
    if request is not None and not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.stallions(
            q=q, sort=sort, farm=farm, min_fee=min_fee, max_fee=max_fee,
            stud_year_min=stud_year_min, stud_year_max=stud_year_max, crop=crop,
        )
    started = time.perf_counter()
    book = profiles()
    rows = horse_svc.list_stallions(
        profiles=book,
        q=q,
        sort=sort,
        farm=farm,
        min_fee=min_fee,
        max_fee=max_fee,
        stud_year_min=stud_year_min,
        stud_year_max=stud_year_max,
        crop=crop,
    )
    ms = round((time.perf_counter() - started) * 1000, 1)
    return {
        "stallions": rows,
        "total": len(rows),
        "source": "mares_bred_2026",
        "ms": ms,
    }


@app.get("/api/stallions/farms")
def stallion_farms(request: Request):
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.farms()
    return {"farms": horse_svc.list_farms(profiles())}


@app.get("/api/stallions/regions")
def stallion_regions(request: Request):
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.regions()
    return {"regions": horse_svc.list_regions(profiles())}


@app.get("/api/similarity")
def pedigree_similarity(
    a: str = "",
    b: str = "",
    a_sire: str = "",
    a_dam: str = "",
    b_sire: str = "",
    b_dam: str = "",
    request: Request = None,
):
    if request is not None and not _historical(request):
        from crossr_core import demo_catalog

        result = demo_catalog.similarity(a or a_sire, b or b_sire)
        if not result:
            raise HTTPException(status_code=404, detail="Could not compare pedigrees")
        return result
    result = horse_svc.pedigree_similarity(
        a=a or None,
        b=b or None,
        a_sire=a_sire or None,
        a_dam=a_dam or None,
        b_sire=b_sire or None,
        b_dam=b_dam or None,
        kinship=True,
    )
    if not result:
        raise HTTPException(status_code=404, detail="Could not compare pedigrees")
    return result


@app.get("/api/horses/{name}")
def horse_profile(name: str, request: Request):
    if not _historical(request):
        from crossr_core import demo_catalog

        payload = demo_catalog.profile(name)
        if not payload:
            raise HTTPException(status_code=404, detail="Horse not found")
        return payload
    payload = horse_svc.get_horse_profile(name, profiles=profiles())
    if not payload:
        raise HTTPException(status_code=404, detail="Horse not found")
    return payload


@app.get("/api/horses/{name}/breeding")
def horse_breeding(name: str, request: Request, limit: int = Query(10, ge=1, le=25)):
    """Suggested stallions (fillies/mares) or similar active stallions (colts/horses).

    Loaded separately from the profile so the page renders first.
    """
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.breeding(name, limit=limit)
    return horse_svc.breeding_panel(name, profiles=profiles(), limit=limit)


def _add_cross_similarity(result):
    """Similarity of each winning cross to the stallion × mare foal being suggested."""
    mare = result.get("mare_key") or result.get("mare")
    if not mare:
        return
    for suggestion in result.get("suggestions") or []:
        try:
            foal_tree = horse_svc.resolve_pedigree_tree(sire=suggestion["name"], dam=mare)
        except Exception:
            continue
        rows = list(suggestion.get("crosses") or []) + list(suggestion.get("cross_meta") or [])
        for row in rows:
            name = row.get("name") or row.get("foal_name")
            if not name:
                continue
            try:
                sim = horse_svc.pedigree_similarity(a_tree=foal_tree, b=name)
            except Exception:
                sim = None
            row["similarity"] = (sim or {}).get("percent")
            row["similarity_label"] = (sim or {}).get("label")


@app.post("/api/hypomating/suggest")
def hypomating_suggest(body: SuggestBody, request: Request):
    if not _historical(request):
        from crossr_core import demo_catalog

        result = demo_catalog.suggest(
            body.mare, surface=body.surface, min_fee=body.min_fee, max_fee=body.max_fee, region=body.region,
        )
        if result.get("error") == "ambiguous_year":
            raise HTTPException(status_code=409, detail={
                "error": "ambiguous_year", "name": result.get("mare"), "years": result.get("years") or [],
            })
        if result.get("error") == "not_found":
            raise HTTPException(status_code=404, detail="That broodmare is not in the portfolio catalog.")
        return result
    result = hypomating_engine.suggest_matings(
        main.PEDIGREE_DATABASE,
        horse_svc.profiles_in_region(profiles(), body.region),
        body.mare,
        surface_pref=body.surface,
        min_fee=body.min_fee,
        max_fee=body.max_fee,
    )
    if result.get("error") == "ambiguous_year":
        raise HTTPException(
            status_code=409,
            detail={
                "error": "ambiguous_year",
                "name": result.get("mare"),
                "years": result.get("years") or [],
            },
        )
    if result.get("error") == "not_found":
        raise HTTPException(
            status_code=404,
            detail="That broodmare is not in the Crossr pedigree database yet.",
        )
    _add_cross_similarity(result)
    brood = result.get("broodmare") or {}
    if brood.get("mare"):
        profile = horse_svc.get_horse_profile(brood["mare"], profiles=profiles())
        if profile:
            brood["pedigree"] = profile.get("pedigree")
            brood["race_record"] = profile.get("race_record")
            brood["race_totals"] = profile.get("race_totals")
            brood["inbreeding"] = profile.get("inbreeding")
            brood["female_family"] = profile.get("female_family") or []
    return result


@app.get("/api/hypomating/lineage/{stallion}")
def hypomating_lineage(stallion: str, request: Request, max_fee: Optional[int] = None, region: str = ""):
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.lineage(stallion, max_fee=max_fee)
    return hypomating_engine.lineage_options_payload(
        stallion, horse_svc.profiles_in_region(profiles(), region), budget_filter=max_fee
    )


@app.get("/api/hypomating/crosses/{stallion}")
def hypomating_crosses(stallion: str, request: Request, limit: int = Query(20, ge=1, le=40)):
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.crosses(stallion, limit=limit)
    return hypomating_engine.top_crosses_payload(main.PEDIGREE_DATABASE, stallion, limit=limit)


@app.post("/api/hypomating/report")
def hypomating_report(body: ReportBody, request: Request):
    if not _historical(request):
        from crossr_core import demo_catalog

        result = demo_catalog.report(body.sire, body.dam)
        if result.get("error") == "ambiguous_year":
            raise HTTPException(status_code=409, detail={
                "error": "ambiguous_year", "name": result.get("mare"), "years": result.get("years") or [],
            })
        if result.get("error") == "not_found":
            raise HTTPException(status_code=404, detail="Broodmare not found")
        return result
    result = hypomating_engine.build_hypo_report(
        main.PEDIGREE_DATABASE,
        profiles(),
        body.sire,
        body.dam,
        persist=False,
    )
    if result.get("error") == "ambiguous_year":
        raise HTTPException(
            status_code=409,
            detail={
                "error": "ambiguous_year",
                "name": result.get("mare"),
                "years": result.get("years") or [],
            },
        )
    if result.get("error") == "not_found":
        raise HTTPException(status_code=404, detail="Broodmare not found")
    return horse_svc.enrich_hypofoal_report(result, body.sire, body.dam, profiles=profiles())


@app.get("/api/sales/years")
def sales_years(request: Request):
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.sales_years()
    return {"years": sales_svc.list_years()}


@app.get("/api/sales/catalogs")
def sales_catalogs(request: Request, year: Optional[int] = None):
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.sales_catalogs(year=year)
    return {"catalogs": sales_svc.list_catalogs(year=year)}


@app.get("/api/sales/lots")
def sales_lots(
    catalog_id: int,
    request: Request,
    sort: str = "hip",
    sex: Optional[str] = None,
    limit: int = Query(80, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.catalog_lots(catalog_id, limit=limit, offset=offset)
    return sales_svc.catalog_lots(catalog_id, sort=sort, sex=sex, limit=limit, offset=offset)


def _split_hips(raw):
    if not raw:
        return []
    return [part.strip() for part in str(raw).split(",") if part.strip()]


def _attach_heights(lots, lookup):
    for lot in lots:
        lot["height"] = horse_svc.sire_height(lot.get("sire"), lookup)
    return lots


def _sale_year_from(lot=None, catalog=None, catalog_title=""):
    """Best-effort catalog / sale year for fee-at-sale lookup."""
    import re

    for raw in (
        (lot or {}).get("sale_year"),
        (lot or {}).get("catalog_year"),
        (catalog or {}).get("year"),
        # Past DB lots use `year` for the catalog/sale year (not foaling year).
        (lot or {}).get("year"),
        catalog_title,
        (lot or {}).get("catalog_title"),
        (lot or {}).get("sale_title"),
        (lot or {}).get("sale"),
    ):
        if raw is None or raw == "":
            continue
        if isinstance(raw, int):
            return raw
        m = re.search(r"(19|20)\d{2}", str(raw))
        if m:
            return int(m.group(0))
    return None


def _attach_filter_prices(lots, book, catalog_title="", sale_year=None):
    """Sale price when present; else Expected Market mid (empirical fee-band / fallback)."""
    from crossr_core import projections as proj_svc

    lookup = horse_svc.profile_lookup(book or {})
    year = sale_year
    if year is None and lots:
        year = _sale_year_from(lots[0], catalog_title=catalog_title)
    modal = proj_svc.annotate_lot_kinds(
        lots, sale_year=year, catalog_title=catalog_title or ""
    )
    for lot in lots:
        sale = lot.get("price_num") or 0
        try:
            sale = float(sale)
        except (TypeError, ValueError):
            sale = 0.0
        if sale > 0:
            lot["filter_price"] = sale
            lot["filter_price_source"] = "sale_price"
            continue
        profile = lookup.get(main.clean_horse_name(lot.get("sire") or ""))
        lot_year = year or _sale_year_from(lot, catalog_title=catalog_title)
        band = proj_svc.expected_market_mid_for_filter(
            lot.get("sire") or "",
            sold_as=lot.get("sold_as") or lot.get("sold_as_kind") or "",
            catalog_title=catalog_title or lot.get("catalog_title") or "",
            sex=lot.get("sex_letter") or lot.get("sex") or "",
            sire_profile=profile,
            sale_year=lot_year,
            birth_year=lot.get("birth_year") or lot.get("birth_date"),
            catalog_default_kind=modal,
        )
        mid = band.get("mid")
        low, high = band.get("low"), band.get("high")
        if mid:
            lot["filter_price"] = float(mid)
            lot["filter_price_source"] = "expected_market_mid"
            if low is not None:
                lot["filter_price_low"] = float(low)
            if high is not None:
                lot["filter_price_high"] = float(high)
        else:
            lot["filter_price"] = None
            lot["filter_price_source"] = "unknown"
    return lots


def _lot_catalog_title(lot, catalog_title=""):
    """Past lots often only carry sale_title; upcoming uses catalog id/title."""
    return (
        (catalog_title or "").strip()
        or (lot.get("catalog_title") or "").strip()
        or (lot.get("sale_title") or "").strip()
        or (lot.get("sale") or "").strip()
        or ""
    )


def _workspace(lot, book, catalog_title="", catalog=None, catalog_default_kind=None):
    from crossr_core import projections as proj_svc

    title = _lot_catalog_title(lot, catalog_title)
    sale_year = _sale_year_from(lot, catalog=catalog, catalog_title=title)
    modal = catalog_default_kind
    if modal is None and lot.get("sold_as_kind") in ("Yearling", "Weanling"):
        modal = lot.get("sold_as_kind")
    if modal is None:
        # Single-hip path: still prefer age; title only as last resort inside classifier.
        modal = proj_svc.kind_from_foaling_age(
            lot.get("birth_year") or lot.get("birth_date"), sale_year
        )
    ctx = horse_svc.sale_workspace(
        name=lot.get("name") or lot.get("raw_name"),
        sire=lot.get("sire"),
        dam=lot.get("dam"),
        year=lot.get("birth_year"),
        sex=lot.get("sex_letter") or lot.get("sex"),
        color=lot.get("color"),
        foaled=lot.get("foaled") or lot.get("foaled_location"),
        sold_as=lot.get("sold_as") or lot.get("sold_as_kind") or "",
        covering_sire=lot.get("covering_sire"),
        damsire=lot.get("damsire") or lot.get("sire_of_dam"),
        profiles=book,
        catalog_title=title,
        sale_year=sale_year,
        birth_year=lot.get("birth_year") or lot.get("birth_date"),
        catalog_default_kind=modal,
        hip_pct=lot.get("hip_pct"),
    )
    # Auction history stays same-sire proven crosses only (Maxson: that panel is locked).
    # SUCCESSFUL SIMILAR CROSSES may also include same-dam stakes winners (e.g. Tiztastic).
    sire_crosses = [
        row for row in (ctx.get("similar_crosses") or [])
        if (row.get("source") or "sire_cross") == "sire_cross"
    ]
    ctx["auction_history"] = sales_svc.auctions_for_horses(sire_crosses)
    ctx["catalog_default_kind"] = modal
    return ctx


@app.get("/api/sales/catalogs/{catalog_id}/nav")
def sales_catalog_nav(catalog_id: int, request: Request):
    if not _historical(request):
        from crossr_core import demo_catalog

        payload = demo_catalog.catalog_nav(catalog_id)
        if not payload:
            raise HTTPException(status_code=404, detail="Catalog not found")
        return payload
    payload = sales_svc.catalog_nav(catalog_id)
    if not payload:
        raise HTTPException(status_code=404, detail="Catalog not found")
    book = profiles()
    lookup = horse_svc.profile_lookup(book)
    _attach_heights(payload["lots"], lookup)
    catalog = payload.get("catalog") or {}
    title = catalog.get("title") or payload.get("title") or ""
    _attach_filter_prices(
        payload["lots"],
        book,
        catalog_title=title,
        sale_year=_sale_year_from(catalog=catalog, catalog_title=title),
    )
    return payload


@app.get("/api/sales/lots/{lot_id}")
def sales_lot_detail(lot_id: int, request: Request):
    if not _historical(request):
        from crossr_core import demo_catalog

        payload = demo_catalog.lot_detail(lot_id)
        if not payload:
            raise HTTPException(status_code=404, detail="Lot not found")
        return payload
    payload = sales_svc.get_lot(lot_id)
    if not payload:
        raise HTTPException(status_code=404, detail="Lot not found")
    lot = payload.get("lot") or {}
    catalog = payload.get("catalog") or {}
    title = catalog.get("title") or _lot_catalog_title(lot)
    payload.update(_workspace(lot, profiles(), catalog_title=title, catalog=catalog))
    return payload


@app.get("/api/predict/status")
def predict_status(request: Request):
    """Which model the price predictions come from, and its held-out scores."""
    if not _historical(request):
        from crossr_core import demo_catalog

        return {"available": True, "model": demo_catalog.DEMO_MODEL_PRICE["model"], "illustrative": True}
    from crossr_core import price_predictions

    return price_predictions.status()


@app.get("/api/predict/sale-price")
def predict_sale_price(
    request: Request,
    source_file: str = Query(..., min_length=1, max_length=200),
    hip: str = Query(..., min_length=1, max_length=12, pattern=r"^\s*[0-9]{1,6}[A-Za-z]?\s*$"),
):
    """The final model's pre-sale prediction for one catalogued lot (catalog file + hip)."""
    if not _historical(request):
        from crossr_core import demo_catalog

        lot = next((r for r in demo_catalog._past_lots() if r["hip"] == hip.strip().lstrip("0")), None)
        if not lot:
            _demo_miss()
        return lot["model_price"]
    from crossr_core import price_predictions

    pred = price_predictions.for_lot(source_file, hip)
    if pred is None:
        raise HTTPException(status_code=404, detail="No prediction for that lot")
    return pred


@app.get("/api/sales/upcoming")
def sales_upcoming(request: Request):
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.upcoming()
    catalogs = [
        row for row in upcoming_svc.list_catalogs()
        if row.get("source") == "upcoming" or not str(row.get("id") or "").lower().startswith("analyzed_")
    ]
    # Prefer raw Upcoming Sales/ entries; fall back to full list if none yet.
    upcoming_only = [row for row in catalogs if row.get("source") == "upcoming"]
    return {"catalogs": upcoming_only or catalogs}


@app.get("/api/sales/upcoming/{catalog_id}/lots")
def sales_upcoming_lots(
    catalog_id: str,
    sex: Optional[str] = None,
    color: Optional[str] = None,
    max_price: Optional[float] = None,
    height: Optional[str] = None,
    starred: Optional[bool] = None,
    exclude_hips: Optional[str] = None,
    only_hips: Optional[str] = None,
    request: Request = None,
):
    if request is not None and not _historical(request):
        from crossr_core import demo_catalog

        lots = demo_catalog.upcoming_lots(catalog_id)
        if lots is None:
            raise HTTPException(status_code=404, detail="Catalog not found")
        return {"lots": lots, "total": len(lots)}
    lots = upcoming_svc.list_lots(catalog_id)
    if lots is None:
        raise HTTPException(status_code=404, detail="Catalog not found")
    book = profiles()
    lookup = horse_svc.profile_lookup(book)
    _attach_heights(lots, lookup)
    _attach_filter_prices(
        lots,
        book,
        catalog_title=catalog_id,
        sale_year=_sale_year_from(catalog_title=catalog_id),
    )
    filtered = upcoming_svc.filter_lots(
        lots,
        sex=sex,
        color=color,
        max_price=max_price,
        height=height,
        starred=starred,
        exclude_hips=_split_hips(exclude_hips),
        only_hips=_split_hips(only_hips),
    )
    return {"lots": filtered, "total": len(filtered)}


@app.get("/api/sales/upcoming/{catalog_id}/lots/{hip}")
def sales_upcoming_lot(catalog_id: str, hip: str, request: Request):
    """Precomputed hip page (crossr_core/hip_cache.py); computed live and stored when missing."""
    if not _historical(request):
        from crossr_core import demo_catalog

        payload = demo_catalog.upcoming_lot(catalog_id, hip)
        if payload is None:
            raise HTTPException(status_code=404, detail="Hip not found")
        return payload
    from crossr_core import hip_cache

    # "50" finds hip "0050" (and the reverse): cache and compute under the catalog's own spelling.
    hip = upcoming_svc.canonical_hip(catalog_id, hip) or hip
    # Stars / notes and the pedigree-collect status are read live on top of the stored page.
    payload = hip_cache.get(catalog_id, hip, _compute_upcoming_lot)
    if payload is None:
        raise HTTPException(status_code=404, detail="Hip not found")
    return payload


def build_upcoming_lot_payload(catalog_id: str, lot: dict, book=None) -> dict:
    """Everything the hip page shows for one catalog lot (what hip_cache stores)."""
    book = profiles() if book is None else book
    lot = dict(lot)
    lot["height"] = horse_svc.sire_height(lot.get("sire"), horse_svc.profile_lookup(book))
    return {
        "lot": lot,
        **_workspace(
            lot,
            book,
            catalog_title=catalog_id,
            catalog={"year": _sale_year_from(catalog_title=catalog_id)},
        ),
    }


def _compute_upcoming_lot(catalog_id: str, hip: str):
    lot = upcoming_svc.get_lot(catalog_id, hip)
    return build_upcoming_lot_payload(catalog_id, lot) if lot else None


@app.post("/api/sales/upcoming/{catalog_id}/lots/{hip}")
def sales_upcoming_update(catalog_id: str, hip: str, body: UpcomingLotBody, request: Request):
    if not _historical(request):
        from crossr_core import demo_catalog

        lot = demo_catalog.update_lot(catalog_id, hip, starred=body.starred, notes=body.notes)
        if not lot:
            raise HTTPException(status_code=404, detail="Hip not found")
        return {"lot": lot}
    lot = upcoming_svc.update_lot(catalog_id, hip, starred=body.starred, notes=body.notes)
    if not lot:
        raise HTTPException(status_code=404, detail="Hip not found")
    return {"lot": lot}


@app.get("/api/sales/sire/{name}/summary")
def sales_sire_summary(name: str, request: Request, catalog_id: Optional[int] = None):
    """Stallion sales panel: period averages, annual averages, his sales, and one sale's horses."""
    if not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.sire_summary(name)
    card = next((v for k, v in profiles().items() if main.clean_horse_name(k) == main.clean_horse_name(name)), None)
    entered = None
    if card:
        try:
            entered = int(str(card.get("Stud Duty Year") or "")[:4])
        except ValueError:
            entered = None
    return sales_svc.sire_sales_summary(name, entered_stud=entered, catalog_id=catalog_id)


@app.get("/api/sales/sire/{name}")
def sales_sire(
    name: str,
    sort: str = "year_desc",
    sex: Optional[str] = None,
    limit: int = Query(80, ge=1, le=200),
    offset: int = Query(0, ge=0),
    request: Request = None,
):
    if request is not None and not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.sire_lots(name, limit=limit, offset=offset)
    return sales_svc.sire_lots(name, sort=sort, sex=sex, limit=limit, offset=offset)


@app.get("/api/sales/horse")
def sales_horse(
    name: str = "",
    year: str = "",
    sire: str = "",
    dam: str = "",
    sort: str = "year_desc",
    limit: int = Query(80, ge=1, le=200),
    offset: int = Query(0, ge=0),
    request: Request = None,
):
    if request is not None and not _historical(request):
        from crossr_core import demo_catalog

        return demo_catalog.horse_lots(name=name, limit=limit, offset=offset)
    if name and (not sire or not dam):
        profile = horse_svc.get_horse_profile(name, profiles=profiles())
        if profile and profile.get("pedigree"):
            tree = profile["pedigree"]
            if not sire and tree.get("sire"):
                sire = tree["sire"]["name"]
            if not dam and tree.get("dam"):
                dam = tree["dam"]["name"]
            if not year and profile.get("year"):
                year = str(profile["year"])
    return sales_svc.horse_lots(name=name, year=year, sire=sire, dam=dam, sort=sort, limit=limit, offset=offset)
