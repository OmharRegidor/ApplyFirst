"""Static guards for the homepage hero, the CTA gradient and the font.

The hero used to be a live canvas scene with CSS aura blobs, and these tests computed its contrast
from those layers. The premium redesign removed the scene, the aura and the scroll story, and the
premium pass v2 put the hero on the one calm page ground (no navy band), styled in app.css and
journey.css like every other page. What is left to pin here: the removed files stay gone, the
public pages still carry no onboarding motion, the head order the motion layer depends on, the one
gradient, and the font (Geist, the Creator Finder pass).
"""

from __future__ import annotations

import hashlib
import importlib.util
import re

import pytest
from fontTools.ttLib import TTFont

from _saas_client import client_for
from test_saas_motion import (
    MOTION_ASSETS, NON_APP_PAGES, REPO, STATIC, TEMPLATES, _five_pages, _strip_comments, _text,
)

APP_CSS = STATIC / "css" / "app.css"
BASE_HTML = STATIC.parents[0] / "templates" / "base.html"
JOURNEY_CSS = STATIC / "css" / "journey.css"
GEIST = {"latin": STATIC / "fonts" / "geist-5.3.0-latin-wght.woff2",
         "latin-ext": STATIC / "fonts" / "geist-5.3.0-latin-ext-wght.woff2"}
GEIST_LICENCE = STATIC / "licenses" / "OFL-geist.txt"
BUILD_GEIST = REPO / "tools" / "fonts" / "build_geist.py"
REMOVED = ("css/hero.css", "css/story.css", "js/scene.js", "js/reveal.js")


# --- the file names stay off the onboarding motion layer -------------------------------------

@pytest.mark.parametrize("name", ["journey.css", *(p.name for p in GEIST.values())])
def test_the_new_filenames_cannot_trip_the_public_page_guard(name):
    """M-2 forbids these substrings on the public pages. A file called, say, home-motion.css
    would contain 'motion.css' and fail that test the moment it loaded."""
    for banned in MOTION_ASSETS:
        assert banned not in name, f"{name} contains {banned!r}"


@pytest.mark.parametrize("path", NON_APP_PAGES)
def test_the_public_pages_still_carry_no_onboarding_motion(saas_cfg, path):
    html = client_for(saas_cfg).get(path).text
    assert [a for a in MOTION_ASSETS if a in html] == []


def test_no_page_loads_the_removed_hero_scene_or_story(saas_cfg):
    pages = dict(_five_pages(saas_cfg))
    for path in NON_APP_PAGES:
        pages[path] = client_for(saas_cfg).get(path).text
    for path, html in pages.items():
        assert [r for r in REMOVED if r in html] == [], path
    for rel in REMOVED:
        assert not (STATIC / rel).exists(), f"{rel} should be deleted"


# --- the head contract ------------------------------------------------------------------------

def test_the_locked_head_order_survives(saas_cfg):
    """app.css first, then the page stylesheets, then the deferred app.js. On the five signed-in
    pages the onboarding motion head still sits between them, untouched."""
    pages = dict(_five_pages(saas_cfg))
    for path in NON_APP_PAGES:
        pages[path] = client_for(saas_cfg).get(path).text
    for path, html in pages.items():
        tags = re.findall(r"<(?:link|script)\b[^>]*>", html)
        at = {}
        for i, tag in enumerate(tags):
            for asset in ("css/app.css", "css/journey.css", "js/app.js"):
                if asset in tag:
                    at.setdefault(asset, i)
        assert "css/app.css" in at and "js/app.js" in at, path
        assert at["css/app.css"] < at["js/app.js"], f"{path}: app.css must come first"
        if "css/journey.css" in at:
            assert at["css/app.css"] < at["css/journey.css"] < at["js/app.js"], path


# --- the gradient -----------------------------------------------------------------------------

