// Agad form filler, content script for LinkedIn Easy Apply, Indeed apply (smartapply.indeed.com)
// and JobStreet Quick apply. Puts the board's message in the cover letter box and answers the common
// screening questions from AgadFill. Fills only empty fields, once each, so the owner's own edits stay.
// It never clicks Next, Continue, Review or Submit. When the site shows its sent screen it tells the
// service worker, which moves the card to Applied.
"use strict";
(function () {
  const TICK_MS = 1200;
  const OUTLINE = "2px solid #f59e0b";
  const done = new WeakSet();       // fields already filled or left for the owner
  let message = null;               // the board's message for this job, or null
  let jobKey = "";                  // the job the message belongs to
  let saved = null;                 // the owner's saved answers (years, salary)
  let sentFor = "";                 // the job already reported as sent
  let filled = 0;
  let toast = null;

  const host = location.hostname;
  const isIndeedForm = host === "smartapply.indeed.com";

  const text = (el) => (el && (el.innerText || el.textContent) || "").replace(/\s+/g, " ").trim();
  const labelFor = (el) => {
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) return text(l); }
    return text(el.closest("label")) || el.getAttribute("aria-label") || "";
  };

  // LinkedIn's Easy Apply box: from its "Apply to ..." heading up to the box that holds the fields.
  function linkedinBox() {
    let m = [...document.querySelectorAll("h2,h3")].find((h) => /^Apply to/.test(text(h)));
    while (m && !(m.querySelector("input,select,textarea") && m.querySelectorAll("button").length > 1)) m = m.parentElement;
    return m;
  }
  const area = () => (host.endsWith("linkedin.com") ? linkedinBox() : document.querySelector("main") || document.body);

  // The question a radio or checkbox group answers: its legend, else the first line of the
  // smallest box that holds the whole group.
  function groupQuestion(inputs) {
    const legend = inputs[0].closest("fieldset")?.querySelector("legend");
    if (legend && text(legend)) return text(legend);
    let p = inputs[0].parentElement;
    for (let i = 0; i < 8 && p; i += 1, p = p.parentElement) {
      if (inputs.every((x) => p.contains(x))) {
        const first = (p.innerText || "").split("\n").map((s) => s.trim()).find(Boolean) || "";
        if (first && first !== labelFor(inputs[0])) return first;
      }
    }
    return "";
  }

  function setValue(el, value) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype
      : el.tagName === "SELECT" ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(el, value);
    for (const t of ["input", "change", "blur"]) el.dispatchEvent(new Event(t, { bubbles: true }));
  }

  const isRequired = (el) => el.required || el.getAttribute("aria-required") === "true";
  function flag(el) { if (isRequired(el)) el.style.outline = OUTLINE; }
  function mark(el, ok) { done.add(el); if (ok) { filled += 1; el.style.outline = ""; } else flag(el); }

  function fillBox(box) {
    // JobStreet: choose "Write a cover letter" so its box shows, then fill it on the next tick.
    const write = box.querySelector('input[name^="coverLetter-method"][value="change"]');
    if (message && write && !write.checked && !done.has(write)) { done.add(write); write.click(); return; }

    for (const el of box.querySelectorAll("input[type=text],input[type=number],input:not([type]),textarea")) {
      if (done.has(el) || el.disabled || !el.offsetParent) continue;
      const q = labelFor(el) || groupQuestion([el]);
      const isCover = el.tagName === "TEXTAREA" && (AgadFill.kindOf(q) === "cover" || /^coverLetter-text/.test(el.id));
      if (el.value && !(isCover && message)) { done.add(el); continue; }   // already answered
      const v = isCover ? message : AgadFill.answer(q, el.tagName === "TEXTAREA" ? "textarea" : "text", null, message, saved);
      if (v) setValue(el, v);
      mark(el, !!v);
    }
    for (const el of box.querySelectorAll("select")) {
      if (done.has(el) || el.disabled) continue;
      if (el.selectedIndex > 0) { done.add(el); continue; }
      const opts = [...el.options].map((o) => o.text.trim());
      const pick = AgadFill.answer(labelFor(el), "choice", opts, message, saved);
      const i = pick ? opts.indexOf(pick) : -1;
      if (i > 0) setValue(el, el.options[i].value);
      mark(el, i > 0);
    }
    const groups = {};
    for (const el of box.querySelectorAll("input[type=radio],input[type=checkbox]")) {
      if (!el.name || el.name.startsWith("coverLetter-method") || el.name.startsWith("document-select")) continue;
      (groups[el.type + ":" + el.name] = groups[el.type + ":" + el.name] || []).push(el);
    }
    for (const inputs of Object.values(groups)) {
      if (inputs.some((x) => done.has(x))) continue;
      if (inputs.some((x) => x.checked)) { inputs.forEach((x) => done.add(x)); continue; }
      const multi = inputs[0].type === "checkbox";
      if (multi && inputs.length < 3) { inputs.forEach((x) => done.add(x)); continue; }   // consent boxes stay the owner's
      const opts = inputs.map(labelFor);
      const got = AgadFill.answer(groupQuestion(inputs), multi ? "multi" : "choice", opts, message, saved);
      const picks = multi ? (got || []) : (got ? [got] : []);
      inputs.forEach((x, i) => { if (picks.includes(opts[i])) x.click(); done.add(x); });
      if (picks.length) filled += 1; else flag(inputs[0]);
    }
  }

  function showToast() {
    if (!filled) return;
    if (!toast) {
      toast = document.createElement("div");
      toast.setAttribute("role", "status");
      toast.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:2147483647;max-width:300px;padding:10px 14px;" +
        "border-radius:8px;background:#111827;color:#fff;font:13px/1.4 system-ui,sans-serif;box-shadow:0 4px 16px rgba(0,0,0,.25)";
      document.body.appendChild(toast);
    }
    toast.textContent = `Agad filled ${filled} answer${filled === 1 ? "" : "s"}. Check the orange boxes, then press Submit yourself.`;
  }

  async function loadFor(href) {
    const job = AgadSites.applyJobOf(href);
    const key = job ? job.site + ":" + job.id : (isIndeedForm ? "indeed:last" : "");
    if (!key || key === jobKey) return;
    jobKey = key;
    message = null;
    filled = 0;
    try {
      const r = await chrome.runtime.sendMessage({ type: "agad:message", url: href });
      if (jobKey === key && r && typeof r.message === "string") message = r.message;
    } catch (_) { /* no token or no ready message: questions are still answered */ }
  }

  function tick() {
    loadFor(location.href);
    if (jobKey && sentFor !== jobKey && AgadFill.isSentText(text(document.body).slice(0, 20000))) {
      sentFor = jobKey;
      chrome.runtime.sendMessage({ type: "agad:applied", url: location.href }).catch(() => {});
    }
    const box = area();
    if (box) { fillBox(box); showToast(); }
  }

  chrome.runtime.sendMessage({ type: "agad:answers" }).then((a) => { saved = a || null; }, () => {})
    .finally(() => { tick(); setInterval(tick, TICK_MS); });
})();
