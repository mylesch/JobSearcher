import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { API_URL } from "../api";

export default function JobListPage() {
  const [backendStatus, setBackendStatus] = useState("checking...");

  useEffect(() => {
    fetch(`${API_URL}/api/health`)
      .then((res) => res.json())
      .then((data) => setBackendStatus(data.status ?? "unknown"))
      .catch(() => setBackendStatus("unreachable"));
  }, []);

  return (
    <div style={{ fontFamily: "sans-serif", padding: "2rem" }}>
      <nav style={{ marginBottom: "1rem" }}>
        <Link to="/candidate-profile">Candidate Profile</Link>
      </nav>
      <h1>Hello, JobSearcher!</h1>
      <p>Backend status: {backendStatus}</p>
      <p>Job List page -- not built yet.</p>
    </div>
  );
}
