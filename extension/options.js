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
