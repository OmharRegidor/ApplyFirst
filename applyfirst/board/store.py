"""All Job board SQL, shared by Agad's board routes and the V1 loop.

Agad alone creates the tables (``saas/db.py`` ``_migrate_v6``). V1 opens the same database with
``open_for_v1``, which refuses a database below version 6 and never migrates. Every write is one
short transaction, so the two processes never hold the lock for long.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from datetime import date, datetime, timedelta, timezone

# Philippine time has had no daylight saving since 1978, so a fixed offset is exact (the same
# constant as saas/app.py, copied because V1 code must not import the SaaS app).
PH = timezone(timedelta(hours=8))
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
TS_FMT = "%Y-%m-%dT%H:%M:%SZ"
SCHEMA_VERSION = 6

BOARD_COLUMNS = ("new", "to_apply", "applied", "replied", "interview", "offer", "rejected",
                 "no_reply")
ALL_COLUMNS = BOARD_COLUMNS + ("skipped",)
COLUMN_LABELS = {"new": "New", "to_apply": "To apply", "applied": "Applied",
                 "replied": "Replied", "interview": "Interview", "offer": "Offer",
                 "rejected": "Rejected", "no_reply": "No reply", "skipped": "Skipped"}
LIST_LIMIT = 50


class BoardUnavailable(Exception):
    """The board database is missing, unreadable, or not yet at version 6."""


def ts(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime(TS_FMT)


def parse_ts(value: str | None) -> datetime | None:
    try:
        return datetime.strptime(value, TS_FMT).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def ph_clock(moment: datetime) -> str:
    """'10:00 am' in Philippine time."""
    t = moment.astimezone(PH)
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'am' if t.hour < 12 else 'pm'}"


def ph_text(moment: datetime, now: datetime) -> str:
    """'15 Dec, 10:00 am' in Philippine time; the year is added only when it is not this year."""
    t = moment.astimezone(PH)
    year = "" if t.year == now.astimezone(PH).year else f" {t.year}"
    return f"{t.day} {MONTHS[t.month - 1]}{year}, {ph_clock(t)}"


def _check_column(column: str, allowed=ALL_COLUMNS) -> None:
    if column not in allowed:
        raise ValueError(f"unknown board column: {column!r}")


# --- opening -------------------------------------------------------------------------------

def open_for_v1(path: str) -> sqlite3.Connection:
    """Open Agad's database for V1's board writes. Refuses below version 6; never migrates."""
    try:
        conn = sqlite3.connect(f"file:{path}?mode=rw", uri=True, timeout=5,
                               check_same_thread=False)
    except sqlite3.Error as exc:
        raise BoardUnavailable("board database cannot be opened") from exc
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000;")
        version = conn.execute("PRAGMA user_version;").fetchone()[0]
    except sqlite3.Error as exc:
        conn.close()
        raise BoardUnavailable("board database cannot be read") from exc
    if version < SCHEMA_VERSION:
        conn.close()
        raise BoardUnavailable(f"board database is at version {version}, needs {SCHEMA_VERSION}")
    return conn


# --- cards ---------------------------------------------------------------------------------

def add_card(conn: sqlite3.Connection, *, site: str, site_job_id: str, url: str, title: str,
             employer: str | None = None, pay_text: str | None = None, column: str,
             source: str, job_text: str | None = None, subject: str | None = None,
             message: str | None = None, message_state: str = "none",
             now: datetime) -> tuple[int, bool]:
    """Insert a card, or find the one already there for (site, site_job_id).
    Returns (id, created). An existing card is never moved or overwritten here."""
    _check_column(column)
    stamp = ts(now)
    with conn:
        cur = conn.execute(
            "INSERT INTO board_cards (site, site_job_id, url, title, employer, pay_text, "
            "column_key, source, job_text, message_subject, message_body, message_state, "
            "created_at, status_changed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(site, site_job_id) DO NOTHING",
            (site, site_job_id, url, (title or "(untitled)")[:300], employer, pay_text, column,
             source, job_text, subject, message, message_state, stamp, stamp))
        created = cur.rowcount == 1
    card = find_card(conn, site, site_job_id)
    return int(card["id"]), created


def get_card(conn: sqlite3.Connection, card_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM board_cards WHERE id=?", (card_id,)).fetchone()


def find_card(conn: sqlite3.Connection, site: str, site_job_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM board_cards WHERE site=? AND site_job_id=?",
                        (site, site_job_id)).fetchone()


def list_column(conn: sqlite3.Connection, column: str,
                limit: int | None = LIST_LIMIT) -> list[sqlite3.Row]:
    """A column's cards, newest move first (interviews soonest first)."""
    _check_column(column)
    order = ("interview_at IS NULL, interview_at, id" if column == "interview"
             else "status_changed_at DESC, id DESC")
    sql = f"SELECT * FROM board_cards WHERE column_key=? ORDER BY {order}"
    if limit is None:
        return conn.execute(sql, (column,)).fetchall()
    return conn.execute(sql + " LIMIT ?", (column, limit)).fetchall()


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    found = dict(conn.execute(
        "SELECT column_key, COUNT(*) FROM board_cards GROUP BY column_key").fetchall())
    return {key: int(found.get(key, 0)) for key in ALL_COLUMNS}


