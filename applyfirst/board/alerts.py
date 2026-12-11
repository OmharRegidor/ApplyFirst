"""Read LinkedIn, Indeed and JobStreet job alert emails from the owner's Gmail into New.

The inbox is opened read-only and every message is fetched with BODY.PEEK[], so nothing is
marked read, moved or deleted. Jobs are found by link pattern (``links.parse_job_link``), not
by email layout, so a layout change on a site does not break the reader. A failed check is
logged without secrets or mail content and the next check is the retry.

    python -m applyfirst.board.alerts --dry-run    # counts per site, writes nothing
"""

from __future__ import annotations

import argparse
import email
import imaplib
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import Message
from email.policy import default as default_policy
from email.utils import parseaddr
from html.parser import HTMLParser

from applyfirst import log
from applyfirst.board import store
from applyfirst.board.links import parse_job_link
from applyfirst.pipeline import title_matches

_LOG = log.get_logger("board.alerts")

# Sender domain -> the site whose job links that sender's mail is trusted for.
SENDER_SITES = {"linkedin.com": "linkedin", "indeed.com": "indeed", "jobstreet.com": "jobstreet",
                "jobstreet.com.ph": "jobstreet"}
FIRST_LOOKBACK_DAYS = 2
_GENERIC = re.compile(r"^(view( job| all| more)?|apply( now)?|see (all|more).*|easy apply|"
                      r"unsubscribe|manage.*|learn more|new|save|more jobs.*)$", re.I)
_URL = re.compile(r"https://[^\s<>\"')\]]+")
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True, slots=True)
class AlertJob:
    site: str
    site_job_id: str
    url: str
    title: str
    employer: str | None = None


@dataclass(slots=True)
class AlertResult:
    found: int = 0
    added: int = 0
    skipped_off_topic: int = 0
    error: str | None = None


