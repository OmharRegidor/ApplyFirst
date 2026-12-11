"""The SaaS FastAPI app — Google sign-in + a gated dashboard (M1).

Run it:
    APPLYFIRST_SAAS_SECURE_COOKIES=1 python -m uvicorn applyfirst.saas.app:app \
        --host 127.0.0.1 --port 8000 --ssl-keyfile localhost-key.pem --ssl-certfile localhost.pem

Routes:
    GET  /                       → redirect to /dashboard (authed) or /login
    GET  /login                  → "Continue with Google" landing
    GET  /auth/login             → 302 to Google (sets the signed oauth-txn cookie)
    GET  /auth/callback          → validate state+nonce, upsert user, set session
    POST /auth/logout            → clear session
    GET  /me                     → JSON identity (401 if not authed)
    GET  /dashboard              → gated page
    GET  /api/oauth-credentials/{id} → tenant-scoped fetch (404 if not owned)
    GET  /healthz                → "ok"
    GET  /static/<path>          → self-hosted CSS/JS/fonts/icons (static_assets.py)
"""

from __future__ import annotations

import logging
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from applyfirst import log, pause
from applyfirst.saas import (crypto, db, google_oauth, onboarding, preview, reconnect,
                             session, static_assets)
from applyfirst.saas.board_routes import is_board_owner, register_board_routes
from applyfirst.saas.config import DEADMAN_THRESHOLD, SaaSConfig, load_saas_config
from applyfirst.saas.tenant import tenant_scope

_LOG = log.get_logger("saas.app")


class _SignedOut(Exception):
    """Raised by require_user_or_login. create_app turns it into a 302 to /login (D9)."""


def check_every_min(worker_interval: int) -> int:
    """The poll interval (seconds) as the whole minutes pages quote, half up, at least 1."""
    return max(1, (int(worker_interval) + 30) // 60)


def _page_context(request: Request) -> dict:
    """Context processor for every render, read from the app serving the request (never a
    module global, so each create_app(cfg) quotes its own config). Starlette applies it AFTER
    the route's dict, so these keys must never be route context keys."""
    cfg = request.app.state.cfg
    return {"check_every_min": check_every_min(cfg.worker_interval),
            "apps_per_day": cfg.daily_tailor_cap}


_TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"),
                             context_processors=[_page_context])
_TEMPLATES.env.globals["static_url"] = static_assets.static_url

# Server-side length caps (the form's maxlength is only a UX hint), the same numbers as the
# templates' maxlength. Measured after strip and with CRLF counted as one character, because
# browsers count a textarea newline as 1 for maxlength but submit it as CRLF.
_PROFILE_MAX_LEN = {"full_name": 80, "job_type": 80, "standard_subject": 150,
                    "standard_message": 5000}
_KEYWORD_MAX_LEN = 60
_KEYWORD_MAX_COUNT = 20     # per user; each unique keyword costs the worker a search per cycle


def _too_long(value: str, limit: int) -> bool:
    return len(value.replace("\r\n", "\n")) > limit


# The only ?error= values Step 2 honours, each mapped to a fixed server-side description:
# "1" is today's blank-field error, "long_<field>" names a field over its cap. Any other value
# is ignored, and no query value is ever rendered.
_PROFILE_FORM_ERRORS = {"1": {"kind": "blank"}} | {
    f"long_{name}": {"kind": "too_long", "field": name, "limit": limit}
    for name, limit in _PROFILE_MAX_LEN.items()}


def _profile_error_token(fields: dict[str, str]) -> str | None:
    """The ?error= token for a profile save, or None when it is valid. A blank field keeps
    today's "1"; otherwise the first field over its cap, in form order, is named."""
    if not all(fields.values()):
        return "1"
    return next((f"long_{name}" for name, value in fields.items()
                 if _too_long(value, _PROFILE_MAX_LEN[name])), None)


def _profile_form_error(request: Request) -> dict | None:
    """Step 2's form_error from the whitelist above (a fresh copy), or None."""
    known = _PROFILE_FORM_ERRORS.get(request.query_params.get("error"))
    return dict(known) if known else None


def _over_cap_fields(profile: db.Profile | None) -> list[str]:
    """Every saved field over its cap, in form order (rows saved before the caps existed), so
    Step 2 can flag them all at once. Built from the stored profile only, never the query."""
    if profile is None:
        return []
    return [name for name, limit in _PROFILE_MAX_LEN.items()
            if _too_long((getattr(profile, name) or "").strip(), limit)]


