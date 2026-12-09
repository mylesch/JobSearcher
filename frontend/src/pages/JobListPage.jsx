import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { getJson, patchJson, postJson } from "../api";

const STATUSES = ["new", "reviewed", "applied", "rejected", "archived"];
const ROLE_CLASSES = ["internal", "vendor", "consultant"];
const DISCOVERY_CHANNELS = ["web_search", "email", "manual"];
const PAGE_SIZE = 50;

export default function JobListPage() {
  const navigate = useNavigate();

  const [statusFilter, setStatusFilter] = useState([]);
  const [roleClass, setRoleClass] = useState("");
  const [minMatchScore, setMinMatchScore] = useState("");
  const [discoveredVia, setDiscoveredVia] = useState("");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState("match_score");

  const [jobs, setJobs] = useState([]);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const [rejectingId, setRejectingId] = useState(null);
  const [rejectReason, setRejectReason] = useState("");

  const [feedbackOpenId, setFeedbackOpenId] = useState(null);
  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackRating, setFeedbackRating] = useState("");

  const sentinelRef = useRef(null);

  function buildQuery(offset) {
    const params = new URLSearchParams();
    statusFilter.forEach((s) => params.append("status", s));
    if (roleClass) params.set("role_class", roleClass);
    if (minMatchScore) params.set("min_match_score", minMatchScore);
    if (discoveredVia) params.set("discovered_via", discoveredVia);
    if (search) params.set("search", search);
    params.set("sort", sort);
    params.set("limit", String(PAGE_SIZE));
    params.set("offset", String(offset));
    return params.toString();
  }

  const loadPage = useCallback(
    (offset, { append }) => {
      setLoading(true);
      setError(null);
      getJson(`/api/jobs?${buildQuery(offset)}`)
        .then((data) => {
          setJobs((prev) => (append ? [...prev, ...data.items] : data.items));
          setHasMore(data.has_more);
        })
        .catch((err) => setError(err.message))
        .finally(() => setLoading(false));
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [statusFilter, roleClass, minMatchScore, discoveredVia, search, sort]
  );

  // Refetch from the top whenever a filter/sort changes (debounced for the free-text search box).
  useEffect(() => {
    const id = setTimeout(() => loadPage(0, { append: false }), search ? 300 : 0);
    return () => clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter, roleClass, minMatchScore, discoveredVia, search, sort]);

  useEffect(() => {
    const el = sentinelRef.current;
    if (!el) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries[0].isIntersecting && hasMore && !loading) {
        loadPage(jobs.length, { append: true });
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [hasMore, loading, jobs.length, loadPage]);

  function toggleStatusFilter(value) {
    setStatusFilter((prev) =>
      prev.includes(value) ? prev.filter((s) => s !== value) : [...prev, value]
    );
  }

  function updateLocalJob(jobId, patch) {
    setJobs((prev) => prev.map((j) => (j.id === jobId ? { ...j, ...patch } : j)));
  }

  async function handleStatusChange(job, newStatus) {
    if (newStatus === "rejected") {
      setRejectingId(job.id);
      setRejectReason("");
      return;
    }
    try {
      await patchJson(`/api/jobs/${job.id}/status`, { status: newStatus });
      updateLocalJob(job.id, { status: newStatus });
    } catch (err) {
      setError(err.message);
    }
  }

  async function confirmReject(job) {
    try {
      await patchJson(`/api/jobs/${job.id}/status`, {
        status: "rejected",
        feedback_text: rejectReason,
      });
      updateLocalJob(job.id, { status: "rejected" });
      setRejectingId(null);
      setRejectReason("");
    } catch (err) {
      setError(err.message);
    }
  }

  async function submitFeedback(job) {
    try {
      await postJson(`/api/jobs/${job.id}/feedback`, {
        feedback: feedbackText,
        rating: feedbackRating ? Number(feedbackRating) : null,
      });
      setFeedbackOpenId(null);
      setFeedbackText("");
      setFeedbackRating("");
    } catch (err) {
      setError(err.message);
    }
  }

  return (
    <div style={styles.page}>
      <nav style={styles.nav}>
        <Link to="/add-jobs">Add jobs</Link>
        <Link to="/candidate-profile">Candidate Profile</Link>
      </nav>
      <h1>Jobs</h1>
      {error && <p style={styles.error}>{error}</p>}

      <div style={styles.filters}>
        <div>
          {STATUSES.map((s) => (
            <label key={s} style={styles.checkboxLabel}>
              <input
                type="checkbox"
                checked={statusFilter.includes(s)}
                onChange={() => toggleStatusFilter(s)}
              />
              {s}
            </label>
          ))}
        </div>
        <select value={roleClass} onChange={(e) => setRoleClass(e.target.value)}>
          <option value="">Any role class</option>
          {ROLE_CLASSES.map((r) => (
            <option key={r} value={r}>
              {r}
            </option>
          ))}
        </select>
        <select value={discoveredVia} onChange={(e) => setDiscoveredVia(e.target.value)}>
          <option value="">Any channel</option>
          {DISCOVERY_CHANNELS.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
        <input
          type="number"
          placeholder="Min match score"
          value={minMatchScore}
          onChange={(e) => setMinMatchScore(e.target.value)}
          style={{ width: 120 }}
        />
        <input
          type="text"
          placeholder="Search title/company"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select value={sort} onChange={(e) => setSort(e.target.value)}>
          <option value="match_score">Sort: match score</option>
          <option value="first_seen_at">Sort: first seen</option>
        </select>
      </div>

      <table style={styles.table}>
        <thead>
          <tr>
            <th>Title</th>
            <th>Company</th>
            <th>Location</th>
            <th>Match</th>
            <th>Status</th>
            <th>Via</th>
            <th>First seen</th>
            <th>Feedback</th>
          </tr>
        </thead>
        <tbody>
          {jobs.map((job) => (
            <Fragment key={job.id}>
              <tr>
                <td>
                  <a href={`/jobs/${job.id}`} onClick={(e) => { e.preventDefault(); navigate(`/jobs/${job.id}`); }}>
                    {job.title}
                  </a>
                </td>
                <td>{job.company ?? "-"}</td>
                <td>{job.location ?? "-"}</td>
                <td>{job.match_score ?? "-"}</td>
                <td>
                  <select
                    value={job.status}
                    onChange={(e) => handleStatusChange(job, e.target.value)}
                  >
                    {STATUSES.map((s) => (
                      <option key={s} value={s}>
                        {s}
                      </option>
                    ))}
                  </select>
                </td>
                <td>{job.discovered_via}</td>
                <td>{new Date(job.first_seen_at).toLocaleDateString()}</td>
                <td>
                  <button
                    onClick={() =>
                      setFeedbackOpenId(feedbackOpenId === job.id ? null : job.id)
                    }
                  >
                    + Feedback
                  </button>
                </td>
              </tr>
              {rejectingId === job.id && (
                <tr>
                  <td colSpan={8} style={styles.inlinePanel}>
                    <strong>Why reject this job?</strong>{" "}
                    <input
                      type="text"
                      value={rejectReason}
                      onChange={(e) => setRejectReason(e.target.value)}
                      style={{ width: 300 }}
                    />
                    <button disabled={!rejectReason} onClick={() => confirmReject(job)}>
                      Confirm reject
                    </button>
                    <button onClick={() => setRejectingId(null)}>Cancel</button>
                  </td>
                </tr>
              )}
              {feedbackOpenId === job.id && (
                <tr>
                  <td colSpan={8} style={styles.inlinePanel}>
                    <input
                      type="text"
                      placeholder="Feedback"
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
                      style={{ width: 100 }}
                    />
                    <button disabled={!feedbackText} onClick={() => submitFeedback(job)}>
                      Save
                    </button>
                    <button onClick={() => setFeedbackOpenId(null)}>Cancel</button>
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>

      <div ref={sentinelRef} style={{ height: 1 }} />
      {loading && <p>Loading...</p>}
      {!loading && jobs.length === 0 && <p>No jobs match these filters.</p>}
    </div>
  );
}

const styles = {
  page: { fontFamily: "sans-serif", padding: "2rem" },
  nav: { marginBottom: "1rem", display: "flex", gap: "1rem" },
  filters: { display: "flex", gap: "1rem", alignItems: "center", marginBottom: "1rem", flexWrap: "wrap" },
  checkboxLabel: { marginRight: "0.75rem" },
  table: { borderCollapse: "collapse", width: "100%" },
  inlinePanel: { background: "#f5f5f5", padding: "0.5rem" },
  error: { color: "crimson" },
};
