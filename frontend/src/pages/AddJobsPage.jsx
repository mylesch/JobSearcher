import { useEffect, useRef, useState } from "react";
import { getJson, postJson } from "../api";
import { PageShell } from "@/components/layout/PageShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { JobResultsTable } from "@/components/jobs/JobResultsTable";
import { cn } from "cn";

const TABS = [
  { value: "manual", label: "Manual URL" },
  { value: "email_check", label: "Check Emails" },
  { value: "web_search", label: "Search the Web" },
];

const TAB_NOTES = {
  manual: "Paste the URL of a single job posting. It's added and analyzed immediately -- no background run, no searches needed.",
  email_check:
    "Runs each search below, verbatim, against your Gmail inbox, and adds any genuine job postings it finds. Already-processed emails aren't re-scanned.",
  web_search:
    "Runs each search below, verbatim, on the web, and adds any genuine job postings it finds among the results.",
};

// Segmented control: tabs sit on a muted track, the active one rendered as
// a raised card-colored pill, like an iOS toggle -- reads clearly as one
// control for switching between the three actions below it.
function TabBar({ active, onChange }) {
  return (
    <div className="mb-6 inline-flex gap-1 rounded-lg bg-muted p-1">
      {TABS.map((tab) => (
        <button
          key={tab.value}
          type="button"
          onClick={() => onChange(tab.value)}
          className={cn(
            "rounded-md px-3 py-1.5 text-sm transition-all",
            active === tab.value
              ? "bg-card font-medium text-foreground shadow-sm"
              : "text-muted-foreground hover:text-foreground"
          )}
        >
          {tab.label}
        </button>
      ))}
    </div>
  );
}

// Editable search keyword recommendations -- not job recommendations, see
// docs/database-schema.md -- for one channel. Local to the browser until
// Search is clicked; nothing here is persisted.
function KeywordEditor({ keywords, onChange, disabled }) {
  function updateAt(index, value) {
    onChange(keywords.map((k, i) => (i === index ? value : k)));
  }
  function removeAt(index) {
    onChange(keywords.filter((_, i) => i !== index));
  }
  function add() {
    onChange([...keywords, ""]);
  }

  return (
    <div className="flex flex-col gap-2">
      <p className="text-sm font-medium text-muted-foreground">Search keyword recommendations</p>
      {keywords.length === 0 && (
        <p className="text-sm text-muted-foreground">No keywords yet -- add one below.</p>
      )}
      {keywords.map((keyword, i) => (
        <div key={i} className="flex items-center gap-2">
          <Input
            value={keyword}
            onChange={(e) => updateAt(i, e.target.value)}
            placeholder="e.g. Solution Architect London remote"
            disabled={disabled}
            className="flex-1"
          />
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            onClick={() => removeAt(i)}
            disabled={disabled}
            aria-label="Remove keyword"
          >
            ×
          </Button>
        </div>
      ))}
      <div>
        <Button type="button" variant="outline" size="sm" onClick={add} disabled={disabled}>
          + Add search
        </Button>
      </div>
    </div>
  );
}