def count_new(conn: sqlite3.Connection) -> int:
    return int(conn.execute(
        "SELECT COUNT(*) FROM board_cards WHERE column_key='new'").fetchone()[0])


def _update(conn: sqlite3.Connection, sql: str, params: tuple) -> bool:
    with conn:
        return conn.execute(sql, params).rowcount == 1


def move(conn: sqlite3.Connection, card_id: int, column: str, now: datetime) -> bool:
    """Move a card. Moving to Applied stamps applied_at. The same column changes nothing."""
    _check_column(column)
    stamp = ts(now)
    applied = stamp if column == "applied" else None
    return _update(conn, "UPDATE board_cards SET column_key=?, status_changed_at=?, "
                         "applied_at=COALESCE(?, applied_at) WHERE id=? AND column_key<>?",
                   (column, stamp, applied, card_id, column))


def approve(conn: sqlite3.Connection, card_id: int, now: datetime) -> bool:
    """New to To apply. The message is queued when there is job text, else it waits for it."""
    return _update(conn, "UPDATE board_cards SET column_key='to_apply', status_changed_at=?, "
                         "message_state=CASE WHEN COALESCE(job_text,'')<>'' THEN 'queued' "
                         "ELSE 'needs_text' END WHERE id=? AND column_key='new'",
                   (ts(now), card_id))


def skip(conn: sqlite3.Connection, card_id: int, now: datetime) -> bool:
    return move(conn, card_id, "skipped", now)


def restore(conn: sqlite3.Connection, card_id: int, now: datetime) -> bool:
    """Skipped back to New when it was an alert card never approved, else to To apply."""
    return _update(conn, "UPDATE board_cards SET status_changed_at=?, column_key=CASE "
                         "WHEN source='alert' AND message_state='none' THEN 'new' "
                         "ELSE 'to_apply' END WHERE id=? AND column_key='skipped'",
                   (ts(now), card_id))


def set_details(conn: sqlite3.Connection, card_id: int, interview_at: str | None,
                pay_offered: str | None) -> bool:
    return _update(conn, "UPDATE board_cards SET interview_at=?, pay_offered=? WHERE id=?",
                   (interview_at, pay_offered, card_id))


def set_job_text(conn: sqlite3.Connection, card_id: int, text: str, *,
                 only_if_empty: bool = False) -> bool:
    """Store job text; a card waiting for text gets its message queued."""
    guard = " AND COALESCE(job_text,'')=''" if only_if_empty else ""
    return _update(conn, "UPDATE board_cards SET job_text=?, message_state=CASE "
                         "WHEN message_state='needs_text' THEN 'queued' ELSE message_state END "
                         f"WHERE id=?{guard}", (text, card_id))


