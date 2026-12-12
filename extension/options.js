// Settings page: stores the Job board token in chrome.storage.local. Only the service worker reads it back.
"use strict";
const KEY = "agad:boardToken";
const TOKEN_RE = /^[A-Za-z0-9_\-.~+/=]{16,200}$/;
const form = document.getElementById("token-form");
const input = document.getElementById("token");
const status = document.getElementById("status");

async function show() {
  const saved = (await chrome.storage.local.get(KEY))[KEY];
  status.textContent = saved ? "A token is saved. Job text is sent to your board." : "No token saved. Nothing is sent.";
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const token = input.value.trim();
  if (!TOKEN_RE.test(token)) {
    status.textContent = "That does not look like a board token. Copy it again from your Job board.";
    return;
  }
  await chrome.storage.local.set({ [KEY]: token });
  input.value = "";
  status.textContent = "Saved. Job text is sent to your board.";
});

document.getElementById("remove").addEventListener("click", async () => {
  await chrome.storage.local.remove(KEY);
  input.value = "";
  status.textContent = "Removed. Nothing is sent.";
});

show();

// Answers for apply forms (years and salary). The service worker hands them to the form filler.
const ANSWERS_KEY = "agad:answers";
const DEFAULT_ANSWERS = { years: 2, salaryMin: 50000, salaryMax: 60000 };
const answersForm = document.getElementById("answers-form");
const answersStatus = document.getElementById("answers-status");
chrome.storage.local.get(ANSWERS_KEY).then((got) => {
  const a = Object.assign({}, DEFAULT_ANSWERS, got[ANSWERS_KEY] || {});
  answersForm.years.value = a.years;
  answersForm.salaryMin.value = a.salaryMin;
  answersForm.salaryMax.value = a.salaryMax;
});
answersForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const years = Number(answersForm.years.value);
  const salaryMin = Number(answersForm.salaryMin.value);
  const salaryMax = Number(answersForm.salaryMax.value);
  if (!(Number.isInteger(years) && years >= 0 && years <= 40 && salaryMin >= 1000 &&
        salaryMax >= salaryMin && salaryMax <= 10000000)) {
    answersStatus.textContent = "Years must be 0 to 40, and the salary range must go from low to high.";
    return;
  }
  await chrome.storage.local.set({ [ANSWERS_KEY]: { years, salaryMin, salaryMax } });
  answersStatus.textContent = "Saved.";
});
