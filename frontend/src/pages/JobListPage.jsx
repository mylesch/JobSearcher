import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getJson, patchJson, postJson } from "../api";
import { PageShell } from "@/components/layout/PageShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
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
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const [rejectingId, setRejectingId] = useState(null);
  const [rejectReason, setRejectReason] = useState("");

  const [feedbackOpenId, setFeedbackOpenId] = useState(null);
  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackRating, setFeedbackRating] = useState("");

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

  async function handleStatusChange(job, newStatus) {
    if (newStatus === "rejected") {
      setRejectingId(job.id);
      setRejectReason("");
      return;
    }
    try {
      await patchJson(`/api/jobs/${job.id}/status`, { status: newStatus });
      updateLocalJob(job.id, { status: newStatus });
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
      updateLocalJob(job.id, { status: "rejected" });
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

  return (
    <PageShell>
      <div className="mb-6 flex items-center justify-between">
        <h1 className="text-2xl font-semibold tracking-tight">Jobs</h1>
        <Button onClick={() => navigate("/add-jobs")}>Add jobs</Button>
      </div>

      {error && <p className="mb-4 text-sm text-destructive">{error}</p>}

      <div className="mb-6 flex flex-wrap items-center gap-4 rounded-lg border bg-card p-4">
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

      <div className="overflow-x-auto rounded-lg border bg-card">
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
                <TableRow className="cursor-pointer" onClick={() => navigate(`/jobs/${job.id}`)}>
                  <TableCell
                    className="max-w-xs truncate font-medium text-foreground underline-offset-2 hover:underline"
                    title={job.title}
                  >
                    {job.title}
                  </TableCell>
                  <TableCell className="max-w-[10rem] truncate" title={job.company ?? undefined}>
                    {job.company ?? "-"}
                  </TableCell>
                  <TableCell className="max-w-[10rem] truncate" title={job.location ?? undefined}>
                    {job.location ?? "-"}
                  </TableCell>
                  <TableCell>{job.match_score ?? "-"}</TableCell>
                  <TableCell onClick={(e) => e.stopPropagation()}>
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

      <div ref={sentinelRef} className="h-1" />
      {loading && <p className="py-4 text-sm text-muted-foreground">Loading...</p>}
      {!loading && jobs.length === 0 && (
        <p className="py-4 text-sm text-muted-foreground">No jobs match these filters.</p>
      )}
    </PageShell>
  );
}
