// Agad job text reader: pure helpers for LinkedIn, Indeed and JobStreet job pages. No chrome.*, no imports.
// Loaded as a classic script by Chrome (capture.js and the service worker) and by `node --test`.
// siteOf follows the same rules as applyfirst/board/links.py parse_job_link for these 3 sites
// (shared cases in tests/fixtures/board_link_vectors.json). onlinejobs.ph is not handled here.
(function (root) {
  "use strict";

  const MAX_URL = 2000;
  const MIN_TEXT = 50;
  const MAX_TEXT = 20000;
  const DIGITS_RE = /^\d{4,20}$/;
  const JK_RE = /^[0-9a-fA-F]{16}$/;
  const LINKEDIN_PATH_RE = /^\/(?:comm\/)?jobs\/view\/(?:[^/]*-)?(\d{4,20})\/?$/;
  const JOBSTREET_PATH_RE = /^\/(?:[a-z]{2}\/)?job\/(\d{4,20})\/?$/;

  // Selectors tried after JSON-LD, per site. The job page body only, never an apply form.
  const SELECTORS = {
    linkedin: [".jobs-description__content", ".jobs-box__html-content", "#job-details", ".description__text"],
    indeed: ["#jobDescriptionText"],
    jobstreet: ['[data-automation="jobAdDetails"]'],
  };

  const CANONICAL = {
    linkedin: (id) => "https://www.linkedin.com/jobs/view/" + id + "/",
    indeed: (id) => "https://ph.indeed.com/viewjob?jk=" + id,
    jobstreet: (id) => "https://ph.jobstreet.com/job/" + id,
  };

  function hostSite(host) {
    if (host === "www.linkedin.com" || host === "linkedin.com") return "linkedin";
    if (host === "indeed.com" || host.endsWith(".indeed.com")) return "indeed";
    if (host === "jobstreet.com" || host.endsWith(".jobstreet.com") || host === "www.jobstreet.com.ph") return "jobstreet";
    return null;
  }

  // {site, id} for a job page link on one of the 3 sites, otherwise null. Never throws.
  function siteOf(url) {
    if (typeof url !== "string" || url.length === 0 || url.length > MAX_URL || /\s/.test(url)) return null;
    let u;
    try { u = new URL(url); } catch (_) { return null; }
    if (u.protocol !== "https:" || u.username || u.password || (u.port && u.port !== "443")) return null;
    const site = hostSite(u.hostname);
    if (site === "linkedin") {
      const m = LINKEDIN_PATH_RE.exec(u.pathname);
      const id = m ? m[1] : u.searchParams.get("currentJobId");
      return id && DIGITS_RE.test(id) ? { site, id } : null;
    }
    if (site === "indeed") {
      const jk = u.searchParams.get("jk") || u.searchParams.get("vjk");
      return jk && JK_RE.test(jk) ? { site, id: jk.toLowerCase() } : null;
    }
    if (site === "jobstreet") {
      const m = JOBSTREET_PATH_RE.exec(u.pathname);
      const id = m ? m[1] : u.searchParams.get("jobId");
      return id && DIGITS_RE.test(id) ? { site, id } : null;
    }
    return null;
  }

  // The job behind an apply form: LinkedIn's Easy Apply sits on the job page, JobStreet's form is
  // /job/<id>/apply/... . Indeed's form (smartapply.indeed.com) has no job id; the service worker
  // remembers the Indeed job page opened last instead. null for anything else.
  const JOBSTREET_APPLY_RE = /^\/(?:[a-z]{2}\/)?job\/(\d{4,20})\/apply(?:\/[a-z-]*)*\/?$/;
  function applyJobOf(url) {
    const job = siteOf(url);
    if (job) return job;
    let u;
    try { u = new URL(url); } catch (_) { return null; }
    if (u.protocol !== "https:" || hostSite(u.hostname) !== "jobstreet") return null;
    const m = JOBSTREET_APPLY_RE.exec(u.pathname);
    return m ? { site: "jobstreet", id: m[1] } : null;
  }

  function canonicalUrl(job) {
    return job && CANONICAL[job.site] ? CANONICAL[job.site](job.id) : null;
  }

  const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: " ", "#39": "'" };

  // Plain text from the HTML in a JSON-LD description. Text only: nothing is ever parsed into a page.
  function textFromHtml(html) {
    return String(html)
      .replace(/<(script|style)[\s\S]*?<\/\1>/gi, " ")
      .replace(/<br\s*\/?>/gi, "\n")
      .replace(/<\/(p|div|li|h[1-6]|ul|ol|tr)>/gi, "\n")
      .replace(/<li[^>]*>/gi, "- ")
      .replace(/<[^>]*>/g, "")
      .replace(/&(amp|lt|gt|quot|apos|nbsp|#39);/g, (_, e) => ENTITIES[e])
      .replace(/&#(\d{1,6});/g, (_, n) => String.fromCodePoint(Math.min(Number(n), 0x10ffff)));
  }

  // Trims each line, keeps at most one empty line in a row, caps the length. null when too short.
  function tidy(text) {
    if (typeof text !== "string") return null;
    const out = text.replace(/\r\n?/g, "\n").split("\n").map((l) => l.replace(/[ \t ]+/g, " ").trim())
      .join("\n").replace(/\n{3,}/g, "\n\n").trim().slice(0, MAX_TEXT);
    return out.length >= MIN_TEXT ? out : null;
  }

  function findPosting(node, depth) {
    if (!node || typeof node !== "object" || depth > 4) return null;
    if (Array.isArray(node)) {
      for (const item of node) { const hit = findPosting(item, depth + 1); if (hit) return hit; }
      return null;
    }
    const type = node["@type"];
    if ((type === "JobPosting" || (Array.isArray(type) && type.includes("JobPosting"))) &&
        typeof node.description === "string") return node;
    return findPosting(node["@graph"], depth + 1);
  }

  // The job description on the page: JSON-LD JobPosting first, then the site's selectors. null when none.
  function readJobText(doc, site) {
    if (!doc || typeof doc.querySelectorAll !== "function") return null;
    for (const s of doc.querySelectorAll('script[type="application/ld+json"]')) {
      let data;
      try { data = JSON.parse(s.textContent); } catch (_) { continue; }
      const posting = findPosting(data, 0);
      const text = posting && tidy(textFromHtml(posting.description));
      if (text) return text;
    }
    for (const sel of SELECTORS[site] || []) {
      const el = doc.querySelector(sel);
      const text = el && tidy(typeof el.innerText === "string" ? el.innerText : el.textContent);
      if (text) return text;
    }
    return null;
  }

  root.AgadSites = { siteOf, applyJobOf, hostSite, canonicalUrl, readJobText, tidy };
})(typeof globalThis !== "undefined" ? globalThis : this);