def test_exactly_one_button_carries_a_gradient():
    """The house rule is one primary per view, so one gradient per view. If a second .btn
    variant grows a background-image the hierarchy stops reading."""
    css = _strip_comments(_text(APP_CSS))
    grads = set()
    for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        if "background-image" in body and "grad-" in body and ".btn" in sel:
            for part in sel.split(","):
                m = re.search(r"\.btn--[a-z]+", part)
                if m:
                    grads.add(m.group(0))
    assert grads == {".btn--primary"}, f"gradients on {sorted(grads)}"


def test_no_sheen_survives_on_a_light_button():
    """Measured when the hero was dark: a white sweep over the light gradient drops the white
    label to 3.33:1 for the whole pass. The hero is light now, so the sheen has no home."""
    css = _strip_comments(_text(APP_CSS))
    assert "cta-sheen" not in css, "the sheen is back on a surface that cannot carry it"
    for sel, body in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        if ".btn--primary::after" in sel:
            assert "content:" not in body, f"a sheen box on a light button: {sel.strip()}"


# --- the font contract ------------------------------------------------------------------------
# Every page loads journey.css, which asks for Geist everywhere (the Creator Finder pass): two
# Fontsource subset files, pinned by sha256 in tools/fonts/build_geist.py, declared in journey.css
# only, never preloaded, with a metric-matched local fallback so the swap barely moves text.
# app.css keeps the device font, so a page without journey.css still reads.

def _builder():
    """tools/fonts/build_geist.py, loaded by path, so the tests and the build share one formula."""
    spec = importlib.util.spec_from_file_location("build_geist", BUILD_GEIST)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _faces(css: str) -> list[dict[str, str]]:
    """Every @font-face in a stylesheet as {descriptor: value} with spaces collapsed."""
    return [{k: " ".join(v.split()) for k, v in re.findall(r"([\w-]+)\s*:\s*([^;]+)", body)}
            for body in re.findall(r"@font-face\s*\{([^}]*)\}", _strip_comments(css))]


def test_app_css_keeps_the_device_font_and_never_asks_for_geist():
    css = _text(APP_CSS)
    faces = re.findall(r"@font-face\s*\{[^}]*\}", css)
    assert len(faces) == 1 and "Google Sans Button" in faces[0], (
        "only Google's own button face may be downloaded by app.css")
    m = re.search(r"--font-sans:\s*([^;]+);", css)
    assert m and m.group(1).strip().startswith("system-ui"), (
        f"--font-sans must lead with system-ui, got {m and m.group(1)!r}")
    for sheet in (APP_CSS, STATIC / "css" / "motion.css"):
        src = _text(sheet)
        assert "Geist" not in src and "Inter" not in src, f"{sheet.name} asks for a web font"


def test_the_fonts_folder_holds_exactly_what_the_stylesheets_ask_for():
    base = _text(BASE_HTML)
    assert "plus-jakarta" not in base and "inter-" not in base
    fonts = sorted(p.name for p in (STATIC / "fonts").glob("*.woff2"))
    assert fonts == sorted(["google-sans-button-500.woff2", *(p.name for p in GEIST.values())]), fonts
    assert not (STATIC / "licenses" / "OFL-inter.txt").exists(), "Inter's licence left with Inter"


def test_no_template_preloads_or_names_geist():
    """Never preloaded: font-display swap and the tuned fallback paint text at once, and a
    preload would fetch both files on every page whatever it prints."""
    for tpl in sorted(TEMPLATES.glob("*.html")):
        src = _text(tpl)
        assert "geist" not in src.lower(), f"{tpl.name} names Geist"


@pytest.mark.parametrize("subset", sorted(GEIST))
def test_each_geist_file_is_the_pinned_fontsource_file_under_its_cap(subset):
    b = _builder()
    data = GEIST[subset].read_bytes()
    assert data[:4] == b"wOF2", "the Geist file must be WOFF2"
    assert len(data) <= b.MAX_BYTES, f"{GEIST[subset].name} is {len(data)} B"
    assert hashlib.sha256(data).hexdigest() == b.FILES[subset][1], (
        "the Geist file changed: fetch it only with tools/fonts/build_geist.py, then re-pin")
    assert GEIST[subset].name == b.font_name(subset)


