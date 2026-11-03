"""Guards for the premium look (premium pass v2, .noxa/trim-agad-homepage/premium-spec.md).

The first premium redesign removed the busy motion (the hero scene, the aura, the scroll story, the
scroll reveal and the confetti) and put every page on the journey look so each one follows the
phone's light or dark setting. Premium pass v2 then took out the navy slabs and their grid and
light-sweep signature: one calm ground, hairline cards, pill buttons, and the smooth part in CSS
only (the homepage window rises in once, and section content rises 24px and fades in as it
scrolls into view). These tests keep it that way: the removed files and the old signature stay
gone, the homepage motion stays CSS-only, transform and opacity only, opt-in and absent from
Connect Gmail and the app pages, the one blur is the static header glass, no text drops under
13px, no script builds HTML, and every colour role has a dark value.
"""

from __future__ import annotations

import re

import pytest

from _journey_css import (
    JOURNEY_CSS, JOURNEY_TEMPLATES, STATIC, TEMPLATES, decls, iter_rules, read_css,
)
from _saas_client import client_for

APP_CSS = STATIC / "css" / "app.css"
MOTION_CSS = STATIC / "css" / "motion.css"
OWN_CSS = sorted((STATIC / "css").glob("*.css"))
OWN_JS = sorted((STATIC / "js").glob("*.js"))
PAGE_TEMPLATES = sorted(p.name for p in TEMPLATES.glob("*.html")
                        if not p.name.startswith("_") and p.name != "base.html")
REMOVED = ["css/hero.css", "css/story.css", "js/scene.js", "js/reveal.js",
           "vendor/canvas-confetti-1.9.4.js", "licenses/canvas-confetti-ISC.txt"]
NO_PREF = re.compile(r"prefers-reduced-motion:\s*no-preference")
TIME = re.compile(r"(?<![\w.-])(\d*\.?\d+)(ms|s)(?![\w-])")
# The fixed brand palette (scheme-free on purpose: navy bands, the frozen button blue, status
# scales). Every other colour token app.css defines names a role and must follow dark mode.
PALETTE = re.compile(r"--(?:navy|blue|sky|green|amber|red)-\d+$|--(?:grad|glow|shadow)-")
COLOUR = re.compile(r"^(?:#[0-9A-Fa-f]{3,8}|rgba?\(.*\)|var\(--(?:navy|blue|sky|green|amber|red)-\d+\))$"
                    r"|^0 \d")


def _keyframes(css: str) -> dict[str, set[str]]:
    """{name: properties its frames set} for every @keyframes in comment-free CSS."""
    out = {}
    for sel, body, _chain in iter_rules(css):
        m = re.match(r"@keyframes\s+([\w-]+)", sel)
        if m:
            out[m.group(1)] = set(re.findall(r"([\w-]+)\s*:", body))
    return out


def _seconds(value: str) -> list[float]:
    return [float(n) / (1000 if unit == "ms" else 1) for n, unit in TIME.findall(value)]


# 1 -----------------------------------------------------------------------------------------------

def test_the_removed_files_are_gone_and_nothing_names_them():
    for rel in REMOVED:
        assert not (STATIC / rel).exists(), f"{rel} is back"
    names = [r.rsplit("/", 1)[1] for r in REMOVED]
    for path in [*TEMPLATES.glob("*.html"), *OWN_CSS, *OWN_JS]:
        text = path.read_text(encoding="utf-8")
        found = [n for n in names if n in text]
        assert found == [], f"{path.name} still names {found}"


# 2 -----------------------------------------------------------------------------------------------

def test_no_template_prints_a_confetti_source_or_the_celebrate_switch():
    for path in TEMPLATES.glob("*.html"):
        text = path.read_text(encoding="utf-8")
        assert "data-burst-src" not in text and "CELEBRATE" not in text, path.name


# 3 -----------------------------------------------------------------------------------------------

def test_every_page_template_wears_the_look():
    assert sorted(JOURNEY_TEMPLATES) == PAGE_TEMPLATES


@pytest.mark.parametrize("path", ["/", "/login", "/privacy", "/terms"])
def test_every_public_page_follows_the_phone_light_or_dark(saas_cfg, path):
    html = client_for(saas_cfg).get(path).text
    assert html.count('<meta name="color-scheme" content="light dark">') == 1, path


