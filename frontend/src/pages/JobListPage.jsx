import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getJson } from "../api";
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
import { JobResultsTable } from "@/components/jobs/JobResultsTable";

const STATUSES = ["new", "reviewed", "applied", "rejected", "archived"];
const ROLE_CLASSES = ["internal", "vendor", "consultant"];
const DISCOVERY_CHANNELS = ["web_search", "email", "manual"];
const PAGE_SIZE = 50;

export default function JobListPage() {
  const navigate = useNavigate();

  const [statusFilter, setStatusFilter] = useState([]);
  const [roleClass, setRoleClass] = useState("all");
  const [minMatchScore, setMinMatchScore] = useState("");
  const [discoveredVia, setDiscoveredVia] = useState("all");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState("match_score");

  const [jobs, setJobs] = useState([]);
  const [hasMore, setHasMore] = useState(false);
  const [total, setTotal] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const sentinelRef = useRef(null);

  function buildQuery(offset) {
    const params = new URLSearchParams();
    statusFilter.forEach((s) => params.append("status", s));
    if (roleClass !== "all") params.set("role_class", roleClass);
    if (minMatchScore) params.set("min_match_score", minMatchScore);
    if (discoveredVia !== "all") params.set("discovered_via", discoveredVia);
    if (search) params.set("search", search);
    params.set("sort", sort);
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
    [statusFilter, roleClass, minMatchScore, discoveredVia, search, sort]
  );

  useEffect(() => {
    const id = setTimeout(() => loadPage(0, { append: false }), search ? 300 : 0);
    return () => clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter, roleClass, minMatchScore, discoveredVia, search, sort]);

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

  function toggleStatusFilter(value) {
    setStatusFilter((prev) =>
      prev.includes(value) ? prev.filter((s) => s !== value) : [...prev, value]
    );
  }

  function updateLocalJob(jobId, patch) {
    setJobs((prev) => prev.map((j) => (j.id === jobId ? { ...j, ...patch } : j)));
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

        <Select value={sort} onValueChange={setSort}>
          <SelectTrigger>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="match_score">Sort: match score</SelectItem>
            <SelectItem value="first_seen_at">Sort: first seen</SelectItem>
          </SelectContent>
        </Select>
      </div>

      <JobResultsTable
        jobs={jobs}
        onJobUpdate={updateLocalJob}
        emptyMessage={loading ? "Loading..." : "No jobs match these filters."}
      />

      <div ref={sentinelRef} className="h-1" />
      {loading && jobs.length > 0 && <p className="py-4 text-sm text-muted-foreground">Loading...</p>}
    </PageShell>
  );
}
