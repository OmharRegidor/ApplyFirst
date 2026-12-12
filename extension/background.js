// Agad Apply Fill service worker. The only place that touches chrome.storage.session.
// Content scripts cannot read session storage at its default (trusted-only) access level,
// and page scripts never can, so the text for each job lives here and is handed out on request.
"use strict";
const AGAD_ORIGIN = "https://applyfirst.tail1fc6ab.ts.net"; // the only server this extension calls
importScripts("lib/payload.js");
importScripts("lib/sites.js");

const SITE = "https://www.onlinejobs.ph/";
const PREFIX = "agad:job:";
const MAX_AGE_MS = 24 * 60 * 60 * 1000;
const MAX_ENTRIES = 50;
const RECENT_MS = 10 * 60 * 1000;
const store = chrome.storage.session;

const keyFor = (j) => PREFIX + j;
const isFresh = (entry, now) =>
  !!entry && typeof entry.savedAt === "number" && now - entry.savedAt < MAX_AGE_MS;

// Drops entries older than 24 hours, then the oldest ones beyond 50.
async function prune(now) {
  const all = await store.get(null);
  const entries = Object.entries(all).filter(([k]) => k.startsWith(PREFIX));
  const stale = entries.filter(([, v]) => !isFresh(v, now)).map(([k]) => k);
  const fresh = entries.filter(([, v]) => isFresh(v, now)).sort((a, b) => b[1].savedAt - a[1].savedAt);
  const extra = fresh.slice(MAX_ENTRIES).map(([k]) => k);
  if (stale.length + extra.length) await store.remove(stale.concat(extra));
}

const pathOf = (url) => { try { return new URL(url).pathname; } catch (_) { return null; } };

// Saves only for the job on the sending page (any job from a page without a job number).
// keepRecent (set when the text arrived by an in-page hashchange) never overwrites a save under 10 minutes old.
async function save(msg, sender) {
  const clean = AgadPayload.validate({ v: 1, j: msg.j, s: msg.s, m: msg.m });
  const path = pathOf(sender.url);
  if (!clean || path === null || !AgadPayload.jobMatchesPage(clean.j, path)) return { ok: false }; // fails closed
  const key = keyFor(clean.j);
  const now = Date.now();
  if (msg.keepRecent === true) {
    const prev = (await store.get(key))[key];
    if (prev && typeof prev.savedAt === "number" && now - prev.savedAt < RECENT_MS) return { ok: true, kept: true };
  }
  await store.set({ [key]: { s: clean.s, m: clean.m, savedAt: now } });
  await prune(now);
  return { ok: true };
}

async function load(msg) {
  if (typeof msg.j !== "string" || !/^\d{1,12}$/.test(msg.j)) return null;
  const key = keyFor(msg.j);
  const entry = (await store.get(key))[key];
  if (!isFresh(entry, Date.now())) {
    if (entry) await store.remove(key);
    return null;
  }
  return { s: entry.s, m: entry.m };
}

// ---- Job text for the owner's Job board (LinkedIn, Indeed, JobStreet job pages) ----
// The board token lives in chrome.storage.local and is read only here, never by a content script.
// Content scripts can read chrome.storage.local by default, so lock it to the worker and the options page.
// Guarded: a Chrome (or a test) without setAccessLevel on local storage just skips it.
try {
  if (typeof chrome.storage.local.setAccessLevel === "function") {
    Promise.resolve(chrome.storage.local.setAccessLevel({ accessLevel: "TRUSTED_CONTEXTS" })).catch(() => {});
  }
} catch (_) { /* not supported for this area in this Chrome */ }
const TOKEN_KEY = "agad:boardToken";
const SENT_PREFIX = "agad:sent:";

// Sends the job text once per job per 24 hours, only for the job on the sending page, only with a token.
// Agad keeps it only for a job already on the board; a job not there yet is tried again on the next visit.
async function sendJobText(msg, sender) {
  const job = AgadSites.siteOf(msg.url);
  const page = AgadSites.siteOf(sender.url);
  const text = typeof msg.text === "string" ? AgadSites.tidy(msg.text) : null;
  if (!job || !page || job.site !== page.site || job.id !== page.id || !text) return { ok: false };
  const local = chrome.storage.local;
  const token = (await local.get(TOKEN_KEY))[TOKEN_KEY];
  if (typeof token !== "string" || token.length === 0) return { ok: false, reason: "no-token" };
  const sentKey = SENT_PREFIX + job.site + ":" + job.id;
  const now = Date.now();
  const last = (await local.get(sentKey))[sentKey];
  if (typeof last === "number" && now - last < MAX_AGE_MS) return { ok: true, kept: true };
  const res = await fetch(AGAD_ORIGIN + "/owner/board/api/job-text", {
    method: "POST",
    credentials: "omit",
    headers: { "Authorization": "Bearer " + token, "Content-Type": "application/json" },
    body: JSON.stringify({ url: AgadSites.canonicalUrl(job), text }),
  });
  if (res.status !== 204) return { ok: false, status: res.status };
  await local.set({ [sentKey]: now });
  await pruneSent(now);
  return { ok: true };
}

