"""Compose alert emails (subject + plain text + HTML).

Two builders:
- build_job_email: pre-AI alert (raw description + detected screening hints).
- build_tailored_email: full AI package (cover letter + answered questions + token),
  used when a profile is configured. All job-supplied/LLM text is HTML-escaped.
"""

from __future__ import annotations

import base64
import html as _html
import json
from typing import Mapping
from urllib.parse import urldefrag

from applyfirst.sources.onlinejobsph import _ID_RE

# The Chrome extension (extension/lib/payload.js) reads this marker and these caps.
_FRAGMENT_KEY = "agad"
_MAX_SUBJECT = 200          # UTF-16 units, the same count as JS String.length
_MAX_MESSAGE = 5000
_MAX_JOB_ID_DIGITS = 12


def _get(job: Mapping, key: str):
    try:
        return job[key]
    except (KeyError, IndexError):
        return None


def _meta(job: Mapping):
    return (
        _get(job, "title") or "(untitled)",
        _get(job, "url") or "",
        _get(job, "employment_type") or "—",
        _get(job, "salary_text") or "—",
        _get(job, "posted_at") or "?",
        _get(job, "matched_keyword") or "—",
    )


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def build_apply_link(url: str, subject: str | None, message: str | None) -> str:
    """The job URL with the Subject and Message tucked after ``#agad=`` for the extension.

    Returns the plain ``url`` when the job id can't be read, both texts are empty, or a
    text is over its cap. The part after ``#`` is not sent to onlinejobs.ph, but Gmail's
    link wrapper and browser history can keep the full link. It only holds the same
    Subject and Message already in this email.
    """
    base = urldefrag(url).url
    match = _ID_RE.search(base)
    subj, msg = subject or "", message or ""
    if not match or len(match.group(1)) > _MAX_JOB_ID_DIGITS or not (subj or msg):
        return url
    try:
        if _utf16_len(subj) > _MAX_SUBJECT or _utf16_len(msg) > _MAX_MESSAGE:
            return url
        raw = json.dumps({"v": 1, "j": match.group(1), "s": subj, "m": msg},
                         ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate, which JS would encode differently
        return url
    payload = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    return f"{base}#{_FRAGMENT_KEY}={payload}"


def build_job_email(job: Mapping, hints: list[str]) -> tuple[str, str, str]:
    title, url, etype, salary, posted, keyword = _meta(job)
    desc = (_get(job, "raw_description") or "").strip()

    subject = f"🆕 {title} [{etype}] — onlinejobs.ph"
    lines = [
        title, "",
        f"Type: {etype}    Salary: {salary}",
        f"Posted: {posted} UTC    Matched keyword: {keyword}",
        f"Apply: {url}",
    ]
    if hints:
        lines += ["", "📋 Application instructions detected — make sure you answer these:"]
        lines += [f"   • {h}" for h in hints]
    lines += ["", "─" * 30, "JOB DESCRIPTION", "─" * 30,
              desc or "(no description captured)", "", "— Caught by Agad"]
    text = "\n".join(lines)

    esc = _html.escape
    hints_html = ""
    if hints:
        items = "".join(f"<li>{esc(h)}</li>" for h in hints)
        hints_html = ('<div style="background:#FFF6E6;border:1px solid #F0C274;border-radius:8px;'
                      'padding:10px 14px;margin:12px 0"><strong>📋 Application instructions detected'
                      f'</strong><ul style="margin:6px 0 0">{items}</ul></div>')
    body = esc(desc) if desc else "(no description captured)"
    html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;color:#111">'
        f'<h2 style="margin:0 0 6px">{esc(title)}</h2>'
        f'<p style="color:#555;margin:0 0 10px">{esc(etype)} · {esc(salary)} · posted '
        f'{esc(str(posted))} UTC · matched &ldquo;{esc(keyword)}&rdquo;</p>'
        f'<p style="margin:0 0 12px"><a href="{esc(url)}" style="background:#0B6BC7;color:#fff;'
        'padding:9px 16px;border-radius:6px;text-decoration:none;display:inline-block">'
        'Apply on onlinejobs.ph</a></p>'
        f'{hints_html}'
        '<h3 style="margin:16px 0 6px">Job description</h3>'
        '<pre style="white-space:pre-wrap;font-family:inherit;background:#f6f7f9;padding:12px;'
        f'border-radius:8px;margin:0">{body}</pre>'
        '<p style="color:#9ca3af;font-size:12px;margin-top:14px">Caught by Agad</p>'
        "</div>"
    )
    return subject, text, html


