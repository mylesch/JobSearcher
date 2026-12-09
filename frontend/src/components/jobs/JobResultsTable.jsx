import { Fragment, useState } from "react";
import { useNavigate } from "react-router-dom";
import { patchJson, postJson } from "../../api";
import { matchScoreClass, statusDotClass } from "@/lib/jobVisuals";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

const STATUSES = ["new", "reviewed", "applied", "rejected", "archived"];

// Shared row rendering + per-row status/feedback controls for any list of
// jobs.* records -- used by Job List (the full list) and by each Add Jobs
// tab (scoped to just that action's results).
export function JobResultsTable({ jobs, onJobUpdate, emptyMessage = "No jobs." }) {
  const navigate = useNavigate();

  const [rejectingId, setRejectingId] = useState(null);
  const [rejectReason, setRejectReason] = useState("");

  const [feedbackOpenId, setFeedbackOpenId] = useState(null);
  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackRating, setFeedbackRating] = useState("");

  const [error, setError] = useState(null);

  async function handleStatusChange(job, newStatus) {
    if (newStatus === "rejected") {
      setRejectingId(job.id);
      setRejectReason("");
      return;
    }
    try {
      await patchJson(`/api/jobs/${job.id}/status`, { status: newStatus });
      onJobUpdate(job.id, { status: newStatus });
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
      onJobUpdate(job.id, { status: "rejected" });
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

  if (jobs.length === 0) {
    return <p className="py-4 text-sm text-muted-foreground">{emptyMessage}</p>;
  }

  // is_new is only present on the scoped results of a Check Emails / Search
  // the Web run (see list_jobs_for_agent_run) -- undefined everywhere else
  // (e.g. the full Job List), where "duplicate within this run" doesn't
  // apply and every row renders normally.
  const hasDuplicates = jobs.some((job) => job.is_new === false);

  return (
    <div className="overflow-x-auto rounded-lg border bg-card shadow-sm">
      {hasDuplicates && (
        <p className="border-b bg-muted/30 px-4 py-2 text-xs text-muted-foreground">
          Greyed-out rows were already in your job list before this run -- this run just found them
          again, they aren't new.
        </p>
      )}
      {error && <p className="px-4 pt-3 text-sm text-destructive">{error}</p>}
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Title</TableHead>
            <TableHead>Company</TableHead>
            <TableHead>Location</TableHead>
            <TableHead>Match</TableHead>
            <TableHead>Status</TableHead>
            <TableHead>Via</TableHead>
            <TableHead>First seen</TableHead>
            <TableHead>Feedback</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {jobs.map((job) => (
            <Fragment key={job.id}>
              <TableRow
                className={`cursor-pointer ${job.is_new === false ? "opacity-50" : ""}`}
                onClick={() => navigate(`/jobs/${job.id}`)}
              >
                <TableCell
                  className="max-w-xs truncate font-medium text-foreground underline-offset-2 hover:underline"
                  title={job.title}
                >
                  {job.title}
                  {job.is_new === false && (
                    <span className="ml-2 text-xs font-normal text-muted-foreground no-underline">
                      (already tracked)
                    </span>
                  )}
                </TableCell>
                <TableCell className="max-w-[10rem] truncate" title={job.company ?? undefined}>
                  {job.company ?? "-"}
                </TableCell>
                <TableCell className="max-w-[10rem] truncate" title={job.location ?? undefined}>
                  {job.location ?? "-"}
                </TableCell>
                <TableCell className={matchScoreClass(job.match_score)}>
                  {job.match_score ?? "-"}
                </TableCell>
                <TableCell onClick={(e) => e.stopPropagation()}>
                  <div className="flex items-center gap-1.5">
                    <span
                      className={`size-2 shrink-0 rounded-full ${statusDotClass(job.status)}`}
                      aria-hidden="true"
                    />
                    <Select value={job.status} onValueChange={(v) => handleStatusChange(job, v)}>
                      <SelectTrigger size="sm">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {STATUSES.map((s) => (
                          <SelectItem key={s} value={s}>
                            {s}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                </TableCell>
                <TableCell>
                  <Badge variant="secondary">{job.discovered_via}</Badge>
                </TableCell>
                <TableCell>{new Date(job.first_seen_at).toLocaleDateString()}</TableCell>
                <TableCell onClick={(e) => e.stopPropagation()}>
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setFeedbackOpenId(feedbackOpenId === job.id ? null : job.id)}
                  >
                    + Feedback
                  </Button>
                </TableCell>
              </TableRow>

              {rejectingId === job.id && (
                <TableRow>
                  <TableCell colSpan={8} className="bg-muted/50">
                    <div className="flex items-center gap-2 py-1">
                      <strong className="text-sm">Why reject this job?</strong>
                      <Input
                        value={rejectReason}
                        onChange={(e) => setRejectReason(e.target.value)}
                        className="w-72"
                      />
                      <Button size="sm" disabled={!rejectReason} onClick={() => confirmReject(job)}>
                        Confirm reject
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setRejectingId(null)}>
                        Cancel
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              )}

              {feedbackOpenId === job.id && (
                <TableRow>
                  <TableCell colSpan={8} className="bg-muted/50">
                    <div className="flex items-center gap-2 py-1">
                      <Input
                        placeholder="Feedback"
                        value={feedbackText}
                        onChange={(e) => setFeedbackText(e.target.value)}
                        className="w-72"
                      />
                      <Input
                        type="number"
                        min="1"
                        max="5"
                        placeholder="Rating (1-5)"
                        value={feedbackRating}
                        onChange={(e) => setFeedbackRating(e.target.value)}
                        className="w-28"
                      />
                      <Button size="sm" disabled={!feedbackText} onClick={() => submitFeedback(job)}>
                        Save
                      </Button>
                      <Button size="sm" variant="ghost" onClick={() => setFeedbackOpenId(null)}>
                        Cancel
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              )}
            </Fragment>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
