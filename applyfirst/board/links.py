"""Read a job link from one of the 4 board sites into (site, job id, canonical url).

Only https links on allowlisted hosts are accepted, and the url the board keeps for LinkedIn,
Indeed and JobStreet is rebuilt from the parsed id, so a card's link can never point anywhere
else. Never raises: anything that is not a job link gives None.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

from applyfirst.sources.onlinejobsph import _ID_RE

MAX_LINK_LEN = 2000

SITE_LABELS = {"onlinejobs": "onlinejobs.ph", "linkedin": "LinkedIn", "indeed": "Indeed",
               "jobstreet": "JobStreet"}

_LINKEDIN_PATH = re.compile(r"^/(?:comm/)?jobs/view/(?:[^/]*-)?(\d{4,20})/?$")
_DIGITS = re.compile(r"^\d{4,20}$")
_INDEED_JK = re.compile(r"^[0-9a-fA-F]{16}$")
_JOBSTREET_PATH = re.compile(r"^/(?:[a-z]{2}/)?job/(\d{4,20})/?$")


@dataclass(frozen=True, slots=True)
class JobLink:
    site: str
    site_job_id: str
    url: str


def _query_value(query: str, name: str) -> str | None:
    values = parse_qs(query).get(name)
    return values[0] if values else None


def _onlinejobs(path: str, url: str) -> JobLink | None:
    if not path.startswith("/jobseekers/job/"):
        return None
    match = _ID_RE.search(path)
    return JobLink("onlinejobs", match.group(1), url.split("#", 1)[0]) if match else None


def _linkedin(path: str, query: str) -> JobLink | None:
    match = _LINKEDIN_PATH.match(path)
    job_id = match.group(1) if match else _query_value(query, "currentJobId")
    if not job_id or not _DIGITS.match(job_id):
        return None
    return JobLink("linkedin", job_id, f"https://www.linkedin.com/jobs/view/{job_id}/")


def _indeed(query: str) -> JobLink | None:
    jk = _query_value(query, "jk") or _query_value(query, "vjk")
    if not jk or not _INDEED_JK.match(jk):
        return None
    jk = jk.lower()
    return JobLink("indeed", jk, f"https://ph.indeed.com/viewjob?jk={jk}")


def _jobstreet(path: str, query: str) -> JobLink | None:
    match = _JOBSTREET_PATH.match(path)
    job_id = match.group(1) if match else _query_value(query, "jobId")
    if not job_id or not _DIGITS.match(job_id):
        return None
    return JobLink("jobstreet", job_id, f"https://ph.jobstreet.com/job/{job_id}")


def parse_job_link(url: str) -> JobLink | None:
    """The job a link points at, or None when it is not an https job link on the 4 sites."""
    if not isinstance(url, str):
        return None
    url = url.strip()
    if not url or len(url) > MAX_LINK_LEN or any(c.isspace() for c in url):
        return None
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() != "https" or port not in (None, 443) or parts.username:
        return None
    if host == "www.onlinejobs.ph":
        return _onlinejobs(parts.path, url)
    if host in ("www.linkedin.com", "linkedin.com"):
        return _linkedin(parts.path, parts.query)
    if host == "indeed.com" or host.endswith(".indeed.com"):
        return _indeed(parts.query)
    if (host == "jobstreet.com" or host.endswith(".jobstreet.com")
            or host == "www.jobstreet.com.ph"):
        return _jobstreet(parts.path, parts.query)
    return None