def build_tailored_email(job: Mapping, package, ai_available: bool,
                         pdf_filename: str | None = None,
                         pdf_failed: bool = False, *,
                         fill_link: bool = False) -> tuple[str, str, str]:
    """``fill_link`` (V1 only) puts the Subject and Message into the HTML Apply button's
    link for the Chrome extension. Off by default, so the SaaS email never changes."""
    title, url, etype, salary, posted, keyword = _meta(job)

    subject = f"🆕 {title} [{etype}] — onlinejobs.ph"
    lines = [
        title, "",
        f"Type: {etype}    Salary: {salary}",
        f"Posted: {posted} UTC    Matched keyword: {keyword}",
        f"Apply: {url}", "",
    ]
    if not ai_available:
        lines += ["(AI unavailable — answers are blank; edit before sending.)", ""]
    if package.application_subject:
        lines += ["📌 SUBJECT TO PASTE", "─" * 30, package.application_subject, ""]
    if package.compliance_token:
        lines += [f"⚠ START YOUR REPLY WITH: {package.compliance_token}", ""]
    lines += ["✍️ MESSAGE — READY-TO-PASTE COVER LETTER", "─" * 30, package.cover_letter or "—", ""]
    if package.screening_questions:
        lines += ["📋 SCREENING QUESTIONS — DRAFTED ANSWERS", "─" * 30]
        for i, qa in enumerate(package.screening_questions, 1):
            lines += [f"{i}. Q: {qa.question}",
                      f"   A: {qa.drafted_answer or '(answer manually)'}", ""]
    if pdf_filename:
        lines += [f"📎 Tailored resume attached: {pdf_filename}", ""]
    elif pdf_failed:
        lines += ["⚠ Resume PDF could not be generated — run `applyfirst tailor` "
                  "to make one manually.", ""]
    if package.digest:
        lines += ["─" * 30, "WHAT THEY WANT", "─" * 30, package.digest, ""]
    lines += ["— Caught & tailored by Agad"]
    text = "\n".join(lines)

    esc = _html.escape
    href = (build_apply_link(url, package.application_subject, package.cover_letter)
            if fill_link else url)
    warn = "" if ai_available else ('<p style="color:#b45309">AI unavailable — answers blank; '
                                    "edit before sending.</p>")
    token = ""
    if package.compliance_token:
        token = ('<p style="background:#DCEFFB;border:1px solid #86CBF2;color:#0B2545;'
                 'border-radius:6px;padding:8px 12px"><strong>⚠ Start your reply with:</strong> '
                 f'{esc(package.compliance_token)}</p>')
    subj_html = ""
    if package.application_subject:
        subj_html = ('<h3 style="margin:16px 0 6px">📌 Subject to paste</h3>'
                     '<pre style="white-space:pre-wrap;font-family:inherit;background:#EEF7FD;'
                     'border:1px solid #BFE3F8;color:#0B2545;padding:12px;border-radius:8px;'
                     'margin:0">'
                     f'{esc(package.application_subject)}</pre>')
    qa_html = ""
    if package.screening_questions:
        items = "".join(
            f"<li style='margin-bottom:8px'><strong>Q:</strong> {esc(q.question)}<br>"
            f"<strong>A:</strong> {esc(q.drafted_answer or '(answer manually)')}</li>"
            for q in package.screening_questions
        )
        qa_html = f'<h3 style="margin:16px 0 6px">Screening questions — drafted answers</h3><ol>{items}</ol>'
    if pdf_filename:
        pdf_html = f'<p>📎 Tailored resume attached: {esc(pdf_filename)}</p>'
    elif pdf_failed:
        pdf_html = ('<p style="color:#b45309">⚠ Resume PDF could not be generated — '
                    "run <code>applyfirst tailor</code> to make one manually.</p>")
    else:
        pdf_html = ""
    digest_html = ""
    if package.digest:
        digest_html = ('<h3 style="margin:16px 0 6px">What they want</h3>'
                       '<p style="white-space:pre-wrap;color:#555;margin:0">'
                       f'{esc(package.digest)}</p>')
    html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;color:#111">'
        f'<h2 style="margin:0 0 4px">{esc(title)}</h2>'
        f'<p style="color:#555;margin:0 0 8px">{esc(etype)} · {esc(salary)} · posted '
        f'{esc(str(posted))} UTC · matched &ldquo;{esc(keyword)}&rdquo;</p>'
        f'<p><a href="{esc(href)}" style="background:#0B6BC7;color:#fff;padding:9px 16px;'
        'border-radius:6px;text-decoration:none;display:inline-block">Apply on onlinejobs.ph</a></p>'
        f'{warn}{token}{subj_html}'
        '<h3 style="margin:16px 0 6px">Message — ready-to-paste cover letter</h3>'
        '<pre style="white-space:pre-wrap;font-family:inherit;background:#f6f7f9;padding:12px;'
        f'border-radius:8px;margin:0">{esc(package.cover_letter or "—")}</pre>'
        f'{qa_html}{pdf_html}{digest_html}'
        '<p style="color:#9ca3af;font-size:12px;margin-top:14px">Caught &amp; tailored by Agad</p>'
        "</div>"
    )
    return subject, text, html


