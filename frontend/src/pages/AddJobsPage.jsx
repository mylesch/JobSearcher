import { Link } from "react-router-dom";

export default function AddJobsPage() {
  return (
    <div style={{ fontFamily: "sans-serif", padding: "2rem" }}>
      <nav style={{ marginBottom: "1rem" }}>
        <Link to="/">Job List</Link>
      </nav>
      <h1>Add Jobs</h1>
      <p>Page not built yet -- will have Add Job URL, Check Emails, Search the Web.</p>
    </div>
  );
}
