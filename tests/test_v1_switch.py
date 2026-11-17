"""The owner's V1 on/off switch: the shared file, Agad's owner-only page, and V1's settings."""

from __future__ import annotations

import dataclasses

from _saas_client import client_for, seed_user

from applyfirst import pause
from applyfirst.config import load_settings
from applyfirst.saas.config import load_saas_config

OWNER = "owner@example.com"


def _cfg(saas_cfg, tmp_path, owner=OWNER):
    return dataclasses.replace(saas_cfg, v1_pause_file=str(tmp_path / "v1-paused"),
                               v1_owner_email=owner)


# --- the shared file -----------------------------------------------------------------------

def test_no_path_means_always_on(tmp_path):
    assert pause.is_paused(None) is False
    assert pause.is_paused("") is False


def test_set_paused_creates_and_removes_the_file(tmp_path):
    f = str(tmp_path / "v1-paused")
    assert pause.is_paused(f) is False
    pause.set_paused(f, True)
    assert pause.is_paused(f) is True
    pause.set_paused(f, True)          # twice is fine
    pause.set_paused(f, False)
    assert pause.is_paused(f) is False
    pause.set_paused(f, False)         # turning on when already on is fine


# --- settings ------------------------------------------------------------------------------

def test_v1_reads_the_switch_path(monkeypatch):
    monkeypatch.setenv("APPLYFIRST_PAUSE_FILE", "/data/v1-paused")
    assert load_settings().pause_file == "/data/v1-paused"
    monkeypatch.delenv("APPLYFIRST_PAUSE_FILE")
    assert load_settings().pause_file is None


def test_agad_owner_email_falls_back_to_the_owner_alert_email(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "x" * 40)
    monkeypatch.setenv("APPLYFIRST_SAAS_SECURE_COOKIES", "false")
    monkeypatch.setenv("APPLYFIRST_V1_PAUSE_FILE", "/data/v1-paused")
    monkeypatch.delenv("APPLYFIRST_V1_OWNER_EMAIL", raising=False)
    monkeypatch.setenv("APPLYFIRST_OWNER_EMAIL", "boss@example.com")
    cfg = load_saas_config()
    assert cfg.v1_owner_email == "boss@example.com" and cfg.v1_switch_enabled
    monkeypatch.setenv("APPLYFIRST_V1_OWNER_EMAIL", "me@example.com")
    assert load_saas_config().v1_owner_email == "me@example.com"


def test_switch_is_hidden_unless_both_settings_are_set(saas_cfg, tmp_path):
    assert not saas_cfg.v1_switch_enabled
    assert not dataclasses.replace(saas_cfg, v1_owner_email=OWNER).v1_switch_enabled
    assert _cfg(saas_cfg, tmp_path).v1_switch_enabled


# --- who can see the page ------------------------------------------------------------------

def test_signed_out_visitor_gets_404(saas_cfg, tmp_path):
    cfg = _cfg(saas_cfg, tmp_path)
    assert client_for(cfg).get("/owner/v1").status_code == 404


def test_other_user_gets_404_and_cannot_flip_it(saas_cfg, tmp_path):
    cfg = _cfg(saas_cfg, tmp_path)
    other = seed_user(cfg, email="maria@example.com")
    c = client_for(cfg, other, csrf_header=True)
    assert c.get("/owner/v1").status_code == 404
    assert c.post("/owner/v1", data={"state": "off"}).status_code == 404
    assert pause.is_paused(cfg.v1_pause_file) is False


def test_page_is_404_when_switch_not_configured(saas_cfg):
    owner = seed_user(saas_cfg, email=OWNER)
    assert client_for(saas_cfg, owner).get("/owner/v1").status_code == 404


def test_owner_email_match_ignores_case(saas_cfg, tmp_path):
    cfg = _cfg(saas_cfg, tmp_path, owner="Owner@Example.com ")
    owner = seed_user(cfg, email=OWNER)
    assert client_for(cfg, owner).get("/owner/v1").status_code == 200


# --- flipping it ---------------------------------------------------------------------------

def test_owner_turns_v1_off_then_on(saas_cfg, tmp_path):
    cfg = _cfg(saas_cfg, tmp_path)
    owner = seed_user(cfg, email=OWNER)
    c = client_for(cfg, owner, csrf_header=True)

    page = c.get("/owner/v1")
    assert page.status_code == 200 and "Turn off" in page.text and 'name="csrf"' in page.text
    assert page.headers["cache-control"] == "no-store"

    r = c.post("/owner/v1", data={"state": "off"})
    assert r.status_code == 303 and r.headers["location"] == "/owner/v1"
    assert pause.is_paused(cfg.v1_pause_file) is True
    assert "Turn on" in c.get("/owner/v1").text

    c.post("/owner/v1", data={"state": "on"})
    assert pause.is_paused(cfg.v1_pause_file) is False


def test_post_needs_csrf(saas_cfg, tmp_path):
    cfg = _cfg(saas_cfg, tmp_path)
    owner = seed_user(cfg, email=OWNER)
    c = client_for(cfg, owner)          # no CSRF token
    assert c.post("/owner/v1", data={"state": "off"}).status_code == 403
    assert pause.is_paused(cfg.v1_pause_file) is False


def test_bad_state_is_rejected(saas_cfg, tmp_path):
    cfg = _cfg(saas_cfg, tmp_path)
    owner = seed_user(cfg, email=OWNER)
    c = client_for(cfg, owner, csrf_header=True)
    assert c.post("/owner/v1", data={"state": "maybe"}).status_code == 400
    assert pause.is_paused(cfg.v1_pause_file) is False


# --- the dashboard link --------------------------------------------------------------------

def test_dashboard_shows_the_link_only_to_the_owner(saas_cfg, tmp_path):
    cfg = _cfg(saas_cfg, tmp_path)
    owner = seed_user(cfg, sub="o", email=OWNER, keywords=("va",), activated=True)
    other = seed_user(cfg, sub="m", email="maria@example.com", keywords=("va",), activated=True)
    assert 'href="/owner/v1"' in client_for(cfg, owner).get("/dashboard").text
    assert 'href="/owner/v1"' not in client_for(cfg, other).get("/dashboard").text
