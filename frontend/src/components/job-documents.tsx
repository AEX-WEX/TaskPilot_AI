/**
 * Files of one job application, shown in groups (resume, cover letter, portfolio, other). Used by the jobs page.
 * Resumes and cover letters can also be edited as text, which saves a new version (see DocumentEditor).
 */

import * as React from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Download, FileText, Trash2, Upload } from "lucide-react";
import { toast } from "sonner";
import { api, attachmentUrl, errorMessage } from "@/lib/api";
import { formatBytes } from "@/lib/utils";
import type { Attachment } from "@/lib/types";
import { Button, ErrorState, Select } from "@/components/ui";
import { DocumentEditor } from "@/components/document-library";
import { ConfirmDialog } from "@/components/ui/overlays";

// The last entry, "other", also collects every file whose kind is not one of the first three.
const folders = [
  { kind: "resume", label: "Resumes" },
  { kind: "cover_letter", label: "Cover letters" },
  { kind: "portfolio", label: "Portfolio" },
  { kind: "other", label: "Supporting documents" },
];

/** Lists, uploads, edits and deletes the files of the given application. */
export function JobDocuments({ jobId }: { jobId: string }) {
  const qc = useQueryClient();
  const [kind, setKind] = React.useState("resume");
  const [busy, setBusy] = React.useState(false);
  const [editing, setEditing] = React.useState<Attachment | null>(null);
  const [removing, setRemoving] = React.useState<Attachment | null>(null);
  const input = React.useRef<HTMLInputElement>(null);
  const path = `/jobs/${jobId}/attachments`;
  // Starts with ["job", jobId], so refreshing the job also refreshes this list.
  const key = ["job", jobId, "documents"];
  const files = useQuery({ queryKey: key, queryFn: () => api.get<Attachment[]>(path) });

  /** Reloads the job, its files and the job list. */
  async function refresh() {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ["job", jobId] }),
      qc.invalidateQueries({ queryKey: ["jobs"] }),
    ]);
  }

  async function upload(file: File) {
    setBusy(true);
    try {
      const form = new FormData();
      form.append("file", file);
      // Resumes have their own endpoint, which also adds an entry to the job's timeline.
      await api.upload(kind === "resume" ? `/jobs/${jobId}/resume` : `${path}?kind=${kind}`, form);
      await refresh();
      toast.success("Document saved.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!removing) return;
    setBusy(true);
    try {
      await api.del(`/tasks/attachments/${removing.id}`);
      setRemoving(null);
      await refresh();
      toast.success("Document deleted.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <h3 className="font-display text-xl text-ink">Application documents</h3>
      {/* Choose a group and upload */}
      <div className="my-4 flex flex-wrap items-end gap-2 rounded-xl border border-line bg-surface-2 p-3">
        <label className="flex-1 text-xs font-medium text-ink-2">Save file under
          <Select className="mt-1" value={kind} onChange={(e) => setKind(e.target.value)} disabled={busy}>
            {folders.map((f) => <option value={f.kind} key={f.kind}>{f.label}</option>)}
          </Select>
        </label>
        <Button variant="signal" size="sm" loading={busy} onClick={() => input.current?.click()}><Upload className="h-4 w-4" /> Upload file</Button>
        <input type="file" ref={input} className="hidden" accept={kind === "resume" ? ".pdf,.doc,.docx,.txt,.md" : ".pdf,.doc,.docx,.txt,.md,.markdown,.png,.jpg,.jpeg,.webp,.gif,.csv,.json"} onChange={(e) => {
          const file = e.target.files?.[0];
          // Clearing the input lets the user pick the same file again.
          e.target.value = "";
          if (file) void upload(file);
        }} />
      </div>
      {files.isError ? <ErrorState message={errorMessage(files.error)} onRetry={() => void files.refetch()} /> : files.isPending ? <p>Loading documents…</p> :
        folders.map((folder) => {
          const items = files.data.filter((file) => folder.kind === "other"
            ? !folders.slice(0, 3).some((f) => f.kind === file.kind) : file.kind === folder.kind);
          return <section key={folder.kind} className="mb-4">
            <h4 className="mb-1 flex items-center gap-2 text-sm font-semibold">{folder.label}<span className="mono text-xs text-muted">{items.length}</span></h4>
            {items.length === 0 ? <p className="border-b border-line pb-2 text-xs text-muted">No files yet</p> :
              items.map((file) => <div key={file.id} className="flex items-center gap-2 border-b border-line py-2">
                <FileText className="h-4 w-4 shrink-0 text-pine" />
                <a href={attachmentUrl(file.id)} className="min-w-0 flex-1 text-sm text-ink hover:text-orange">
                  <span className="block truncate">{file.filename}</span>
                  <span className="text-xs text-muted">{new Date(file.created_at).toLocaleString()} · {formatBytes(file.size_bytes)}</span>
                </a>
                {["resume", "cover_letter"].includes(file.kind) && <button aria-label={`Edit ${file.filename}`} onClick={() => setEditing(file)} className="p-1 text-muted hover:text-ink"><Pencil size={15} /></button>}
                <a aria-label={`Download ${file.filename}`} href={attachmentUrl(file.id)} className="p-1 text-muted hover:text-ink"><Download size={15} /></a>
                <button aria-label={`Delete ${file.filename}`} disabled={busy} onClick={() => setRemoving(file)} className="p-1 text-muted hover:text-danger"><Trash2 size={15} /></button>
              </div>)}
          </section>;
        })}
      {/* Editor and delete confirmation */}
      {editing && <DocumentEditor file={editing} close={() => setEditing(null)} onSaved={refresh} />}
      <ConfirmDialog open={!!removing} onOpenChange={(open) => { if (!open) setRemoving(null); }}
        title="Delete document?" description={`Permanently delete ${removing?.filename ?? "this file"} from this application?`}
        confirmLabel="Delete file" loading={busy} onConfirm={() => void remove()} />
    </section>
  );
}
