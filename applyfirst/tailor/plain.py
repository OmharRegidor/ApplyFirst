"""Plain-words cleanup run on every AI-written package.

The prompt already asks for simple everyday words, but the model still copies stiff
words straight from the job post ("scalable", "leverage"). This swaps the common ones
for plain words after the AI writes, so a busy owner gets the point in a few seconds.
Only the digest, the drafted answers and the cover letter are touched; the subject
line keeps its "<positioning> – <name>" separator.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from applyfirst.tailor.contract import TailoredPackage

# (pattern, replacement). Order matters: phrases before their single words.
_SWAPS: list[tuple[str, str]] = [
    (r"\bis seeking\b", "wants"),
    (r"\bare seeking\b", "want"),
    (r"\bseeking\b", "looking for"),
    (r",\s*scalable\b", ""),
    (r"\bscalable\s+", ""),
    (r"\bscalable\b", "able to grow"),
    (r"\bleveraging\b", "using"),
    (r"\bleverages\b", "uses"),
    (r"\bleveraged\b", "used"),
    (r"\bleverage\b", "use"),
    (r"\butilizing\b", "using"),
    (r"\butilizes\b", "uses"),
    (r"\butilized\b", "used"),
    (r"\butilize\b", "use"),
    (r"\bproficient (in|with)\b", r"good \1"),
    (r"\bproficiency (in|with)\b", r"skill \1"),
    (r"\bproficiency\b", "skill"),
    (r"\bproficient\b", "skilled"),
    (r"\bcutting-edge\b", "modern"),
    (r"\brobust\b", "solid"),
    (r"\bseamlessly\b", "smoothly"),
    (r"\bseamless\b", "smooth"),
    (r"\bstreamlining\b", "simplifying"),
    (r"\bstreamlines\b", "simplifies"),
    (r"\bstreamlined\b", "simpler"),
    (r"\bstreamline\b", "simplify"),
    (r"\bfacilitates\b", "helps with"),
    (r"\bfacilitate\b", "help with"),
    (r"\benhancing\b", "improving"),
    (r"\benhances\b", "improves"),
    (r"\benhanced\b", "improved"),
    (r"\benhance\b", "improve"),
    (r"\boptimizing\b", "improving"),
    (r"\boptimizes\b", "improves"),
    (r"\boptimized\b", "improved"),
    (r"\boptimization\b", "speed-up"),
    (r"\boptimize\b", "improve"),
    (r"\baccelerating\b", "speeding up"),
    (r"\baccelerates\b", "speeds up"),
    (r"\baccelerate\b", "speed up"),
    (r"\bensuring\b", "making sure"),
    (r"\bensures\b", "makes sure"),
    (r"\bensure\b", "make sure"),
    (r"\bstakeholders\b", "the team"),
    (r"\bsynergy\b", "teamwork"),
    (r"\s+[—–]\s+", ", "),  # a dash between words in a sentence
    (r"—", ", "),
]
_COMPILED = [(re.compile(p, re.IGNORECASE), r) for p, r in _SWAPS]
_URL = re.compile(r"\S+\.\S+/\S*|https?://\S+")


def _keep_case(match: re.Match, repl: str) -> str:
    out = match.expand(repl)
    first = match.group(0)[:1]
    return out[:1].upper() + out[1:] if first.isupper() and out else out


def plain_words(text: str) -> str:
    """Swap stiff words for plain ones. Links are left exactly as written."""
    if not text:
        return text
    parts = _URL.split(text)
    links = _URL.findall(text)
    for i, part in enumerate(parts):
        for pattern, repl in _COMPILED:
            part = pattern.sub(lambda m, r=repl: _keep_case(m, r), part)
        parts[i] = part
    out = parts[0]
    for link, part in zip(links, parts[1:]):
        out += link + part
    return out


def _plain_letter(letter: str, token: str | None) -> str:
    """The post's required opening word or phrase must stay exactly as the employer wrote it."""
    if token and letter.startswith(token):
        return token + plain_words(letter[len(token):])
    return plain_words(letter)


def keep_greeting(letter: str, base_pitch: str, token: str | None = None) -> str:
    """Put the saved greeting paragraph back word for word.

    The AI is told to keep it, but it still tacks on a sentence or writes an opener above it.
    When the greeting is found in the letter, anything before it is dropped (except the post's
    required opening word) and its paragraph is reset to the saved text."""
    greeting = (base_pitch or "").strip().split("\n\n")[0].strip()
    start = letter.find(greeting) if greeting else -1
    if start < 0:
        return letter
    end = letter.find("\n\n", start)
    rest = letter[end:] if end >= 0 else ""
    head = f"{token}\n\n" if token and start > 0 and letter.startswith(token) else ""
    return head + greeting + _drop_added_paragraphs(rest, base_pitch)


def _paragraph_key(paragraph: str) -> str:
    """How a saved paragraph is recognised after the AI reorders or trims it: the text of its
    first line up to a colon ("What I've built:", "Tools:"), else its first 20 characters."""
    first = paragraph.strip().split("\n")[0].strip()
    return first.split(":")[0].strip().lower() if ":" in first else first[:20].lower()


def _drop_added_paragraphs(rest: str, base_pitch: str) -> str:
    """Drop the AI's own paragraphs between the greeting and the next saved paragraph.
    An "Availability:" line is kept, since the rules allow it when the post asks."""
    keys = {_paragraph_key(p) for p in base_pitch.strip().split("\n\n")[1:] if p.strip()}
    keys.add("availability")
    parts = rest.split("\n\n")
    i = 1  # parts[0] is the empty text right after the greeting
    while i < len(parts) and _paragraph_key(parts[i]) not in keys:
        i += 1
    if i == len(parts):  # no saved paragraph found after it, so change nothing
        return rest
    return "\n\n".join(parts[:1] + parts[i:])


_LINK = re.compile(r"https?://[^\s<>()\[\]]+[^\s<>()\[\].,;:!?'\"]")
# A bare domain like "sweetblooms.ph", never part of a URL or an email address.
_DOMAIN = re.compile(r"(?<![\w./@:-])(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[^\s<>()\[\]]*[^\s<>()\[\].,;:!?])?",
                     re.IGNORECASE)


def keep_links(letter: str, base_pitch: str) -> str:
    """Put the saved links back exactly as written.

    The AI copies links from the saved message but sometimes garbles one while rewriting
    ("apps.apps.apple.com"). A link in the letter that is not in the saved message but is
    nearly the same as a saved one is reset to the saved one. A link nothing like any saved
    link (one the job post asked for, say) is left alone."""
    for pattern in (_LINK, _DOMAIN):
        saved = set(pattern.findall(base_pitch or ""))
        if not saved:
            continue

        def fix(m: re.Match[str]) -> str:
            link = m.group(0)
            if link in saved:
                return link
            best = max(saved, key=lambda s: SequenceMatcher(None, link, s).ratio())
            return best if SequenceMatcher(None, link, best).ratio() >= 0.9 else link

        letter = pattern.sub(fix, letter)
    return letter


def plain_package(package: TailoredPackage) -> TailoredPackage:
    return package.model_copy(update={
        "digest": plain_words(package.digest),
        "cover_letter": _plain_letter(package.cover_letter, package.compliance_token),
        "screening_questions": [
            qa.model_copy(update={"drafted_answer": plain_words(qa.drafted_answer)})
            for qa in package.screening_questions
        ],
    })