# 4 -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", OWN_CSS, ids=lambda p: p.name)
def test_the_only_blur_is_the_static_header_glass(path):
    """Blur is slow on budget Android phones and the Facebook in-app browser, so nothing may use
    filter, and backdrop-filter only on the sticky header, only where the browser says it can
    (@supports, so the solid header stays the fallback), never moving."""
    bad = []
    for sel, body, chain in iter_rules(read_css(path)):
        d = decls(body)
        for prop in ("filter", "backdrop-filter", "-webkit-backdrop-filter"):
            if prop not in d:
                continue
            ok = (prop != "filter" and sel.strip() == ".site-header"
                  and any(c.startswith("@supports") and "backdrop-filter" in c for c in chain))
            if not ok:
                bad.append((sel, prop, chain))
        if any(re.search(r"(?:filter|blur)", d.get(k, "")) for k in ("transition", "animation")):
            bad.append((sel, "animates a blur", chain))
    assert bad == []


def test_people_who_ask_for_less_transparency_get_the_solid_header():
    css = read_css(JOURNEY_CSS)
    solid = [decls(body) for sel, body, chain in iter_rules(css) if sel.strip() == ".site-header"
             and any("prefers-reduced-transparency:reduce" in c.replace(" ", "") for c in chain)]
    assert solid and solid[-1].get("backdrop-filter") == "none"
    assert solid[-1].get("background") == "var(--j-surface)"


# 5 -----------------------------------------------------------------------------------------------

def test_the_navy_slabs_and_the_old_signature_are_gone():
    for path in [*OWN_CSS, *TEMPLATES.glob("*.html")]:
        text = path.read_text(encoding="utf-8")
        found = [w for w in ("look-sig", "sig-grid", "sig-pass", "--band", "on-dark") if w in text]
        assert found == [], f"{path.name} still names {found}"


def _home_motion():
    """(selector, declarations, chain) for every app.css rule that animates."""
    return [(sel, decls(body), chain) for sel, body, chain in iter_rules(read_css(APP_CSS))
            if not sel.startswith("@keyframes")
            and {"animation", "animation-name", "animation-timeline"} & set(decls(body))]


def test_every_animation_waits_for_no_preference_and_moves_only_transform_or_opacity():
    css = read_css(APP_CSS)
    frames = _keyframes(css)
    for sel, d, chain in _home_motion():
        assert any(NO_PREF.search(c) for c in chain), f"{sel} moves without no-preference"
        names = [w.strip(",") for w in d.get("animation", "").split() if w.strip(",") in frames]
        for name in names:
            assert frames[name] <= {"opacity", "transform", "translate", "scale"}, (name, frames[name])
        value = d.get("animation", "")
        if "infinite" in value:
            assert sel.strip() == ".btn__spin", f"only the busy spinner may loop: {sel}"


def test_the_window_rises_in_once_and_the_scroll_parts_need_scroll_timelines():
    rules = _home_motion()
    load = [(d, c) for sel, d, c in rules if sel.strip() == ".window"
            and "animation-timeline" not in d]
    assert len(load) == 1
    first = load[0][0]["animation"].split(",")[0]
    assert sum(_seconds(first)) <= 1.2, f"the window's entrance runs too long: {first}"
    timed = [(sel, d, c) for sel, d, c in rules if "animation-timeline" in d]
    assert {sel.strip() for sel, _d, _c in timed} == {".window", ".reveal"}
    for sel, d, chain in timed:
        assert any(c.startswith("@supports") and "animation-timeline" in c for c in chain), sel
        assert "view()" in d["animation-timeline"], sel


def test_the_reveal_only_lives_on_the_homepage():
    for path in TEMPLATES.glob("*.html"):
        if path.name == "home.html":
            continue
        classes = {c for attr in re.findall(r'class="([^"]*)"', path.read_text(encoding="utf-8"))
                   for c in attr.split()}
        assert not classes & {"reveal", "window"}, path.name


# 6 -----------------------------------------------------------------------------------------------

def test_connect_gmail_never_moves_on_scroll(saas_cfg):
    from _saas_client import seed_user
    src = (TEMPLATES / "onboarding_connect_gmail.html").read_text(encoding="utf-8")
    assert "reveal" not in src and "look-sig" not in src
    for activated in (False, True):
        user = seed_user(saas_cfg, sub=f"plain{activated}", email=f"plain{activated}@example.com",
                         profile=True, activated=activated)
        html = client_for(saas_cfg, user).get("/onboarding/connect_gmail").text
        assert "reveal" not in html and "look-sig" not in html, f"activated={activated}"


# 7 -----------------------------------------------------------------------------------------------