class _Anchors(HTMLParser):
    """Every <a href> with its visible text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            self.links.append((self._href, _SPACE.sub(" ", "".join(self._text)).strip()))
            self._href = None


def _sender_site(msg: Message) -> str | None:
    domain = parseaddr(str(msg.get("From", "")))[1].rpartition("@")[2].lower()
    for known, site in SENDER_SITES.items():
        if domain == known or domain.endswith("." + known):
            return site
    return None


def _parts(msg: Message, subtype: str) -> list[str]:
    out = []
    for part in msg.walk():
        if part.get_content_type() == f"text/{subtype}":
            try:
                out.append(part.get_content())
            except (LookupError, ValueError, AttributeError):
                payload = part.get_payload(decode=True) or b""
                out.append(payload.decode("utf-8", "replace"))
    return out


def _text_links(text: str) -> list[tuple[str, str]]:
    """Links in a plain-text body, each titled by the nearest non-empty line above it."""
    links, last_line = [], ""
    for line in text.splitlines():
        found = _URL.findall(line)
        before = _URL.sub("", line).strip(" :-\t")
        for url in found:
            links.append((url, before or last_line))
        if not found and line.strip():
            last_line = line.strip()
    return links


def parse_alert_email(msg: Message) -> list[AlertJob]:
    """The jobs in one alert email from LinkedIn, Indeed or JobStreet, one per job id."""
    site = _sender_site(msg)
    if site is None:
        return []
    pairs: list[tuple[str, str]] = []
    for html in _parts(msg, "html"):
        anchors = _Anchors()
        anchors.feed(html)
        pairs += anchors.links
    if not pairs:
        for text in _parts(msg, "plain"):
            pairs += _text_links(text)
    titles: dict[str, str] = {}
    order: list = []
    for href, text in pairs:
        link = parse_job_link(href.strip())
        if link is None or link.site != site:
            continue
        if link.site_job_id not in titles:
            titles[link.site_job_id] = ""
            order.append(link)
        if not titles[link.site_job_id] and text and not _GENERIC.match(text):
            titles[link.site_job_id] = text[:200]
    return [AlertJob(link.site, link.site_job_id, link.url, titles[link.site_job_id])
            for link in order if titles[link.site_job_id]]


# --- the mailbox ---------------------------------------------------------------------------

def _uidvalidity(imap) -> str:
    _typ, data = imap.response("UIDVALIDITY")
    value = data[0] if data and data[0] is not None else b"0"
    return value.decode() if isinstance(value, bytes) else str(value)


def _search_uids(imap, last_uid: int, now: datetime) -> list[int]:
    criteria = ['OR', 'OR', 'FROM', '"linkedin.com"', 'FROM', '"indeed.com"',
                'FROM', '"jobstreet.com"']
    if last_uid:
        criteria = ['UID', f'{last_uid + 1}:*'] + criteria
    else:
        since = (now - timedelta(days=FIRST_LOOKBACK_DAYS)).strftime("%d-%b-%Y")
        criteria = ['SINCE', since] + criteria
    typ, data = imap.uid("SEARCH", None, *criteria)
    if typ != "OK":
        raise imaplib.IMAP4.error("search failed")
    uids = sorted(int(u) for u in (data[0] or b"").split())
    return [u for u in uids if u > last_uid]   # "n:*" always returns the newest message


def _fetch(imap, uid: int) -> Message | None:
    typ, data = imap.uid("FETCH", str(uid), "(BODY.PEEK[])")
    if typ != "OK":
        return None
    for item in data or []:
        if isinstance(item, tuple) and len(item) == 2:
            return email.message_from_bytes(item[1], policy=default_policy)
    return None


def _read_messages(imap, last_uid: int, now: datetime,
                   max_messages: int) -> tuple[list[tuple[int, Message]], str]:
    typ, _ = imap.select("INBOX", readonly=True)
    if typ != "OK":
        raise imaplib.IMAP4.error("select failed")
    validity = _uidvalidity(imap)
    uids = _search_uids(imap, last_uid, now)[:max_messages]
    out = []
    for uid in uids:
        msg = _fetch(imap, uid)
        if msg is not None:
            out.append((uid, msg))
    return out, validity


def _last_uid(conn: sqlite3.Connection) -> tuple[str | None, int]:
    row = conn.execute("SELECT key, value FROM board_meta WHERE key LIKE 'imap_uid:%' "
                       "ORDER BY key LIMIT 1").fetchone()
    if row is None:
        return None, 0
    return row[0].partition(":")[2], int(row[1])


def _save_jobs(conn, jobs: list[AlertJob], title_words, now: datetime, result: AlertResult):
    for job in jobs:
        result.found += 1
        if not title_matches(job.title, title_words):
            result.skipped_off_topic += 1
            continue
        _id, created = store.add_card(conn, site=job.site, site_job_id=job.site_job_id,
                                      url=job.url, title=job.title, employer=job.employer,
                                      column="new", source="alert", now=now)
        result.added += int(created)


def fetch_alert_jobs(host: str, user: str, password: str, conn: sqlite3.Connection, *,
                     now: datetime, title_words: list[str] | None, timeout: int = 20,
                     max_messages: int = 50, imap_factory=imaplib.IMAP4_SSL) -> AlertResult:
    """One check of the inbox. Never raises; a failure is returned in ``error``."""
    result = AlertResult()
    store.meta_set(conn, "alerts_last_check_at", store.ts(now))
    imap = None
    try:
        known_validity, last_uid = _last_uid(conn)
        imap = imap_factory(host, 993, timeout=timeout)
        imap.login(user, password)
        messages, validity = _read_messages(imap, last_uid if known_validity else 0, now,
                                            max_messages)
        if known_validity is not None and validity != known_validity:
            messages, validity = _read_messages(imap, 0, now, max_messages)
        if validity != known_validity:
            last_uid = 0
        for uid, msg in messages:
            _save_jobs(conn, parse_alert_email(msg), title_words, now, result)
            last_uid = max(last_uid, uid)
        with conn:
            conn.execute("DELETE FROM board_meta WHERE key LIKE 'imap_uid:%' AND key<>?",
                         (f"imap_uid:{validity}",))
        if messages:
            store.meta_set(conn, f"imap_uid:{validity}", str(last_uid))
        store.meta_set(conn, "alerts_last_ok_at", store.ts(now))
        store.meta_delete(conn, "alerts_failing_since")
    except Exception as exc:   # IMAP, socket, parse or database: the next check is the retry
        result.error = type(exc).__name__
        log.event(_LOG, "board_alerts_failed", level=logging.WARNING, error=result.error)
        try:
            if store.meta_get(conn, "alerts_failing_since") is None:
                store.meta_set(conn, "alerts_failing_since", store.ts(now))
        except sqlite3.Error:
            pass
    finally:
        if imap is not None:
            try:
                imap.logout()
            except Exception:
                pass
    log.event(_LOG, "board_alerts_checked", found=result.found, added=result.added,
              off_topic=result.skipped_off_topic, ok=result.error is None)
    return result


def _dry_run() -> int:
    """Counts per site from the last 2 days of alert mail. Writes nothing, prints no content."""
    from applyfirst.config import load_settings
    s = load_settings()
    imap = imaplib.IMAP4_SSL(s.board_imap_host, 993, timeout=20)
    try:
        imap.login(s.board_imap_user or "", s.board_imap_password or "")
        messages, _ = _read_messages(imap, 0, datetime.now(timezone.utc), 50)
    finally:
        imap.logout()
    per_site: dict[str, int] = {}
    for _uid, msg in messages:
        for job in parse_alert_email(msg):
            per_site[job.site] = per_site.get(job.site, 0) + 1
    print(f"emails={len(messages)}")
    for site in ("linkedin", "indeed", "jobstreet"):
        print(f"{site}={per_site.get(site, 0)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="applyfirst.board.alerts")
    parser.add_argument("--dry-run", action="store_true", required=True,
                        help="count alert jobs per site without saving anything")
    parser.parse_args(argv)
    return _dry_run()


if __name__ == "__main__":
    raise SystemExit(main())
