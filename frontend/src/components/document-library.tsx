"use client";

/**
 * The user's own library of resumes and cover letters, plus the text editor for documents.
 * Used by the jobs page; job-documents reuses DocumentEditor for the files of one application.
 * Library files are separate from application files: each application gets its own copy,
 * so changing the library never changes an application.
 */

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
/** Chosen file id for each document kind. */
export type DocumentSelection = Partial<Record<DocumentKind, string | null>>;
interface Library {
  items: Attachment[];
  defaults: DocumentSelection;
}
const libraryKey = ["job-document-library"];

/** Loads the library files and the default file of each kind. `enabled` lets a caller wait, e.g. until a dialog opens. */
export function useDocumentLibrary(enabled = true) {
  return useQuery({ queryKey: libraryKey, queryFn: () => api.get<Library>("/jobs/documents"), enabled });
}

/**
 * Edits the plain text of a document and saves it as a new PDF or Word file. The original file is never changed.
 * `onSaved` should refresh the list that shows the files.
 */
export function DocumentEditor({ file, close, onSaved }: {
  file: Attachment; close: () => void; onSaved: () => Promise<unknown>;
}) {
  const content = useQuery({ queryKey: ["document-text", file.id], queryFn: () => api.get<{text: string}>(`/jobs/documents/${file.id}/text`) });
  const [name, setName] = React.useState(file.filename.replace(/\.[^.]+$/, "") + " - edited");
  const [format, setFormat] = React.useState("pdf");
  // null means "not edited yet", so the loaded text is shown. An empty string means the user cleared it.
  const [edited, setEdited] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);
  const text = edited ?? content.data?.text ?? "";

  async function save() {
    setBusy(true);
    try {
      const saved = await api.post<Attachment>(`/jobs/documents/${file.id}/versions`, { name, text, format });
      await onSaved();
      // An older backend ignores the format and always returns Word. Tell the user instead of claiming a PDF was made.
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

  // The dialog can't be closed while a save is running.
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

/** Upload, set default, edit and delete library files. Shown on the jobs page. */
export function DocumentLibrary() {
  const query = useDocumentLibrary();
  const qc = useQueryClient();
  const [editing, setEditing] = React.useState<Attachment | null>(null);
  const [removing, setRemoving] = React.useState<Attachment | null>(null);
  const [busy, setBusy] = React.useState(false);
  const refresh = () => qc.invalidateQueries({ queryKey: libraryKey });

  /**
   * Runs a change with shared busy and error handling. The list is refreshed even after an error,
   * because some files of a multi-file upload may already be saved.
   */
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

  /** Uploads the files one after the other, so the first failure stops the rest. */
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
        // The backend stores library files under kinds like "library_resume".
        const items = query.data?.items?.filter((f) => f.kind === "library_" + kind) ?? [];
        return <section key={kind} className="min-w-0 rounded-xl border border-line p-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="font-semibold">{kind === "resume" ? "Resumes" : "Cover letters"}</h3>
            <label className="relative inline-flex cursor-pointer items-center gap-1 rounded-full border border-line px-3 py-1 text-sm focus-within:ring-2">
              <Upload size={14} /> Upload
              <input className="absolute inset-0 w-full cursor-pointer opacity-0" type="file" multiple disabled={busy}
                aria-label={`Upload ${documentLabel[kind]}`} accept=".pdf,.doc,.docx,.md,.txt"
                // Clearing the input lets the user pick the same file again.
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
