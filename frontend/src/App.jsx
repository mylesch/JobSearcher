import { Route, Routes } from "react-router-dom";
import JobListPage from "./pages/JobListPage.jsx";
import JobDetailPage from "./pages/JobDetailPage.jsx";
import AddJobsPage from "./pages/AddJobsPage.jsx";
import CandidateProfilePage from "./pages/CandidateProfilePage.jsx";
import ManualFetchQueuePage from "./pages/ManualFetchQueuePage.jsx";

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<JobListPage />} />
      <Route path="/jobs/:jobId" element={<JobDetailPage />} />
      <Route path="/add-jobs" element={<AddJobsPage />} />
      <Route path="/candidate-profile" element={<CandidateProfilePage />} />
      <Route path="/manual-fetch" element={<ManualFetchQueuePage />} />
    </Routes>
  );
}
