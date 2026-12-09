import { useEffect, useRef, useState } from "react";
import { API_URL, getJson, postForm, postJson, putJson } from "../api";
import { PageShell } from "@/components/layout/PageShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Checkbox } from "@/components/ui/checkbox";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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

  const [analysisRun, setAnalysisRun] = useState({ status: "idle" });
  const analysisPollRef = useRef(null);

  function loadProfile() {
    return getJson("/api/candidate-profile")
      .then((data) => {
        setProfile(data);
        setInstructions(data.user.analysis_instructions ?? "");
        setLocation(data.user.location ?? "");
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

        <Card>
          <CardHeader>
            <CardTitle>Search Keyword Recommendations</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {recommendation ? (
              <div className="space-y-3 text-sm">
                <div>
                  <p className="font-medium text-muted-foreground">Email search keywords</p>
                  {recommendation.keywords.email.length > 0 ? (
                    <ul className="list-inside list-disc">
                      {recommendation.keywords.email.map((kw, i) => (
                        <li key={i}>{kw}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-muted-foreground">None suggested.</p>
                  )}
                </div>
                <div>
                  <p className="font-medium text-muted-foreground">Web search keywords</p>
                  {recommendation.keywords.web_search.length > 0 ? (
                    <ul className="list-inside list-disc">
                      {recommendation.keywords.web_search.map((kw, i) => (
                        <li key={i}>{kw}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-muted-foreground">None suggested.</p>
                  )}
                </div>
                <p>Notes: {recommendation.notes ?? "-"}</p>
                <p>Generated: {new Date(recommendation.generated_at).toLocaleString()}</p>
                <p className="text-xs text-muted-foreground">
                  Edited on the Add Jobs page before running a search, not here.
                </p>
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">No recommendation yet.</p>
            )}
            <div className="flex items-center gap-3">
              <Button onClick={handleRegenerateRecommendation} disabled={analysisRun.status === "running"}>
                {analysisRun.status === "running" ? "Regenerating..." : "Regenerate search keyword recommendations"}
              </Button>
              {analysisRun.status === "failed" && (
                <span className="text-sm text-destructive">
                  Failed: {analysisRun.result_summary?.error ?? "unknown error"}
                </span>
              )}
            </div>
          </CardContent>
        </Card>
      </div>
    </PageShell>
  );
}
