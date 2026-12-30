"use client";

import * as React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { FileText, Pencil, Upload } from "lucide-react";
import { toast } from "sonner";
import { api, attachmentUrl, errorMessage } from "@/lib/api";
import type { Attachment } from "@/lib/types";
import { Badge, Button, ErrorState, Input, Select, Textarea } from "@/components/ui";
import { ConfirmDialog, Modal } from "@/components/ui/overlays";

export const documentKinds = ["cover_letter", "resume"] as const;
export type DocumentKind = typeof documentKinds[number];
export const documentLabel = { cover_letter: "Cover letter", resume: "Resume" };
export type DocumentSelection = Partial<Record<DocumentKind, string | null>>;
interface Library {
  items: Attachment[];
  defaults: DocumentSelection;
}
const libraryKey = ["job-document-library"];

export function useDocumentLibrary(enabled = true) {
  return useQuery({ queryKey: libraryKey, queryFn: () => api.get<Library>("/jobs/documents"), enabled });
}

export function DocumentEditor({ file, close, onSaved }: {
  file: Attachment; close: () => void; onSaved: () => Promise<unknown>;
}) {
  const content = useQuery({ queryKey: ["document-text", file.id], queryFn: () => api.get<{text: string}>(`/jobs/documents/${file.id}/text`) });
  const [name, setName] = React.useState(file.filename.replace(/\.[^.]+$/, "") + " - edited");
  const [format, setFormat] = React.useState("pdf");
  const [edited, setEdited] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const text = edited ?? content.data?.text ?? "";

  async function save() {
    setBusy(true);
    try {
      const saved = await api.post<Attachment>(`/jobs/documents/${file.id}/versions`, { name, text, format });
      await onSaved();
      if (format === "pdf" && saved.content_type !== "application/pdf") {
        toast.error("The running server saved a Word version. Restart TaskPilot to enable PDF export.");
        return;
      }
      toast.success(format === "pdf" ? "PDF version saved." : "Word version saved.");
      close();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return <Modal open onOpenChange={(v) => { if (!v && !busy) close(); }} title="Edit document text"
    description="Save a separate version with simple paragraph formatting."
    footer={<Button variant="signal" loading={busy} disabled={!text.trim() || !name.trim() || !content.isSuccess} onClick={() => void save()}>Save {format === "pdf" ? "PDF" : "Word"} version</Button>}>
    <label className="block text-sm font-medium">Version name<Input value={name} maxLength={150} onChange={(e) => setName(e.target.value)} /></label>
    <label className="mt-3 block text-sm font-medium">Save as
      <Select value={format} disabled={busy} onChange={(e) => setFormat(e.target.value)}>
        <option value="pdf">PDF (.pdf)</option>
        <option value="docx">Word (.docx)</option>
      </Select>
    </label>
    {content.isError ? <ErrorState message={errorMessage(content.error)} onRetry={() => void content.refetch()} /> :
      <label className="mt-3 block text-sm font-medium">Document text
        <Textarea value={text} disabled={content.isPending} maxLength={60000} rows={14} onChange={(e) => setEdited(e.target.value)}
          placeholder={content.isPending ? "Loading text…" : "Paste the document text here to create an editable version."} />
      </label>}
  </Modal>;
}

export function DocumentLibrary() {
  const query = useDocumentLibrary();
  const qc = useQueryClient();
  const [editing, setEditing] = React.useState<Attachment | null>(null);
  const [removing, setRemoving] = React.useState<Attachment | null>(null);
  const [busy, setBusy] = React.useState(false);
  const refresh = () => qc.invalidateQueries({ queryKey: libraryKey });

  async function update(action: () => Promise<unknown>) {
    setBusy(true);
    try {
      await action();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      await refresh();
      setBusy(false);
    }
  }

  async function upload(kind: DocumentKind, files: File[]) {
    for (const file of files) {
      const form = new FormData();
      form.append("file", file);
      await api.upload(`/jobs/documents?kind=${kind}`, form);
    }
    toast.success(files.length === 1 ? "Document uploaded." : `${files.length} documents uploaded.`);
  }

  return <section aria-label="Document library" className="rounded-2xl border border-line bg-surface p-4">
    <h2 className="font-display text-2xl">Document library</h2>
    <p className="mt-1 text-sm text-muted">Choose a default cover letter and resume for new applications.</p>
    {query.isError && <ErrorState message={errorMessage(query.error)} onRetry={() => void query.refetch()} />}
    <div className="mt-3 grid gap-3 md:grid-cols-2">
      {documentKinds.map((kind) => {
        const items = query.data?.items?.filter((f) => f.kind === "library_" + kind) ?? [];
        return <section key={kind} className="min-w-0 rounded-xl border border-line p-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="font-semibold">{kind === "resume" ? "Resumes" : "Cover letters"}</h3>
            <label className="relative inline-flex cursor-pointer items-center gap-1 rounded-full border border-line px-3 py-1 text-sm focus-within:ring-2">
              <Upload size={14} /> Upload
              <input className="absolute inset-0 w-full cursor-pointer opacity-0" type="file" multiple disabled={busy}
                aria-label={`Upload ${documentLabel[kind]}`} accept=".pdf,.doc,.docx,.md,.txt"
                onChange={(e) => { const files = Array.from(e.target.files ?? []); e.target.value = ""; if (files.length) void update(() => upload(kind, files)); }} />
            </label>
          </div>
          <ul className="mt-2 max-h-56 overflow-y-auto">
            {items.map((f) => <li key={f.id} className="flex flex-wrap items-center gap-2 border-t border-line py-2 text-xs">
              <FileText size={15} /><a className="min-w-20 flex-1 truncate text-sm hover:underline" href={attachmentUrl(f.id)}>{f.filename}</a>
              {query.data?.defaults[kind] === f.id ? <Badge tone="pine">Default</Badge> :
                <button disabled={busy} className="text-orange" onClick={() => void update(() => api.put(`/jobs/documents/${f.id}/default`, {}))}>Set default</button>}
              <button aria-label={`Edit ${f.filename}`} onClick={() => setEditing(f)}><Pencil size={14} /></button>
              <button disabled={busy} onClick={() => setRemoving(f)} className="text-muted hover:text-danger">Delete</button>
            </li>)}
          </ul>
          {!items.length && <p className="text-xs text-muted">{query.isPending ? "Loading…" : "PDF, Word, Markdown or plain text"}</p>}
        </section>;
      })}
    </div>
    {editing && <DocumentEditor key={editing.id} file={editing} close={() => setEditing(null)} onSaved={refresh} />}
    <ConfirmDialog open={!!removing} onOpenChange={(open) => { if (!open) setRemoving(null); }}
      title="Delete library document?" description={`Delete ${removing?.filename ?? "this file"} from your personal library? Applications keep their saved copies.`}
      confirmLabel="Delete" loading={busy} onConfirm={() => void update(async () => {
        if (removing) await api.del(`/tasks/attachments/${removing.id}`);
        setRemoving(null);
      })} />
  </section>;
}
