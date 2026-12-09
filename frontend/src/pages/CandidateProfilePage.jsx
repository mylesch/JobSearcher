import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { API_URL, getJson, postForm, putJson } from "../api";

const DOC_TYPES = [
  { value: "cv", label: "CV" },
  { value: "linkedin", label: "LinkedIn" },
  { value: "other", label: "Other" },
];

export default function CandidateProfilePage() {
  const [profile, setProfile] = useState(null);
  const [error, setError] = useState(null);

  const [docType, setDocType] = useState("cv");
  const [title, setTitle] = useState("");
  const [file, setFile] = useState(null);
  const [uploading, setUploading] = useState(false);

  const [instructions, setInstructions] = useState("");
  const [savingInstructions, setSavingInstructions] = useState(false);

  function loadProfile() {
    return getJson("/api/candidate-profile")
      .then((data) => {
        setProfile(data);
        setInstructions(data.user.analysis_instructions ?? "");
        setError(null);
      })
      .catch((err) => setError(err.message));
  }

  useEffect(() => {
    loadProfile();
  }, []);

  async function handleUpload(e) {
    e.preventDefault();
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      const formData = new FormData();
      formData.append("doc_type", docType);
      if (title) formData.append("title", title);
      formData.append("file", file);
      await postForm("/api/candidate-documents", formData);
      setTitle("");
      setFile(null);
      e.target.reset();
      await loadProfile();
    } catch (err) {
      setError(err.message);
    } finally {
      setUploading(false);
    }
  }

  async function handleSaveInstructions() {
    setSavingInstructions(true);
    setError(null);
    try {
      await putJson("/api/candidate-profile/instructions", { instructions });
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingInstructions(false);
    }
  }

  if (error && !profile) {
    return (
      <div style={styles.page}>
        <p style={styles.error}>Failed to load profile: {error}</p>
      </div>
    );
  }

  if (!profile) {
    return (
      <div style={styles.page}>
        <p>Loading...</p>
      </div>
    );
  }

  const { documents, recommendation } = profile;

  return (
    <div style={styles.page}>
      <nav style={styles.nav}>
        <Link to="/">Job List</Link>
      </nav>
      <h1>Candidate Profile</h1>
      {error && <p style={styles.error}>{error}</p>}

      <section style={styles.section}>
        <h2>Documents</h2>
        {documents.length === 0 ? (
          <p>No documents uploaded yet.</p>
        ) : (
          <table style={styles.table}>
            <thead>
              <tr>
                <th>Type</th>
                <th>Title</th>
                <th>File</th>
                <th>Uploaded</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {documents.map((doc) => (
                <tr key={doc.id}>
                  <td>{doc.doc_type}</td>
                  <td>{doc.title ?? "-"}</td>
                  <td>{doc.file_name ?? "-"}</td>
                  <td>{new Date(doc.uploaded_at).toLocaleString()}</td>
                  <td>
                    {doc.file_name && (
                      <a href={`${API_URL}/api/candidate-documents/${doc.id}/download`}>
                        Download
                      </a>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        <form onSubmit={handleUpload} style={styles.form}>
          <select value={docType} onChange={(e) => setDocType(e.target.value)}>
            {DOC_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
          <input
            type="text"
            placeholder="Title (optional)"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
          <input
            type="file"
            accept=".pdf,.docx,.txt"
            onChange={(e) => setFile(e.target.files[0] ?? null)}
          />
          <button type="submit" disabled={!file || uploading}>
            {uploading ? "Uploading..." : "Upload"}
          </button>
        </form>
      </section>

      <section style={styles.section}>
        <h2>Instructions for the Candidate Analysis Agent</h2>
        <textarea
          rows={5}
          style={styles.textarea}
          value={instructions}
          onChange={(e) => setInstructions(e.target.value)}
        />
        <div>
          <button onClick={handleSaveInstructions} disabled={savingInstructions}>
            {savingInstructions ? "Saving..." : "Save"}
          </button>
        </div>
      </section>

      <section style={styles.section}>
        <h2>Latest Recommendation</h2>
        {recommendation ? (
          <ul>
            <li>Target roles: {recommendation.target_roles}</li>
            <li>Location: {recommendation.location ?? "-"}</li>
            <li>Notes: {recommendation.notes ?? "-"}</li>
            <li>Generated: {new Date(recommendation.generated_at).toLocaleString()}</li>
          </ul>
        ) : (
          <p>No recommendation yet.</p>
        )}
        <button disabled title="Candidate Analysis Agent isn't implemented yet">
          Regenerate recommendation
        </button>
      </section>
    </div>
  );
}

const styles = {
  page: { fontFamily: "sans-serif", padding: "2rem", maxWidth: 800 },
  nav: { marginBottom: "1rem" },
  section: { marginBottom: "2rem" },
  table: { borderCollapse: "collapse", width: "100%", marginBottom: "1rem" },
  form: { display: "flex", gap: "0.5rem", alignItems: "center" },
  textarea: { width: "100%", fontFamily: "inherit" },
  error: { color: "crimson" },
};
