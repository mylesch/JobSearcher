import { useCallback, useEffect, useRef, useState } from "react";
import { getJson, postJson } from "../api";
import { PageShell } from "@/components/layout/PageShell";
import { Button } from "@/components/ui/button";
import { JobResultsTable } from "@/components/jobs/JobResultsTable";

const PAGE_SIZE = 50;

// Jobs whose automated extraction (ATS lookup, Tavily search, and --
// for LinkedIn -- the direct/guest-endpoint chain) has exhausted every
// tier. See docs/database-schema.md's extraction_state design note. Same
// list+bulk-selection shape as Job List, but fixed to this one filter and
// with only the Re-pull bulk action (retrying the tiered chain is free and
// self-clears the flag on success -- see docs/ui-design.md).
export default function ManualFetchQueuePage() {
  const [jobs, setJobs] = useState([]);
  const [hasMore, setHasMore] = useState(false);
  const [total, setTotal] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const [selectedIds, setSelectedIds] = useState(new Set());
  const [selectAllMatching, setSelectAllMatching] = useState(false);
  const [bulkRun, setBulkRun] = useState(null);
  const bulkPollRef = useRef(null);

  const sentinelRef = useRef(null);

  function buildQuery(offset) {
    const params = new URLSearchParams();
    params.set("extraction_state", "needs_manual_fetch");
    params.set("sort_by", "first_seen_at");
    params.set("sort_dir", "desc");
    params.set("limit", String(PAGE_SIZE));
    params.set("offset", String(offset));
    return params.toString();
  }

  const loadPage = useCallback((offset, { append }) => {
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
  }, []);

  useEffect(() => {
    loadPage(0, { append: false });
  }, [loadPage]);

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
    return selectAllMatching
      ? { filters: { extraction_state: "needs_manual_fetch" } }
      : { job_ids: [...selectedIds] };
  }

  function pollBulkRun() {
    bulkPollRef.current = setInterval(() => {
      getJson("/api/agent-runs/job_repull").then((run) => {
        setBulkRun(run);
        if (run.status !== "running") {
          clearInterval(bulkPollRef.current);
          bulkPollRef.current = null;
          clearSelection();
          loadPage(0, { append: false });
        }
      });
    }, 2000);
  }

  async function startBulkRepull() {
    setError(null);
    try {
      const started = await postJson("/api/agent-runs/job_repull", selectionBody());
      setBulkRun(started);
      pollBulkRun();
    } catch (err) {
      setError(err.message);
    }
  }

  return (
    <PageShell>
      <div className="mb-6 flex items-baseline gap-2">
        <h1 className="text-2xl font-semibold tracking-tight">Needs Manual Fetch</h1>
        {total !== null && (
          <span className="text-sm text-muted-foreground">
            {total} job{total === 1 ? "" : "s"}
          </span>
        )}
      </div>
      <p className="mb-6 text-sm text-muted-foreground">
        Every automated fetch tier failed on these jobs. Open a job to see why, and to submit its
        page content manually (one-click via the browser extension for LinkedIn, or paste its
        HTML). Re-pulling retries the automated chain first -- a job clears itself from this list
        if that now succeeds.
      </p>

      {error && <p className="mb-4 text-sm text-destructive">{error}</p>}

      {(selectionCount > 0 || bulkRun?.status === "running") && (
        <div className="mb-4 flex flex-wrap items-center gap-3 rounded-lg border bg-muted/40 p-3">
          <span className="text-sm font-medium">
            {selectAllMatching
              ? `All ${total ?? 0} job${total === 1 ? "" : "s"} selected`
              : `${selectionCount} selected`}
          </span>

          {!selectAllMatching && selectedIds.size === jobs.length && jobs.length < (total ?? 0) && (
            <Button variant="link" size="sm" className="h-auto p-0" onClick={() => setSelectAllMatching(true)}>
              Select all {total}
            </Button>
          )}

          <Button
            size="sm"
            variant="outline"
            disabled={bulkRun?.status === "running"}
            onClick={startBulkRepull}
          >
            Re-pull
          </Button>

          {bulkRun?.status === "running" && (
            <span className="text-sm text-muted-foreground">{bulkRun.progress ?? "Working..."}</span>
          )}
          {bulkRun?.status === "done" && (
            <span className="text-sm text-muted-foreground">
              {bulkRun.result_summary?.refreshed ?? 0} refreshed, {bulkRun.result_summary?.failed ?? 0} failed
            </span>
          )}

          <Button size="sm" variant="ghost" onClick={clearSelection}>
            Clear
          </Button>
        </div>
      )}

      <JobResultsTable
        jobs={jobs}
        onJobUpdate={updateLocalJob}
        emptyMessage={loading ? "Loading..." : "No jobs currently need manual fetch."}
        selectable
        selectedIds={selectAllMatching ? new Set(jobs.map((j) => j.id)) : selectedIds}
        onToggleRow={toggleRow}
        headerChecked={selectAllMatching || (jobs.length > 0 && selectedIds.size === jobs.length)}
        onToggleHeader={toggleHeader}
      />

      <div ref={sentinelRef} className="h-1" />
      {loading && jobs.length > 0 && <p className="py-4 text-sm text-muted-foreground">Loading...</p>}
    </PageShell>
  );
}
