import { Route, Routes, useLocation } from "react-router-dom";
import JobListPage from "./pages/JobListPage.jsx";
import JobDetailPage from "./pages/JobDetailPage.jsx";
import JobDetailDialog from "./components/jobs/JobDetailDialog.jsx";
import AddJobsPage from "./pages/AddJobsPage.jsx";
import CandidateProfilePage from "./pages/CandidateProfilePage.jsx";
import ManualFetchQueuePage from "./pages/ManualFetchQueuePage.jsx";

export default function App() {
  const location = useLocation();
  // Set only when a list page opened a job via JobDetailDialog (see
  // JobResultsTable) -- the main Routes below then keep rendering that
  // list's own location underneath, so it never unmounts/loses state,
  // while the dialog overlays on top of it from the real location.
  const backgroundLocation = location.state?.backgroundLocation;

  return (
    <>
      <Routes location={backgroundLocation ?? location}>
        <Route path="/" element={<JobListPage />} />
        <Route path="/jobs/:jobId" element={<JobDetailPage />} />
        <Route path="/add-jobs" element={<AddJobsPage />} />
        <Route path="/candidate-profile" element={<CandidateProfilePage />} />
        <Route path="/manual-fetch" element={<ManualFetchQueuePage />} />
      </Routes>
      {backgroundLocation && (
        <Routes>
          <Route path="/jobs/:jobId" element={<JobDetailDialog />} />
        </Routes>
      )}
    </>
  );
}
