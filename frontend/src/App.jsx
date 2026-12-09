import { Route, Routes } from "react-router-dom";
import JobListPage from "./pages/JobListPage.jsx";
import CandidateProfilePage from "./pages/CandidateProfilePage.jsx";

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<JobListPage />} />
      <Route path="/candidate-profile" element={<CandidateProfilePage />} />
    </Routes>
  );
}