def _prefill_name(display_name: str | None) -> str:
    """Google's display name as the Step 2 name prefill, cut to the full_name cap so an
    untouched prefill always saves (browsers do not enforce maxlength on prefilled text)."""
    return (display_name or "")[:_PROFILE_MAX_LEN["full_name"]].rstrip()


def _is_activated(profile: db.Profile | None) -> bool:
    return profile is not None and profile.is_activated


def _gmail_error_flag(request: Request) -> str | None:
    """The only honoured value of ?gmail_error= is the exact string "scope" (set by our own
    gmail-callback redirect). Anything else is ignored, and the raw value is never rendered."""
    return "scope" if request.query_params.get("gmail_error") == "scope" else None


# Philippine time has had no daylight saving since 1978, so a fixed offset is exact and
# needs no tzdata on Windows.
PH = timezone(timedelta(hours=8))
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

# Every timestamp this DB writes uses this shape (db.py _now_iso).
_TS_FMT = "%Y-%m-%dT%H:%M:%SZ"

# How fresh an activation is when the dashboard should play the switch-on moment.
_FRESH_SECONDS = 120


def _utcnow() -> datetime:
    """The server clock, as one seam. Route code must call this rather than datetime.now
    directly, so a test can freeze the clock with monkeypatch (M-12, M-13)."""
    return datetime.now(timezone.utc)


def _parse_ts(value: str | None) -> datetime | None:
    """One stored timestamp, or None when it is missing or not the shape db.py writes.
    Tolerant on purpose: both readers below feed decorative lines on the dashboard, and a row
    that predates _now_iso (a restored backup, a hand-edited column) must never cost a user
    their whole page."""
    try:
        return datetime.strptime(value, _TS_FMT).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def watching_since_text(activated_at: str | None, gmail_at: str | None,
                        now: datetime) -> str | None:
    """The start of the current unbroken watch, in Philippine time (R1).

    The later of activation and the last Gmail (re)connect, because while Gmail is off the
    worker skips every match. Same Manila day → "9:14 AM"; another day this year → "14 Sep";
    another year → "14 Sep 2025". No %-I (Windows strftime lacks it) and no %b (locale).
    """
    start = _parse_ts(activated_at)
    if start is None:
        return None
    reconnected = _parse_ts(gmail_at)
    if reconnected is not None:
        start = max(start, reconnected)
    t, today = start.astimezone(PH), now.astimezone(PH).date()
    if t.date() == today:
        return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"
    return f"{t.day} {MONTHS[t.month - 1]}" + ("" if t.year == today.year else f" {t.year}")


def _activated_fresh(activated_at: str | None, now: datetime) -> bool:
    """True for the first _FRESH_SECONDS after activation. A missing or unparsable
    timestamp is simply not fresh."""
    started = _parse_ts(activated_at)
    if started is None:
        return False
    return (now - started).total_seconds() <= _FRESH_SECONDS


# /health reports the worker stale (503) once last_cycle_at is older than this × the poll
# interval — generous enough that ordinary jitter never trips it.
_HEALTH_STALE_FACTOR = 2.5


def _client_ip(request: Request, trust_proxy: bool, trusted_header: str | None = None) -> str:
    """Caller IP for the rate limiter.

    With ``trust_proxy`` on, read the client IP from a proxy-set header:
    - ``trusted_header`` set (e.g. ``fly-client-ip`` on Fly.io) → use it. Fly Proxy sets
      Fly-Client-IP from the real TCP peer and it is NOT client-forgeable. Do not use
      X-Forwarded-For on Fly: its last hop is a constant app IP that would collapse every client
      into one bucket, and its first hop is forgeable.
    - ``trusted_header`` unset → take the LAST X-Forwarded-For hop, correct for a reverse proxy
      that *appends* the real peer (Caddy on the Oracle VM); the first hop is forgeable.
    """
    if trust_proxy:
        if trusted_header:
            val = request.headers.get(trusted_header)
            if val:
                return val.split(",")[-1].strip()
        else:
            xff = request.headers.get("x-forwarded-for")
            if xff:
                return xff.split(",")[-1].strip()
    return request.client.host if request.client else "unknown"


