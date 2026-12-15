const DEFAULT_BACKEND_URL = "http://localhost:8000";
const input = document.getElementById("backendUrl");

chrome.storage.local.get("backendUrl", ({ backendUrl }) => {
  input.value = backendUrl || DEFAULT_BACKEND_URL;
});

document.getElementById("save").addEventListener("click", () => {
  chrome.storage.local.set({ backendUrl: input.value.trim() || DEFAULT_BACKEND_URL });
});
