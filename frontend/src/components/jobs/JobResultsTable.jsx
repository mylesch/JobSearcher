import { Fragment, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { patchJson, postJson } from "../../api";
import { availabilityBadge, matchScoreClass, statusDotClass } from "@/lib/jobVisuals";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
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

// Server-sortable columns -> the sort_by value GET /api/jobs expects. Only
// present (sortBy/sortDir/onSort given) on Job List -- Add Jobs' own result
// tables are small, one-off scoped lists that don't take this prop, so
// their headers just render as plain, unclickable text.
const SORT_KEYS = {
  Title: "title",
  Company: "company",
  Location: "location",
  Match: "match_score",
  Priority: "current_rating",
  Status: "status",
  Via: "discovered_via",
  "First seen": "first_seen_at",
};

function SortableHead({ label, sortBy, sortDir, onSort, className }) {
  const key = SORT_KEYS[label];
  if (!onSort || !key) {
    return <TableHead className={className}>{label}</TableHead>;
  }
  const active = sortBy === key;
  return (
    <TableHead className={className}>
      <button
        type="button"
        onClick={() => onSort(key)}
        className="flex items-center gap-1 font-medium hover:text-foreground"
      >
        {label}
        <span className="text-xs text-muted-foreground">{active ? (sortDir === "asc" ? "▲" : "▼") : ""}</span>
      </button>
    </TableHead>
  );
}

// Shared row rendering + per-row status/feedback controls for any list of
// jobs.* records -- used by Job List (the full list, selectable and
// sortable) and by each Add Jobs tab (scoped to just that action's
// results, not selectable or sortable).
export function JobResultsTable({
  jobs,
  onJobUpdate,
  emptyMessage = "No jobs.",
  selectable = false,
  selectedIds,
  onToggleRow,
  headerChecked = false,
  onToggleHeader,
  sortBy,
  sortDir,
  onSort,
}) {
  const navigate = useNavigate();
  const location = useLocation();

  const [feedbackOpenId, setFeedbackOpenId] = useState(null);
  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackRating, setFeedbackRating] = useState("");

  const [error, setError] = useState(null);

  // No reason required for any status, including rejected -- feedback is
  // always a separate, optional action (below).
  async function handleStatusChange(job, newStatus) {
    try {
      await patchJson(`/api/jobs/${job.id}/status`, { status: newStatus });
      onJobUpdate(job.id, { status: newStatus });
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
  const columnCount = (selectable ? 1 : 0) + 9;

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
            {selectable && (
              <TableHead className="w-10">
                <Checkbox checked={headerChecked} onCheckedChange={onToggleHeader} aria-label="Select all loaded" />
              </TableHead>
            )}
            <SortableHead label="Title" sortBy={sortBy} sortDir={sortDir} onSort={onSort} />
            <SortableHead label="Company" sortBy={sortBy} sortDir={sortDir} onSort={onSort} />
            <SortableHead label="Location" sortBy={sortBy} sortDir={sortDir} onSort={onSort} />
            <TableHead>Salary</TableHead>
            <SortableHead label="Match" sortBy={sortBy} sortDir={sortDir} onSort={onSort} />
            <SortableHead label="Priority" sortBy={sortBy} sortDir={sortDir} onSort={onSort} />
            <SortableHead label="Status" sortBy={sortBy} sortDir={sortDir} onSort={onSort} />
            <SortableHead label="Via" sortBy={sortBy} sortDir={sortDir} onSort={onSort} />
            <SortableHead label="First seen" sortBy={sortBy} sortDir={sortDir} onSort={onSort} />
            <TableHead>Feedback</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {jobs.map((job) => {
            const badge = availabilityBadge(job.availability_status);
            return (
              <Fragment key={job.id}>
                <TableRow
                  className={`cursor-pointer ${job.is_new === false ? "opacity-50" : ""}`}
                  onClick={() => navigate(`/jobs/${job.id}`, { state: { backgroundLocation: location } })}
                >
                  {selectable && (
                    <TableCell onClick={(e) => e.stopPropagation()}>
                      <Checkbox
                        checked={selectedIds?.has(job.id) ?? false}
                        onCheckedChange={() => onToggleRow(job.id)}
                        aria-label={`Select ${job.title}`}
                      />
                    </TableCell>
                  )}
                  <TableCell
                    className="max-w-[17rem] truncate font-medium text-foreground underline-offset-2 hover:underline"
                    title={job.title}
                  >
                    {job.title}
                    {job.is_new === false && (
                      <span className="ml-2 text-xs font-normal text-muted-foreground no-underline">
                        (already tracked)
                      </span>
                    )}
                    {badge && (
                      <Badge className={`ml-2 no-underline ${badge.className}`}>{badge.label}</Badge>
                    )}
                  </TableCell>
                  <TableCell className="max-w-[10rem] truncate" title={job.company ?? undefined}>
                    {job.company ?? "-"}
                  </TableCell>
                  <TableCell className="max-w-[10rem] truncate" title={job.location ?? undefined}>
                    {job.location ?? "-"}
                  </TableCell>
                  <TableCell className="max-w-[10rem] truncate" title={job.salary ?? undefined}>
                    {job.salary ?? "-"}
                  </TableCell>
                  <TableCell>
                    <span className={matchScoreClass(job.match_score)}>{job.match_score ?? "-"}</span>
                  </TableCell>
                  <TableCell>{job.current_rating != null ? `${job.current_rating}/5` : "-"}</TableCell>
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

                {feedbackOpenId === job.id && (
                  <TableRow>
                    <TableCell colSpan={columnCount} className="bg-muted/50">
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
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}
