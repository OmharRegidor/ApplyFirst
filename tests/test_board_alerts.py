"""Alert emails from LinkedIn, Indeed and JobStreet land in New, read-only, deduped."""

from __future__ import annotations

import email
from email.policy import default as default_policy
from pathlib import Path

from test_board_store import NOW, board_db

from applyfirst.board import alerts, store

FIXTURES = Path(__file__).parent / "fixtures"
WORDS = ["python", "developer", "engineer", "automation"]


def _msg(name: str):
    return email.message_from_bytes((FIXTURES / f"board_alert_{name}.eml").read_bytes(),
                                    policy=default_policy)


def test_linkedin_email():
    jobs = alerts.parse_alert_email(_msg("linkedin"))
    assert [(j.site, j.site_job_id, j.title) for j in jobs] == [
        ("linkedin", "4012345678", "Senior Python Developer (Remote)"),
        ("linkedin", "4099999999", "Backend Engineer & Automation"),
        ("linkedin", "4055555555", "Senior Accountant")]
    assert jobs[0].url == "https://www.linkedin.com/jobs/view/4012345678/"


def test_indeed_email():
    jobs = alerts.parse_alert_email(_msg("indeed"))
    assert [(j.site_job_id, j.title) for j in jobs] == [
        ("0123456789abcdef", "Full Stack Developer - Remote"),
        ("aaaabbbbccccdddd", "Customer Service Representative")]
    assert jobs[0].url == "https://ph.indeed.com/viewjob?jk=0123456789abcdef"


def test_jobstreet_plain_text_email():
    jobs = alerts.parse_alert_email(_msg("jobstreet"))
    assert [(j.site_job_id, j.title) for j in jobs] == [
        ("81234567", "Software Engineer (Work from Home)"), ("81234999", "Data Entry Clerk")]


def test_other_senders_are_ignored():
    msg = _msg("linkedin")
    msg.replace_header("From", "Someone <news@example.com>")
    assert alerts.parse_alert_email(msg) == []


class FakeImap:
    """Records every call; serves the fixture emails with uids 1, 2, 3."""

    def __init__(self, files=("linkedin", "indeed", "jobstreet"), validity=b"7", fail=False):
        self.mail = {i + 1: (FIXTURES / f"board_alert_{n}.eml").read_bytes()
                     for i, n in enumerate(files)}
        self.validity, self.fail = validity, fail
        self.calls: list[tuple] = []

    def __call__(self, host, port, timeout):
        self.calls.append(("connect", host, port, timeout))
        if self.fail:
            raise OSError("network down")
        return self

    def login(self, user, password):
        self.calls.append(("login",))

    def select(self, box, readonly=False):
        self.calls.append(("select", box, readonly))
        return "OK", [b"3"]

    def response(self, name):
        return name, [self.validity]

    def uid(self, command, *args):
        self.calls.append(("uid", command) + args)
        if command == "SEARCH":
            low = 0
            if args[1] == "UID":
                low = int(args[2].split(":")[0])
            found = [u for u in self.mail if u >= low] or [max(self.mail)]
            return "OK", [" ".join(str(u) for u in found).encode()]
        return "OK", [(b"1 (BODY[] {10}", self.mail[int(args[0])]), b")"]

    def logout(self):
        self.calls.append(("logout",))


def _check(conn, imap, now=NOW):
    return alerts.fetch_alert_jobs("imap.example", "u", "p", conn, now=now, title_words=WORDS,
                                   imap_factory=imap)


def test_fetch_adds_on_topic_jobs_to_new_and_dedupes(tmp_path):
    _, conn = board_db(tmp_path)
    imap = FakeImap()
    res = _check(conn, imap)
    assert (res.found, res.added, res.skipped_off_topic, res.error) == (7, 4, 3, None)
    titles = {r["title"] for r in store.list_column(conn, "new")}
    assert titles == {"Senior Python Developer (Remote)", "Backend Engineer & Automation",
                      "Full Stack Developer - Remote", "Software Engineer (Work from Home)"}
    assert all(r["source"] == "alert" for r in store.list_column(conn, "new"))
    # read-only: opened read-only and fetched with BODY.PEEK, never a STORE
    assert ("select", "INBOX", True) in imap.calls
    fetches = [c for c in imap.calls if c[:2] == ("uid", "FETCH")]
    assert fetches and all(c[3] == "(BODY.PEEK[])" for c in fetches)
    assert not [c for c in imap.calls if c[:2] in (("uid", "STORE"), ("uid", "COPY"))]
    assert store.meta_get(conn, "imap_uid:7") == "3"
    # a second check reads only newer mail and adds nothing
    again = _check(conn, FakeImap())
    assert again.added == 0 and store.count_new(conn) == 4


def test_new_uidvalidity_rereads_without_duplicates(tmp_path):
    _, conn = board_db(tmp_path)
    _check(conn, FakeImap())
    res = _check(conn, FakeImap(validity=b"8"))
    assert res.added == 0 and res.found == 7
    assert store.meta_get(conn, "imap_uid:8") == "3" and store.meta_get(conn, "imap_uid:7") is None


def test_failure_sets_the_banner_once_and_clears_on_success(tmp_path, caplog):
    _, conn = board_db(tmp_path)
    res = _check(conn, FakeImap(fail=True))
    assert res.error == "OSError"
    first = store.meta_get(conn, "alerts_failing_since")
    assert first == store.ts(NOW)
    from datetime import timedelta
    _check(conn, FakeImap(fail=True), now=NOW + timedelta(hours=1))
    assert store.meta_get(conn, "alerts_failing_since") == first
    assert "network down" not in caplog.text
    _check(conn, FakeImap(), now=NOW + timedelta(hours=2))
    assert store.meta_get(conn, "alerts_failing_since") is None
    assert store.meta_get(conn, "alerts_last_ok_at") == store.ts(NOW + timedelta(hours=2))
