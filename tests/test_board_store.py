"""Board SQL (and the small helpers the other board tests import): cards, moves, the 14-day No reply rule, V1's guarded open, the extension token."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from applyfirst.board import store
from applyfirst.saas import db

NOW = datetime(2026, 12, 11, 1, 0, tzinfo=timezone.utc)      # 09:00 Philippine time


def board_db(tmp_path):
    """A migrated Agad database (version 6) and an open connection to it."""
    path = str(tmp_path / "agad.db")
    conn = db.init_db(path)
    return path, conn


def add(conn, site="linkedin", job_id="4012345678", column="new", now=NOW, **kw):
    kw.setdefault("url", f"https://www.linkedin.com/jobs/view/{job_id}/")
    kw.setdefault("title", "Senior Python Developer (Remote)")
    kw.setdefault("source", "alert")
    card_id, _ = store.add_card(conn, site=site, site_job_id=job_id, column=column, now=now,
                                **kw)
    return card_id


def test_add_is_deduped_by_site_and_id(tmp_path):
    _, conn = board_db(tmp_path)
    first = add(conn, column="new")
    second, created = store.add_card(conn, site="linkedin", site_job_id="4012345678", url="u",
                                     title="other", column="to_apply", source="paste", now=NOW)
    assert second == first and created is False
    assert store.get_card(conn, first)["column_key"] == "new"


def test_bad_column_is_refused(tmp_path):
    _, conn = board_db(tmp_path)
    with pytest.raises(ValueError):
        store.list_column(conn, "nope")


def test_approve_queues_with_text_or_waits_for_it(tmp_path):
    _, conn = board_db(tmp_path)
    a = add(conn, job_id="1111", job_text="x" * 60)
    b = add(conn, job_id="2222")
    assert store.approve(conn, a, NOW) and store.approve(conn, b, NOW)
    assert store.get_card(conn, a)["message_state"] == "queued"
    assert store.get_card(conn, b)["message_state"] == "needs_text"
    assert store.approve(conn, a, NOW) is False          # only from New
    store.set_job_text(conn, b, "y" * 60)
    assert store.get_card(conn, b)["message_state"] == "queued"


def test_skip_and_restore(tmp_path):
    _, conn = board_db(tmp_path)
    alert = add(conn, job_id="1111")
    pasted = add(conn, job_id="2222", source="paste", column="to_apply", message_state="queued")
    for card in (alert, pasted):
        store.skip(conn, card, NOW)
        store.restore(conn, card, NOW)
    assert store.get_card(conn, alert)["column_key"] == "new"
    assert store.get_card(conn, pasted)["column_key"] == "to_apply"


def test_move_to_applied_stamps_it(tmp_path):
    _, conn = board_db(tmp_path)
    card = add(conn, column="to_apply")
    assert store.move(conn, card, "applied", NOW)
    assert store.get_card(conn, card)["applied_at"] == store.ts(NOW)
    assert store.move(conn, card, "applied", NOW) is False   # same column is a no-op


def test_14_days_in_applied_moves_to_no_reply_13_does_not(tmp_path):
    _, conn = board_db(tmp_path)
    card = add(conn, column="to_apply")
    store.move(conn, card, "applied", NOW)
    assert store.sweep_no_reply(conn, NOW + timedelta(days=13, hours=23)) == 0
    assert store.get_card(conn, card)["column_key"] == "applied"
    assert store.sweep_no_reply(conn, NOW + timedelta(days=14)) == 1
    assert store.get_card(conn, card)["column_key"] == "no_reply"


def test_interviews_today_in_ph_time(tmp_path):
    _, conn = board_db(tmp_path)
    today = add(conn, job_id="1111", column="interview")
    late = add(conn, job_id="2222", column="interview")
    # 15:30 UTC on the 11th is 23:30 PH on the 11th; 16:30 UTC is already the 12th in PH.
    store.set_details(conn, today, "2026-12-11T15:30:00Z", None)
    store.set_details(conn, late, "2026-12-11T16:30:00Z", None)
    assert [r["id"] for r in store.interviews_on(conn, date(2026, 12, 11))] == [today]
    assert [r["id"] for r in store.upcoming_interviews(conn, NOW)] == [today, late]


def test_ph_text():
    moment = datetime(2026, 12, 15, 2, 0, tzinfo=timezone.utc)
    assert store.ph_text(moment, NOW) == "15 Dec, 10:00 am"
    assert store.ph_text(moment + timedelta(days=30), NOW) == "14 Jan 2027, 10:00 am"


def test_open_for_v1_refuses_below_v6_and_never_migrates(tmp_path):
    path = str(tmp_path / "old.db")
    conn = db.connect(path)
    db._migrate_v1(conn)
    conn.execute("PRAGMA user_version=5;")
    conn.commit()
    conn.close()
    with pytest.raises(store.BoardUnavailable):
        store.open_for_v1(path)
    check = db.connect(path)
    assert check.execute("PRAGMA user_version").fetchone()[0] == 5
    assert "board_cards" not in {r[0] for r in check.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    with pytest.raises(store.BoardUnavailable):
        store.open_for_v1(str(tmp_path / "missing.db"))


def test_open_for_v1_works_on_v6(tmp_path):
    path, _ = board_db(tmp_path)
    conn = store.open_for_v1(path)
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    add(conn)
    assert store.count_new(conn) == 1


def test_token_is_hashed_and_rotates(tmp_path):
    _, conn = board_db(tmp_path)
    assert not store.check_ext_token(conn, "anything")
    first = store.set_ext_token(conn)
    assert len(first) >= 43 and store.check_ext_token(conn, first)
    assert store.meta_get(conn, "ext_token_sha256") != first
    second = store.set_ext_token(conn)
    assert store.check_ext_token(conn, second) and not store.check_ext_token(conn, first)
    assert not store.check_ext_token(conn, None) and not store.check_ext_token(conn, "")