def test_the_geist_files_hold_what_the_pages_print():
    latin, ext = (TTFont(GEIST[s]).getBestCmap() for s in ("latin", "latin-ext"))
    need = [*range(0x20, 0x7F), *range(0xA0, 0xAD), *range(0xAE, 0x100),
            0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2022, 0x2026]
    assert [f"U+{c:04X}" for c in need if c not in latin] == []
    assert 0x20B1 in ext, "the peso sign lives in latin-ext"
    axes = [(a.axisTag, a.minValue, a.maxValue) for a in TTFont(GEIST["latin"])["fvar"].axes]
    assert axes == [("wght", 100, 900)], axes


def test_the_geist_faces_are_declared_in_journey_css_only():
    b = _builder()
    faces = _faces(_text(JOURNEY_CSS))
    geist = [f for f in faces if f["font-family"].strip('"') == "Geist Agad"]
    assert len(geist) == 2 and {f["font-family"].strip('"') for f in faces} == {
        "Geist Agad", "Geist Agad Fallback"}
    for face, subset in zip(geist, ("latin", "latin-ext")):
        assert face["font-display"] == "swap" and face["font-style"] == "normal"
        assert face["font-weight"] == "100 900"
        one_url = r'url\("\.\./fonts/' + re.escape(b.font_name(subset)) + r'"\) format\("woff2"\)'
        assert re.fullmatch(one_url, face["src"]), face["src"]
        assert face["unicode-range"].replace(" ", "") == b.FILES[subset][2]


def test_the_fallback_face_is_tuned_to_the_served_geist():
    fb = next(f for f in _faces(_text(JOURNEY_CSS))
              if f["font-family"].strip('"') == "Geist Agad Fallback")
    assert "url(" not in fb["src"], "the fallback face must never download anything"
    names = re.findall(r'local\("([^"]+)"\)', fb["src"])
    assert "Segoe UI" in names and "Roboto" in names, names
    want = _builder().fallback_descriptors(TTFont(GEIST["latin"]))
    assert {k: fb.get(k) for k in want} == want, f"retune Geist Agad Fallback to {want}"


def test_the_geist_licence_ships_beside_the_font():
    lic = _text(GEIST_LICENCE)
    assert "SIL OPEN FONT LICENSE Version 1.1" in lic and "The Geist Project Authors" in lic
    assert all(p.name in lic for p in GEIST.values()) and _builder().VERSION in lic


def test_the_build_script_pins_one_version_and_one_hash_per_file():
    b = _builder()
    assert re.fullmatch(r"\d+\.\d+\.\d+", b.VERSION) and f"@{b.VERSION}/" in b.BASE_URL
    assert set(b.FILES) == {"latin", "latin-ext"}
    assert all(re.fullmatch(r"[0-9a-f]{64}", sha) for _p, sha, _r in b.FILES.values())
    assert re.fullmatch(r"[0-9a-f]{64}", b.LICENCE_SHA256)


@pytest.mark.parametrize("subset", sorted(GEIST))
def test_the_geist_files_are_served_as_cached_fonts(saas_cfg, subset):
    r = client_for(saas_cfg).get(f"/static/fonts/{GEIST[subset].name}")
    assert r.status_code == 200
    assert r.headers["content-type"] == "font/woff2"
    assert r.headers["cache-control"] == "public, max-age=86400"
    assert r.headers.get("etag")
    assert r.content == GEIST[subset].read_bytes()


def test_the_headline_measure_is_font_relative_not_glyph_relative():
    """1ch is 0.732em in Plus Jakarta and 0.539em in Segoe UI, a 26% collapse. A ch-based cap on
    the hero headline would wrap it to three lines on every phone after the font swap."""
    css = _strip_comments(_text(APP_CSS))
    m = re.search(r"\.hero h1\s*\{([^}]*)\}", css)
    assert m, "the hero headline rule is gone"
    mw = re.search(r"max-width:\s*([^;]+);", m.group(1))
    assert mw and mw.group(1).strip().endswith("em"), (
        f"the headline cap must be em-based, got {mw and mw.group(1)!r}")
