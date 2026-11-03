// Agad motion, after load. Deferred, the 5 app pages only. Spec: onboarding-motion.md section 6.
// Taps only arm one-shot flags for vt.js: never preventDefault, never wait for an animation. CSP-safe.
(() => {
  "use strict";
  const d = document, root = d.documentElement, nav = navigator;
  const arm = (k, v) => { try { sessionStorage.setItem(k, (v || "") + "|" + Date.now()); } catch (_) { /* blocked */ } };
  const label = (el) => el.querySelector(":scope > span:not(.visually-hidden)");

  // Connect Gmail: say where we are going, and arm the arrival on the page Google sends you back to.
  d.addEventListener("click", (e) => {
    const a = e.target.closest && e.target.closest('a[href="/auth/connect-gmail"]');
    if (!a || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    arm("af:gmail");
    const s = label(a);
    if (s && !a.dataset.label) { a.dataset.label = s.textContent; s.textContent = "Opening Google's page"; a.dataset.state = "busy"; }
  });
  addEventListener("pageshow", (e) => {                     // back from Google through the back/forward cache
    if (e.persisted) d.querySelectorAll("a[data-label]").forEach((a) => { const s = label(a); if (s) s.textContent = a.dataset.label; delete a.dataset.label; delete a.dataset.state; });
  });

  // Submits, capture phase: flags only.
  d.addEventListener("submit", (e) => {
    const f = e.target, action = f.getAttribute("action");
    if (action === "/onboarding/activate") {
      arm("af:act");
      if (root.dataset.motion !== "off" && f.querySelector(".btn--primary") && nav.vibrate) { try { nav.vibrate(12); } catch (_) { /* none */ } }
    } else if (action === "/onboarding/keywords" && f.elements.keyword) {
      const k = f.elements.keyword.value.trim().toLowerCase();
      if (k) arm("af:kw", k.slice(0, 60));
    }
  }, true);

  // Reduced motion switched on mid-way: jump every running animation to its end.
  const mq = matchMedia("(prefers-reduced-motion: reduce)");
  if (mq.addEventListener) mq.addEventListener("change", () => {
    if (!mq.matches) return;
    root.dataset.motion = "off";
    d.getAnimations().forEach((x) => { try { x.finish(); } catch (_) { x.cancel(); } });
  });

  // A struggling main thread in the first 3 s (Chromium): the rest of this tab gets the lite tier.
  const PO = window.PerformanceObserver;
  if (PO && PO.supportedEntryTypes && PO.supportedEntryTypes.includes("long-animation-frame")) {
    let blocked = 0;
    const po = new PO((list) => {
      list.getEntries().forEach((x) => { blocked += x.blockingDuration; });
      if (blocked > 200) { arm("af:motion", "lite"); po.disconnect(); }
    });
    po.observe({ type: "long-animation-frame", buffered: true });
    setTimeout(() => po.disconnect(), 3000);
  }
})();
