import { Link, useParams } from "react-router-dom";
import { PageShell } from "@/components/layout/PageShell";
import { JobDetailContent } from "@/components/jobs/JobDetailContent";

// Full-page fallback for a direct link to a job (e.g. a bookmark or a
// pasted URL) -- in-app navigation instead opens JobDetailDialog on top
// of whatever list page is already showing. Same content either way,
// see JobDetailContent.
export default function JobDetailPage() {
  const { jobId } = useParams();

  return (
    <PageShell>
      <Link to="/" className="mb-4 inline-block text-sm text-muted-foreground hover:text-foreground">
        &larr; Job List
      </Link>
      <JobDetailContent jobId={jobId} />
    </PageShell>
  );
}
