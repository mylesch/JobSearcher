import { useEffect, useState } from "react";
import { API_URL, getJson, postForm, putJson } from "../api";
import { PageShell } from "@/components/layout/PageShell";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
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

export default function CandidateProfilePage() {
  const [profile, setProfile] = useState(null);
  const [error, setError] = useState(null);

  const [docType, setDocType] = useState("cv");
  const [title, setTitle] = useState("");
  const [file, setFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [fileInputKey, setFileInputKey] = useState(0);

  const [instructions, setInstructions] = useState("");
  const [savingInstructions, setSavingInstructions] = useState(false);

  function loadProfile() {
    return getJson("/api/candidate-profile")
      .then((data) => {
        setProfile(data);
        setInstructions(data.user.analysis_instructions ?? "");
        setError(null);
      })
      .catch((err) => setError(err.message));
  }

  useEffect(() => {
    loadProfile();
  }, []);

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

  async function handleSaveInstructions() {
    setSavingInstructions(true);
    setError(null);
    try {
      await putJson("/api/candidate-profile/instructions", { instructions });
    } catch (err) {
      setError(err.message);
    } finally {
      setSavingInstructions(false);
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
            <CardTitle>Instructions for the Candidate Analysis Agent</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            <Textarea
              rows={5}
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
            />
            <div>
              <Button onClick={handleSaveInstructions} disabled={savingInstructions}>
                {savingInstructions ? "Saving..." : "Save"}
              </Button>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Latest Recommendation</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {recommendation ? (
              <ul className="space-y-1 text-sm">
                <li>Target roles: {recommendation.target_roles}</li>
                <li>Location: {recommendation.location ?? "-"}</li>
                <li>Notes: {recommendation.notes ?? "-"}</li>
                <li>Generated: {new Date(recommendation.generated_at).toLocaleString()}</li>
              </ul>
            ) : (
              <p className="text-sm text-muted-foreground">No recommendation yet.</p>
            )}
            <div>
              <Button disabled title="Candidate Analysis Agent isn't implemented yet">
                Regenerate recommendation
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    </PageShell>
  );
}