// Check Emails / Search the Web tabs share this: editable keyword boxes
// seeded from this channel's search keyword recommendations, a Search
// button, and -- once the run finishes -- a job-list view scoped to just
// this run's jobs, not the full Job List.
function KeywordSearchTab({ runType, suggestedKeywords }) {
  const [keywords, setKeywords] = useState(() =>
    suggestedKeywords.length > 0 ? suggestedKeywords : [""]
  );
  const [run, setRun] = useState({ status: "idle" });
  const [error, setError] = useState(null);
  const pollRef = useRef(null);

  function loadRun() {
    return getJson(`/api/agent-runs/${runType}`).then((data) => {
      setRun(data);
      return data;
    });
  }

  useEffect(() => {
    loadRun();
    return () => clearInterval(pollRef.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (run.status === "running" && !pollRef.current) {
      pollRef.current = setInterval(() => {
        loadRun().then((r) => {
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

  const nonEmptyKeywords = keywords.map((k) => k.trim()).filter(Boolean);
  const isRunning = run.status === "running";

  async function startSearch() {
    setError(null);
    try {
      const started = await postJson(`/api/agent-runs/${runType}`, { keywords: nonEmptyKeywords });
      setRun(started);
    } catch (err) {
      setError(err.message);
    }
  }

  function updateJobInResults(jobId, patch) {
    setRun((prev) => ({
      ...prev,
      jobs: (prev.jobs ?? []).map((j) => (j.id === jobId ? { ...j, ...patch } : j)),
    }));
  }

  return (
    <div className="flex flex-col gap-6">
      <Card>
        <CardHeader>
          <CardTitle>{TABS.find((t) => t.value === runType)?.label}</CardTitle>
          <CardDescription>{TAB_NOTES[runType]}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <KeywordEditor keywords={keywords} onChange={setKeywords} disabled={isRunning} />
          <div className="flex items-center gap-3">
            <Button onClick={startSearch} disabled={isRunning || nonEmptyKeywords.length === 0}>
              {isRunning ? "Running..." : "Search"}
            </Button>
            {isRunning && run.progress && (
              <span className="text-sm text-muted-foreground">{run.progress}</span>
            )}
            {run.status === "done" && (
              <span className="text-sm text-muted-foreground">
                {run.result_summary?.new_jobs ?? 0} new,{" "}
                {run.result_summary?.updated_jobs ?? 0} updated
                {run.result_summary?.emails_scanned != null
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
          {error && <p className="text-sm text-destructive">{error}</p>}
        </CardContent>
      </Card>

      {run.status === "done" && (
        <JobResultsTable
          jobs={run.jobs ?? []}
          onJobUpdate={updateJobInResults}
          emptyMessage="This run didn't find any jobs."
        />
      )}
    </div>
  );
}

function ManualUrlTab() {
  const [url, setUrl] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null);
  const [job, setJob] = useState(null);

  async function handleSubmit(e) {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const created = await postJson("/api/jobs/manual", { url });
      setJob(created);
      setUrl("");
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  }

  function updateJob(jobId, patch) {
    setJob((prev) => (prev && prev.id === jobId ? { ...prev, ...patch } : prev));
  }

  return (
    <div className="flex flex-col gap-6">
      <Card className="max-w-2xl">
        <CardHeader>
          <CardTitle>Manual URL</CardTitle>
          <CardDescription>{TAB_NOTES.manual}</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="flex gap-2">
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

      {job && <JobResultsTable jobs={[job]} onJobUpdate={updateJob} />}
    </div>
  );
}

export default function AddJobsPage() {
  const [activeTab, setActiveTab] = useState("manual");
  const [recommendationKeywords, setRecommendationKeywords] = useState({
    email: [],
    web_search: [],
  });

  useEffect(() => {
    getJson("/api/candidate-profile")
      .then((data) => {
        if (data.recommendation?.keywords) {
          setRecommendationKeywords(data.recommendation.keywords);
        }
      })
      .catch(() => {
        // No recommendation yet (or profile not reachable) -- keyword
        // boxes just start empty; not fatal to this page.
      });
  }, []);

  return (
    <PageShell>
      <h1 className="mb-6 text-2xl font-semibold tracking-tight">Add Jobs</h1>

      <TabBar active={activeTab} onChange={setActiveTab} />

      {activeTab === "manual" && <ManualUrlTab />}
      {activeTab === "email_check" && (
        <KeywordSearchTab
          runType="email_check"
          suggestedKeywords={recommendationKeywords.email ?? []}
        />
      )}
      {activeTab === "web_search" && (
        <KeywordSearchTab
          runType="web_search"
          suggestedKeywords={recommendationKeywords.web_search ?? []}
        />
      )}
    </PageShell>
  );
}
