// Shared visual treatment for a job's status and match score -- used by
// both the Job List/Add Jobs results table and the Job Detail page, so the
// two don't drift into different color meanings for the same values.

// Semantic status colors, independent of the brand/primary color: each
// status gets a small color dot next to its (still editable) Select, so a
// row's state reads at a glance instead of requiring opening the dropdown.
export const STATUS_DOT_CLASSES = {
  new: "bg-blue-500",
  reviewed: "bg-amber-500",
  applied: "bg-emerald-500",
  rejected: "bg-red-500",
  archived: "bg-slate-400",
};

export function statusDotClass(status) {
  return STATUS_DOT_CLASSES[status] ?? "bg-slate-400";
}

// match_score is 0-100 from the Candidate Match Agent; null until that
// agent has run. Color communicates strength of match at a glance -- not a
// judgment on the job itself, just how well it currently scores.
export function matchScoreClass(score) {
  if (score == null) return "text-muted-foreground";
  if (score >= 80) return "font-semibold text-emerald-600 dark:text-emerald-400";
  if (score >= 60) return "font-medium text-amber-600 dark:text-amber-400";
  return "text-foreground";
}

// jobs.availability_status, set by the Job Extraction Agent -- independent
// of jobs.status (the user's own workflow state). "open"/"unknown" aren't
// worth a badge (the default assumption, or simply no signal either way);
// only "closed" is actionable information worth flagging.
export function availabilityBadge(status) {
  if (status !== "closed") return null;
  return { label: "Closed", className: "bg-red-100 text-red-700 dark:bg-red-950 dark:text-red-300" };
}

// job_skills.match_status, set by the Candidate Match Agent.
export const SKILL_MATCH_LABELS = {
  matched: "Matched",
  gap: "Gap",
  unclear: "Unclear",
};

export function skillMatchClass(status) {
  if (status === "matched") return "text-emerald-600 dark:text-emerald-400";
  if (status === "gap") return "text-red-600 dark:text-red-400";
  if (status === "unclear") return "text-amber-600 dark:text-amber-400";
  return "text-muted-foreground";
}
