"""Job links from the 4 sites, checked against the vectors the extension tests share."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from applyfirst.board.links import MAX_LINK_LEN, SITE_LABELS, parse_job_link

VECTORS = json.loads((Path(__file__).parent / "fixtures" / "board_link_vectors.json")
                     .read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", VECTORS["valid"], ids=lambda c: c["url"][:60])
def test_valid_links(case):
    link = parse_job_link(case["url"])
    assert link is not None
    assert (link.site, link.site_job_id, link.url) == (case["site"], case["id"], case["canonical"])


@pytest.mark.parametrize("url", VECTORS["invalid"])
def test_invalid_links(url):
    assert parse_job_link(url) is None


def test_too_long_and_odd_input():
    long = "https://www.linkedin.com/jobs/view/4012345678/?x=" + "a" * MAX_LINK_LEN
    assert parse_job_link(long) is None
    assert parse_job_link(None) is None
    assert parse_job_link("https://[::1") is None


def test_every_site_has_a_label():
    assert set(SITE_LABELS) == {"onlinejobs", "linkedin", "indeed", "jobstreet"}
