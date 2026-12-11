// Pure helper tests for lib/sites.js (job page link rules and job text reading).
"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
require("../lib/sites.js");
const { siteOf, canonicalUrl, readJobText } = globalThis.AgadSites;

const VECTORS = path.join(__dirname, "..", "..", "tests", "fixtures", "board_link_vectors.json");
const SITES = new Set(["linkedin", "indeed", "jobstreet"]);

test("siteOf reads job ids from the 3 sites", () => {
  assert.deepEqual(siteOf("https://www.linkedin.com/jobs/view/4012345678/"), { site: "linkedin", id: "4012345678" });
  assert.deepEqual(siteOf("https://linkedin.com/comm/jobs/view/4242"), { site: "linkedin", id: "4242" });
  assert.deepEqual(siteOf("https://www.linkedin.com/jobs/search/?currentJobId=7777&keywords=python"), { site: "linkedin", id: "7777" });
  assert.deepEqual(siteOf("https://ph.indeed.com/viewjob?jk=0123456789abcdef"), { site: "indeed", id: "0123456789abcdef" });
  assert.deepEqual(siteOf("https://www.indeed.com/jobs?q=dev&vjk=x&jk=fedcba9876543210"), { site: "indeed", id: "fedcba9876543210" });
  assert.deepEqual(siteOf("https://ph.jobstreet.com/job/81234567"), { site: "jobstreet", id: "81234567" });
  assert.deepEqual(siteOf("https://ph.jobstreet.com/python-jobs?jobId=81234567"), { site: "jobstreet", id: "81234567" });
  assert.deepEqual(siteOf("https://www.jobstreet.com.ph/job/5555"), { site: "jobstreet", id: "5555" });
});

test("siteOf refuses everything else", () => {
  for (const url of [
    "http://www.linkedin.com/jobs/view/1/", "https://evil.com/jobs/view/1/", "https://linkedin.com.evil.com/jobs/view/1/",
    "https://www.linkedin.com/in/someone/", "https://ph.indeed.com/viewjob?jk=xyz", "https://indeed.com.evil.com/viewjob?jk=0123456789abcdef",
    "https://ph.jobstreet.com/job/abc", "https://www.linkedin.com/jobs/view/123/", "https://www.onlinejobs.ph/jobseekers/job/Dev-1234567", "not a link", "",
    "https://user:pw@www.linkedin.com/jobs/view/1/", "https://www.linkedin.com:8443/jobs/view/1/",
    "https://www.linkedin.com/jobs/view/1/?x=" + "a".repeat(2000), null, 42,
  ]) assert.equal(siteOf(url), null, String(url).slice(0, 80));
});

test("siteOf agrees with the shared Python link vectors for the 3 sites", (t) => {
  if (!fs.existsSync(VECTORS)) { t.skip("tests/fixtures/board_link_vectors.json not written yet"); return; }
  const raw = JSON.parse(fs.readFileSync(VECTORS, "utf8"));
  const cases = Array.isArray(raw) ? raw : [].concat(raw.valid || [], raw.invalid || [], raw.cases || []);
  let checked = 0;
  for (const c of cases) {
    const url = typeof c === "string" ? c : c.url;
    const expSite = c && typeof c === "object" ? (c.site ?? (c.expected && c.expected.site) ?? null) : null;
    const expId = c && typeof c === "object" ? (c.id ?? c.site_job_id ?? (c.expected && c.expected.site_job_id) ?? null) : null;
    if (expSite === "onlinejobs") { assert.equal(siteOf(url), null, url); continue; }
    if (expSite && !SITES.has(expSite)) continue;
    const got = siteOf(url);
    if (expSite) assert.deepEqual(got, { site: expSite, id: String(expId) }, url);
    if (expSite && c.canonical) assert.equal(canonicalUrl(got), c.canonical, url);
    else assert.equal(got, null, String(url));
    checked += 1;
  }
  assert.ok(checked > 0, "the vectors hold cases for the 3 sites");
});

test("canonicalUrl matches the board's canonical links", () => {
  assert.equal(canonicalUrl({ site: "linkedin", id: "1" }), "https://www.linkedin.com/jobs/view/1/");
  assert.equal(canonicalUrl({ site: "indeed", id: "0123456789abcdef" }), "https://ph.indeed.com/viewjob?jk=0123456789abcdef");
  assert.equal(canonicalUrl({ site: "jobstreet", id: "9" }), "https://ph.jobstreet.com/job/9");
  assert.equal(canonicalUrl({ site: "onlinejobs", id: "9" }), null);
});

function fakeDoc({ ld = [], nodes = {} } = {}) {
  return {
    querySelectorAll: (sel) => (sel === 'script[type="application/ld+json"]' ? ld.map((t) => ({ textContent: t })) : []),
    querySelector: (sel) => (sel in nodes ? { innerText: nodes[sel] } : null),
  };
}
const LONG = "Build and run Python data pipelines for a remote team, with tests and reviews.";

test("readJobText prefers JSON-LD JobPosting and turns its HTML into plain text", () => {
  const ld = JSON.stringify({ "@context": "https://schema.org", "@graph": [{ "@type": "Organization" },
    { "@type": "JobPosting", description: "<p>" + LONG + "</p><ul><li>Python &amp; SQL</li></ul><script>alert(1)</script>" }] });
  const text = readJobText(fakeDoc({ ld: ["{bad json", ld], nodes: { "#jobDescriptionText": "selector text ".repeat(10) } }), "indeed");
  assert.equal(text, LONG + "\n- Python & SQL");
});

test("readJobText falls back to the site's selector, and gives null when the text is too short", () => {
  assert.equal(readJobText(fakeDoc({ nodes: { "#jobDescriptionText": "  " + LONG + "  \n\n\n\n" + LONG } }), "indeed"), LONG + "\n\n" + LONG);
  assert.equal(readJobText(fakeDoc({ nodes: { "#jobDescriptionText": "Short." } }), "indeed"), null);
  assert.equal(readJobText(fakeDoc({ nodes: { "#jobDescriptionText": LONG } }), "linkedin"), null);
  assert.equal(readJobText(null, "indeed"), null);
});

test("readJobText caps the text at 20000 characters", () => {
  const text = readJobText(fakeDoc({ nodes: { '[data-automation="jobAdDetails"]': "x".repeat(25000) } }), "jobstreet");
  assert.equal(text.length, 20000);
});
