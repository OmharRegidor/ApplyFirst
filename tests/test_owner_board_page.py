"""Job board page template checks (owner_board.html, board.css), rendered straight from the
template with a sample context shaped like the plan's Props sketch. The routes are tested in
tests/test_owner_board.py; this file checks what the page prints for each state."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from applyfirst.saas import app as app_module

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "applyfirst" / "saas" / "templates"
BOARD_CSS = ROOT / "applyfirst" / "saas" / "static" / "css" / "board.css"
COLS = [("new", "New"), ("to_apply", "To apply"), ("applied", "Applied"), ("replied", "Replied"),
        ("interview", "Interview"), ("offer", "Offer"), ("rejected", "Rejected"), ("no_reply", "No reply")]
EVIL = '<script>alert(1)</script>"><img src=x onerror=alert(2)>'


class _User:
    email = "owner@example.com"
    display_name = "Owner"


def _card(cid, col, **kw):
    c = {"id": cid, "title": "Job " + str(cid), "employer": "Acme", "site": "linkedin", "site_label": "LinkedIn",
         "href": f"https://www.linkedin.com/jobs/view/{cid}0000/", "apply_href": f"https://www.linkedin.com/jobs/view/{cid}0000/",
         "col": col, "message_state": "none", "message_subject": None, "message_body": None, "has_job_text": True,
         "pay_text": None, "pay_offered": None, "interview_text": None, "interview_date": "", "interview_time": "",
         "applied_text": None}
    c.update(kw)
    return c


def _ctx(cards=None, **kw):
    cards = cards or {}
    ctx = {
        "user": _User(), "csrf_token": "tok", "active_col": "new",
        "columns": [{"key": k, "label": lbl, "count": len(cards.get(k, [])), "cards": cards.get(k, []), "more": 0}
                    for k, lbl in COLS],
        "skipped": [], "skipped_count": 0, "upcoming": [], "flash": None, "add_error": None, "add_value": "",
        "alerts_problem_since": None, "next_check": "9:30 am", "ext_token": None, "ext_connected": False,
        "column_choices": COLS,
    }
    ctx.update(kw)
    return ctx


def _render(ctx) -> str:
    return app_module._TEMPLATES.env.get_template("owner_board.html").render(ctx)


SAMPLE = {
    "new": [_card(1, "new", title="Senior Python Developer (Remote)", has_job_text=False)],
    "to_apply": [_card(2, "to_apply", title="Full Stack Developer", site="onlinejobs", site_label="onlinejobs.ph",
                       message_state="ready", message_body="Hi team,\nI build things.")],
    "applied": [_card(3, "applied", title="Backend Engineer", site="indeed", site_label="Indeed",
                      applied_text="Applied 9 Dec")],
}


def test_page_shows_8_columns_with_counts_tabs_and_one_primary_button():
    html = _render(_ctx(SAMPLE))
    for key, label in COLS:
        assert f'id="col-{key}"' in html
        assert f'href="/owner/board?col={key}#col-{key}"' in html
        assert f'id="ch-{key}">{label}</h2>' in html
    assert html.count("btn--primary") == 1
    assert re.search(r'btn btn--primary[^>]*>.*?<span>Add job</span>', html)
    assert 'aria-current="page">New <span class="board-count">1</span>' in html
    assert 'class="board-col is-active" id="col-new"' in html
    for cid in (1, 2, 3):
        assert f'id="card-{cid}"' in html
    assert "Upcoming interviews" not in html          # the strip takes no space when empty


def test_each_card_has_one_main_action_and_carries_back():
    html = _render(_ctx(SAMPLE, active_col="to_apply"))
    new = html[html.index('id="card-1"'):html.index('id="card-2"')]
    assert new.count("btn--secondary") >= 1 and "<span>Approve</span>" in new and "<span>Skip</span>" in new
    assert "Paste job text" in new and "No job text yet" in new
    ready = html[html.index('id="card-2"'):html.index('id="card-3"')]
    assert '<span>Apply</span>' in ready and 'data-copy="#msg-2" hidden' in ready and 'id="msg-2"' in ready
    assert "<span>Mark applied</span>" in ready and '<input type="hidden" name="column" value="applied">' in ready
    applied = html[html.index('id="card-3"'):]
    assert 'name="column"' in applied and "<span>Move</span>" in applied
    forms = re.findall(r'<form[^>]*method="post"[^>]*>(.*?)</form>', html, re.S)
    card_forms = [f for f in forms if 'name="back"' in f]
    assert card_forms and all('name="back" value="to_apply"' in f for f in card_forms)
    assert all('name="csrf" value="tok"' in f for f in forms)


@pytest.mark.parametrize("state,text", [
    ("queued", "Writing your message. Ready in about 5 minutes."),
    ("failed", "Message not ready."),
    ("needs_text", "No job text yet."),
])
def test_to_apply_states(state, text):
    cards = {"to_apply": [_card(5, "to_apply", message_state=state, has_job_text=state != "needs_text")]}
    html = _render(_ctx(cards, active_col="to_apply"))
    assert text in html
    assert ("<span>Retry</span>" in html) == (state == "failed")


def test_empty_board_and_empty_columns():
    html = _render(_ctx())
    assert "No jobs yet" in html and 'id="col-new"' not in html and "Upcoming interviews" not in html
    html = _render(_ctx({"applied": SAMPLE["applied"]}))
    assert "No new jobs. Next check at 9:30 am." in html and "No cards here." in html


def test_upcoming_interviews_alerts_problem_flash_and_show_all():
    iv = _card(7, "interview", title="Backend Engineer", interview_text="15 Dec, 10:00 am",
               pay_offered="USD 1,500 a month", interview_date="2026-12-15", interview_time="10:00")
    cards = {"interview": [iv]}
    ctx = _ctx(cards, upcoming=[iv], alerts_problem_since="10 Dec, 6:30 pm", flash="moved")
    ctx["columns"][4]["more"] = 3
    ctx["columns"][4]["count"] = 53
    html = _render(ctx)
    assert "Upcoming interviews" in html
    assert re.search(r"Backend Engineer,</span> <time>15 Dec, 10:00 am</time>", html)
    assert "Pay offered:</b> <span>USD 1,500 a month</span>" in html
    assert 'value="2026-12-15"' in html and 'value="10:00"' in html
    assert "Could not check job alerts since 10 Dec, 6:30 pm." in html
    assert "Moved." in html
    assert "Show all 53" in html and 'href="/owner/board?col=interview&amp;all=interview#col-interview"' in html


def test_interview_card_without_a_date_asks_for_one():
    html = _render(_ctx({"interview": [_card(8, "interview")]}))
    assert "Add date and time in Details." in html


def test_bad_link_keeps_the_typed_text_escaped():
    html = _render(_ctx(SAMPLE, add_error="link", add_value=EVIL))
    assert "That is not a job link." in html
    assert EVIL not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert 'aria-invalid="true"' in html


def test_unknown_flash_is_never_printed():
    html = _render(_ctx(SAMPLE, flash=EVIL))
    assert "alert(1)" not in html


def test_untrusted_card_text_is_escaped():
    bad = _card(9, "to_apply", title=EVIL, employer=EVIL, pay_text=EVIL, pay_offered=EVIL, message_state="ready",
                message_body=EVIL, applied_text=EVIL)
    html = _render(_ctx({"to_apply": [bad]}, skipped=[_card(10, "skipped", title=EVIL)], skipped_count=1))
    assert "<script>alert(1)" not in html and "<img src=x" not in html


def test_skipped_fold_and_extension_token():
    html = _render(_ctx(SAMPLE, skipped=[_card(11, "skipped")], skipped_count=1, ext_token="tok_abc", ext_connected=True))
    assert "Skipped (1)" in html and "<span>Restore</span>" in html
    assert "/owner/board/cards/11/restore" in html
    assert 'id="ext-token">tok_abc</pre>' in html and "Connected" in html
    assert "tok_abc" not in _render(_ctx(SAMPLE))


def test_page_css_and_no_inline_script_or_style():
    src = (TEMPLATES / "owner_board.html").read_text(encoding="utf-8")
    assert "css/board.css" in src.split("{% block head_extra %}")[1].split("{% endblock %}")[0]
    assert "<script" not in src and "<style" not in src and " style=" not in src
    assert "|safe" not in src.replace(" ", "")
    assert "btn--primary" not in src         # the one primary button comes from ui.button's default


def test_board_css_palette_and_tokens():
    css = BOARD_CSS.read_text(encoding="utf-8")
    assert not re.search(r"\b(hsla?|oklch|color-mix)\(", css)
    assert "prefers-color-scheme" not in css
    hexes = set(re.findall(r"#[0-9A-Fa-f]{3,8}\b", css))
    assert hexes <= {"#000"}, hexes                  # the fade mask only; colours come from --j-* tokens
    assert "@media (max-width:767px)" in css


def test_dashboard_row_only_for_the_board_owner():
    src = (TEMPLATES / "dashboard.html").read_text(encoding="utf-8")
    block = src.split("{%- if board_owner | default(false) %}")[1].split("{%- endif %}")[0]
    assert 'href="/owner/board">Job board</a>' in block
