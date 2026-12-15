// Makes the actual network call to the JobSearcher backend. Deliberately
// here, not in content.js: a fetch from the background service worker is
// the extension's own request (covered by manifest.json's host_permissions,
// which Chrome exempts from CORS/preflight), whereas a fetch from a
// content script would run as the LinkedIn page's own script and be
// subject to the page's Content-Security-Policy -- which is the whole
// reason this is a dedicated extension rather than a bookmarklet or
// userscript. See docs/ui-design.md.

const DEFAULT_BACKEND_URL = "http://localhost:8000";

async function getBackendUrl() {
  const { backendUrl } = await chrome.storage.local.get("backendUrl");
  return backendUrl || DEFAULT_BACKEND_URL;
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type !== "SUBMIT_JOB_HTML") return false;

  (async () => {
    const backendUrl = await getBackendUrl();
    try {
      const response = await fetch(`${backendUrl}/api/jobs/manual-fetch`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          linkedin_job_id: message.linkedinJobId,
          html: message.html,
        }),
      });

      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        sendResponse({ ok: false, error: body.detail || `Backend returned ${response.status}` });
        return;
      }

      sendResponse({ ok: true });
    } catch (err) {
      sendResponse({ ok: false, error: `Could not reach backend at ${backendUrl}: ${err.message}` });
    }
  })();

  return true; // keep the message channel open for the async sendResponse above
});
