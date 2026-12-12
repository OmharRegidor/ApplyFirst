"""The owner's Job board at /owner/board (owner-only, 404 for everyone else).

Same shape as /owner/v1 in app.py: the owner check runs before anything else, every form POST
needs the CSRF token, and every action is a 303 back to the same column at the next card. The
JSON endpoints are for the owner's Chrome extension and is guarded by a board token instead of
the session. Agad never calls Gemini, IMAP or a job site here; the V1 loop does that work.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from typing import Callable

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from applyfirst import log
from applyfirst.board import store
from applyfirst.board.links import SITE_LABELS, parse_job_link
from applyfirst.notify.compose import build_apply_link

_LOG = log.get_logger("saas.board")

FLASHES = ("added", "exists", "approved", "skipped", "restored", "moved", "saved",
           "text_saved", "retry")
EXTENSION_SITES = ("linkedin", "indeed", "jobstreet")
PAY_MAX = 80
TEXT_MIN, TEXT_MAX = 50, 20000
API_BODY_MAX = 64 * 1024
ADD_VALUE_MAX = 2100
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^\d{2}:\d{2}$")
_SLUG_TITLE = re.compile(r"/jobseekers/job/(.+)-\d+/?$")


# --- view building -------------------------------------------------------------------------

def _applied_text(moment: datetime, now: datetime) -> str:
    """'Applied 9 Dec' in Philippine time; the year is added only when it is not this year."""
    t = moment.astimezone(store.PH)
    year = "" if t.year == now.astimezone(store.PH).year else f" {t.year}"
    return f"Applied {t.day} {store.MONTHS[t.month - 1]}{year}"


def card_view(row, now: datetime) -> dict:
    """One CardView for the template. Every link is rebuilt from a parsed, allowlisted url."""
    link = parse_job_link(row["url"])
    href = link.url if link else ""
    ready = row["message_state"] == "ready"
    apply_href = href
    if link and row["site"] == "onlinejobs" and ready:
        apply_href = build_apply_link(href, row["message_subject"], row["message_body"])
    interview = store.parse_ts(row["interview_at"])
    local = interview.astimezone(store.PH) if interview else None
    applied = store.parse_ts(row["applied_at"])
    return {
        "id": row["id"], "title": row["title"], "employer": row["employer"],
        "site": row["site"], "site_label": SITE_LABELS.get(row["site"], row["site"]),
        "href": href, "apply_href": apply_href, "col": row["column_key"],
        "message_state": row["message_state"],
        "message_subject": row["message_subject"] if ready else None,
        "message_body": row["message_body"] if ready else None,
        "has_job_text": bool(row["job_text"]),
        "pay_text": row["pay_text"], "pay_offered": row["pay_offered"],
        "interview_text": store.ph_text(interview, now) if interview else None,
        "interview_date": local.strftime("%Y-%m-%d") if local else "",
        "interview_time": local.strftime("%H:%M") if local else "",
        "applied_text": _applied_text(applied, now) if applied else None,
    }


def _default_col(counts: dict[str, int]) -> str:
    return "new" if counts["new"] else "to_apply"


def board_context(conn, request: Request, now: datetime, col: str | None = None) -> dict:
    """Everything owner_board.html renders except user, csrf_token and the add/token extras.

    ``col`` (the posted ``back``) wins over the query, so a form re-render keeps its column."""
    q = request.query_params
    counts = store.counts(conn)
    want = col or q.get("col")
    col = want if want in store.BOARD_COLUMNS else _default_col(counts)
    show_all = q.get("all") if q.get("all") in store.BOARD_COLUMNS else None
    columns = []
    for key in store.BOARD_COLUMNS:
        rows = store.list_column(conn, key, None if key == show_all else store.LIST_LIMIT)
        columns.append({"key": key, "label": store.COLUMN_LABELS[key], "count": counts[key],
                        "cards": [card_view(r, now) for r in rows],
                        "more": max(0, counts[key] - len(rows))})
    failing = store.parse_ts(store.meta_get(conn, "alerts_failing_since"))
    last_check = store.parse_ts(store.meta_get(conn, "alerts_last_check_at"))
    return {
        "active_col": col, "columns": columns,
        "skipped": [card_view(r, now) for r in store.list_column(conn, "skipped")],
        "skipped_count": counts["skipped"],
        "upcoming": [card_view(r, now) for r in store.upcoming_interviews(conn, now)],
        "flash": q.get("done") if q.get("done") in FLASHES else None,
        "add_error": None, "add_value": "", "details_error": None,
        "alerts_problem_since": store.ph_text(failing, now) if failing else None,
        "next_check": store.ph_clock(last_check + timedelta(minutes=30)) if last_check else None,
        "ext_token": None, "ext_connected": store.has_ext_token(conn),
        "column_choices": [(k, store.COLUMN_LABELS[k]) for k in store.BOARD_COLUMNS],
    }


# --- small helpers -------------------------------------------------------------------------

def _back(value: str) -> str:
    return value if value in store.ALL_COLUMNS else "to_apply"


def _next_id(conn, card_id: int, back: str) -> int | None:
    """The card after this one in ``back`` before the change, else the one before it."""
    ids = [r["id"] for r in store.list_column(conn, back, None)]
    if card_id not in ids:
        return None
    i = ids.index(card_id)
    if i + 1 < len(ids):
        return ids[i + 1]
    return ids[i - 1] if i > 0 else None


def _redirect(col: str, flash: str, card_id: int | None) -> RedirectResponse:
    frag = f"#card-{card_id}" if card_id else ""
    return RedirectResponse(f"/owner/board?col={col}&done={flash}{frag}", status_code=303)


def _pasted_title(link) -> str:
    if link.site == "onlinejobs":
        match = _SLUG_TITLE.search(link.url.split("?", 1)[0])
        if match:
            return match.group(1).replace("-", " ").strip()[:200] or "onlinejobs.ph job"
    return f"{SITE_LABELS[link.site]} job {link.site_job_id}"


def _interview_utc(day: str, clock: str) -> str | None:
    """Both empty clears the interview; both valid is PH local time, stored in UTC.

    Raises ValueError with a message the owner reads next to the Details fields."""
    day, clock = day.strip(), clock.strip()
    if not day and not clock:
        return None
    if not (_DATE.match(day) and _TIME.match(clock)):
        raise ValueError("Add both a date and a time, or leave both empty.")
    try:
        local = datetime.strptime(f"{day} {clock}", "%Y-%m-%d %H:%M").replace(tzinfo=store.PH)
    except ValueError:
        raise ValueError("That date or time is not valid.") from None
    return store.ts(local)


def _bearer(request: Request) -> str | None:
    scheme, _, token = (request.headers.get("authorization") or "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


# --- routes --------------------------------------------------------------------------------

def is_board_owner(cfg, user) -> bool:
    """The board is on and this is the owner's account (email compared without case)."""
    return bool(user and cfg.board_owner_ready
                and user.email.strip().lower() == cfg.v1_owner_email.strip().lower())


