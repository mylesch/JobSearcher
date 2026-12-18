import { useEffect, useRef, useState } from "react";
import { getJson, patchJson, postJson } from "../../api";
import { availabilityBadge, matchScoreClass, skillMatchClass, statusDotClass, SKILL_MATCH_LABELS } from "@/lib/jobVisuals";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

const STATUSES = ["new", "reviewed", "applied", "rejected", "archived"];

function SkillsTable({ title, skills }) {
  if (skills.length === 0) return null;
  return (
    <div>
      <h3 className="mb-2 font-medium">{title}</h3>
      <div className="overflow-hidden rounded-lg border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Skill</TableHead>
              <TableHead>Match</TableHead>
              <TableHead>Notes</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {skills.map((s, i) => (
              <TableRow key={i}>
                <TableCell className="max-w-xs min-w-40 whitespace-normal break-words font-medium">
                  {s.skill}
                </TableCell>
                <TableCell className={`whitespace-nowrap font-medium ${skillMatchClass(s.match_status)}`}>
                  {s.match_status ? SKILL_MATCH_LABELS[s.match_status] : "Not yet matched"}
                </TableCell>
                <TableCell className="max-w-xs min-w-40 whitespace-normal break-words text-muted-foreground">
                  {s.match_notes ?? "-"}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}

// Status, the candidate's own rating/priority, and feedback -- rendered
// once above the fold and again at the end of the posting, so you can
// react right after reading the full text without scrolling back up.
// Both copies are bound to the same state, so they always agree.
function ActionBar({
  pendingStatus,
  onStatusChange,
  feedbackText,
  onFeedbackTextChange,
  feedbackRating,
  onFeedbackRatingChange,
  onSave,
  saveDisabled,
  saving,
}) {
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-lg border bg-card p-3 shadow-sm">
      <div className="flex items-center gap-2">
        <span className="text-sm font-medium">Status</span>
        <span className={`size-2 shrink-0 rounded-full ${statusDotClass(pendingStatus)}`} aria-hidden="true" />
        <Select value={pendingStatus} onValueChange={onStatusChange}>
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

      <div className="flex items-center gap-2">
        <span className="text-sm font-medium">Your rating</span>
        <RadioGroup value={feedbackRating} onValueChange={(v) => onFeedbackRatingChange(v)}>
          {["1", "2", "3", "4", "5"].map((n) => (
            <label key={n} className="flex items-center gap-1 text-sm">
              <RadioGroupItem value={n} />
              {n}
            </label>
          ))}
        </RadioGroup>
      </div>

      <Input
        placeholder="Feedback (optional)"
        value={feedbackText}
        onChange={(e) => onFeedbackTextChange(e.target.value)}
        className="min-w-40 flex-1"
      />

      <Button size="sm" disabled={saveDisabled || saving} onClick={onSave}>
        {saving ? "Saving..." : "Save"}
      </Button>
    </div>
  );
}

// The actual job-detail view, independent of whether it's shown as its own
// page (JobDetailPage, for a direct link) or as a dialog over the jobs
// list (JobDetailDialog) -- both just mount this with a jobId.
export function JobDetailContent({ jobId, onStatusSaved }) {
  const [job, setJob] = useState(null);
  const [error, setError] = useState(null);

  // Held locally -- not sent to the server -- until Save, so changing the
  // status dropdown doesn't commit (and dismiss the popup) by itself;
  // see handleSave. Synced to job.status whenever a fresh job loads.
  const [pendingStatus, setPendingStatus] = useState(null);
  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackRating, setFeedbackRating] = useState("");
  const [savingFeedback, setSavingFeedback] = useState(false);

  // Re-pull/Re-match now go through the same background agent_runs run_type
  // as the bulk bars (job_repull/job_rematch, just with a single-element
  // job_ids), polled the same way as Add Jobs' KeywordSearchTab -- this job's
  // own tiered fetch chain (see job_extraction_agent.py) can be slow enough
  // (several outbound calls) to want a progress string instead of the old
  // synchronous "Re-pulling..." with nothing in between.
  const [repullRun, setRepullRun] = useState({ status: "idle" });
  const [rematchRun, setRematchRun] = useState({ status: "idle" });
  const repullPollRef = useRef(null);
  const rematchPollRef = useRef(null);
  const [fullTextOpen, setFullTextOpen] = useState(false);

  const [manualHtml, setManualHtml] = useState("");
  const [submittingManual, setSubmittingManual] = useState(false);

  function loadJob() {
    return getJson(`/api/jobs/${jobId}`)
      .then((data) => {
        setJob(data);
        setPendingStatus(data.status);
        setFeedbackRating(data.current_rating != null ? String(data.current_rating) : "");
        setError(null);
      })
      .catch((err) => setError(err.message));
  }

  useEffect(() => {
    loadJob();
    clearInterval(repullPollRef.current);
    clearInterval(rematchPollRef.current);
    repullPollRef.current = null;
    rematchPollRef.current = null;
    setRepullRun({ status: "idle" });
    setRematchRun({ status: "idle" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [jobId]);

  useEffect(
    () => () => {
      clearInterval(repullPollRef.current);
      clearInterval(rematchPollRef.current);
    },
    []
  );

  // Status, rating, and feedback text are all committed together by the one
  // Save button (see handleSave) -- selecting a new status here only updates
  // local state, so changing it doesn't immediately save-and-dismiss while
  // you're still deciding on other changes.
  const statusDirty = pendingStatus !== null && pendingStatus !== job?.status;

  async function handleSave() {
    setSavingFeedback(true);
    setError(null);
    try {
      let effectiveStatus = job.status;
      if (statusDirty) {
        await patchJson(`/api/jobs/${jobId}/status`, { status: pendingStatus });
        effectiveStatus = pendingStatus;
      }
      if (feedbackText || feedbackRating) {
        await postJson(`/api/jobs/${jobId}/feedback`, {
          feedback: feedbackText,
          rating: feedbackRating ? Number(feedbackRating) : null,
        });
        // Rating/feedback via the action bar is itself the act of reviewing
        // a job -- bump it out of "new" automatically, but only if the
        // status wasn't itself just explicitly set above (that choice wins).
        if (effectiveStatus === "new") {
          await patchJson(`/api/jobs/${jobId}/status`, { status: "reviewed" });
          effectiveStatus = "reviewed";
        }
      }
      setFeedbackText("");
      setFeedbackRating("");
      // Only when shown as a popup over a list (see JobDetailDialog) -- the
      // standalone page (JobDetailPage) has no popup to dismiss and no list
      // underneath to refresh, so it passes no callback here and just
      // reloads itself in place instead.
      if (onStatusSaved) {
        onStatusSaved();
      } else {
        await loadJob();
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingFeedback(false);
    }
  }

  function pollRun(runType, setRun, pollRef) {
    pollRef.current = setInterval(() => {
      getJson(`/api/agent-runs/${runType}`).then((run) => {
        setRun(run);
        if (run.status !== "running") {
          clearInterval(pollRef.current);
          pollRef.current = null;
          loadJob();
        }
      });
    }, 2000);
  }

  async function handleRepull() {
    setError(null);
    try {
      const started = await postJson("/api/agent-runs/job_repull", { job_ids: [jobId] });
      setRepullRun(started);
      pollRun("job_repull", setRepullRun, repullPollRef);
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleRematch() {
    setError(null);
    try {
      const started = await postJson("/api/agent-runs/job_rematch", { job_ids: [jobId] });
      setRematchRun(started);
      pollRun("job_rematch", setRematchRun, rematchPollRef);
    } catch (err) {
      setError(err.message);
    }
  }

  async function submitManualHtml() {
    setSubmittingManual(true);
    setError(null);
    try {
      await postJson(`/api/jobs/${jobId}/manual-fetch`, { html: manualHtml });
      setManualHtml("");
      await loadJob();
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmittingManual(false);
    }
  }

  if (error && !job) {
    return <p className="text-sm text-destructive">Failed to load job: {error}</p>;
  }

  if (!job) {
    return <p className="text-sm text-muted-foreground">Loading...</p>;
  }

  const badge = availabilityBadge(job.availability_status);
  const requiredSkills = job.skills.filter((s) => s.kind === "required");
  const niceToHaveSkills = job.skills.filter((s) => s.kind === "nice_to_have");

  const actionBarProps = {
    pendingStatus,
    onStatusChange: setPendingStatus,
    feedbackText,
    onFeedbackTextChange: setFeedbackText,
    feedbackRating,
    onFeedbackRatingChange: setFeedbackRating,
    onSave: handleSave,
    saveDisabled: !statusDirty && !feedbackText && !feedbackRating,
    saving: savingFeedback,
  };

  return (
    <div className="space-y-6">
      {error && <p className="text-sm text-destructive">{error}</p>}

      <div>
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

      <ActionBar {...actionBarProps} />

      <Card>
        <CardHeader>
          <CardTitle>Feedback history</CardTitle>
        </CardHeader>
        <CardContent>
          {job.feedback.length === 0 ? (
            <p className="text-sm text-muted-foreground">No feedback yet.</p>
          ) : (
            <ul className="space-y-2 text-sm">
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
        </CardContent>
      </Card>

      <div className="flex flex-wrap items-center gap-3">
        <Button size="sm" variant="outline" disabled={repullRun.status === "running"} onClick={handleRepull}>
          {repullRun.status === "running" ? "Re-pulling..." : "Re-pull"}
        </Button>
        {repullRun.status === "running" && (
          <span className="text-sm text-muted-foreground">{repullRun.progress ?? "Working..."}</span>
        )}
        {repullRun.status === "done" && (
          <span className="text-sm text-muted-foreground">
            {repullRun.result_summary?.refreshed ?? 0} refreshed, {repullRun.result_summary?.failed ?? 0} failed
          </span>
        )}
        {repullRun.status === "failed" && (
          <span className="text-sm text-destructive">
            Re-pull failed: {repullRun.result_summary?.error ?? "unknown error"}
          </span>
        )}

        <Button size="sm" variant="outline" disabled={rematchRun.status === "running"} onClick={handleRematch}>
          {rematchRun.status === "running" ? "Re-matching..." : "Re-match"}
        </Button>
        {rematchRun.status === "running" && (
          <span className="text-sm text-muted-foreground">{rematchRun.progress ?? "Working..."}</span>
        )}
        {rematchRun.status === "done" && (
          <span className="text-sm text-muted-foreground">
            {rematchRun.result_summary?.matched ?? 0} matched, {rematchRun.result_summary?.failed ?? 0} failed
          </span>
        )}
        {rematchRun.status === "failed" && (
          <span className="text-sm text-destructive">
            Re-match failed: {rematchRun.result_summary?.error ?? "unknown error"}
          </span>
        )}

        {job.extracted_at && (
          <span className="text-xs text-muted-foreground">
            Last pulled {new Date(job.extracted_at).toLocaleString()}
          </span>
        )}
      </div>

      {job.extraction_state === "needs_manual_fetch" && (
        <Card className="border-amber-300">
          <CardHeader>
            <CardTitle>Needs manual fetch</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-sm">
            <p className="text-muted-foreground">
              Every automated fetch tier failed{job.extraction_note ? `: ${job.extraction_note}` : "."}
              {" "}If this is a LinkedIn job, the JobSearcher browser extension can send its page
              content here with one click -- open the posting, click the extension's button.
              Otherwise, paste the page's HTML below.
            </p>
            <Textarea
              placeholder="Paste the job posting page's HTML here"
              value={manualHtml}
              onChange={(e) => setManualHtml(e.target.value)}
              className="min-h-32 font-mono text-xs"
            />
            <Button size="sm" disabled={!manualHtml || submittingManual} onClick={submitManualHtml}>
              {submittingManual ? "Submitting..." : "Submit HTML"}
            </Button>
          </CardContent>
        </Card>
      )}

      <Card>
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

      <Card>
        <CardHeader>
          <CardTitle>Match</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4 text-sm">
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

          <SkillsTable title="Required skills" skills={requiredSkills} />
          <SkillsTable title="Nice to have" skills={niceToHaveSkills} />
        </CardContent>
      </Card>

      <Card>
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
          {/* channel above is how the job was discovered (email/web search/manual);
              extraction_source is a separate, later step -- how the posting's own
              details were actually fetched, which can fail independently (e.g. an
              email-discovered LinkedIn job that only yielded a Tavily snippet). */}
          <p className="mt-3 text-sm">
            <span className="text-muted-foreground">Details retrieved via: </span>
            {job.extraction_source ? (
              <Badge variant="outline">{job.extraction_source}</Badge>
            ) : (
              <span className="text-muted-foreground">not yet extracted</span>
            )}
          </p>
          {/* Only set (and only worth showing) when the fetched page differs from
              the job's own url -- e.g. a Tavily/ATS result found by title+company,
              not job.url itself. Null for direct/linkedin_direct/manual tiers. */}
          {job.extraction_source_url && (
            <p className="mt-1 text-sm">
              <span className="text-muted-foreground">Fetched from: </span>
              <a
                href={job.extraction_source_url}
                target="_blank"
                rel="noreferrer"
                className="break-all text-primary underline-offset-2 hover:underline"
              >
                {job.extraction_source_url}
              </a>
            </p>
          )}
        </CardContent>
      </Card>

      <ActionBar {...actionBarProps} />
    </div>
  );
}
