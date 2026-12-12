"""The owner's Job board routes: who can see it, every action, the keep-place redirect, the API."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from datetime import timedelta

import pytest
from _saas_client import EXPECTED_CSP, client_for, db_conn, seed_user
from test_board_store import NOW, add

from applyfirst.board import store
from applyfirst.saas import app as saas_app
from applyfirst.saas import db

OWNER = "owner@example.com"
LINK = "https://www.linkedin.com/jobs/view/4012345678/"
CARD_POSTS = ("approve", "skip", "restore", "move", "details", "text", "retry")


@pytest.fixture(autouse=True)
def _clock(monkeypatch):
    monkeypatch.setattr(saas_app, "_utcnow", lambda: NOW)


def _cfg(saas_cfg, **kw):
    return dataclasses.replace(saas_cfg, **({"board_enabled": True, "v1_owner_email": OWNER}
                                            | kw))


def _owner(saas_cfg, csrf=True, **kw):
    cfg = _cfg(saas_cfg, **kw)
    user = seed_user(cfg, sub="o", email=OWNER, keywords=("va",), activated=True)
    return cfg, client_for(cfg, user, csrf_header=csrf)


def _card(cfg, **kw):
    conn = db.init_db(cfg.db_path)
    try:
        return add(conn, **kw)
    finally:
        conn.close()


def _row(cfg, card_id):
    with db_conn(cfg) as conn:
        return store.get_card(conn, card_id)


# --- who can see it ------------------------------------------------------------------------

def _all_paths(card_id=1):
    posts = ["/owner/board/add", "/owner/board/token"] + [
        f"/owner/board/cards/{card_id}/{a}" for a in CARD_POSTS]
    return posts


def test_signed_out_gets_404_everywhere(saas_cfg):
    cfg = _cfg(saas_cfg)
    c = client_for(cfg)
    assert c.get("/owner/board").status_code == 404
    for path in _all_paths():
        assert c.post(path, data={"url": LINK}).status_code == 404, path


def test_other_user_gets_404_and_no_dashboard_row(saas_cfg):
    cfg = _cfg(saas_cfg)
    card = _card(cfg)
    other = seed_user(cfg, sub="m", email="maria@example.com", keywords=("va",), activated=True)
    c = client_for(cfg, other, csrf_header=True)
    assert c.get("/owner/board").status_code == 404
    for path in _all_paths(card):
        assert c.post(path, data={"column": "applied"}).status_code == 404, path
    assert _row(cfg, card)["column_key"] == "new"
    assert 'href="/owner/board"' not in c.get("/dashboard").text


def test_board_off_gives_404_even_to_the_owner(saas_cfg):
    cfg, c = _owner(saas_cfg, board_enabled=False)
    assert c.get("/owner/board").status_code == 404
    assert c.post("/owner/board/add", data={"url": LINK}).status_code == 404
    assert 'href="/owner/board"' not in c.get("/dashboard").text


def test_owner_email_ignores_case_and_sees_the_page(saas_cfg):
    cfg, c = _owner(saas_cfg, v1_owner_email=" Owner@Example.com ")
    r = c.get("/owner/board")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    assert r.headers["content-security-policy"] == EXPECTED_CSP
    assert 'href="/owner/board"' in c.get("/dashboard").text


def test_posts_need_csrf(saas_cfg):
    cfg, c = _owner(saas_cfg, csrf=False)
    card = _card(cfg)
    assert c.post("/owner/board/add", data={"url": LINK}).status_code == 403
    assert c.post(f"/owner/board/cards/{card}/skip", data={}).status_code == 403
    assert _row(cfg, card)["column_key"] == "new"


def test_unknown_card_is_404(saas_cfg):
    cfg, c = _owner(saas_cfg)
    assert c.post("/owner/board/cards/999/skip", data={}).status_code == 404


# --- adding a link -------------------------------------------------------------------------

def test_add_link_then_the_same_link_then_junk(saas_cfg):
    cfg, c = _owner(saas_cfg)
    r = c.post("/owner/board/add", data={"url": LINK, "back": "new"})
    assert r.status_code == 303
    with db_conn(cfg) as conn:
        [card] = store.list_column(conn, "to_apply")
    assert r.headers["location"] == f"/owner/board?col=to_apply&done=added#card-{card['id']}"
    assert (card["source"], card["message_state"]) == ("paste", "needs_text")
    again = c.post("/owner/board/add", data={"url": LINK + "?x=1"})
    assert again.headers["location"] == f"/owner/board?col=to_apply&done=exists#card-{card['id']}"
    bad = c.post("/owner/board/add", data={"url": "not <b>a</b> link", "back": "applied"})
    assert bad.status_code == 400 and bad.headers["cache-control"] == "no-store"
    assert 'class="board-col is-active" id="col-applied"' in bad.text      # keeps the open column
    assert "not &lt;b&gt;a&lt;/b&gt; link" in bad.text and "<b>a</b>" not in bad.text
    with db_conn(cfg) as conn:
        assert store.counts(conn)["to_apply"] == 1


def test_pasted_onlinejobs_link_is_queued_with_a_title(saas_cfg):
    cfg, c = _owner(saas_cfg)
    c.post("/owner/board/add",
           data={"url": "https://www.onlinejobs.ph/jobseekers/job/Full-Stack-Developer-1234567"})
    with db_conn(cfg) as conn:
        [card] = store.list_column(conn, "to_apply")
    assert (card["title"], card["message_state"]) == ("Full Stack Developer", "queued")


@pytest.mark.parametrize("url", ["", "http://www.linkedin.com/jobs/view/4012345678/",
                                 "https://example.com/jobs/view/1", LINK + "?q=" + "a" * 2000])
def test_bad_links_are_refused(saas_cfg, url):
    cfg, c = _owner(saas_cfg)
    assert c.post("/owner/board/add", data={"url": url}).status_code == 400


# --- card actions and the keep-place redirect ----------------------------------------------

def test_approve_goes_to_to_apply_and_lands_on_the_next_card(saas_cfg):
    cfg, c = _owner(saas_cfg)
    first = _card(cfg, job_id="1111", now=NOW)
    second = _card(cfg, job_id="2222", now=NOW + timedelta(minutes=1), job_text="t" * 60)
    # New is newest first: second, then first
    r = c.post(f"/owner/board/cards/{second}/approve", data={"back": "new"})
    assert r.headers["location"] == f"/owner/board?col=new&done=approved#card-{first}"
    assert (_row(cfg, second)["column_key"], _row(cfg, second)["message_state"]) == (
        "to_apply", "queued")
    r = c.post(f"/owner/board/cards/{first}/approve", data={"back": "nonsense"})
    # an unknown back falls back to To apply; the card was not there, so no fragment
    assert r.headers["location"] == "/owner/board?col=to_apply&done=approved"
    assert _row(cfg, first)["message_state"] == "needs_text"


def test_skip_restore_move_and_mark_applied(saas_cfg):
    cfg, c = _owner(saas_cfg)
    card = _card(cfg)
    c.post(f"/owner/board/cards/{card}/skip", data={"back": "new"})
    assert _row(cfg, card)["column_key"] == "skipped"
    c.post(f"/owner/board/cards/{card}/restore", data={"back": "skipped"})
    assert _row(cfg, card)["column_key"] == "new"
    r = c.post(f"/owner/board/cards/{card}/move", data={"column": "applied", "back": "new"})
    assert r.status_code == 303 and "done=moved" in r.headers["location"]
    assert _row(cfg, card)["applied_at"] == store.ts(NOW)
    assert c.post(f"/owner/board/cards/{card}/move",
                  data={"column": "skipped"}).status_code == 400
    assert c.post(f"/owner/board/cards/{card}/move", data={"column": "x"}).status_code == 400


def test_details_store_ph_time_as_utc_and_show_upcoming(saas_cfg):
    cfg, c = _owner(saas_cfg)
    card = _card(cfg, column="interview", title="Backend Engineer")
    r = c.post(f"/owner/board/cards/{card}/details",
               data={"interview_date": "2026-12-15", "interview_time": "10:00",
                     "pay_offered": "USD 1,500 a month", "back": "interview"})
    assert r.headers["location"] == f"/owner/board?col=interview&done=saved#card-{card}"
    row = _row(cfg, card)
    assert (row["interview_at"], row["pay_offered"]) == ("2026-12-15T02:00:00Z",
                                                         "USD 1,500 a month")
    page = c.get("/owner/board?col=interview").text
    assert "15 Dec, 10:00 am" in page and "USD 1,500 a month" in page
    c.post(f"/owner/board/cards/{card}/details", data={"interview_date": "", "interview_time": ""})
    assert _row(cfg, card)["interview_at"] is None


@pytest.mark.parametrize("data", [{"interview_date": "2026-12-15"},
                                  {"interview_date": "2026-13-45", "interview_time": "10:00"},
                                  {"pay_offered": "x" * 81}])
def test_bad_details_are_400(saas_cfg, data):
    cfg, c = _owner(saas_cfg)
    card = _card(cfg)
    r = c.post(f"/owner/board/cards/{card}/details", data=data | {"back": "new"})
    assert r.status_code == 400 and r.headers["cache-control"] == "no-store"
    # the board comes back on the same column with that card's Details open and the reason shown
    assert f'<p class="bc__err" id="de-{card}" role="alert">' in r.text
    assert 'class="board-col is-active" id="col-new"' in r.text
    assert re.search(rf'id="card-{card}".*?<details class="bc__more" open>', r.text, re.S)
    assert _row(cfg, card)["interview_at"] is None


def test_job_text_and_retry(saas_cfg):
    cfg, c = _owner(saas_cfg)
    card = _card(cfg, column="to_apply", message_state="needs_text")
    assert c.post(f"/owner/board/cards/{card}/text", data={"job_text": "short"}).status_code == 400
    assert c.post(f"/owner/board/cards/{card}/text",
                  data={"job_text": "x" * 20001}).status_code == 400
    r = c.post(f"/owner/board/cards/{card}/text", data={"job_text": "y" * 60, "back": "to_apply"})
    assert "done=text_saved" in r.headers["location"]
    assert _row(cfg, card)["message_state"] == "queued"
    with db_conn(cfg) as conn:
        store.mark_failed(conn, card)
    c.post(f"/owner/board/cards/{card}/retry", data={"back": "to_apply"})
    assert _row(cfg, card)["message_state"] == "queued"


def test_page_sweeps_no_reply_and_ignores_unknown_query_values(saas_cfg, monkeypatch):
    cfg, c = _owner(saas_cfg)
    card = _card(cfg, column="to_apply")
    with db_conn(cfg) as conn:
        store.move(conn, card, "applied", NOW - timedelta(days=14))
    r = c.get("/owner/board?col=<script>&all=zzz&done=<b>")
    assert r.status_code == 200 and "<script>" not in r.text and "&lt;script&gt;" not in r.text
    assert _row(cfg, card)["column_key"] == "no_reply"


# --- the extension token and API -----------------------------------------------------------

def _make_token(cfg, c) -> str:
    r = c.post("/owner/board/token", data={})
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    with db_conn(cfg) as conn:
        stored = store.meta_get(conn, "ext_token_sha256")
    tokens = [t for t in re.findall(r"[A-Za-z0-9_-]{43}", r.text)
              if hashlib.sha256(t.encode()).hexdigest() == stored]
    assert tokens, "the new token is shown once on the page"
    return tokens[0]


def _api(c, token, body, path="job-text", **headers):
    hdrs = {"Content-Type": "application/json"} | headers
    if token is not None:
        hdrs["Authorization"] = f"Bearer {token}"
    raw = body if isinstance(body, (bytes, str)) else json.dumps(body)
    return c.post(f"/owner/board/api/{path}", content=raw, headers=hdrs)


def test_api_fills_job_text_with_the_right_token(saas_cfg):
    cfg, c = _owner(saas_cfg)
    card = _card(cfg, column="to_apply", message_state="needs_text")
    token = _make_token(cfg, c)
    anon = client_for(cfg)
    r = _api(anon, token, {"url": LINK, "text": "z" * 300})
    assert r.status_code == 204 and "access-control-allow-origin" not in r.headers
    row = _row(cfg, card)
    assert row["job_text"] == "z" * 300 and row["message_state"] == "queued"
    # never replaces text already there
    assert _api(anon, token, {"url": LINK, "text": "q" * 300}).status_code == 204
    assert _row(cfg, card)["job_text"] == "z" * 300


def test_api_refusals(saas_cfg):
    cfg, c = _owner(saas_cfg)
    card = _card(cfg, column="to_apply", message_state="needs_text")
    _card(cfg, site="onlinejobs", job_id="1234567",
          url="https://www.onlinejobs.ph/jobseekers/job/Dev-1234567")
    token = _make_token(cfg, c)
    anon = client_for(cfg)
    body = {"url": LINK, "text": "z" * 300}
    assert _api(anon, None, body).status_code == 404
    assert _api(anon, "wrong", body).status_code == 404
    assert _api(anon, token, {"url": "https://www.onlinejobs.ph/jobseekers/job/Dev-1234567",
                              "text": "z" * 300}).status_code == 404
    assert _api(anon, token, {"url": "https://www.linkedin.com/jobs/view/999999/",
                              "text": "z" * 300}).status_code == 404
    assert _api(anon, token, "{not json").status_code == 400
    assert _api(anon, token, {"url": LINK, "text": "short"}).status_code == 400
    assert _api(anon, token, {"url": LINK, "text": "z" * 20001}).status_code == 413
    assert _api(anon, token, {"url": LINK, "text": "z" * 70000}).status_code == 413
    chunked = iter([b'{"url": "' + LINK.encode() + b'", "text": "', b"z" * 40000, b"z" * 40000, b'"}'])
    r = anon.post("/owner/board/api/job-text", content=chunked,
                  headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    assert r.status_code == 413                                   # no Content-Length, still capped
    new_token = _make_token(cfg, c)
    assert _api(anon, token, body).status_code == 404           # rotated
    off = client_for(_cfg(saas_cfg, board_enabled=False))
    assert _api(off, new_token, body).status_code == 404
    assert _row(cfg, card)["job_text"] is None


def test_new_card_takes_pasted_text_and_applied_date_shows(saas_cfg):
    cfg, c = _owner(saas_cfg)
    card = _card(cfg)
    r = c.post(f"/owner/board/cards/{card}/text", data={"job_text": "y" * 60, "back": "new"})
    assert r.status_code == 303 and _row(cfg, card)["job_text"] == "y" * 60
    page = c.get(r.headers["location"]).text
    assert "Job text saved.</p>" in page and "Writing your message" not in page   # not approved yet
    c.post(f"/owner/board/cards/{card}/approve", data={"back": "new"})
    assert _row(cfg, card)["message_state"] == "queued"
    c.post(f"/owner/board/cards/{card}/move", data={"column": "applied", "back": "to_apply"})
    assert "Applied 11 Dec" in c.get("/owner/board?col=applied").text


def test_api_message_gives_only_a_ready_approved_message(saas_cfg):
    cfg, c = _owner(saas_cfg)
    card = _card(cfg, column="to_apply", message_state="needs_text")
    token = _make_token(cfg, c)
    anon = client_for(cfg)
    assert _api(anon, token, {"url": LINK}, path="message").status_code == 404   # not written yet
    with db_conn(cfg) as conn:
        store.save_message(conn, card, "Subj", "Hi there, here is my message.")
    r = _api(anon, token, {"url": LINK}, path="message")
    assert r.status_code == 200 and r.json() == {"message": "Hi there, here is my message."}
    assert r.headers["cache-control"] == "no-store" and "access-control-allow-origin" not in r.headers
    assert _api(anon, "wrong" * 9, {"url": LINK}, path="message").status_code == 404
    assert _api(anon, None, {"url": LINK}, path="message").status_code == 404
    with db_conn(cfg) as conn:
        store.move(conn, card, "applied", NOW)
    assert _api(anon, token, {"url": LINK}, path="message").status_code == 404   # already applied


def test_api_applied_moves_only_new_or_to_apply_cards(saas_cfg):
    cfg, c = _owner(saas_cfg)
    card = _card(cfg, column="to_apply")
    token = _make_token(cfg, c)
    anon = client_for(cfg)
    assert _api(anon, "wrong" * 9, {"url": LINK}, path="applied").status_code == 404
    assert _row(cfg, card)["column_key"] == "to_apply"
    assert _api(anon, token, {"url": LINK}, path="applied").status_code == 204
    row = _row(cfg, card)
    assert row["column_key"] == "applied" and row["applied_at"]
    with db_conn(cfg) as conn:
        store.move(conn, card, "interview", NOW)
    assert _api(anon, token, {"url": LINK}, path="applied").status_code == 204
    assert _row(cfg, card)["column_key"] == "interview"                         # never moved back
    assert _api(anon, token, {"url": "https://www.linkedin.com/jobs/view/999999/"},
                path="applied").status_code == 404
