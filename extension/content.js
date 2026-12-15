// Injected on https://www.linkedin.com/jobs/view/* (see manifest.json).
// Adds a floating button that captures this tab's rendered HTML and hands
// it to the background service worker, which does the actual POST to the
// JobSearcher backend -- not this script, since a request made here would
// be subject to LinkedIn's own Content-Security-Policy. See
// background.js for why that matters.

const LINKEDIN_JOB_ID_RE = /\/jobs\/view\/(\d+)/;

function currentLinkedinJobId() {
  const match = LINKEDIN_JOB_ID_RE.exec(location.pathname);
  return match ? match[1] : null;
}

function showToast(message, isError) {
  const existing = document.getElementById("jobsearcher-toast");
  if (existing) existing.remove();

  const toast = document.createElement("div");
  toast.id = "jobsearcher-toast";
  toast.textContent = message;
  Object.assign(toast.style, {
    position: "fixed",
    bottom: "76px",
    right: "16px",
    zIndex: 999999,
    padding: "10px 14px",
    borderRadius: "6px",
    fontSize: "13px",
    fontFamily: "sans-serif",
    color: "#fff",
    background: isError ? "#b91c1c" : "#15803d",
    boxShadow: "0 2px 8px rgba(0,0,0,0.3)",
  });
  document.body.appendChild(toast);
  setTimeout(() => toast.remove(), 5000);
}

function handleClick(button) {
  const linkedinJobId = currentLinkedinJobId();
  if (!linkedinJobId) {
    showToast("Couldn't find a job id in this page's URL", true);
    return;
  }

  button.disabled = true;
  button.textContent = "Sending...";

  chrome.runtime.sendMessage(
    {
      type: "SUBMIT_JOB_HTML",
      linkedinJobId,
      html: document.documentElement.outerHTML,
    },
    (response) => {
      button.disabled = false;
      button.textContent = "Send to JobSearcher";
      if (response?.ok) {
        showToast("Sent -- job extracted successfully.", false);
      } else {
        showToast(response?.error ?? "Failed to send to JobSearcher", true);
      }
    }
  );
}

function injectButton() {
  if (document.getElementById("jobsearcher-send-button")) return;

  const button = document.createElement("button");
  button.id = "jobsearcher-send-button";
  button.textContent = "Send to JobSearcher";
  Object.assign(button.style, {
    position: "fixed",
    bottom: "16px",
    right: "16px",
    zIndex: 999999,
    padding: "10px 16px",
    borderRadius: "6px",
    border: "none",
    fontSize: "13px",
    fontFamily: "sans-serif",
    fontWeight: "600",
    color: "#fff",
    background: "#0a66c2",
    cursor: "pointer",
    boxShadow: "0 2px 8px rgba(0,0,0,0.3)",
  });
  button.addEventListener("click", () => handleClick(button));
  document.body.appendChild(button);
}

injectButton();
