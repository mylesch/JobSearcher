import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { getJson, patchJson, postJson } from "../api";

const STATUSES = ["new", "reviewed", "applied", "rejected", "archived"];

export default function JobDetailPage() {
  const { jobId } = useParams();
  const [job, setJob] = useState(null);
  const [error, setError] = useState(null);

  const [rejecting, setRejecting] = useState(false);
  const [rejectReason, setRejectReason] = useState("");

  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackRating, setFeedbackRating] = useState("");
  const [savingFeedback, setSavingFeedback] = useState(false);

  function loadJob() {
    return getJson(`/api/jobs/${jobId}`)
      .then((data) => {
        setJob(data);
        setError(null);
      })
      .catch((err) => setError(err.message));
  }

  useEffect(() => {
    loadJob();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  async function handleStatusChange(newStatus) {
    if (newStatus === "rejected") {
      setRejecting(true);
      setRejectReason("");
      return;
    }
    try {
      await patchJson(`/api/jobs/${jobId}/status`, { status: newStatus });
      setJob((prev) => ({ ...prev, status: newStatus }));
    } catch (err) {
      setError(err.message);
    }
  }

  async function confirmReject() {
    try {
      await patchJson(`/api/jobs/${jobId}/status`, {
        status: "rejected",
        feedback_text: rejectReason,
      });
      setRejecting(false);
      setRejectReason("");
      await loadJob();
    } catch (err) {
      setError(err.message);
    }
  }

  async function submitFeedback() {
    setSavingFeedback(true);
    try {
      await postJson(`/api/jobs/${jobId}/feedback`, {
        feedback: feedbackText,
        rating: feedbackRating ? Number(feedbackRating) : null,
      });
      setFeedbackText("");
      setFeedbackRating("");
      await loadJob();
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingFeedback(false);
    }
  }

  if (error && !job) {
    return (
      <div style={styles.page}>
        <p style={styles.error}>Failed to load job: {error}</p>
      </div>
    );
  }

  if (!job) {
    return (
      <div style={styles.page}>
        <p>Loading...</p>
      </div>
    );
  }

  return (
    <div style={styles.page}>
      <nav style={styles.nav}>
        <Link to="/">Job List</Link>
      </nav>
      {error && <p style={styles.error}>{error}</p>}

      <h1>{job.title}</h1>
      <p>
        {job.company ?? "Unknown company"} &middot; {job.location ?? "Location unknown"}
      </p>
      {job.url && (
        <p>
          <a href={job.url} target="_blank" rel="noreferrer">
            View original posting
          </a>
        </p>
      )}

      <section style={styles.section}>
        <label>
          Status:{" "}
          <select value={job.status} onChange={(e) => handleStatusChange(e.target.value)}>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
        {rejecting && (
          <div style={styles.inlinePanel}>
            <strong>Why reject this job?</strong>{" "}
            <input
              type="text"
              value={rejectReason}
              onChange={(e) => setRejectReason(e.target.value)}
              style={{ width: 300 }}
            />
            <button disabled={!rejectReason} onClick={confirmReject}>
              Confirm reject
            </button>
            <button onClick={() => setRejecting(false)}>Cancel</button>
          </div>
        )}
      </section>

      <section style={styles.section}>
        <h2>Match</h2>
        <p>Score: {job.match_score ?? "Not yet analyzed"}</p>
        <p>Role class: {job.role_class ?? "-"}</p>
        {job.match_rationale && <p>Rationale: {job.match_rationale}</p>}
      </section>

      <section style={styles.section}>
        <h2>Overview</h2>
        <p>{job.overview ?? "-"}</p>
        {job.responsibilities && (
          <>
            <h3>Responsibilities</h3>
            <p style={styles.pre}>{job.responsibilities}</p>
          </>
        )}
        {job.requirements && (
          <>
            <h3>Requirements</h3>
            <p style={styles.pre}>{job.requirements}</p>
          </>
        )}
      </section>

      <section style={styles.section}>
        <h2>Found via</h2>
        <ul>
          {job.sightings.map((s, i) => (
            <li key={i}>
              {s.channel} &mdash; {new Date(s.seen_at).toLocaleString()}
            </li>
          ))}
        </ul>
      </section>

      <section style={styles.section}>
        <h2>Feedback</h2>
        {job.feedback.length === 0 ? (
          <p>No feedback yet.</p>
        ) : (
          <ul>
            {job.feedback.map((f) => (
              <li key={f.id}>
                {new Date(f.created_at).toLocaleString()}
                {f.rating != null ? ` (rating: ${f.rating})` : ""} &mdash; {f.feedback}
              </li>
            ))}
          </ul>
        )}

        <div style={styles.form}>
          <input
            type="text"
            placeholder="New feedback"
            value={feedbackText}
            onChange={(e) => setFeedbackText(e.target.value)}
            style={{ width: 300 }}
          />
          <input
            type="number"
            min="1"
            max="5"
            placeholder="Rating (1-5)"
            value={feedbackRating}
            onChange={(e) => setFeedbackRating(e.target.value)}
            style={{ width: 120 }}
          />
          <button disabled={!feedbackText || savingFeedback} onClick={submitFeedback}>
            {savingFeedback ? "Saving..." : "Add feedback"}
          </button>
        </div>
      </section>
    </div>
  );
}

const styles = {
  page: { fontFamily: "sans-serif", padding: "2rem", maxWidth: 800 },
  nav: { marginBottom: "1rem" },
  section: { marginBottom: "2rem" },
  inlinePanel: { background: "#f5f5f5", padding: "0.5rem", marginTop: "0.5rem" },
  form: { display: "flex", gap: "0.5rem", alignItems: "center", marginTop: "1rem" },
  pre: { whiteSpace: "pre-wrap" },
  error: { color: "crimson" },
};
