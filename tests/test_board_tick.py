"""The board's work in the V1 loop: V1 cards, messages, No reply, the 8 am digest, paused V1."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import pytest
from test_board_alerts import WORDS, FakeImap
from test_board_store import NOW, add, board_db

from applyfirst.board import alerts, store, tick
from applyfirst.models import RawJob
from applyfirst.pipeline import run_cycle
from applyfirst.store import Store

URL = "https://www.onlinejobs.ph/jobseekers/job/Full-Stack-Developer-1234567"


def ph(hour, minute=0, day=11):
    return datetime(2026, 12, day, hour, minute, tzinfo=store.PH).astimezone(timezone.utc)


@dataclass
class Pkg:
    application_subject: str = "Full Stack Developer - Omhar"
    cover_letter: str = "Hi, I build web apps."


@dataclass
class Res:
    package: Pkg = field(default_factory=Pkg)
    ai_available: bool = True


class FakeEngine:
    def __init__(self, ok=True, boom=False):
        self.ok, self.boom, self.calls = ok, boom, []

    def build(self, text, profile):
        self.calls.append(text)
        if self.boom:
            raise RuntimeError("gemini down")
        return Res(ai_available=self.ok)


class Notifier:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def send(self, subject, text, html=None, attachments=None):
        if self.fail:
            raise OSError("smtp down")
        self.sent.append((subject, text, html))


def _tick(conn, now=NOW, engine=None, notifier=None, imap=None, fetch=None):
    return tick.run_tick(conn, now=now, engine=engine, profile=object() if engine else None,
                         notifier=notifier, board_url="https://agad.example", imap=imap,
                         title_words=WORDS, fetch_onlinejobs_text=fetch)


# --- messages ------------------------------------------------------------------------------

def test_queued_card_gets_its_message(tmp_path):
    _, conn = board_db(tmp_path)
    card = add(conn, job_text="t" * 80)
    store.approve(conn, card, NOW)
    res = _tick(conn, engine=FakeEngine())
    row = store.get_card(conn, card)
    assert res.written == 1 and row["message_state"] == "ready"
    assert row["message_body"] == "Hi, I build web apps."


@pytest.mark.parametrize("engine", [FakeEngine(ok=False), FakeEngine(boom=True)])
def test_ai_failure_marks_failed_then_retry_works(tmp_path, engine):
    _, conn = board_db(tmp_path)
    card = add(conn, job_text="t" * 80)
    store.approve(conn, card, NOW)
    assert _tick(conn, engine=engine).failed == 1
    assert store.get_card(conn, card)["message_state"] == "failed"
    store.retry(conn, card)
    _tick(conn, engine=FakeEngine())
    assert store.get_card(conn, card)["message_state"] == "ready"


def test_no_engine_leaves_cards_queued(tmp_path):
    _, conn = board_db(tmp_path)
    card = add(conn, job_text="t" * 80)
    store.approve(conn, card, NOW)
    _tick(conn)
    assert store.get_card(conn, card)["message_state"] == "queued"


def test_pasted_onlinejobs_card_fetches_its_text_first(tmp_path):
    _, conn = board_db(tmp_path)
    card = add(conn, site="onlinejobs", job_id="1234567", url=URL, source="paste",
               column="to_apply", message_state="queued")
    engine = FakeEngine()
    _tick(conn, engine=engine, fetch=lambda url: "Full job text " * 10 if url == URL else "")
    assert engine.calls and engine.calls[0].startswith("Full job text")
    assert store.get_card(conn, card)["message_state"] == "ready"


def test_at_most_5_messages_per_tick(tmp_path):
    _, conn = board_db(tmp_path)
    for i in range(7):
        store.approve(conn, add(conn, job_id=f"{1000 + i}", job_text="t" * 80), NOW)
    assert _tick(conn, engine=FakeEngine()).written == 5


# --- No reply ------------------------------------------------------------------------------

def test_tick_moves_14_day_applied_cards(tmp_path):
    _, conn = board_db(tmp_path)
    card = add(conn, column="to_apply")
    store.move(conn, card, "applied", NOW)
    assert _tick(conn, now=NOW + timedelta(days=14)).no_reply == 1


# --- the digest ----------------------------------------------------------------------------

def _two_new_and_an_interview(conn):
    add(conn, job_id="1111")
    add(conn, job_id="2222", title="Backend Engineer")
    iv = add(conn, site="indeed", job_id="0123456789abcdef", title="Data <Engineer>",
             url="https://ph.indeed.com/viewjob?jk=0123456789abcdef", column="interview",
             employer="Acme")
    store.set_details(conn, iv, store.ts(ph(15)), None)


def test_digest_once_at_8_with_news(tmp_path):
    _, conn = board_db(tmp_path)
    _two_new_and_an_interview(conn)
    n = Notifier()
    assert not _tick(conn, now=ph(7, 55), notifier=n).digest_sent
    assert _tick(conn, now=ph(8, 0), notifier=n).digest_sent
    assert not _tick(conn, now=ph(8, 5), notifier=n).digest_sent
    assert len(n.sent) == 1
    subject, text, html = n.sent[0]
    assert subject == "2 new jobs and 1 interview today"
    assert "Data <Engineer>, Acme, 11 Dec, 3:00 pm" in text
    assert "https://agad.example/owner/board?col=new" in text and "Data &lt;Engineer&gt;" in html
    # next day: nothing new, no interview, no email
    for r in store.list_column(conn, "new"):
        store.skip(conn, r["id"], NOW)
    assert not _tick(conn, now=ph(8, 0, day=12), notifier=n).digest_sent
    assert len(n.sent) == 1 and store.meta_get(conn, "digest_done_date") == "2026-12-12"


def test_interview_alone_sends_the_digest(tmp_path):
    _, conn = board_db(tmp_path)
    iv = add(conn, column="interview", title="Backend Engineer")
    store.set_details(conn, iv, store.ts(ph(10)), None)
    n = Notifier()
    _tick(conn, now=ph(8), notifier=n)
    assert [s for s, _t, _h in n.sent] == ["Interview today: Backend Engineer"]


def test_failed_send_retries_until_noon(tmp_path):
    _, conn = board_db(tmp_path)
    _two_new_and_an_interview(conn)
    bad = Notifier(fail=True)
    _tick(conn, now=ph(8), notifier=bad)
    assert store.meta_get(conn, "digest_done_date") is None
    good = Notifier()
    assert _tick(conn, now=ph(11, 55), notifier=good).digest_sent
    assert store.meta_get(conn, "digest_done_date") == "2026-12-11"


def test_failed_send_gives_up_at_noon(tmp_path):
    _, conn = board_db(tmp_path)
    _two_new_and_an_interview(conn)
    _tick(conn, now=ph(8), notifier=Notifier(fail=True))
    n = Notifier()
    assert not _tick(conn, now=ph(12, 0), notifier=n).digest_sent
    assert n.sent == [] and store.meta_get(conn, "digest_done_date") == "2026-12-11"


# --- alerts inside the tick ----------------------------------------------------------------

def _fake_alerts(monkeypatch, imap):
    real = alerts.fetch_alert_jobs
    monkeypatch.setattr(tick, "fetch_alert_jobs",
                        lambda *a, **kw: real(*a, imap_factory=imap, **kw))


def test_alerts_run_every_30_minutes(tmp_path, monkeypatch):
    _, conn = board_db(tmp_path)
    imap = FakeImap()
    _fake_alerts(monkeypatch, imap)
    settings = tick.ImapSettings("imap.example", "u", "p")
    assert _tick(conn, imap=settings).alerts.added == 4
    assert _tick(conn, now=NOW + timedelta(minutes=29), imap=settings).alerts is None
    assert _tick(conn, now=NOW + timedelta(minutes=30), imap=settings).alerts is not None


def test_a_broken_step_does_not_stop_the_others(tmp_path, monkeypatch):
    _, conn = board_db(tmp_path)
    card = add(conn, column="to_apply")
    store.move(conn, card, "applied", NOW)
    monkeypatch.setattr(tick, "_write_messages", lambda *a: 1 / 0)
    assert _tick(conn, now=NOW + timedelta(days=14), engine=FakeEngine()).no_reply == 1


# --- V1: the email always goes out first ---------------------------------------------------

class Source:
    def search_latest(self, keyword):
        return [RawJob(source="onlinejobs.ph", external_id="1234567", url=URL,
                       title="Full Stack Developer", salary_text="USD 1,000")]


def _v1_store(tmp_path):
    s = Store(str(tmp_path / "v1.db"))
    s.add_search("developer")
    s.set_baselined("developer")
    return s


def _cycle(v1, notifier=None, board=None):
    return run_cycle(v1, Source(), notifier=notifier, fetch_details=False, verbose=False,
                     keyword_pause=(0, 0), board=board)


def test_v1_email_makes_a_to_apply_card(tmp_path):
    _, conn = board_db(tmp_path)
    n = Notifier()
    res = _cycle(_v1_store(tmp_path), n, tick.V1Board(conn, clock=lambda: NOW))
    assert res.emailed == 1 and len(n.sent) == 1
    [card] = store.list_column(conn, "to_apply")
    assert (card["site"], card["site_job_id"], card["source"]) == ("onlinejobs", "1234567", "v1")
    assert card["pay_text"] == "USD 1,000" and card["message_state"] == "queued"


def test_v1_card_carries_the_emailed_message(tmp_path):
    _, conn = board_db(tmp_path)
    row = {"source": "onlinejobs.ph", "external_id": "1234567", "url": URL, "title": "Dev",
           "employer": None, "salary_text": None, "raw_description": "d" * 60}
    tailored = {"application_subject": "Subj", "cover_letter": "Letter body"}
    board = tick.V1Board(conn, clock=lambda: NOW)
    board.add_v1_job(row, None)
    board.add_v1_job(row, tailored)        # an existing card only gains a missing message
    [card] = store.list_column(conn, "to_apply")
    assert (card["message_subject"], card["message_body"], card["message_state"]) == (
        "Subj", "Letter body", "ready")


def test_broken_board_never_blocks_the_email(tmp_path, monkeypatch):
    _, conn = board_db(tmp_path)

    def boom(*a, **kw):
        raise RuntimeError("database is locked")
    monkeypatch.setattr(store, "add_card", boom)
    n = Notifier()
    res = _cycle(_v1_store(tmp_path), n, tick.V1Board(conn))
    assert res.emailed == 1 and len(n.sent) == 1


def test_board_object_that_raises_still_counts_the_email(tmp_path):
    class Broken:
        def add_v1_job(self, row, tailored):
            raise RuntimeError("boom")
    n = Notifier()
    assert _cycle(_v1_store(tmp_path), n, Broken()).emailed == 1


def test_paused_v1_adds_no_card_but_the_tick_still_works(tmp_path, monkeypatch):
    _, conn = board_db(tmp_path)
    _cycle(_v1_store(tmp_path))          # the paused branch: no notifier, no board
    assert store.counts(conn)["to_apply"] == 0
    queued = add(conn, job_id="9999", job_text="t" * 80)
    store.approve(conn, queued, NOW)
    _fake_alerts(monkeypatch, FakeImap())
    n = Notifier()
    res = _tick(conn, now=ph(8), engine=FakeEngine(), notifier=n,
                imap=tick.ImapSettings("imap.example", "u", "p"))
    assert res.alerts.added == 4 and res.written == 1 and res.digest_sent
    assert store.get_card(conn, queued)["message_state"] == "ready"
