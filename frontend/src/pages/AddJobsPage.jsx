import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getJson, postJson } from "../api";
import { PageShell } from "@/components/layout/PageShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

function AgentRunButton({ runType, label }) {
  const [run, setRun] = useState({ status: "idle" });
  const pollRef = useRef(null);

  function load() {
    return getJson(`/api/agent-runs/${runType}`).then(setRun);
  }

  useEffect(() => {
    load();
    return () => clearInterval(pollRef.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (run.status === "running" && !pollRef.current) {
      pollRef.current = setInterval(() => {
        load().then((r) => {
          if (r.status !== "running") {
            clearInterval(pollRef.current);
            pollRef.current = null;
          }
        });
      }, 2000);
    }
    return () => {
      if (run.status !== "running" && pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
    };
  }, [run.status]);

  async function start() {
    try {
      const started = await postJson(`/api/agent-runs/${runType}`, {});
      setRun(started);
    } catch (err) {
      setRun({ status: "failed", result_summary: { error: err.message } });
    }
  }

  return (
    <div className="flex items-center gap-3">
      <Button onClick={start} disabled={run.status === "running"}>
        {run.status === "running" ? `${label} (running...)` : label}
      </Button>
      {run.status === "done" && run.result_summary && (
        <span className="text-sm text-muted-foreground">
          Last run: {run.result_summary.new_jobs ?? 0} new,{" "}
          {run.result_summary.updated_jobs ?? 0} updated
          {run.result_summary.emails_scanned != null
            ? ` (${run.result_summary.emails_scanned} emails scanned)`
            : ""}
        </span>
      )}
      {run.status === "failed" && (
        <span className="text-sm text-destructive">
          Failed: {run.result_summary?.error ?? "unknown error"}
        </span>
      )}
    </div>
  );
}

export default function AddJobsPage() {
  const navigate = useNavigate();
  const [url, setUrl] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);

  async function handleAddUrl(e) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const job = await postJson("/api/jobs/manual", { url });
      navigate(`/jobs/${job.id}`);
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <PageShell>
      <h1 className="mb-6 text-2xl font-semibold tracking-tight">Add Jobs</h1>

      <div className="flex max-w-2xl flex-col gap-6">
        <Card>
          <CardHeader>
            <CardTitle>Add Job URL</CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleAddUrl} className="flex gap-2">
              <Input
                type="url"
                placeholder="https://..."
                required
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                className="flex-1"
              />
              <Button type="submit" disabled={submitting}>
                {submitting ? "Adding..." : "Add"}
              </Button>
            </form>
            {error && <p className="mt-2 text-sm text-destructive">{error}</p>}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Check Emails</CardTitle>
          </CardHeader>
          <CardContent>
            <AgentRunButton runType="email_check" label="Check Emails" />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Search the Web</CardTitle>
          </CardHeader>
          <CardContent>
            <AgentRunButton runType="web_search" label="Search the Web" />
          </CardContent>
        </Card>
      </div>
    </PageShell>
  );
}
