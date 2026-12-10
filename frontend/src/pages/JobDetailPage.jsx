import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { getJson, patchJson, postJson } from "../api";
import { availabilityBadge, matchScoreClass, skillMatchClass, statusDotClass, SKILL_MATCH_LABELS } from "@/lib/jobVisuals";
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

function SkillList({ title, skills }) {
  if (skills.length === 0) return null;
  return (
    <div>
      <h3 className="mb-1 font-medium">{title}</h3>
      <ul className="space-y-1">
        {skills.map((s, i) => (
          <li key={i} className="flex items-start gap-2">
            <span className={`shrink-0 font-medium ${skillMatchClass(s.match_status)}`}>
              {s.match_status ? SKILL_MATCH_LABELS[s.match_status] : "Not yet matched"}
            </span>
            <span>
              {s.skill}
              {s.match_notes && <span className="text-muted-foreground"> -- {s.match_notes}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function JobDetailPage() {
  const { jobId } = useParams();
  const [job, setJob] = useState(null);
  const [error, setError] = useState(null);

  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackRating, setFeedbackRating] = useState("");
  const [savingFeedback, setSavingFeedback] = useState(false);

  const [repulling, setRepulling] = useState(false);
  const [rematching, setRematching] = useState(false);
  const [fullTextOpen, setFullTextOpen] = useState(false);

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

  // No reason required for any status, including rejected -- feedback is
  // always a separate, optional action (below).
  async function handleStatusChange(newStatus) {
    try {
      await patchJson(`/api/jobs/${jobId}/status`, { status: newStatus });
      setJob((prev) => ({ ...prev, status: newStatus }));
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

  async function handleRepull() {
    setRepulling(true);
    setError(null);
    try {
      await postJson(`/api/jobs/${jobId}/repull`, {});
      await loadJob();
    } catch (err) {
      setError(err.message);
    } finally {
      setRepulling(false);
    }
  }

  async function handleRematch() {
    setRematching(true);
    setError(null);
    try {
      await postJson(`/api/jobs/${jobId}/rematch`, {});
      await loadJob();
    } catch (err) {
      setError(err.message);
    } finally {
      setRematching(false);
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

  const badge = availabilityBadge(job.availability_status);
  const requiredSkills = job.skills.filter((s) => s.kind === "required");
  const niceToHaveSkills = job.skills.filter((s) => s.kind === "nice_to_have");

  return (
    <PageShell>
      <Link to="/" className="mb-4 inline-block text-sm text-muted-foreground hover:text-foreground">
        &larr; Job List
      </Link>
      {error && <p className="mb-4 text-sm text-destructive">{error}</p>}

      <div className="mb-6">
        <div className="flex items-center gap-2">
          <h1 className="text-2xl font-semibold tracking-tight">{job.title}</h1>
          {badge && <Badge className={badge.className}>{badge.label}</Badge>}
        </div>
        <p className="mt-1 text-sm text-muted-foreground">
          {job.company ?? "Unknown company"} &middot; {job.location ?? "Location unknown"}
          {job.salary && <> &middot; {job.salary}</>}
        </p>
        {job.availability_note && (
          <p className="mt-1 text-sm text-muted-foreground">{job.availability_note}</p>
        )}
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
        <CardContent className="flex flex-wrap items-center gap-3">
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

          <Button size="sm" variant="outline" disabled={repulling} onClick={handleRepull}>
            {repulling ? "Re-pulling..." : "Re-pull"}
          </Button>
          <Button size="sm" variant="outline" disabled={rematching} onClick={handleRematch}>
            {rematching ? "Re-matching..." : "Re-match"}
          </Button>
          {job.extracted_at && (
            <span className="text-xs text-muted-foreground">
              Last pulled {new Date(job.extracted_at).toLocaleString()}
            </span>
          )}
        </CardContent>
      </Card>

      <Card className="mb-6">
        <CardHeader>
          <CardTitle>Match</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          <p>
            Score: <span className={matchScoreClass(job.match_score)}>{job.match_score ?? "Not yet analyzed"}</span>
          </p>
          <p>Role class: {job.role_class ?? "-"}</p>
          {job.match_rationale && <p>Rationale: {job.match_rationale}</p>}
          {job.analyzed_at && (
            <p className="text-xs text-muted-foreground">
              Last matched {new Date(job.analyzed_at).toLocaleString()}
            </p>
          )}

          <SkillList title="Required skills" skills={requiredSkills} />
          <SkillList title="Nice to have" skills={niceToHaveSkills} />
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
          {job.full_text && (
            <div>
              <Button variant="link" size="sm" className="h-auto p-0" onClick={() => setFullTextOpen((v) => !v)}>
                {fullTextOpen ? "Hide full posting text" : "Show full posting text"}
              </Button>
              {fullTextOpen && (
                <p className="mt-2 max-h-96 overflow-y-auto whitespace-pre-wrap rounded-md bg-muted/40 p-3 text-xs">
                  {job.full_text}
                </p>
              )}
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
                    {f.rating != null ? ` (rating: ${f.rating}/5)` : ""}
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
