const ENDPOINT = "http://127.0.0.1:6473/update";

async function report() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  let body = { clear: true };
  if (tab && tab.url && /^https?:\/\/(www\.)?roblox\.com\//.test(tab.url)) {
    body = { title: tab.title || "", url: tab.url };
  }
  fetch(ENDPOINT, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).catch(() => {}); // script not running, ignore
}

chrome.tabs.onActivated.addListener(report);
chrome.tabs.onUpdated.addListener((id, info) => {
  if (info.title || info.url || info.status === "complete") report();
});
chrome.windows.onFocusChanged.addListener(report);