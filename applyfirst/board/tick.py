"""The Job board's work inside the V1 loop: V1 cards, alert reading, messages, No reply, digest.

Every step runs in its own try/except and logs ``board_tick_failed`` with the step name, so a
board problem never stops a V1 cycle or a V1 email. The tick runs while V1 is switched off too;
only V1's own cards and emails stop then (decision 13).
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from applyfirst import log
from applyfirst.board import store
from applyfirst.board.alerts import AlertResult, fetch_alert_jobs
from applyfirst.models import RawJob
from applyfirst.notify.compose import build_board_digest

_LOG = log.get_logger("board.tick")

ALERT_EVERY = timedelta(minutes=30)
MESSAGES_PER_TICK = 5
DIGEST_HOUR = 8
DIGEST_LAST_HOUR = 12   # a digest that could not be sent by noon is dropped for the day
V1_SOURCE = "onlinejobs.ph"


@dataclass(frozen=True, slots=True)
class ImapSettings:
    host: str
    user: str
    password: str


@dataclass(slots=True)
class TickResult:
    alerts: AlertResult | None = None
    written: int = 0
    failed: int = 0
    no_reply: int = 0
    digest_sent: bool = False


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _field(row, key: str):
    try:
        return row[key]
    except (KeyError, IndexError, TypeError):
        return None


class V1Board:
    """What V1's pipeline calls after an email has gone out. Never raises."""

    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], datetime] = _utcnow) -> None:
        self.conn = conn
        self.clock = clock

    def add_v1_job(self, row, tailored_row) -> None:
        try:
            if _field(row, "source") != V1_SOURCE or not _field(row, "external_id"):
                return
            subject = _field(tailored_row, "application_subject")
            message = _field(tailored_row, "cover_letter")
            card_id, created = store.add_card(
                self.conn, site="onlinejobs", site_job_id=str(row["external_id"]),
                url=row["url"], title=row["title"], employer=_field(row, "employer"),
                pay_text=_field(row, "salary_text"), column="to_apply", source="v1",
                job_text=_field(row, "raw_description"), subject=subject, message=message,
                message_state="ready" if message else "queued", now=self.clock())
            if not created:
                store.add_message_if_missing(self.conn, card_id, subject, message)
        except Exception as exc:
            log.event(_LOG, "board_card_failed", level=logging.WARNING,
                      error=type(exc).__name__)


def onlinejobs_text_fetcher(source) -> Callable[[str], str]:
    """Job text for a pasted onlinejobs.ph link, through V1's existing source."""
    def fetch(url: str) -> str:
        raw = RawJob(source=V1_SOURCE, external_id="", url=url, title="")
        return source.fetch_detail(raw).description or ""
    return fetch


def _step(name: str, fn, *args, default=None):
    try:
        return fn(*args)
    except Exception as exc:
        log.event(_LOG, "board_tick_failed", level=logging.WARNING, step=name,
                  error=type(exc).__name__)
        return default


def _alerts_due(conn, now: datetime) -> bool:
    last = store.parse_ts(store.meta_get(conn, "alerts_last_check_at"))
    return last is None or now - last >= ALERT_EVERY


def _write_one(conn, card, engine, profile, fetch_text) -> bool:
    text = card["job_text"] or ""
    if not text and card["site"] == "onlinejobs" and fetch_text is not None:
        text = (fetch_text(card["url"]) or "").strip()
        if text:
            store.set_job_text(conn, card["id"], text)
    if not text:
        store.mark_failed(conn, card["id"])
        return False
    res = engine.build(text, profile)
    if not res.ai_available or not res.package.cover_letter:
        store.mark_failed(conn, card["id"])
        return False
    store.save_message(conn, card["id"], res.package.application_subject,
                       res.package.cover_letter)
    return True


def _write_messages(conn, engine, profile, fetch_text, result: TickResult) -> None:
    if engine is None or profile is None:
        return   # cards stay queued until V1 has its engine and profile
    for card in store.claim_queued(conn, MESSAGES_PER_TICK):
        try:
            ok = _write_one(conn, card, engine, profile, fetch_text)
        except Exception as exc:
            ok = False
            log.event(_LOG, "board_message_failed", level=logging.WARNING, card_id=card["id"],
                      error=type(exc).__name__)
            _step("mark_failed", store.mark_failed, conn, card["id"])
        if ok:
            result.written += 1
        else:
            result.failed += 1


def _digest(conn, now: datetime, notifier, board_url: str) -> bool:
    """One email a day at the first tick at or after 08:00 PH, only with news to tell."""
    local = now.astimezone(store.PH)
    today = local.date().isoformat()
    if local.hour < DIGEST_HOUR or store.meta_get(conn, "digest_done_date") == today:
        return False
    if local.hour >= DIGEST_LAST_HOUR or notifier is None:
        store.meta_set(conn, "digest_done_date", today)
        return False
    new_count = store.count_new(conn)
    interviews = [{"title": r["title"], "employer": r["employer"],
                   "time_text": store.ph_text(store.parse_ts(r["interview_at"]), now)}
                  for r in store.interviews_on(conn, local.date())]
    if not new_count and not interviews:
        store.meta_set(conn, "digest_done_date", today)
        return False
    subject, text, html = build_board_digest(new_count, interviews, board_url)
    try:
        notifier.send(subject, text, html, None)
    except Exception as exc:
        log.event(_LOG, "board_digest_failed", level=logging.WARNING, error=type(exc).__name__)
        return False
    store.meta_set(conn, "digest_done_date", today)
    log.event(_LOG, "board_digest_sent", new=new_count, interviews=len(interviews))
    return True


def run_tick(conn: sqlite3.Connection, *, now: datetime, engine, profile, notifier,
             board_url: str, imap: ImapSettings | None, title_words: list[str] | None,
             fetch_onlinejobs_text: Callable[[str], str] | None) -> TickResult:
    """One pass of board work. Never raises into the V1 loop."""
    result = TickResult()
    if imap is not None and _step("alerts_due", _alerts_due, conn, now, default=False):
        result.alerts = _step("alerts", lambda: fetch_alert_jobs(
            imap.host, imap.user, imap.password, conn, now=now, title_words=title_words))
    _step("messages", _write_messages, conn, engine, profile, fetch_onlinejobs_text, result)
    result.no_reply = _step("no_reply", store.sweep_no_reply, conn, now, default=0)
    result.digest_sent = bool(_step("digest", _digest, conn, now, notifier, board_url))
    return result
