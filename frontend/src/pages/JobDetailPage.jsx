import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { getJson, patchJson, postJson } from "../api";
import { matchScoreClass, statusDotClass } from "@/lib/jobVisuals";
import { PageShell } from "@/components/layout/PageShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

const STATUSES = ["new", "reviewed", "applied", "rejected", "archived"];

export default function JobDetailPage() {
  const { jobId } = useParams();
  const [job, setJob] = useState(null);
  const [error, setError] = useState(null);

  const [rejecting, setRejecting] = useState(false);
  const [rejectReason, setRejectReason] = useState("");

  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackRating, setFeedbackRating] = useState("");
  const [savingFeedback, setSavingFeedback] = useState(false);

  function loadJob() {
    return getJson(`/api/jobs/${jobId}`)
      .then((data) => {
        setJob(data);
        setError(null);
      })
      .catch((err) => setError(err.message));
  }

  useEffect(() => {
    loadJob();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  async function handleStatusChange(newStatus) {
    if (newStatus === "rejected") {
      setRejecting(true);
      setRejectReason("");
      return;
    }
    try {
      await patchJson(`/api/jobs/${jobId}/status`, { status: newStatus });
      setJob((prev) => ({ ...prev, status: newStatus }));
    } catch (err) {
      setError(err.message);
    }
  }

  async function confirmReject() {
    try {
      await patchJson(`/api/jobs/${jobId}/status`, {
        status: "rejected",
        feedback_text: rejectReason,
      });
      setRejecting(false);
      setRejectReason("");
      await loadJob();
    } catch (err) {
      setError(err.message);
    }
  }

  async function submitFeedback() {
    setSavingFeedback(true);
    try {
      await postJson(`/api/jobs/${jobId}/feedback`, {
        feedback: feedbackText,
        rating: feedbackRating ? Number(feedbackRating) : null,
      });
      setFeedbackText("");
      setFeedbackRating("");
      await loadJob();
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingFeedback(false);
    }
  }

  if (error && !job) {
    return (
      <PageShell>
        <p className="text-sm text-destructive">Failed to load job: {error}</p>
      </PageShell>
    );
  }

  if (!job) {
    return (
      <PageShell>
        <p className="text-sm text-muted-foreground">Loading...</p>
      </PageShell>
    );
  }

  return (
    <PageShell>
      <Link to="/" className="mb-4 inline-block text-sm text-muted-foreground hover:text-foreground">
        &larr; Job List
      </Link>
      {error && <p className="mb-4 text-sm text-destructive">{error}</p>}

      <div className="mb-6">
        <h1 className="text-2xl font-semibold tracking-tight">{job.title}</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {job.company ?? "Unknown company"} &middot; {job.location ?? "Location unknown"}
        </p>
        {job.url && (
          <a
            href={job.url}
            target="_blank"
            rel="noreferrer"
            className="mt-1 inline-block text-sm text-primary underline-offset-2 hover:underline"
          >
            View original posting
          </a>
        )}
      </div>

      <Card className="mb-6">
        <CardContent className="flex flex-col gap-3">
          <div className="flex items-center gap-2">
            <span className="text-sm font-medium">Status</span>
            <span className={`size-2 shrink-0 rounded-full ${statusDotClass(job.status)}`} aria-hidden="true" />
            <Select value={job.status} onValueChange={handleStatusChange}>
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
          {rejecting && (
            <div className="flex items-center gap-2 rounded-md bg-muted/50 p-3">
              <strong className="text-sm">Why reject this job?</strong>
              <Input
                value={rejectReason}
                onChange={(e) => setRejectReason(e.target.value)}
                className="w-72"
              />
              <Button size="sm" disabled={!rejectReason} onClick={confirmReject}>
                Confirm reject
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setRejecting(false)}>
                Cancel
              </Button>
            </div>
          )}
        </CardContent>
      </Card>

      <Card className="mb-6">
        <CardHeader>
          <CardTitle>Match</CardTitle>
        </CardHeader>
        <CardContent className="space-y-1 text-sm">
          <p>
            Score: <span className={matchScoreClass(job.match_score)}>{job.match_score ?? "Not yet analyzed"}</span>
          </p>
          <p>Role class: {job.role_class ?? "-"}</p>
          {job.match_rationale && <p>Rationale: {job.match_rationale}</p>}
        </CardContent>
      </Card>

      <Card className="mb-6">
        <CardHeader>
          <CardTitle>Overview</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4 text-sm">
          <p>{job.overview ?? "-"}</p>
          {job.responsibilities && (
            <div>
              <h3 className="mb-1 font-medium">Responsibilities</h3>
              <p className="whitespace-pre-wrap">{job.responsibilities}</p>
            </div>
          )}
          {job.requirements && (
            <div>
              <h3 className="mb-1 font-medium">Requirements</h3>
              <p className="whitespace-pre-wrap">{job.requirements}</p>
            </div>
          )}
        </CardContent>
      </Card>

      <Card className="mb-6">
        <CardHeader>
          <CardTitle>Found via</CardTitle>
        </CardHeader>
        <CardContent>
          <ul className="space-y-1 text-sm">
            {job.sightings.map((s, i) => (
              <li key={i} className="flex items-center gap-2">
                <Badge variant="secondary">{s.channel}</Badge>
                {s.source_dated_at && (
                  <span>dated {new Date(s.source_dated_at).toLocaleString()}</span>
                )}
                <span className="text-muted-foreground">
                  retrieved {new Date(s.seen_at).toLocaleString()}
                </span>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Feedback</CardTitle>
        </CardHeader>
        <CardContent>
          {job.feedback.length === 0 ? (
            <p className="text-sm text-muted-foreground">No feedback yet.</p>
          ) : (
            <ul className="mb-4 space-y-2 text-sm">
              {job.feedback.map((f) => (
                <li key={f.id}>
                  <span className="text-muted-foreground">
                    {new Date(f.created_at).toLocaleString()}
                    {f.rating != null ? ` (rating: ${f.rating})` : ""}
                  </span>{" "}
                  &mdash; {f.feedback}
                </li>
              ))}
            </ul>
          )}

          <div className="flex items-center gap-2">
            <Input
              placeholder="New feedback"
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
              className="w-32"
            />
            <Button disabled={!feedbackText || savingFeedback} onClick={submitFeedback}>
              {savingFeedback ? "Saving..." : "Add feedback"}
            </Button>
          </div>
        </CardContent>
      </Card>
    </PageShell>
  );
}
