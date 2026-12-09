import { useEffect, useRef, useState } from "react";
import { API_URL, getJson, postForm, postJson, putJson } from "../api";
import { PageShell } from "@/components/layout/PageShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Checkbox } from "@/components/ui/checkbox";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { KeywordEditor } from "@/components/searches/KeywordEditor";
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

const DOC_TYPES = [
  { value: "cv", label: "CV" },
  { value: "linkedin", label: "LinkedIn" },
  { value: "other", label: "Other" },
];

const EMPLOYMENT_TYPES = [
  { value: "remote", label: "Remote" },
  { value: "hybrid", label: "Hybrid" },
  { value: "onsite", label: "On-site" },
];

export default function CandidateProfilePage() {
  const [profile, setProfile] = useState(null);
  const [error, setError] = useState(null);

  const [docType, setDocType] = useState("cv");
  const [title, setTitle] = useState("");
  const [file, setFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [fileInputKey, setFileInputKey] = useState(0);

  const [instructions, setInstructions] = useState("");
  const [location, setLocation] = useState("");
  const [employmentTypes, setEmploymentTypes] = useState([]);
  const [savingPreferences, setSavingPreferences] = useState(false);

  const [emailSearches, setEmailSearches] = useState([]);
  const [webSearches, setWebSearches] = useState([]);
  const [savingSearches, setSavingSearches] = useState(false);

  const [analysisRun, setAnalysisRun] = useState({ status: "idle" });
  const analysisPollRef = useRef(null);

  function loadProfile() {
    return getJson("/api/candidate-profile")
      .then((data) => {
        setProfile(data);
        setInstructions(data.user.analysis_instructions ?? "");
        setLocation(data.user.location ?? "");
        setEmailSearches(data.recommendation?.keywords?.email ?? []);
        setWebSearches(data.recommendation?.keywords?.web_search ?? []);
        setEmploymentTypes(data.user.employment_types ?? []);
        setError(null);
      })
      .catch((err) => setError(err.message));
  }

  function loadAnalysisRun() {
    return getJson("/api/agent-runs/candidate_analysis").then((data) => {
      setAnalysisRun(data);
      return data;
    });
  }

  useEffect(() => {
    loadProfile();
    loadAnalysisRun();
    return () => clearInterval(analysisPollRef.current);
  }, []);

  useEffect(() => {
    if (analysisRun.status === "running" && !analysisPollRef.current) {
      analysisPollRef.current = setInterval(() => {
        loadAnalysisRun().then((r) => {
          if (r.status !== "running") {
            clearInterval(analysisPollRef.current);
            analysisPollRef.current = null;
            if (r.status === "done") loadProfile();
          }
        });
      }, 2000);
    }
    return () => {
      if (analysisRun.status !== "running" && analysisPollRef.current) {
        clearInterval(analysisPollRef.current);
        analysisPollRef.current = null;
      }
    };
  }, [analysisRun.status]);

  function toggleEmploymentType(value) {
    setEmploymentTypes((prev) =>
      prev.includes(value) ? prev.filter((t) => t !== value) : [...prev, value]
    );
  }

  async function handleRegenerateRecommendation() {
    setError(null);
    try {
      const started = await postJson("/api/agent-runs/candidate_analysis", {});
      setAnalysisRun(started);
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleUpload(e) {
    e.preventDefault();
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      const formData = new FormData();
      formData.append("doc_type", docType);
      if (title) formData.append("title", title);
      formData.append("file", file);
      await postForm("/api/candidate-documents", formData);
      setTitle("");
      setFile(null);
      setFileInputKey((k) => k + 1);
      await loadProfile();
    } catch (err) {
      setError(err.message);
    } finally {
      setUploading(false);
    }
  }

  async function handleSavePreferences() {
    setSavingPreferences(true);
    setError(null);
    try {
      await putJson("/api/candidate-profile/preferences", {
        instructions,
        location,
        employment_types: employmentTypes,
      });
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingPreferences(false);
    }
  }

  async function handleSaveSearches() {
    setSavingSearches(true);
    setError(null);
    try {
      const updated = await putJson("/api/candidate-profile/searches", {
        email: emailSearches.map((k) => k.trim()).filter(Boolean),
        web_search: webSearches.map((k) => k.trim()).filter(Boolean),
      });
      setProfile((prev) => ({ ...prev, recommendation: updated }));
      setEmailSearches(updated.keywords.email);
      setWebSearches(updated.keywords.web_search);
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingSearches(false);
    }
  }

  if (error && !profile) {
    return (
      <PageShell>
        <p className="text-sm text-destructive">Failed to load profile: {error}</p>
      </PageShell>
    );
  }

  if (!profile) {
    return (
      <PageShell>
        <p className="text-sm text-muted-foreground">Loading...</p>
      </PageShell>
    );
  }

  const { documents, recommendation } = profile;

  return (
    <PageShell>
      <h1 className="mb-6 text-2xl font-semibold tracking-tight">Candidate Profile</h1>
      {error && <p className="mb-4 text-sm text-destructive">{error}</p>}

      <div className="flex max-w-3xl flex-col gap-6">
        <Card>
          <CardHeader>
            <CardTitle>Documents</CardTitle>
          </CardHeader>
          <CardContent>
            {documents.length === 0 ? (
              <p className="mb-4 text-sm text-muted-foreground">No documents uploaded yet.</p>
            ) : (
              <Table className="mb-4">
                <TableHeader>
                  <TableRow>
                    <TableHead>Type</TableHead>
                    <TableHead>Title</TableHead>
                    <TableHead>File</TableHead>
                    <TableHead>Uploaded</TableHead>
                    <TableHead></TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {documents.map((doc) => (
                    <TableRow key={doc.id}>
                      <TableCell>{doc.doc_type}</TableCell>
                      <TableCell>{doc.title ?? "-"}</TableCell>
                      <TableCell>{doc.file_name ?? "-"}</TableCell>
                      <TableCell>{new Date(doc.uploaded_at).toLocaleString()}</TableCell>
                      <TableCell>
                        {doc.file_name && (
                          <a
                            href={`${API_URL}/api/candidate-documents/${doc.id}/download`}
                            className="text-primary underline-offset-2 hover:underline"
                          >
                            Download
                          </a>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}

            <form onSubmit={handleUpload} className="flex items-center gap-2">
              <Select value={docType} onValueChange={setDocType}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {DOC_TYPES.map((t) => (
                    <SelectItem key={t.value} value={t.value}>
                      {t.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Input
                type="text"
                placeholder="Title (optional)"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                className="w-48"
              />
              <Input
                key={fileInputKey}
                type="file"
                accept=".pdf,.docx,.txt"
                onChange={(e) => setFile(e.target.files[0] ?? null)}
                className="flex-1"
              />
              <Button type="submit" disabled={!file || uploading}>
                {uploading ? "Uploading..." : "Upload"}
              </Button>
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Preferences for the Candidate Analysis Agent</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <div className="flex flex-col gap-1.5">
              <label className="text-sm font-medium text-muted-foreground">Location</label>
              <Input
                type="text"
                placeholder="e.g. Oxford, UK"
                value={location}
                onChange={(e) => setLocation(e.target.value)}
                className="max-w-xs"
              />
            </div>

            <div className="flex flex-col gap-1.5">
              <label className="text-sm font-medium text-muted-foreground">Employment type</label>
              <div className="flex flex-wrap gap-3">
                {EMPLOYMENT_TYPES.map((t) => (
                  <label key={t.value} className="flex items-center gap-1.5 text-sm">
                    <Checkbox
                      checked={employmentTypes.includes(t.value)}
                      onCheckedChange={() => toggleEmploymentType(t.value)}
                    />
                    {t.label}
                  </label>
                ))}
              </div>
            </div>

            <div className="flex flex-col gap-1.5">
              <label className="text-sm font-medium text-muted-foreground">
                Free-text instructions
              </label>
              <Textarea
                rows={5}
                value={instructions}
                onChange={(e) => setInstructions(e.target.value)}
              />
            </div>

            <div>
              <Button onClick={handleSavePreferences} disabled={savingPreferences}>
                {savingPreferences ? "Saving..." : "Save"}
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Full width, not capped at max-w-3xl like the cards above --
          same reasoning as the Add Jobs search tabs: these boxes need
          room to show a long search phrase. */}
      <Card className="mt-6">
        <CardHeader>
          <CardTitle>Suggested Searches</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <div className="space-y-4 text-sm">
            <div>
              <h3 className="mb-1 font-medium">Email searches</h3>
              <KeywordEditor
                keywords={emailSearches}
                onChange={setEmailSearches}
                disabled={savingSearches}
                label={null}
              />
            </div>
            <div>
              <h3 className="mb-1 font-medium">Web searches</h3>
              <KeywordEditor
                keywords={webSearches}
                onChange={setWebSearches}
                disabled={savingSearches}
                label={null}
              />
            </div>
            <div>
              <Button onClick={handleSaveSearches} disabled={savingSearches}>
                {savingSearches ? "Saving..." : "Save searches"}
              </Button>
            </div>
            {recommendation && (
              <>
                <div>
                  <h3 className="mb-1 font-medium">Notes</h3>
                  <p>{recommendation.notes ?? "-"}</p>
                </div>
                <p>Generated: {new Date(recommendation.generated_at).toLocaleString()}</p>
              </>
            )}
            <p className="text-xs text-muted-foreground">
              Check Emails and Search the Web each remember their own edits once changed there --
              use "Reset to suggested searches" on those tabs to pull these back in.
            </p>
          </div>
          <div className="flex items-center gap-3">
            <Button onClick={handleRegenerateRecommendation} disabled={analysisRun.status === "running"}>
              {analysisRun.status === "running" ? "Regenerating..." : "Regenerate suggested searches"}
            </Button>
            {analysisRun.status === "failed" && (
              <span className="text-sm text-destructive">
                Failed: {analysisRun.result_summary?.error ?? "unknown error"}
              </span>
            )}
          </div>
        </CardContent>
      </Card>
    </PageShell>
  );
}
