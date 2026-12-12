// Agad form filler: pure answer rules for LinkedIn, Indeed and JobStreet apply forms.
// No chrome.*, no DOM. Loaded by fill.js (content script), the options page and `node --test`.
// It only decides answers. It never clicks Next, Continue, Review or Submit: the owner does.
(function (root) {
  "use strict";

  // The owner's saved answers (2026-12-12). The options page can change years and salary.
  const DEFAULTS = { years: 2, salaryMin: 50000, salaryMax: 60000, remoteOnly: true };
  // A form takes one figure: the middle of the range (50K to 60K gives 55000, or the nearest option).
  const salaryOf = (a) => Math.round((a.salaryMin + a.salaryMax) / 2);

  // Skills on the owner's resume. A years question about one of these gets `years`.
  const HAVE = ["react", "next.js", "nextjs", "node", "typescript", "javascript", "html", "css",
    "supabase", "postgres", "sql", "mysql", "mongodb", "shopify", "n8n", "openai", "llm", "ai ",
    "artificial intelligence", "automation", "chatbot", "agent", "prompt", "react native", " expo",
    "tailwind", "express", "rest api", " api", "github", " git ", "docker", "vercel", "web develop",
    "web developer", "software develop", "software engineer", "full stack", "full-stack",
    "frontend", "front-end", "front end", "backend", "back-end", "back end", "programming", "coding"];
  // Skills not on the resume. Checked after HAVE, answered 0 so nothing untrue is claimed.
  const LACK = ["wordpress", "php", "python", "angular", "graphic design", "java", "c#", ".net",
    "ruby", "swift", "oxygen", "laravel", "vue", "web3", "blockchain", "kotlin", "flutter",
    "salesforce", " sap ", "accounting", "bookkeeping", "seo", "video edit"];
  // Ticked in "which of the following" lists.
  const TICK = ["html", "css", "javascript", "typescript", "react.js", "react", "next.js",
    "node.js", "node", "mysql", "postgresql", "postgres", "mongodb", "supabase", "shopify",
    "react native", "tailwind", "express"];

  const low = (s) => (typeof s === "string" ? s.toLowerCase().replace(/\s+/g, " ").trim() : "");
  const has = (q, words) => words.some((w) => q.includes(w));

  function kindOf(question) {
    const q = low(question);
    if (!q) return null;
    if (/cover letter/.test(q)) return "cover";
    if (/salary|compensation|expected pay|pay expectation|rate per|hourly rate|monthly rate/.test(q)) return "salary";
    if (/years|how long/.test(q) && /experience|worked|using|with/.test(q)) return "years";
    if (/qualification|degree|education|highest level/.test(q)) return "degree";
    if (/on-?site|office|face-to-face|face to face|in-person|in person|relocat|hybrid|report(ing)? to|commute/.test(q)) return "onsite";
    if (/remote|work from home|wfh/.test(q)) return "remote";
    if (/which of the following|select all|proficient in|experienced (in|with)/.test(q)) return "multi";
    return null;
  }

  // Years for a years question: the saved years for a skill on the resume, 0 for one that is not,
  // the saved years for a general experience question, null when it cannot tell.
  function yearsFor(question, a) {
    const q = " " + low(question) + " ";
    if (has(q, HAVE)) return a.years;
    if (has(q, LACK)) return 0;
    if (/work experience|professional experience|relevant experience|experience do you have\?? $/.test(q)) return a.years;
    return null;
  }

  // The answer for one field. kind: "text" | "number" | "textarea" | "choice" (radio or select) | "multi".
  // options: the visible option labels for choice and multi. Returns a string (text or number),
  // a label (choice), a list of labels (multi), or null when the owner has to answer.
  function answer(question, field, options, message, saved) {
    const a = Object.assign({}, DEFAULTS);
    for (const [key, v] of Object.entries(saved || {})) if (Number.isFinite(v)) a[key] = v;   // old or missing values keep the defaults
    const k = kindOf(question);
    const opts = Array.isArray(options) ? options : [];
    if (k === "cover") return field === "textarea" && message ? message : null;
    if (k === "years") {
      const y = yearsFor(question, a);
      if (y === null) return null;
      return field === "choice" ? pickYears(opts, y) : String(y);
    }
    if (k === "salary") return field === "choice" ? pickSalary(opts, salaryOf(a)) : String(salaryOf(a));
    if (k === "degree") return field === "choice" ? (opts.find((o) => /bachelor/i.test(o)) || null) : null;
    if (k === "onsite" || k === "remote") {
      const yes = k === "remote" ? true : !a.remoteOnly;
      if (field !== "choice") return null;
      return opts.find((o) => (yes ? /^yes\b/i : /^no\b/i).test(o.trim())) || null;
    }
    if (k === "multi" && field === "multi") {
      const picked = opts.filter((o) => TICK.includes(low(o)));
      return picked.length ? picked : null;
    }
    return null;
  }

  function pickYears(opts, y) {
    const clean = opts.map((o) => [o, low(o)]);
    const hit = y === 0
      ? clean.find(([, o]) => /^(no experience|none|0\b|less than 1)/.test(o))
      : clean.find(([, o]) => new RegExp("^" + y + "( |\\+|$)").test(o)) ||
        clean.find(([, o]) => o.includes(y + " year"));
    return hit ? hit[0] : null;
  }

  // The option nearest the saved salary, read from labels like "₱60K", "PHP 60,000" or "60000".
  function pickSalary(opts, salary) {
    let best = null;
    for (const o of opts) {
      const m = /(\d[\d,.]*)\s*(k)?/i.exec(o.replace(/₱|php/gi, ""));
      if (!m) continue;
      const n = parseFloat(m[1].replace(/,/g, "")) * (m[2] ? 1000 : 1);
      if (!isFinite(n)) continue;
      const d = Math.abs(n - salary);
      if (!best || d < best.d) best = { o, d };
    }
    return best ? best.o : null;
  }

  // The sent screen of each site, read from the page text.
  const SENT_RE = /your application was sent|your application has been (sent|submitted)|application submitted|application sent/i;
  const isSentText = (text) => typeof text === "string" && SENT_RE.test(text);

  root.AgadFill = { DEFAULTS, kindOf, yearsFor, answer, pickYears, pickSalary, isSentText };
})(typeof globalThis !== "undefined" ? globalThis : this);