def register_board_routes(app: FastAPI, cfg, *, current_user, require_user, require_csrf,
                          csrf_for: Callable, get_conn, utcnow: Callable[[], datetime],
                          templates) -> None:

    def board_owner(user=Depends(current_user)):
        """Runs before the CSRF check, so a signed-out or other visitor always gets 404."""
        if not is_board_owner(cfg, user):
            raise HTTPException(status_code=404)
        return user

    guarded = [Depends(board_owner), Depends(require_csrf)]

    def render(request: Request, conn, user, status: int = 200, col: str | None = None,
               **extra) -> HTMLResponse:
        now = utcnow()
        store.sweep_no_reply(conn, now)
        ctx = board_context(conn, request, now, col)
        ctx.update(user=user, csrf_token=csrf_for(user), **extra)
        resp = templates.TemplateResponse(request, "owner_board.html", ctx, status_code=status)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def card_or_404(conn, card_id: int):
        row = store.get_card(conn, card_id)
        if row is None:
            raise HTTPException(status_code=404)
        return row

    def act(conn, card_id: int, back: str, flash: str, change) -> RedirectResponse:
        card_or_404(conn, card_id)
        back = _back(back)
        nxt = _next_id(conn, card_id, back)
        change()
        log.event(_LOG, "board_card_action", action=flash, card_id=card_id)
        return _redirect(back, flash, nxt)

    @app.get("/owner/board", response_class=HTMLResponse)
    def board_page(request: Request, user=Depends(board_owner), conn=Depends(get_conn)):
        return render(request, conn, user)

    @app.post("/owner/board/add", dependencies=guarded)
    def board_add(request: Request, url: str = Form(""), back: str = Form(""),
                  user=Depends(require_user), conn=Depends(get_conn)):
        link = parse_job_link(url)
        if link is None:
            return render(request, conn, user, 400, col=back, add_error="link",
                          add_value=url[:ADD_VALUE_MAX])
        existing = store.find_card(conn, link.site, link.site_job_id)
        if existing is not None:
            return _redirect(existing["column_key"], "exists", existing["id"])
        state = "queued" if link.site == "onlinejobs" else "needs_text"
        card_id, _ = store.add_card(conn, site=link.site, site_job_id=link.site_job_id,
                                    url=link.url, title=_pasted_title(link), column="to_apply",
                                    source="paste", message_state=state, now=utcnow())
        log.event(_LOG, "board_card_added", card_id=card_id, site=link.site)
        return _redirect("to_apply", "added", card_id)

    @app.post("/owner/board/cards/{card_id}/approve", dependencies=guarded)
    def board_approve(card_id: int, back: str = Form(""), user=Depends(require_user),
                      conn=Depends(get_conn)):
        return act(conn, card_id, back, "approved",
                   lambda: store.approve(conn, card_id, utcnow()))

    @app.post("/owner/board/cards/{card_id}/skip", dependencies=guarded)
    def board_skip(card_id: int, back: str = Form(""), user=Depends(require_user),
                   conn=Depends(get_conn)):
        return act(conn, card_id, back, "skipped", lambda: store.skip(conn, card_id, utcnow()))

    @app.post("/owner/board/cards/{card_id}/restore", dependencies=guarded)
    def board_restore(card_id: int, back: str = Form(""), user=Depends(require_user),
                      conn=Depends(get_conn)):
        return act(conn, card_id, back, "restored",
                   lambda: store.restore(conn, card_id, utcnow()))

    @app.post("/owner/board/cards/{card_id}/move", dependencies=guarded)
    def board_move(card_id: int, column: str = Form(""), back: str = Form(""),
                   user=Depends(require_user), conn=Depends(get_conn)):
        if column not in store.BOARD_COLUMNS:
            raise HTTPException(status_code=400, detail="unknown column")
        return act(conn, card_id, back, "moved",
                   lambda: store.move(conn, card_id, column, utcnow()))

    @app.post("/owner/board/cards/{card_id}/details", dependencies=guarded)
    def board_details(request: Request, card_id: int, interview_date: str = Form(""),
                      interview_time: str = Form(""), pay_offered: str = Form(""),
                      back: str = Form(""), user=Depends(require_user), conn=Depends(get_conn)):
        card_or_404(conn, card_id)
        pay = pay_offered.strip()
        try:
            when = _interview_utc(interview_date, interview_time)
            if len(pay) > PAY_MAX:
                raise ValueError(f"Pay offered can be up to {PAY_MAX} characters.")
        except ValueError as err:
            return render(request, conn, user, 400, col=back,
                          details_error={"card_id": card_id, "message": str(err)})
        store.set_details(conn, card_id, when, pay or None)
        return _redirect(_back(back), "saved", card_id)

    @app.post("/owner/board/cards/{card_id}/text", dependencies=guarded)
    def board_text(card_id: int, job_text: str = Form(""), back: str = Form(""),
                   user=Depends(require_user), conn=Depends(get_conn)):
        text = job_text.strip()
        if not TEXT_MIN <= len(text) <= TEXT_MAX:
            raise HTTPException(status_code=400,
                                detail=f"job text must be {TEXT_MIN} to {TEXT_MAX} characters")
        card_or_404(conn, card_id)
        store.set_job_text(conn, card_id, text)
        return _redirect(_back(back), "text_saved", card_id)

    @app.post("/owner/board/cards/{card_id}/retry", dependencies=guarded)
    def board_retry(card_id: int, back: str = Form(""), user=Depends(require_user),
                    conn=Depends(get_conn)):
        card_or_404(conn, card_id)
        store.retry(conn, card_id)
        return _redirect(_back(back), "retry", card_id)

    @app.post("/owner/board/token", dependencies=guarded)
    def board_token(request: Request, user=Depends(require_user), conn=Depends(get_conn)):
        token = store.set_ext_token(conn)
        log.event(_LOG, "board_token_made")
        return render(request, conn, user, ext_token=token)

    async def api_card(request: Request, conn, *fields: str):
        """Token check, size cap and JSON body shared by the extension endpoints.

        Returns (card, link, data) for a LinkedIn, Indeed or JobStreet job already on the board.
        Every refusal that could tell a stranger something is the same 404."""
        if not cfg.board_owner_ready or not store.check_ext_token(conn, _bearer(request)):
            raise HTTPException(status_code=404)
        declared = request.headers.get("content-length") or "0"
        if not declared.isdigit() or int(declared) > API_BODY_MAX:
            raise HTTPException(status_code=413)
        body = bytearray()
        async for chunk in request.stream():   # stop early: a chunked body has no Content-Length
            body += chunk
            if len(body) > API_BODY_MAX:
                raise HTTPException(status_code=413)
        try:
            data = json.loads(bytes(body))
        except (ValueError, UnicodeDecodeError):
            raise HTTPException(status_code=400, detail="body must be JSON")
        if not (isinstance(data, dict) and all(isinstance(data.get(f), str)
                                               for f in ("url",) + fields)):
            raise HTTPException(status_code=400, detail="url" + "".join(
                f" and {f}" for f in fields) + " are needed")
        link = parse_job_link(data["url"])
        card = (store.find_card(conn, link.site, link.site_job_id)
                if link and link.site in EXTENSION_SITES else None)
        if card is None:
            raise HTTPException(status_code=404)
        return card, link, data

    @app.post("/owner/board/api/job-text")
    async def board_api_job_text(request: Request, conn=Depends(get_conn)):
        card, link, data = await api_card(request, conn, "text")
        text = data["text"].strip()
        if len(text) < TEXT_MIN:
            raise HTTPException(status_code=400, detail="job text is too short")
        if len(text) > TEXT_MAX:
            raise HTTPException(status_code=413)
        store.set_job_text(conn, card["id"], text, only_if_empty=True)
        log.event(_LOG, "board_job_text", level=logging.INFO, card_id=card["id"],
                  site=link.site)
        return Response(status_code=204)

    @app.post("/owner/board/api/message")
    async def board_api_message(request: Request, conn=Depends(get_conn)):
        """The ready message for an approved job, so the extension can put it in the form."""
        card, _, _ = await api_card(request, conn)
        if card["column_key"] != "to_apply" or card["message_state"] != "ready":
            raise HTTPException(status_code=404)
        resp = JSONResponse({"message": card["message_body"] or ""})
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.post("/owner/board/api/applied")
    async def board_api_applied(request: Request, conn=Depends(get_conn)):
        """The site showed its sent screen: a New or To apply card moves to Applied."""
        card, link, _ = await api_card(request, conn)
        if card["column_key"] in ("new", "to_apply"):
            store.move(conn, card["id"], "applied", utcnow())
            log.event(_LOG, "board_auto_applied", level=logging.INFO, card_id=card["id"],
                      site=link.site)
        return Response(status_code=204)