_DIGEST_MAX_INTERVIEWS = 10


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def build_board_digest(new_count: int, interviews: list[Mapping],
                       board_url: str) -> tuple[str, str, str]:
    """The owner's 8 am Job board email: new jobs waiting, today's interviews, one link.

    Each interview mapping carries ``title``, ``employer`` (or None) and ``time_text`` (already
    in Philippine time). Every value is escaped in the HTML part.
    """
    n, m = new_count, len(interviews)
    link = f"{board_url.rstrip('/')}/owner/board?col=new"
    if n and m:
        subject = f"{_plural(n, 'new job')} and {_plural(m, 'interview')} today"
    elif n:
        subject = f"{_plural(n, 'new job')} on your board"
    elif m == 1:
        subject = f"Interview today: {_get(interviews[0], 'title') or '(untitled)'}"
    else:
        subject = f"{_plural(m, 'interview')} today"
    shown = interviews[:_DIGEST_MAX_INTERVIEWS]
    more = m - len(shown)

    def line(i: Mapping) -> str:
        who = _get(i, "employer")
        return (f"{_get(i, 'title') or '(untitled)'}" + (f", {who}" if who else "")
                + f", {_get(i, 'time_text') or ''}")

    lines = [f"{_plural(n, 'new job')} waiting on your board."] if n else []
    if shown:
        lines += ["", "Interviews today:"] + [f"- {line(i)}" for i in shown]
        if more:
            lines.append(f"and {more} more")
    lines += ["", f"Open your board: {link}"]
    text = "\n".join(lines)

    esc = _html.escape
    items = "".join(f'<li style="margin-bottom:4px">{esc(line(i))}</li>' for i in shown)
    if more:
        items += f"<li>and {more} more</li>"
    html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.5;'
        'color:#0B2545">'
        + (f'<p style="margin:0 0 10px">{esc(_plural(n, "new job"))} waiting on your board.</p>'
           if n else "")
        + (f'<h3 style="margin:12px 0 6px">Interviews today</h3><ul>{items}</ul>' if shown else "")
        + f'<p style="margin:12px 0"><a href="{esc(link)}" style="background:#0B6BC7;color:#fff;'
        'padding:9px 16px;border-radius:6px;text-decoration:none;display:inline-block">'
        'Open your board</a></p></div>'
    )
    return subject, text, html