def create_app(config: SaaSConfig | None = None) -> FastAPI:
    cfg = config or load_saas_config()
    app = FastAPI(title="Agad", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.cfg = cfg
    app.state.started_at = time.monotonic()   # /health: how long "starting" may last
    # Self-hosted CSS/JS/fonts/icons. Read through the module so a test can point
    # static_assets.STATIC_DIR at a temp folder. Raises here if the folder is missing.
    app.mount("/static", static_assets.CachedStaticFiles(directory=static_assets.STATIC_DIR),
              name="static")

    # Ensure the schema exists before serving.
    db.init_db(cfg.db_path).close()

    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        )
        return resp

    @app.middleware("http")
    async def _rate_limit(request: Request, call_next):
        # Bound brute-force / abuse on the auth surface. One shared DB-backed counter so the
        # limit holds across all uvicorn workers (no Redis). Other paths are untouched.
        if request.url.path.startswith("/auth/") and cfg.auth_rate_limit > 0:
            ip = _client_ip(request, cfg.trust_proxy, cfg.trusted_ip_header)
            conn = db.connect(cfg.db_path)
            try:
                allowed = db.record_auth_hit(conn, ip, cfg.auth_rate_limit, cfg.auth_rate_window)
            except sqlite3.Error as exc:
                # The limiter is a security control — fail CLOSED if its store is unavailable.
                log.event(_LOG, "rate_limit_store_unavailable", level=logging.ERROR,
                          error=str(exc)[:200])
                return PlainTextResponse("service temporarily unavailable", status_code=503)
            finally:
                conn.close()
            if not allowed:
                return PlainTextResponse("rate limit exceeded; please slow down",
                                         status_code=429)
        return await call_next(request)

    @app.exception_handler(_SignedOut)
    async def _signed_out_to_login(request: Request, exc: _SignedOut) -> RedirectResponse:
        # D9: no next= parameter, because /onboarding already sends a signed-in user to the
        # right step. The security headers middleware still stamps this response.
        return RedirectResponse("/login", status_code=302)

    # --- dependencies --------------------------------------------------------

    def get_cfg(request: Request) -> SaaSConfig:
        return request.app.state.cfg

    def get_conn(request: Request):
        conn = db.connect(request.app.state.cfg.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def current_user(request: Request, conn=Depends(get_conn)) -> db.User | None:
        cfg_ = request.app.state.cfg
        uid = session.read_session(request, cfg_.session_secret, cfg_.secure_cookies)
        return db.get_user(conn, uid) if uid else None

    def require_user(user: db.User | None = Depends(current_user)) -> db.User:
        if user is None:
            raise HTTPException(status_code=401, detail="authentication required")
        return user

    def require_user_or_login(user: db.User | None = Depends(current_user)) -> db.User:
        """require_user for the signed-in GET pages of spec 6.5 (D9): a visitor with no valid
        session is sent to /login instead of getting a 401 JSON reply. POST routes and the
        JSON API keep require_user, so their 401 and 403 replies do not change."""
        if user is None:
            raise _SignedOut()
        return user

    async def require_csrf(request: Request, user: db.User = Depends(require_user)) -> None:
        """Reject state-changing POSTs lacking a valid session-bound CSRF token.

        Accepts the token from a hidden ``csrf`` form field (browser forms) or an
        ``X-CSRF-Token`` header. ``request.form()`` is cached by Starlette, so a route's own
        ``Form(...)`` params still parse normally.
        """
        cfg_ = request.app.state.cfg
        token = request.headers.get("x-csrf-token")
        if not token:
            form = await request.form()
            token = form.get("csrf", "")
        if not session.verify_csrf(cfg_.session_secret, token, user.id):
            raise HTTPException(status_code=403, detail="invalid or missing CSRF token")

    def csrf_for(user: db.User) -> str:
        return session.issue_csrf(cfg.session_secret, user.id)

    # --- the one-shot confirmation (flash) --------------------------------------
    # auth_callback and gmail_callback set it on success only. Redirects never read it, so it
    # rides the whole /dashboard -> /onboarding -> /onboarding/<step> chain, and the first of
    # the five journey pages to render shows it and deletes it in that same response.

    def _journey_page(request: Request, name: str, context: dict, conn, user: db.User,
                      *, own_gmail_alert: bool = False) -> HTMLResponse:
        """Render one of the five journey pages with its flash banner, spending the flash.

        own_gmail_alert=True is a page that prints its own green "Gmail connected" box
        near its top whenever Gmail is connected (Step 1), so it never gets a second one.
        Step 4 prints one too, but at its foot past the whole letter, below the first
        screen, so it keeps the banner and the two are never side by side. A retry
        note (?gmail_error=) wins over any success line, and "Gmail connected" is only said
        while the grant is really there."""
        flash = session.read_flash(request, cfg.session_secret, cfg.secure_cookies)
        if _gmail_error_flag(request) or (flash == "gmail_connected" and (
                own_gmail_alert or not db.gmail_connected(conn, user.id))):
            flash = None
        resp = _TEMPLATES.TemplateResponse(request, name, {**context, "flash": flash})
        if session.flash_cookie_name(cfg.secure_cookies) in request.cookies:
            # Spent even when not shown (suppressed, forged, stale). no-store makes Back and a
            # refresh ask the server again, which no longer has a flash to show.
            session.clear_flash(resp, cfg.secure_cookies)
            resp.headers["Cache-Control"] = "no-store"
        return resp

    # --- pages ---------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def root(request: Request, user: db.User | None = Depends(current_user)):
        if user:
            return RedirectResponse("/dashboard", status_code=302)
        # Public landing page (the homepage Google verification points at).
        return _TEMPLATES.TemplateResponse(request, "home.html", {})

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request, user: db.User | None = Depends(current_user)):
        if user:
            return RedirectResponse("/dashboard", status_code=302)
        return _TEMPLATES.TemplateResponse(request, "login.html", {})

    @app.get("/privacy", response_class=HTMLResponse)
    def privacy(request: Request):
        # Public, no auth — Google verification requires a login-free privacy URL.
        return _TEMPLATES.TemplateResponse(request, "privacy.html", {})

    @app.get("/terms", response_class=HTMLResponse)
    def terms(request: Request):
        return _TEMPLATES.TemplateResponse(request, "terms.html", {})

    @app.get("/dashboard", response_class=HTMLResponse)
    def dashboard(request: Request, user: db.User | None = Depends(current_user),
                  conn=Depends(get_conn)):
        if user is None:
            return RedirectResponse("/login", status_code=302)
        profile = db.get_profile(conn, user.id)
        if not _is_activated(profile):
            return RedirectResponse("/onboarding", status_code=302)
        now = _utcnow()
        return _journey_page(request, "dashboard.html", {
            "user": user,
            "profile": profile,
            "gmail_connected": db.gmail_connected(conn, user.id),
            "keywords": db.list_keywords(conn, user.id),
            "usage_today": db.get_ai_usage_today(conn, user.id),
            "daily_cap": cfg.daily_tailor_cap,
            "csrf_token": csrf_for(user),
            "gmail_error": _gmail_error_flag(request),
            "activated_fresh": _activated_fresh(profile.activated_at, now),
            "v1_owner": _is_v1_owner(user),
            "board_owner": is_board_owner(cfg, user),
            "watching_since": watching_since_text(
                profile.activated_at, db.gmail_connected_at(conn, user.id), now),
        }, conn, user)

    # --- the owner's V1 on/off switch -------------------------------------------
    # One page, seen only by the account whose email is cfg.v1_owner_email. Everyone else,
    # signed in or not, gets the same 404 as a page that does not exist.

    def _is_v1_owner(user: db.User | None) -> bool:
        return bool(user and cfg.v1_switch_enabled
                    and user.email.strip().lower() == cfg.v1_owner_email.strip().lower())

    @app.get("/owner/v1", response_class=HTMLResponse)
    def v1_switch_page(request: Request, user: db.User | None = Depends(current_user)):
        if not _is_v1_owner(user):
            raise HTTPException(status_code=404)
        resp = _TEMPLATES.TemplateResponse(request, "owner_v1.html", {
            "user": user,
            "v1_on": not pause.is_paused(cfg.v1_pause_file),
            "csrf_token": csrf_for(user),
        })
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.post("/owner/v1", dependencies=[Depends(require_csrf)])
    def v1_switch_set(state: str = Form(""), user: db.User = Depends(require_user)):
        if not _is_v1_owner(user):
            raise HTTPException(status_code=404)
        if state not in ("on", "off"):
            raise HTTPException(status_code=400, detail="state must be on or off")
        pause.set_paused(cfg.v1_pause_file, state == "off")
        log.event(_LOG, "v1_switch", state=state)
        return RedirectResponse("/owner/v1", status_code=303)

    # --- the owner's Job board (saas/board_routes.py) ---------------------------------
    register_board_routes(app, cfg, current_user=current_user, require_user=require_user,
                          require_csrf=require_csrf, csrf_for=csrf_for, get_conn=get_conn,
                          utcnow=lambda: _utcnow(), templates=_TEMPLATES)

    # --- auth ----------------------------------------------------------------

    @app.get("/auth/login")
    def auth_login(cfg_: SaaSConfig = Depends(get_cfg)):
        if not cfg_.google_client_id:
            raise HTTPException(status_code=503, detail="Google sign-in is not configured")
        state = google_oauth.make_state()
        nonce = google_oauth.make_nonce()
        verifier, challenge = google_oauth.make_pkce()
        url = google_oauth.build_auth_url(cfg_, state=state, nonce=nonce, code_challenge=challenge)
        resp = RedirectResponse(url, status_code=302)
        session.set_oauth_txn(resp, cfg_.session_secret, cfg_.secure_cookies,
                              state=state, nonce=nonce, verifier=verifier)
        return resp

    @app.get("/auth/callback")
    def auth_callback(request: Request, cfg_: SaaSConfig = Depends(get_cfg),
                      conn=Depends(get_conn)):
        params = request.query_params
        if params.get("error"):
            return _fail(request, cfg_, "google_error")

        txn = session.read_oauth_txn(request, cfg_.session_secret, cfg_.secure_cookies)
        returned_state = params.get("state", "")
        # Validate state BEFORE touching the code (defeats login-CSRF / token replay).
        if not txn or not returned_state or returned_state != txn.get("state"):
            return _fail(request, cfg_, "state")

        code = params.get("code")
        if not code:
            return _fail(request, cfg_, "no_code")

        try:
            identity = google_oauth.fetch_identity(
                cfg_, code=code, code_verifier=txn["verifier"], expected_nonce=txn["nonce"],
            )
        except google_oauth.OAuthError:
            return _fail(request, cfg_, "exchange")

        user = db.upsert_user_by_google(conn, **identity)
        resp = RedirectResponse("/dashboard", status_code=302)
        session.set_session(resp, cfg_.session_secret, cfg_.secure_cookies, user.id)
        session.set_flash(resp, cfg_.session_secret, cfg_.secure_cookies, "signed_in")
        session.clear_oauth_txn(resp, cfg_.secure_cookies)
        return resp

    @app.post("/auth/logout", dependencies=[Depends(require_csrf)])
    def auth_logout(cfg_: SaaSConfig = Depends(get_cfg)):
        resp = RedirectResponse("/login", status_code=302)
        session.clear_session(resp, cfg_.secure_cookies)
        return resp

    # --- api -----------------------------------------------------------------

    @app.get("/me")
    def me(user: db.User = Depends(require_user)):
        return {"user_id": user.id, "email": user.email,
                "display_name": user.display_name, "plan": user.plan}

    @app.get("/api/oauth-credentials/{cred_id}")
    def get_oauth_credential(cred_id: str, user: db.User = Depends(require_user),
                             conn=Depends(get_conn)):
        """Tenant-scoped fetch. A credential owned by another user → 404, never 403."""
        with tenant_scope(conn, user.id) as scope:
            row = scope.fetch_by_id("oauth_credentials", cred_id)
        if row is None:
            raise HTTPException(status_code=404, detail="not found")
        # Never return token material — only safe metadata.
        return {"id": row["id"], "provider": row["provider"],
                "gmail_scope_granted": bool(row["gmail_scope_granted"])}

    @app.get("/healthz", response_class=PlainTextResponse)
    def healthz():
        return "ok"

    @app.get("/health")
    def health(request: Request):
        """Readiness probe. 503 → UptimeRobot pages. Four things make it 503: the worker is
        stale; it has never finished a cycle long after this server started; it is blind
        (onlinejobs.ph answered nothing for DEADMAN_THRESHOLD cycles in a row); or this is
        production and the worker is running without an AI credential it was not told to do
        without, so every letter goes out as the user's own unchanged message.

        A worker that has never recorded a cycle is 'starting' (200) for the first
        worker_interval x _HEALTH_STALE_FACTOR seconds, so a fresh deploy doesn't page before
        the first poll completes, then 'never_ran' (503).
        """
        from datetime import datetime, timezone
        cfg_ = request.app.state.cfg
        conn = db.connect(cfg_.db_path)
        try:
            conn.execute("SELECT 1").fetchone()
            last = db.get_worker_meta(conn, "last_cycle_at")
            blind = db.get_worker_meta(conn, "blind_cycles")
            ai_state = db.get_worker_meta(conn, "ai_state")
        finally:
            conn.close()

        worker_state, stale = "starting", False
        if not last:
            up = time.monotonic() - request.app.state.started_at
            if up > cfg_.worker_interval * _HEALTH_STALE_FACTOR:
                worker_state, stale = "never_ran", True
        else:
            try:
                age = (datetime.now(timezone.utc)
                       - datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
                       ).total_seconds()
                stale = age > cfg_.worker_interval * _HEALTH_STALE_FACTOR
                worker_state = "stale" if stale else "ok"
            except ValueError:
                # Unparseable timestamp = something corrupted it → degraded, not "ok".
                worker_state, stale = "unknown", True

        try:
            blind_n = int(blind or 0)
        except ValueError:
            blind_n = DEADMAN_THRESHOLD   # corrupted → degraded, never a 500
        is_blind = blind_n >= DEADMAN_THRESHOLD
        # The worker's own record wins: it writes the letters, and on Oracle the web and the
        # worker restart separately. Before the worker has started, fall back to this process.
        if ai_state is None:
            ai_state = ("on" if cfg_.ai_configured else "off_ok" if cfg_.ai_off_ok else "off")
        ai_missing = cfg_.is_production and ai_state == "off"
        degraded = stale or is_blind or ai_missing
        return JSONResponse(
            {"status": "degraded" if degraded else "ok", "db": "ok", "worker": worker_state,
             "last_cycle_at": last, "blind_cycles": blind_n,
             "polling": "blind" if is_blind else "ok",
             "ai": "on" if ai_state == "on" else "off"},
            status_code=503 if degraded else 200,
        )

    # --- onboarding wizard ---------------------------------------------------

    @app.get("/onboarding")
    def onboarding_root(user: db.User = Depends(require_user_or_login), conn=Depends(get_conn)):
        step = onboarding.next_step(conn, user.id)
        if step == "done":
            return RedirectResponse("/dashboard", status_code=302)
        return RedirectResponse(f"/onboarding/{step}", status_code=302)

    def _connect_gmail_ctx(user: db.User, conn, gmail_error: str | None) -> dict:
        """Step 1 context, shared by the connect page and the gmail-callback 400 retry page."""
        return {
            "user": user, "gmail_connected": db.gmail_connected(conn, user.id),
            "csrf_token": csrf_for(user),
            "activated": _is_activated(db.get_profile(conn, user.id)),
            "gmail_error": gmail_error,
        }

    @app.get("/onboarding/connect_gmail", response_class=HTMLResponse)
    def onboarding_connect_gmail(request: Request, user: db.User = Depends(require_user_or_login),
                                 conn=Depends(get_conn)):
        return _journey_page(request, "onboarding_connect_gmail.html",
                             _connect_gmail_ctx(user, conn, _gmail_error_flag(request)),
                             conn, user, own_gmail_alert=True)

    @app.get("/onboarding/profile", response_class=HTMLResponse)
    def onboarding_profile_form(request: Request, user: db.User = Depends(require_user_or_login),
                                conn=Depends(get_conn)):
        profile = db.get_profile(conn, user.id)
        return _journey_page(request, "onboarding_profile.html", {
            "user": user, "profile": profile,
            "default_name": (profile.full_name if profile else "") or _prefill_name(
                user.display_name),
            "csrf_token": csrf_for(user), "activated": _is_activated(profile),
            "form_error": _profile_form_error(request),
            "over_cap_fields": _over_cap_fields(profile),
            "gmail_connected": db.gmail_connected(conn, user.id),
            "gmail_error": _gmail_error_flag(request),
        }, conn, user)

    @app.post("/onboarding/profile", dependencies=[Depends(require_csrf)])
    def onboarding_profile_save(
        user: db.User = Depends(require_user), conn=Depends(get_conn),
        full_name: str = Form(""), job_type: str = Form(""),
        standard_subject: str = Form(""), standard_message: str = Form(""),
    ):
        fields = {"full_name": full_name.strip(), "job_type": job_type.strip(),
                  "standard_subject": standard_subject.strip(),
                  "standard_message": standard_message.strip()}
        error = _profile_error_token(fields)
        if error is not None:       # a fixed token, never the submitted text; nothing saved
            return RedirectResponse(f"/onboarding/profile?error={error}", status_code=302)
        saved = db.upsert_profile(conn, user.id, **fields)
        # An activated user only came to edit their details: send them home, where the
        # "Your details" card is the confirmation. First-timers continue to Step 3.
        where = "/dashboard" if _is_activated(saved) else "/onboarding/keywords"
        return RedirectResponse(where, status_code=302)

    @app.get("/onboarding/keywords", response_class=HTMLResponse)
    def onboarding_keywords_page(request: Request, user: db.User = Depends(require_user_or_login),
                                 conn=Depends(get_conn)):
        profile = db.get_profile(conn, user.id)
        if profile is None or not profile.is_complete:
            return RedirectResponse("/onboarding/profile", status_code=302)
        return _journey_page(request, "onboarding_keywords.html", {
            "user": user, "keywords": db.list_keywords(conn, user.id),
            "csrf_token": csrf_for(user), "activated": _is_activated(profile),
        }, conn, user)

    @app.post("/onboarding/keywords", dependencies=[Depends(require_csrf)])
    def onboarding_keywords_add(user: db.User = Depends(require_user), conn=Depends(get_conn),
                                keyword: str = Form("")):
        # Over either cap is silently ignored, like a blank or duplicate (the list is the
        # feedback). The count cap bounds each worker cycle, which searches once per keyword.
        if (not _too_long(keyword.strip(), _KEYWORD_MAX_LEN)
                and len(db.list_keywords(conn, user.id)) < _KEYWORD_MAX_COUNT):
            db.add_keyword(conn, user.id, keyword)
        return RedirectResponse("/onboarding/keywords", status_code=302)

    @app.post("/onboarding/keywords/{keyword_id}/delete", dependencies=[Depends(require_csrf)])
    def onboarding_keywords_delete(keyword_id: str, user: db.User = Depends(require_user),
                                   conn=Depends(get_conn)):
        db.delete_keyword(conn, user.id, keyword_id)
        return RedirectResponse("/onboarding/keywords", status_code=302)

    @app.get("/onboarding/preview", response_class=HTMLResponse)
    def onboarding_preview_page(request: Request, user: db.User = Depends(require_user_or_login),
                                conn=Depends(get_conn)):
        profile = db.get_profile(conn, user.id)
        if profile is None or not profile.is_complete:
            return RedirectResponse("/onboarding/profile", status_code=302)
        if not db.list_keywords(conn, user.id):
            return RedirectResponse("/onboarding/keywords", status_code=302)
        pv = preview.build_preview(
            full_name=profile.full_name, job_type=profile.job_type,
            standard_subject=profile.standard_subject, standard_message=profile.standard_message,
        )
        return _journey_page(request, "onboarding_preview.html", {
            "user": user, "preview": pv,
            "gmail_connected": db.gmail_connected(conn, user.id),
            "csrf_token": csrf_for(user), "activated": _is_activated(profile),
            # Step 4's success alert drops data-arrive-gmail on ?gmail_error=scope (M-11),
            # which the template can only know if the route passes the flag.
            "gmail_error": _gmail_error_flag(request),
        }, conn, user)

    @app.post("/onboarding/activate", dependencies=[Depends(require_csrf)])
    def onboarding_activate(user: db.User = Depends(require_user), conn=Depends(get_conn)):
        profile = db.get_profile(conn, user.id)
        if profile is None or not profile.is_complete or not db.list_keywords(conn, user.id):
            return RedirectResponse("/onboarding", status_code=302)
        db.set_activated(conn, user.id)
        return RedirectResponse("/dashboard", status_code=302)

    # --- connect / disconnect Gmail (incremental gmail.send authorization) ----

    @app.get("/auth/connect-gmail")
    def connect_gmail(cfg_: SaaSConfig = Depends(get_cfg),
                      user: db.User = Depends(require_user_or_login)):
        if not cfg_.google_client_id:
            raise HTTPException(status_code=503, detail="Google is not configured")
        state = google_oauth.make_state()
        verifier, challenge = google_oauth.make_pkce()
        url = google_oauth.build_connect_gmail_url(cfg_, state=state, code_challenge=challenge)
        resp = RedirectResponse(url, status_code=302)
        session.set_oauth_txn(resp, cfg_.session_secret, cfg_.secure_cookies,
                              state=state, nonce="n/a", verifier=verifier)
        return resp

    @app.get("/auth/gmail-callback")
    def gmail_callback(request: Request, cfg_: SaaSConfig = Depends(get_cfg),
                       user: db.User = Depends(require_user_or_login), conn=Depends(get_conn)):
        params = request.query_params
        if params.get("error"):
            return _gmail_retry(request, cfg_, user, conn, "google_error")
        txn = session.read_oauth_txn(request, cfg_.session_secret, cfg_.secure_cookies)
        returned_state = params.get("state", "")
        if not txn or not returned_state or returned_state != txn.get("state"):
            return _gmail_retry(request, cfg_, user, conn, "state")
        code = params.get("code")
        if not code:
            return _gmail_retry(request, cfg_, user, conn, "no_code")
        try:
            refresh_token = google_oauth.exchange_code_for_gmail(
                cfg_, code=code, code_verifier=txn["verifier"])
        except google_oauth.GmailScopeError as exc:     # BEFORE the generic OAuthError clause
            return _gmail_scope_missing(cfg_, user, conn, exc)
        except google_oauth.OAuthError:
            return _gmail_retry(request, cfg_, user, conn, "exchange")
        try:
            db.store_gmail_credential(conn, user.id, refresh_token=refresh_token,
                                      master_key=crypto.load_master_key())
        except crypto.CryptoError:
            return _gmail_retry(request, cfg_, user, conn, "crypto")
        reconnect.forget(conn, user.id)   # back on Gmail: the next expiry is news again (B6)
        resp = RedirectResponse("/onboarding", status_code=302)
        session.set_flash(resp, cfg_.session_secret, cfg_.secure_cookies, "gmail_connected")
        session.clear_oauth_txn(resp, cfg_.secure_cookies)
        return resp

    def _gmail_retry(request: Request, cfg_: SaaSConfig, user: db.User, conn,
                     reason: str) -> HTMLResponse:
        # Every gmail-callback failure shows the SAME friendly Step 1 retry page (still 400,
        # txn cleared, nothing stored). The reason is logged server-side only, so the page
        # is no oracle that tells bad-state from missing-code from exchange failure.
        log.event(_LOG, "gmail_connect_failed", level=logging.WARNING, user_id=user.id,
                  reason=reason)
        resp = _TEMPLATES.TemplateResponse(request, "onboarding_connect_gmail.html",
                                           _connect_gmail_ctx(user, conn, "failed"),
                                           status_code=400)
        session.clear_oauth_txn(resp, cfg_.secure_cookies)
        return resp

    def _gmail_scope_missing(cfg_: SaaSConfig, user: db.User, conn,
                             exc: google_oauth.GmailScopeError) -> RedirectResponse:
        # Consent finished but "Send email on your behalf" was left unticked. Reachable only
        # after valid state + PKCE + code exchange, so it reveals nothing the generic page
        # hides. Nothing is stored and an earlier working grant is kept. The page shows the
        # "tick the box" note from the exact flag; scope names are public, safe to log.
        log.event(_LOG, "gmail_scope_missing", level=logging.WARNING, user_id=user.id,
                  detail=str(exc)[:300])
        where = ("/dashboard" if _is_activated(db.get_profile(conn, user.id))
                 else "/onboarding/connect_gmail")
        resp = RedirectResponse(f"{where}?gmail_error=scope", status_code=302)
        session.clear_oauth_txn(resp, cfg_.secure_cookies)
        return resp

    @app.post("/auth/disconnect-gmail", dependencies=[Depends(require_csrf)])
    def disconnect_gmail(user: db.User = Depends(require_user), conn=Depends(get_conn)):
        # First, before the revoke: a worker send in flight fails on it exactly like an expiry,
        # and this mark is what keeps the "your connection ended" email from going out (B6).
        reconnect.disconnected_on_purpose(conn, user.id, db.gmail_connected_at(conn, user.id))
        try:
            token = db.get_gmail_refresh_token(conn, user.id, crypto.load_master_key())
            if token:
                google_oauth.revoke_token(token)
        except crypto.CryptoError:
            pass  # still clear locally even if we cannot decrypt to revoke
        db.clear_gmail_credential(conn, user.id)
        return RedirectResponse("/dashboard", status_code=302)

    def _fail(request: Request, cfg_: SaaSConfig, reason: str) -> HTMLResponse:
        # D8: every failure mode shows the SAME "Sign-in didn't finish" page (still 400, now
        # HTML), so the page is no oracle that tells bad-state from missing-code from
        # verify-failure. The page never reads the session or the query, so it is the same
        # bytes for everyone. The reason is logged server-side only. Always clears the txn.
        log.event(_LOG, "signin_failed", level=logging.WARNING, reason=reason)
        resp = _TEMPLATES.TemplateResponse(request, "signin_failed.html", {}, status_code=400)
        session.clear_oauth_txn(resp, cfg_.secure_cookies)
        return resp

    return app


def __getattr__(name: str):
    """Lazily build the ASGI app on first attribute access (PEP 562).

    Lets uvicorn target ``applyfirst.saas.app:app`` (which loads config from the
    environment) without forcing config to load merely on ``import`` — so tests can
    ``from applyfirst.saas.app import create_app`` and pass their own config.
    """
    if name == "app":
        # This is the production entry (uvicorn), so it is where web logging is switched on.
        # Tests build their own app through create_app and keep pytest's log capture intact.
        cfg = load_saas_config()
        log.configure(cfg.log_json, cfg.log_level)
        return create_app(cfg)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
