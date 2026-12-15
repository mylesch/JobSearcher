import { useLocation, useNavigate, useParams } from "react-router-dom";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { JobDetailContent } from "./JobDetailContent";

// Rendered only when App.jsx finds a backgroundLocation in router state --
// i.e. the user clicked a job row from a list page rather than landing on
// /jobs/:jobId directly. Dismissing it (X, Escape, or an outside click)
// just pops this route back off, leaving the list page underneath exactly
// as it was -- it was never unmounted.
export default function JobDetailDialog() {
  const { jobId } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const backgroundLocation = location.state?.backgroundLocation;

  function handleOpenChange(open) {
    if (!open) navigate(-1);
  }

  // A status change can move the job out of whatever filter the list page
  // underneath is currently showing (e.g. rejecting a job while only
  // "new" is checked) -- closing like this, instead of a plain navigate(-1),
  // replaces this dialog's own history entry with a direct navigation back
  // to the list's own location, carrying a nonce the list page re-fetches
  // on (see JobListPage), so the row disappears right away instead of only
  // on the next unrelated reload.
  function handleStatusSaved() {
    if (backgroundLocation) {
      navigate(
        { pathname: backgroundLocation.pathname, search: backgroundLocation.search },
        { replace: true, state: { ...backgroundLocation.state, jobsRefreshedAt: Date.now() } }
      );
    } else {
      navigate(-1);
    }
  }

  return (
    <Dialog open onOpenChange={handleOpenChange}>
      <DialogContent className="max-w-4xl">
        <DialogTitle className="sr-only">Job details</DialogTitle>
        <JobDetailContent jobId={jobId} onStatusSaved={handleStatusSaved} />
      </DialogContent>
    </Dialog>
  );
}