def retry(conn: sqlite3.Connection, card_id: int) -> bool:
    return _update(conn, "UPDATE board_cards SET message_state='queued' "
                         "WHERE id=? AND message_state='failed'", (card_id,))


def claim_queued(conn: sqlite3.Connection, limit: int = 5) -> list[sqlite3.Row]:
    """The oldest queued cards. Only the V1 loop writes messages, so no lock is needed."""
    return conn.execute("SELECT * FROM board_cards WHERE message_state='queued' "
                        "ORDER BY status_changed_at, id LIMIT ?", (limit,)).fetchall()


def save_message(conn: sqlite3.Connection, card_id: int, subject: str, body: str) -> bool:
    return _update(conn, "UPDATE board_cards SET message_subject=?, message_body=?, "
                         "message_state='ready' WHERE id=?", (subject, body, card_id))


def add_message_if_missing(conn: sqlite3.Connection, card_id: int, subject: str | None,
                           body: str | None) -> bool:
    """Give an existing card a ready message only when it has none yet."""
    if not body:
        return False
    return _update(conn, "UPDATE board_cards SET message_subject=?, message_body=?, "
                         "message_state='ready' WHERE id=? AND message_state<>'ready'",
                   (subject, body, card_id))


def mark_failed(conn: sqlite3.Connection, card_id: int) -> bool:
    return _update(conn, "UPDATE board_cards SET message_state='failed' WHERE id=?", (card_id,))


def sweep_no_reply(conn: sqlite3.Connection, now: datetime, days: int = 14) -> int:
    """Cards in Applied for ``days`` or more with no move go to No reply."""
    cutoff = ts(now - timedelta(days=days))
    with conn:
        return conn.execute("UPDATE board_cards SET column_key='no_reply', status_changed_at=? "
                            "WHERE column_key='applied' AND status_changed_at<=?",
                            (ts(now), cutoff)).rowcount


def upcoming_interviews(conn: sqlite3.Connection, now: datetime,
                        limit: int = 10) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM board_cards WHERE interview_at>=? "
                        "AND column_key NOT IN ('skipped','rejected') "
                        "ORDER BY interview_at, id LIMIT ?", (ts(now), limit)).fetchall()


def interviews_on(conn: sqlite3.Connection, ph_date: date) -> list[sqlite3.Row]:
    start = datetime(ph_date.year, ph_date.month, ph_date.day, tzinfo=PH)
    return conn.execute("SELECT * FROM board_cards WHERE interview_at>=? AND interview_at<? "
                        "AND column_key NOT IN ('skipped','rejected') ORDER BY interview_at, id",
                        (ts(start), ts(start + timedelta(days=1)))).fetchall()


# --- meta ----------------------------------------------------------------------------------

def meta_get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM board_meta WHERE key=?", (key,)).fetchone()
    return row[0] if row is not None else None


def meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    with conn:
        conn.execute("INSERT INTO board_meta (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def meta_delete(conn: sqlite3.Connection, key: str) -> None:
    with conn:
        conn.execute("DELETE FROM board_meta WHERE key=?", (key,))


# --- the extension token -------------------------------------------------------------------

def _sha256(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def set_ext_token(conn: sqlite3.Connection) -> str:
    """Make a new 256-bit token, keep only its hash, and return it once. The old one stops."""
    token = secrets.token_urlsafe(32)
    meta_set(conn, "ext_token_sha256", _sha256(token))
    return token


def has_ext_token(conn: sqlite3.Connection) -> bool:
    return meta_get(conn, "ext_token_sha256") is not None


def check_ext_token(conn: sqlite3.Connection, token: str | None) -> bool:
    stored = meta_get(conn, "ext_token_sha256")
    if not stored or not token:
        return False
    return hmac.compare_digest(stored, _sha256(token))
