import { useEffect, useRef, useState } from "react";
import { getJson, patchJson, postJson } from "../api";
import { PageShell } from "@/components/layout/PageShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { JobResultsTable } from "@/components/jobs/JobResultsTable";
import { KeywordEditor } from "@/components/searches/KeywordEditor";
import { cn } from "cn";

const TABS = [
  { value: "email_check", label: "Check Emails" },
  { value: "manual", label: "Manual URL" },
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

// Check Emails / Search the Web tabs share this: editable search boxes,
// a Search button, and -- once the run finishes -- a job-list view scoped
// to just this run's jobs, not the full Job List.
//
// The boxes seed from draftKeywords (this tab's own remembered edits, see
// users.draft_email_keywords / draft_web_search_keywords) if there is one,
// falling back to suggestedKeywords (the Candidate Profile's current
// suggestion) only the first time this tab is ever used. Every subsequent
// edit is persisted (debounced) back to that same draft, independently of
// the other tab and of the suggestion -- "Reset to suggested searches" is
// the only thing that pulls the suggestion back in.
function KeywordSearchTab({ runType, channel, suggestedKeywords, draftKeywords }) {
  const [keywords, setKeywords] = useState(() => {
    const seed = draftKeywords ?? suggestedKeywords;
    return seed.length > 0 ? seed : [""];
  });
  const [run, setRun] = useState({ status: "idle" });
  const [error, setError] = useState(null);
  const pollRef = useRef(null);
  const draftSaveRef = useRef(null);
  const skipNextSaveRef = useRef(true);
  const keywordsRef = useRef(keywords);
  const channelRef = useRef(channel);
  keywordsRef.current = keywords;
  channelRef.current = channel;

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

  // Skips the save on the very first render (just the seed from
  // draftKeywords/suggestedKeywords, not a real edit) so a tab that's
  // never been touched keeps following the suggestion instead of locking
  // in today's snapshot of it. Debounced while typing; flushed immediately
  // on unmount (below) so switching tabs right after an edit doesn't drop
  // it along with the cancelled timer.
  function saveDraft(toSave) {
    draftSaveRef.current = null;
    patchJson("/api/candidate-profile/search-draft", { channel: channelRef.current, keywords: toSave }).catch(
      () => {
        // Best-effort -- losing one debounced save isn't worth surfacing.
      }
    );
  }

  useEffect(() => {
    if (skipNextSaveRef.current) {
      skipNextSaveRef.current = false;
      return;
    }
    clearTimeout(draftSaveRef.current);
    draftSaveRef.current = setTimeout(() => saveDraft(keywords), 500);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keywords, channel]);

  useEffect(() => {
    return () => {
      if (draftSaveRef.current) {
        clearTimeout(draftSaveRef.current);
        saveDraft(keywordsRef.current);
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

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

  function resetToSuggested() {
    setKeywords(suggestedKeywords.length > 0 ? suggestedKeywords : [""]);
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
            <Button variant="outline" onClick={resetToSuggested} disabled={isRunning}>
              Reset to suggested searches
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
  const [activeTab, setActiveTab] = useState("email_check");
  const [recommendationKeywords, setRecommendationKeywords] = useState({
    email: [],
    web_search: [],
  });
  const [draftKeywords, setDraftKeywords] = useState({ email: null, web_search: null });

  useEffect(() => {
    getJson("/api/candidate-profile")
      .then((data) => {
        if (data.recommendation?.keywords) {
          setRecommendationKeywords(data.recommendation.keywords);
        }
        if (data.drafts) {
          setDraftKeywords(data.drafts);
        }
      })
      .catch(() => {
        // No suggested searches yet (or profile not reachable) -- search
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
          channel="email"
          suggestedKeywords={recommendationKeywords.email ?? []}
          draftKeywords={draftKeywords.email}
        />
      )}
      {activeTab === "web_search" && (
        <KeywordSearchTab
          runType="web_search"
          channel="web_search"
          suggestedKeywords={recommendationKeywords.web_search ?? []}
          draftKeywords={draftKeywords.web_search}
        />
      )}
    </PageShell>
  );
}
