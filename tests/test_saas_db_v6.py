"""Schema v6: the owner's Job board tables, added by Agad only."""

from __future__ import annotations

import sqlite3

import pytest

from applyfirst.board import store
from applyfirst.saas import db


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _indexes(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}


def test_fresh_database_has_the_board_tables(tmp_path):
    conn = db.init_db(str(tmp_path / "a.db"))
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 6 == db._SCHEMA_VERSION
    assert {"board_cards", "board_meta"} <= _tables(conn)
    assert {"ix_board_cards_col", "ix_board_cards_interview"} <= _indexes(conn)
    assert "board_cards" not in db.TENANT_TABLES and "board_meta" not in db.TENANT_TABLES


def test_v5_database_moves_to_v6_and_keeps_its_data(tmp_path):
    path = str(tmp_path / "a.db")
    conn = db.connect(path)
    for step in (db._migrate_v1, db._migrate_v2, db._migrate_v3, db._migrate_v4, db._migrate_v5):
        step(conn)
    conn.execute("PRAGMA user_version=5;")
    conn.commit()
    db.upsert_user_by_google(conn, google_sub="s", email="a@example.com", display_name=None)
    assert "board_cards" not in _tables(conn)
    conn.close()
    conn = db.init_db(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
    assert "board_cards" in _tables(conn)
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


def test_v6_restart_leaves_cards_alone(tmp_path):
    path = str(tmp_path / "a.db")
    conn = db.init_db(path)
    from test_board_store import add
    add(conn)
    conn.close()
    conn = db.init_db(path)
    assert store.counts(conn)["new"] == 1


def test_checks_refuse_bad_values(tmp_path):
    conn = db.init_db(str(tmp_path / "a.db"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO board_cards (site, site_job_id, url, title, column_key, source,"
                     " created_at, status_changed_at) VALUES ('monster','1','u','t','new','alert',"
                     "'x','x')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO board_cards (site, site_job_id, url, title, column_key, source,"
                     " created_at, status_changed_at) VALUES ('indeed','1','u','t','maybe',"
                     "'alert','x','x')")
