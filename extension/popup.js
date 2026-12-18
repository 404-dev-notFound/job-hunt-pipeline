// Popup controller: the only code with chrome.* access. It runs when the user opens the popup (a user gesture,
// which grants `activeTab` for the current tab) and does everything on click; there is no background worker.
import { captureCurrentPage } from "./src/capture.js";
import { TOKEN_PATTERN } from "./src/api.js";

const statusEl = document.getElementById("status");
const tokenEl = document.getElementById("token");
const saveButton = document.getElementById("save");

function show(state, message) {
  statusEl.dataset.state = state;
  statusEl.textContent = message;
}

async function storedToken() {
  const { token } = await chrome.storage.local.get("token");
  return typeof token === "string" ? token : "";
}

async function runInPage(tabId, func, args) {
  const [injection] = await chrome.scripting.executeScript({ target: { tabId }, func, args });
  return injection ? injection.result : undefined;
}

saveButton.addEventListener("click", async () => {
  saveButton.disabled = true;
  show("working", "Reading the page...");
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (!tab || tab.id === undefined) {
      show("error", "No active tab.");
      return;
    }
    const result = await captureCurrentPage({
      tab,
      token: await storedToken(),
      run: runInPage,
      fetchFn: (url, init) => fetch(url, init),
      now: () => new Date().toISOString(),
      newId: () => crypto.randomUUID(),
      makeParser: () => new DOMParser(),
    });
    const detail = result.title ? `\n${result.title} at ${result.company}` : "";
    show(result.status, result.message + detail);
  } catch (error) {
    show("error", "Something went wrong. Nothing was saved.");
  } finally {
    saveButton.disabled = false;
  }
});

document.getElementById("save-token").addEventListener("click", async () => {
  const value = tokenEl.value.trim();
  if (!TOKEN_PATTERN.test(value)) {
    show("error", "That does not look like an app token (jhp_it_...).");
    return;
  }
  await chrome.storage.local.set({ token: value });
  tokenEl.value = "";
  show("saved", "Token stored on this computer.");
});

document.getElementById("clear-token").addEventListener("click", async () => {
  await chrome.storage.local.remove("token");
  show("saved", "Token removed.");
});

storedToken().then((token) => {
  if (!token) {
    document.getElementById("settings").open = true;
    show("error", "Add your app token first.");
  }
});
