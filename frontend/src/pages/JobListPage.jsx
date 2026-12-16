import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { getJson, patchJson, postJson } from "../api";
import { PageShell } from "@/components/layout/PageShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { JobResultsTable } from "@/components/jobs/JobResultsTable";
import { BulkActionBar } from "@/components/jobs/BulkActionBar";

const STATUSES = ["new", "reviewed", "applied", "rejected", "archived"];
const ROLE_CLASSES = ["internal", "vendor", "consultant"];
const DISCOVERY_CHANNELS = ["web_search", "email", "manual"];
const PAGE_SIZE = 50;

export default function JobListPage() {
  const navigate = useNavigate();
  const location = useLocation();

  const [statusFilter, setStatusFilter] = useState(["new"]);
  const [roleClass, setRoleClass] = useState("all");
  const [minMatchScore, setMinMatchScore] = useState("");
  const [discoveredVia, setDiscoveredVia] = useState("all");
  const [search, setSearch] = useState("");
  const [sortBy, setSortBy] = useState("match_score");
  const [sortDir, setSortDir] = useState("desc");

  const [jobs, setJobs] = useState([]);
  const [hasMore, setHasMore] = useState(false);
  const [total, setTotal] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  // Selection: either an explicit set of loaded-row ids, or "every job
  // matching the current filters" (selectAllMatching), which covers rows
  // not yet scrolled into view too -- see docs/ui-design.md. Changing any
  // filter clears both, since a stale selection could otherwise silently
  // include jobs no longer shown.
  const [selectedIds, setSelectedIds] = useState(new Set());
  const [selectAllMatching, setSelectAllMatching] = useState(false);
  const [bulkStatus, setBulkStatus] = useState("new");
  const [bulkRun, setBulkRun] = useState(null);
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkFeedbackText, setBulkFeedbackText] = useState("");
  const [bulkFeedbackRating, setBulkFeedbackRating] = useState("");
  const [bulkFeedbackSaving, setBulkFeedbackSaving] = useState(false);
  const bulkPollRef = useRef(null);

  const sentinelRef = useRef(null);

  function currentFilters() {
    return {
      status: statusFilter.length ? statusFilter : null,
      role_class: roleClass !== "all" ? roleClass : null,
      min_match_score: minMatchScore ? Number(minMatchScore) : null,
      discovered_via: discoveredVia !== "all" ? discoveredVia : null,
      search: search || null,
    };
  }

  function buildQuery(offset) {
    const params = new URLSearchParams();
    statusFilter.forEach((s) => params.append("status", s));
    if (roleClass !== "all") params.set("role_class", roleClass);
    if (minMatchScore) params.set("min_match_score", minMatchScore);
    if (discoveredVia !== "all") params.set("discovered_via", discoveredVia);
    if (search) params.set("search", search);
    params.set("sort_by", sortBy);
    params.set("sort_dir", sortDir);
    params.set("limit", String(PAGE_SIZE));
    params.set("offset", String(offset));
    return params.toString();
  }

  const loadPage = useCallback(
    (offset, { append }) => {
      setLoading(true);
      setError(null);
      getJson(`/api/jobs?${buildQuery(offset)}`)
        .then((data) => {
          setJobs((prev) => (append ? [...prev, ...data.items] : data.items));
          setHasMore(data.has_more);
          setTotal(data.total);
        })
        .catch((err) => setError(err.message))
        .finally(() => setLoading(false));
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [statusFilter, roleClass, minMatchScore, discoveredVia, search, sortBy, sortDir]
  );

  useEffect(() => {
    const id = setTimeout(() => loadPage(0, { append: false }), search ? 300 : 0);
    setSelectedIds(new Set());
    setSelectAllMatching(false);
    return () => clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter, roleClass, minMatchScore, discoveredVia, search, sortBy, sortDir]);

  // Set by JobDetailDialog when a status change is saved in the job popup
  // (see its handleStatusSaved) -- this page stays mounted the whole time
  // the popup is open, so a plain re-navigate back here wouldn't otherwise
  // trigger a re-fetch. Re-running with the current filters is what makes
  // e.g. a just-rejected job disappear immediately if only "new" is checked.
  useEffect(() => {
    if (location.state?.jobsRefreshedAt) {
      loadPage(0, { append: false });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.state?.jobsRefreshedAt]);

  useEffect(() => {
    const el = sentinelRef.current;
    if (!el) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries[0].isIntersecting && hasMore && !loading) {
        loadPage(jobs.length, { append: true });
      }
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, [hasMore, loading, jobs.length, loadPage]);

  useEffect(() => () => clearInterval(bulkPollRef.current), []);

  // Clicking the already-active column flips direction; clicking a new one
  // starts it at descending (matches the old default sort: best match /
  // most recent first).
  function handleSort(column) {
    if (column === sortBy) {
      setSortDir((prev) => (prev === "asc" ? "desc" : "asc"));
    } else {
      setSortBy(column);
      setSortDir("desc");
    }
  }

  function toggleStatusFilter(value) {
    setStatusFilter((prev) =>
      prev.includes(value) ? prev.filter((s) => s !== value) : [...prev, value]
    );
  }

  function updateLocalJob(jobId, patch) {
    setJobs((prev) => prev.map((j) => (j.id === jobId ? { ...j, ...patch } : j)));
  }

  function toggleRow(jobId) {
    setSelectAllMatching(false);
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(jobId)) next.delete(jobId);
      else next.add(jobId);
      return next;
    });
  }

  function toggleHeader() {
    setSelectAllMatching(false);
    setSelectedIds((prev) => (prev.size === jobs.length ? new Set() : new Set(jobs.map((j) => j.id))));
  }

  function clearSelection() {
    setSelectedIds(new Set());
    setSelectAllMatching(false);
  }

  const selectionCount = selectAllMatching ? total ?? 0 : selectedIds.size;

  function selectionBody() {
    return selectAllMatching ? { filters: currentFilters() } : { job_ids: [...selectedIds] };
  }

  async function handleBulkStatus() {
    setBulkBusy(true);
    setError(null);
    try {
      await patchJson("/api/jobs/bulk-status", { ...selectionBody(), status: bulkStatus });
      clearSelection();
      loadPage(0, { append: false });
    } catch (err) {
      setError(err.message);
    } finally {
      setBulkBusy(false);
    }
  }

  // Rating/feedback is a separate bulk action from status (see BulkActionBar)
  // rather than folded into one combined Save, since there's no single
  // "current status" across a mixed selection to compare against the way
  // a single job's Save does (see JobDetailContent) -- applying a status
  // here is always an explicit, separate choice.
  async function handleBulkFeedback() {
    setBulkFeedbackSaving(true);
    setError(null);
    try {
      await postJson("/api/jobs/bulk-feedback", {
        ...selectionBody(),
        feedback: bulkFeedbackText,
        rating: bulkFeedbackRating ? Number(bulkFeedbackRating) : null,
      });
      setBulkFeedbackText("");
      setBulkFeedbackRating("");
      clearSelection();
      loadPage(0, { append: false });
    } catch (err) {
      setError(err.message);
    } finally {
      setBulkFeedbackSaving(false);
    }
  }

  function pollBulkRun(runType) {
    bulkPollRef.current = setInterval(() => {
      getJson(`/api/agent-runs/${runType}`).then((run) => {
        setBulkRun({ run_type: runType, ...run });
        if (run.status !== "running") {
          clearInterval(bulkPollRef.current);
          bulkPollRef.current = null;
          clearSelection();
          loadPage(0, { append: false });
        }
      });
    }, 2000);
  }

  async function startBulkRun(runType) {
    setError(null);
    try {
      const started = await postJson(`/api/agent-runs/${runType}`, selectionBody());
      setBulkRun({ run_type: runType, ...started });
      pollBulkRun(runType);
    } catch (err) {
      setError(err.message);
    }
  }

  return (
    <PageShell>
      <div className="mb-6 flex items-center justify-between">
        <div className="flex items-baseline gap-2">
          <h1 className="text-2xl font-semibold tracking-tight">Jobs</h1>
          {total !== null && (
            <span className="text-sm text-muted-foreground">
              {total} matching job{total === 1 ? "" : "s"}
            </span>
          )}
        </div>
        <Button onClick={() => navigate("/add-jobs")}>Add jobs</Button>
      </div>

      {error && <p className="mb-4 text-sm text-destructive">{error}</p>}

      <div className="mb-6 flex flex-wrap items-center gap-4 rounded-lg border bg-card p-4 shadow-sm">
        <div className="flex flex-wrap gap-3">
          {STATUSES.map((s) => (
            <label key={s} className="flex items-center gap-1.5 text-sm">
              <Checkbox
                checked={statusFilter.includes(s)}
                onCheckedChange={() => toggleStatusFilter(s)}
              />
              {s}
            </label>
          ))}
        </div>

        <Select value={roleClass} onValueChange={setRoleClass}>
          <SelectTrigger>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Any role class</SelectItem>
            {ROLE_CLASSES.map((r) => (
              <SelectItem key={r} value={r}>
                {r}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Select value={discoveredVia} onValueChange={setDiscoveredVia}>
          <SelectTrigger>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">Any channel</SelectItem>
            {DISCOVERY_CHANNELS.map((c) => (
              <SelectItem key={c} value={c}>
                {c}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Input
          type="number"
          placeholder="Min match score"
          value={minMatchScore}
          onChange={(e) => setMinMatchScore(e.target.value)}
          className="w-36"
        />
        <Input
          type="text"
          placeholder="Search title/company"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="w-56"
        />
      </div>

      <JobResultsTable
        jobs={jobs}
        onJobUpdate={updateLocalJob}
        emptyMessage={loading ? "Loading..." : "No jobs match these filters."}
        selectable
        selectedIds={selectAllMatching ? new Set(jobs.map((j) => j.id)) : selectedIds}
        onToggleRow={toggleRow}
        headerChecked={selectAllMatching || (jobs.length > 0 && selectedIds.size === jobs.length)}
        onToggleHeader={toggleHeader}
        sortBy={sortBy}
        sortDir={sortDir}
        onSort={handleSort}
      />

      <div ref={sentinelRef} className="h-1" />
      {loading && jobs.length > 0 && <p className="py-4 text-sm text-muted-foreground">Loading...</p>}

      {/* Extra room at the bottom so the fixed bar below never covers the
          last rows of a short list. */}
      {(selectionCount > 0 || bulkRun?.status === "running") && <div className="h-28" />}

      {(selectionCount > 0 || bulkRun?.status === "running") && (
        <BulkActionBar
          selectionCount={selectionCount}
          selectAllMatching={selectAllMatching}
          total={total}
          onSelectAllMatching={
            !selectAllMatching && selectedIds.size === jobs.length && jobs.length < (total ?? 0)
              ? () => setSelectAllMatching(true)
              : null
          }
          onClear={clearSelection}
        >
          <div className="flex items-center gap-2">
            <Select value={bulkStatus} onValueChange={setBulkStatus}>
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
            <Button size="sm" variant="outline" disabled={bulkBusy} onClick={handleBulkStatus}>
              Set status
            </Button>
          </div>

          <div className="flex items-center gap-2">
            <span className="text-sm font-medium">Rating</span>
            <RadioGroup value={bulkFeedbackRating} onValueChange={setBulkFeedbackRating}>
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
            value={bulkFeedbackText}
            onChange={(e) => setBulkFeedbackText(e.target.value)}
            className="min-w-40 flex-1"
          />
          <Button
            size="sm"
            disabled={bulkFeedbackSaving || (!bulkFeedbackText && !bulkFeedbackRating)}
            onClick={handleBulkFeedback}
          >
            {bulkFeedbackSaving ? "Saving..." : "Save"}
          </Button>

          <Button
            size="sm"
            variant="outline"
            disabled={bulkRun?.status === "running"}
            onClick={() => startBulkRun("job_repull")}
          >
            Re-pull
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={bulkRun?.status === "running"}
            onClick={() => startBulkRun("job_rematch")}
          >
            Re-match
          </Button>

          {bulkRun?.status === "running" && (
            <span className="text-sm text-muted-foreground">{bulkRun.progress ?? "Working..."}</span>
          )}
          {bulkRun?.status === "done" && (
            <span className="text-sm text-muted-foreground">
              {bulkRun.run_type === "job_repull"
                ? `${bulkRun.result_summary?.refreshed ?? 0} refreshed, ${bulkRun.result_summary?.failed ?? 0} failed`
                : `${bulkRun.result_summary?.matched ?? 0} matched, ${bulkRun.result_summary?.failed ?? 0} failed`}
            </span>
          )}
        </BulkActionBar>
      )}
    </PageShell>
  );
}