def test_the_calm_cue_replaces_confetti_once_and_only_when_fresh_and_welcome():
    css = read_css(MOTION_CSS)
    frames = _keyframes(css)
    cues = [(sel, decls(body), chain) for sel, body, chain in iter_rules(css)
            if "af-ring" in decls(body).get("animation", "")]
    assert len(cues) == 1, "one ring rule"
    sel, d, chain = cues[0]
    assert sel.startswith("html:not([data-still]) [data-fresh]"), sel
    assert any(NO_PREF.search(c) for c in chain)
    assert frames["af-ring"] <= {"opacity", "transform"}
    assert "infinite" not in d["animation"] and not re.search(r"\s\d+\s*$", d["animation"]), \
        "the ring plays exactly once"
    assert "af-radar" not in css, "the old double radar is gone"


# 8 -----------------------------------------------------------------------------------------------

def _px(value: str) -> float | None:
    v = value.replace("!important", "").strip()
    m = re.fullmatch(r"(\d*\.?\d+)(px|rem)", v)
    return float(m.group(1)) * (1 if m.group(2) == "px" else 16) if m else None


@pytest.mark.parametrize("path", OWN_CSS, ids=lambda p: p.name)
def test_no_own_stylesheet_sets_text_under_13px(path):
    css = read_css(path)
    small = []
    for sel, body, _chain in iter_rules(css):
        for prop, value in decls(body).items():
            if prop == "font-size" or prop.startswith("--fs-"):
                px = _px(value)                       # px and rem only; em and % follow a parent
                if px is not None and px < 13:
                    small.append((sel, prop, value))
    assert small == []


# 9 -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", OWN_CSS, ids=lambda p: p.name)
def test_every_downloaded_face_swaps_and_comes_from_our_fonts_folder(path):
    for sel, body, _chain in iter_rules(read_css(path)):
        if not sel.startswith("@font-face"):
            continue
        d = decls(body)
        urls = re.findall(r'url\("?([^")]+)"?\)', d.get("src", ""))
        if urls:
            assert d.get("font-display") == "swap", d
            assert all(u.startswith("../fonts/") for u in urls), urls


# 10 ----------------------------------------------------------------------------------------------

def test_safe_is_only_in_the_icon_macro_exactly_once():
    hits = {p.name: len(re.findall(r"\|\s*safe\b", p.read_text(encoding="utf-8")))
            for p in TEMPLATES.glob("*.html")}
    assert {k: v for k, v in hits.items() if v} == {"_icons.html": 1}


# 11 ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", OWN_JS, ids=lambda p: p.name)
def test_no_script_builds_html_or_calls_the_network(path):
    text = path.read_text(encoding="utf-8")
    found = [w for w in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write",
                         "eval(", "fetch(") if w in text]
    assert found == []


# 12 (moved from test_saas_story.py) ---------------------------------------------------------------

def test_no_token_is_silently_redefined_by_the_onboarding_motion_layer():
    """motion.css loads after app.css on the signed-in pages and its layer wins, so a token with
    the same name would quietly change there. --ease-settle collided once."""
    app = set(re.findall(r"(--[\w-]+)\s*:", read_css(APP_CSS)))
    motion = set(re.findall(r"(--[\w-]+)\s*:", read_css(MOTION_CSS)))
    assert app & motion == set()


# 13 ----------------------------------------------------------------------------------------------

def _app_tokens(dark: bool) -> dict[str, str]:
    out = {}
    for sel, body, chain in iter_rules(read_css(APP_CSS)):
        if sel.strip() != ":root" or not chain or chain[0] != "@layer tokens":
            continue
        is_dark = any("prefers-color-scheme" in c and "dark" in c for c in chain[1:])
        if is_dark == dark:
            out.update({k: v for k, v in decls(body).items() if k.startswith("--")})
    return out


def _journey_points() -> set[str]:
    """The app.css surface and text tokens journey.css re-points at its own --j-* tokens, which
    have their dark values there (section 2)."""
    return {k for sel, body, _c in iter_rules(read_css(JOURNEY_CSS)) if ":root" in sel
            for k, v in decls(body).items() if v.startswith("var(--j-")}


def test_every_colour_role_in_app_css_has_a_dark_value():
    light, dark = _app_tokens(False), _app_tokens(True)
    roles = {k for k, v in light.items() if COLOUR.match(v) and not PALETTE.search(k)}
    assert {"--ink", "--tint", "--accent", "--well", "--ink-faint"} <= roles, "sanity"
    assert sorted(roles - set(dark) - _journey_points()) == []
    assert set(dark) <= roles, "the dark block only redefines roles, never the brand palette"