async function pruneSent(now) {
  const all = await chrome.storage.local.get(null);
  const stale = Object.keys(all).filter((k) => k.startsWith(SENT_PREFIX) &&
    !(typeof all[k] === "number" && now - all[k] < MAX_AGE_MS));
  if (stale.length) await chrome.storage.local.remove(stale);
}

// ---- Apply form filling (LinkedIn Easy Apply, Indeed apply, JobStreet Quick apply) ----
const INDEED_LAST = "agad:indeedLast";
const INDEED_LAST_MS = 30 * 60 * 1000;
const ANSWERS_KEY = "agad:answers";

// The job behind the sending form: its own job id, or for Indeed's form the Indeed job page opened last.
async function formJob(msg, sender) {
  const page = AgadSites.applyJobOf(sender.url);
  if (page) {
    const asked = AgadSites.applyJobOf(msg.url);
    return asked && asked.site === page.site && asked.id === page.id ? page : null;
  }
  if (hostOf(sender.url) !== "smartapply.indeed.com") return null;
  const last = (await store.get(INDEED_LAST))[INDEED_LAST];
  return last && Date.now() - last.at < INDEED_LAST_MS ? { site: "indeed", id: last.id } : null;
}

async function boardPost(path, job) {
  const token = (await chrome.storage.local.get(TOKEN_KEY))[TOKEN_KEY];
  if (typeof token !== "string" || token.length === 0) return null;
  return fetch(AGAD_ORIGIN + "/owner/board/api/" + path, {
    method: "POST",
    credentials: "omit",
    headers: { "Authorization": "Bearer " + token, "Content-Type": "application/json" },
    body: JSON.stringify({ url: AgadSites.canonicalUrl(job) }),
  });
}

// The board's ready message for this job, or null (no token, not approved yet, not written yet).
async function getMessage(msg, sender) {
  const job = await formJob(msg, sender);
  const res = job && await boardPost("message", job);
  if (!res || res.status !== 200) return null;
  const data = await res.json();
  return data && typeof data.message === "string" ? { message: data.message.slice(0, 20000) } : null;
}

// The site showed its sent screen: the card moves to Applied.
async function markApplied(msg, sender) {
  const job = await formJob(msg, sender);
  const res = job && await boardPost("applied", job);
  return { ok: !!res && res.status === 204 };
}

// An Indeed job page was opened: remember it for Indeed's apply form, which has no job id.
async function seen(msg, sender) {
  const job = AgadSites.siteOf(sender.url);
  if (!job || job.site !== "indeed") return { ok: false };
  await store.set({ [INDEED_LAST]: { id: job.id, at: Date.now() } });
  return { ok: true };
}

// The owner's saved answers (years, salary range) from the settings page, or null for the defaults.
async function getAnswers() {
  const a = (await chrome.storage.local.get(ANSWERS_KEY))[ANSWERS_KEY];
  return a && typeof a === "object" ? { years: a.years, salaryMin: a.salaryMin, salaryMax: a.salaryMax } : null;
}

const hostOf = (url) => { try { return new URL(url).hostname; } catch (_) { return ""; } };
const fromApplySite = (url) => url.startsWith("https://") && AgadSites.hostSite(hostOf(url)) !== null;
const fromOnlineJobs = (url) => url.startsWith(SITE);
const fromJobPage = (url) => AgadSites.siteOf(url) !== null;

// Each message type names the pages it trusts.
const HANDLERS = {
  "agad:save": { run: save, trusts: fromOnlineJobs, failed: { ok: false } },
  "agad:load": { run: load, trusts: fromOnlineJobs, failed: null },
  "agad:jobtext": { run: sendJobText, trusts: fromJobPage, failed: { ok: false } },
  "agad:seen": { run: seen, trusts: fromJobPage, failed: { ok: false } },
  "agad:message": { run: getMessage, trusts: fromApplySite, failed: null },
  "agad:applied": { run: markApplied, trusts: fromApplySite, failed: { ok: false } },
  "agad:answers": { run: getAnswers, trusts: fromApplySite, failed: null },
};

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  const handler = msg && Object.prototype.hasOwnProperty.call(HANDLERS, msg.type) ? HANDLERS[msg.type] : null;
  const trusted = !!handler && sender.id === chrome.runtime.id &&
    typeof sender.url === "string" && handler.trusts(sender.url);
  if (!trusted) return false;
  handler.run(msg, sender).then(sendResponse, () => sendResponse(handler.failed));
  return true; // keeps the channel open for the async reply
});
