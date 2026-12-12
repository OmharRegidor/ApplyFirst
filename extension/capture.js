// Agad job text reader, content script for LinkedIn, Indeed and JobStreet job pages.
// Reads the job description (never an apply form) and hands it to the service worker, which alone
// holds the board token and talks to Agad. It never clicks, types or submits anything on the page.
"use strict";
(function () {
  const TRY_EVERY_MS = 1500;
  const MAX_TRIES = 10;
  const sent = new Set();      // jobs already handed over from this tab
  let lastHref = "";
  let timer = null;

  function trySend(job, href, triesLeft) {
    if (location.href !== href) return;           // the page moved on; the next check starts over
    const text = AgadSites.readJobText(document, job.site);
    if (!text) {
      if (triesLeft > 1) timer = setTimeout(() => trySend(job, href, triesLeft - 1), TRY_EVERY_MS);
      return;
    }
    const key = job.site + ":" + job.id;
    sent.add(key);
    chrome.runtime.sendMessage({ type: "agad:jobtext", url: href, text }).catch(() => sent.delete(key));
  }

  function check() {
    if (location.href === lastHref) return;
    lastHref = location.href;
    clearTimeout(timer);
    const job = AgadSites.siteOf(location.href);
    if (job && job.site === "indeed") chrome.runtime.sendMessage({ type: "agad:seen" }).catch(() => {});
    if (!job || sent.has(job.site + ":" + job.id)) return;
    trySend(job, location.href, MAX_TRIES);
  }

  check();
  // LinkedIn and JobStreet change jobs without a page load, so the address is checked again now and then.
  setInterval(check, TRY_EVERY_MS);
})();
