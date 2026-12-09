import { Link, useParams } from "react-router-dom";

export default function JobDetailPage() {
  const { jobId } = useParams();
  return (
    <div style={{ fontFamily: "sans-serif", padding: "2rem" }}>
      <nav style={{ marginBottom: "1rem" }}>
        <Link to="/">Job List</Link>
      </nav>
      <h1>Job Detail</h1>
      <p>Job {jobId} -- page not built yet.</p>
    </div>
  );
}
