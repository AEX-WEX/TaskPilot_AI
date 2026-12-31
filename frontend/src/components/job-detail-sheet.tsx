"use client";

/**
 * Side sheet with the details of one job application: stage, dates, resume, email drafts, notes and timeline.
 * Key rule: an email is never sent without the user. The draft editor opens a second dialog where the user must tick
 * "I've reviewed..." first.
 * No page imports this component at the moment; the jobs page has its own sheet (JobSheet in app/(app)/jobs/page.tsx).
 */

import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  AlertTriangle,
  Briefcase,
  CheckCircle2,
  ClipboardCopy,
  Clock,
  ExternalLink,
  FileText,
  History,
  Mail,
  MailCheck,
  MapPin,
  MoreHorizontal,
  Paperclip,
  Plus,
  Send,
  Sparkles,
  Trash2,
  Upload,
  UserRound,
  X,
} from "lucide-react";
import { ApiError, api, attachmentUrl, errorMessage } from "@/lib/api";
import { useDrafts, useGmailStatus, useJob, useRefreshTasks } from "@/lib/hooks";
import type { EmailDraft, JobApplication } from "@/lib/types";
import { DRAFT_PURPOSES, DRAFT_TONES, JOB_STAGES, JOB_STAGE_LABEL, JOB_STAGE_TONE } from "@/lib/constants";
import { cn, formatDue, formatDueShort, fromDateTimeLocal, relativeTime, toDateTimeLocal } from "@/lib/utils";
import { Badge, Button, ErrorState, Field, Input, Label, Select, Skeleton, Textarea } from "@/components/ui";
import { ConfirmDialog, Menu, Modal, Sheet } from "@/components/ui/overlays";

// Allows only the badge colours used for stages; anything else falls back to "slate".
const TONE_TO_BADGE: Record<string, "slate" | "amber" | "pine" | "orange" | "aster"> = {
  slate: "slate",
  amber: "amber",
  pine: "pine",
  orange: "orange",
  aster: "aster",
};

function StageBadge({ stage, label }: { stage: string; label?: string }) {
  const tone = TONE_TO_BADGE[JOB_STAGE_TONE[stage] ?? "slate"] ?? "slate";
  return (
    <Badge tone={tone} className="!text-[10.5px]">
      {label || JOB_STAGE_LABEL[stage] || stage.replace(/_/g, " ")}
    </Badge>
  );
}

function draftStatusTone(status: string): "slate" | "pine" | "amber" {
  if (status === "sent") return "pine";
  if (status === "discarded") return "slate";
  return "amber";
}

/** A draft as plain text, for pasting into another email program. */
function draftToClipboard(d: Pick<EmailDraft, "to_email" | "subject" | "body">): string {
  return `To: ${d.to_email || ""}\nSubject: ${d.subject}\n\n${d.body}`;
}

/** Copies text and shows a toast. Browsers can refuse clipboard access, so the error tells the user to copy by hand. */
async function copyText(text: string, okMessage = "Copied to clipboard.") {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(okMessage);
  } catch {
    toast.error("Couldn't access the clipboard — select and copy manually.");
  }
}

// ---------------------------------------------------------------------------
// Draft editor + explicit send approval
// ---------------------------------------------------------------------------

/**
 * Editor for one draft (`draft` null = closed), plus the "Send this email now?" and delete dialogs.
 * `onChanged` runs after a save so the parent can reload the drafts.
 */
function DraftEditorModal({ draft, onClose, onChanged }: { draft: EmailDraft | null; onClose: () => void; onChanged: () => void }) {
  const qc = useQueryClient();
  const refresh = useRefreshTasks();
  const gmail = useGmailStatus();
  const [to, setTo] = React.useState("");
  const [subject, setSubject] = React.useState("");
  const [body, setBody] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  // The next group is for the send dialog: open, tick box, request running, and the error of the last try.
  const [sendOpen, setSendOpen] = React.useState(false);
  const [reviewed, setReviewed] = React.useState(false);
  const [sending, setSending] = React.useState(false);
  const [sendError, setSendError] = React.useState<{ message: string; code?: string } | null>(null);
  const [confirmDelete, setConfirmDelete] = React.useState(false);
  const [deleting, setDeleting] = React.useState(false);
  const current = draft;

  // Fill the fields when another draft is opened. It depends on the id only, so a refetch of the same draft keeps the user's edits.
  React.useEffect(() => {
    if (draft) {
      setTo(draft.to_email ?? "");
      setSubject(draft.subject ?? "");
      setBody(draft.body ?? "");
      setSendOpen(false);
      setReviewed(false);
      setSendError(null);
      setConfirmDelete(false);
    }
  }, [draft?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!current) {
    return <Modal open={false} onOpenChange={() => undefined} />;
  }

  // `dirty` = the text differs from the saved draft. It enables "Save draft" and makes "Send" save first.
  const dirty = to.trim() !== (current.to_email ?? "") || subject !== current.subject || body !== current.body;
  // An empty recipient is fine for a draft. openSend requires one.
  const emailValid = !to.trim() || /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(to.trim());
  const purposeLabel = DRAFT_PURPOSES.find((p) => p.value === current.purpose)?.label ?? (current.purpose || "Email");
  const alreadySent = current.status === "sent";

  /** Saves the draft. Returns the saved draft, or null if a check or the request failed. */
  async function save(): Promise<EmailDraft | null> {
    if (!subject.trim()) {
      toast.error("Add a subject before saving.");
      return null;
    }
    if (!emailValid) {
      toast.error("The recipient doesn't look like a valid email address.");
      return null;
    }
    setSaving(true);
    try {
      const payload: Record<string, unknown> = { subject: subject.trim(), body };
      if (to.trim()) payload.to_email = to.trim();
      const updated = await api.patch<EmailDraft>(`/emails/${current!.id}`, payload);
      await qc.invalidateQueries({ queryKey: ["drafts"] });
      toast.success("Draft saved.");
      onChanged();
      return updated;
    } catch (err) {
      toast.error(errorMessage(err));
      return null;
    } finally {
      setSaving(false);
    }
  }

  /**
   * Step 1 of sending: check the fields and save open edits, then show the confirmation dialog.
   * Saving first matters, because the server sends the stored draft and not the text on screen.
   */
  async function openSend() {
    setSendError(null);
    setReviewed(false);
    if (!to.trim()) {
      toast.error("Add the recipient's email address first.");
      return;
    }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(to.trim())) {
      toast.error("The recipient doesn't look like a valid email address.");
      return;
    }
    if (!subject.trim()) {
      toast.error("Add a subject before sending.");
      return;
    }
    if (dirty) {
      const saved = await save();
      if (!saved) return;
    }
    setSendOpen(true);
  }

  /** Step 2: really send the email through the user's Gmail. Also marks a task linked to the draft as done. */
  async function confirmSend() {
    if (!reviewed || sending) return;
    setSending(true);
    setSendError(null);
    try {
      await api.post(`/emails/${current!.id}/send`, { confirm: true, mark_task_done: true });
      toast.success("Email sent from your Gmail account.");
      await qc.invalidateQueries({ queryKey: ["drafts"] });
      await qc.invalidateQueries({ queryKey: ["gmail"] });
      refresh();
      setSendOpen(false);
      onClose();
    } catch (err) {
      // The code tells the dialog why it failed, e.g. "gmail_not_connected" offers a copy button instead.
      const code = err instanceof ApiError ? err.code : undefined;
      setSendError({ message: errorMessage(err), code });
    } finally {
      setSending(false);
    }
  }

  async function remove() {
    setDeleting(true);
    try {
      await api.del(`/emails/${current!.id}`);
      await qc.invalidateQueries({ queryKey: ["drafts"] });
      toast.success("Draft deleted.");
      setConfirmDelete(false);
      onClose();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDeleting(false);
    }
  }

  // The z-index values stack the dialogs: sheet, then draft editor, then send confirmation.
  return (
    <>
      <Modal
        open={!!draft}
        onOpenChange={(open) => {
          if (!open) {
            setSendOpen(false);
            onClose();
          }
        }}
        className="!z-[72] !w-[720px]"
        eyebrow={`Email draft · ${purposeLabel}${current.generated_by ? ` · generated by ${current.generated_by}` : ""}`}
        title="Review before it goes anywhere"
        description="Edit freely. Nothing is sent until you confirm in the next step — and only if Gmail is connected."
        footer={
          <>
            <Button variant="ghost" size="sm" className="mr-auto text-danger hover:bg-danger/10" onClick={() => setConfirmDelete(true)}>
              <Trash2 className="h-3.5 w-3.5" /> Delete
            </Button>
            <Button variant="outline" size="sm" onClick={() => void copyText(draftToClipboard({ to_email: to.trim() || null, subject, body }), "Draft copied — paste it into your email client.")}>
              <ClipboardCopy className="h-3.5 w-3.5" /> Copy
            </Button>
            <Button variant="outline" size="sm" loading={saving} disabled={!dirty} onClick={() => void save()}>
              Save draft
            </Button>
            <Button variant="signal" size="sm" disabled={alreadySent || sending} onClick={() => void openSend()} data-testid="open-send">
              <Send className="h-3.5 w-3.5" /> {alreadySent ? "Already sent" : "Send…"}
            </Button>
          </>
        }
      >
        {/* Status of the draft, then recipient, subject and text */}
        <div className="space-y-3">
          {current.status === "sent" ? (
            <div className="flex items-center gap-2 rounded-xl border border-pine/30 bg-pine-soft/50 px-3 py-2 text-[12.5px] text-pine">
              <CheckCircle2 className="h-4 w-4 shrink-0" /> Sent {current.sent_at ? relativeTime(current.sent_at) : ""} to {current.to_email || "the recipient"}.
            </div>
          ) : null}
          {current.error ? (
            <div className="flex items-start gap-2 rounded-xl border border-danger/30 bg-danger/5 px-3 py-2 text-[12.5px] text-danger">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" /> {current.error}
            </div>
          ) : null}

          <div className="grid gap-3 sm:grid-cols-2">
            <Field label="To" htmlFor="draft-to" hint={!emailValid ? "That doesn't look like a valid email address." : undefined}>
              <Input id="draft-to" type="email" value={to} onChange={(e) => setTo(e.target.value)} placeholder="recruiter@company.com" className={cn(!emailValid && "border-danger/60")} />
            </Field>
            <Field label="Subject" htmlFor="draft-subject">
              <Input id="draft-subject" value={subject} onChange={(e) => setSubject(e.target.value)} maxLength={400} placeholder="Subject line" />
            </Field>
          </div>
          <Field label="Message" htmlFor="draft-body" hint="Grounded in the job details, your resume filename and any instructions you gave. Edit anything that doesn't sound like you.">
            <Textarea id="draft-body" value={body} onChange={(e) => setBody(e.target.value)} rows={12} maxLength={40000} className="min-h-[260px] resize-y font-sans text-[13.5px] leading-relaxed" />
          </Field>
          <p className="flex items-center gap-1.5 text-[11.5px] text-muted">
            <Sparkles className="h-3.5 w-3.5 text-orange" /> Source: {current.provider || current.generated_by || "built-in template"}. AI-drafted emails are suggestions — you are the sender.
          </p>
        </div>
      </Modal>

      {/* Explicit send approval dialog */}
      <Modal
        open={sendOpen}
        onOpenChange={(open) => {
          setSendOpen(open);
          if (!open) {
            setReviewed(false);
            setSendError(null);
          }
        }}
        className="!z-[76] !w-[600px]"
        eyebrow="Final confirmation"
        title="Send this email now?"
        description="This sends a real email from your connected Gmail account. Check the recipient and wording one last time."
        footer={
          <>
            <Button variant="outline" size="sm" onClick={() => setSendOpen(false)} disabled={sending}>
              Go back
            </Button>
            <Button
              variant="signal"
              size="sm"
              loading={sending}
              disabled={!reviewed || !!sendError?.code?.startsWith("gmail")}
              onClick={() => void confirmSend()}
              data-testid="confirm-send"
            >
              <Send className="h-3.5 w-3.5" /> Send email
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          {/* Gmail is not connected: sending can't work, copying still can */}
          {gmail.data && !gmail.data.connected ? (
            <div className="flex items-start gap-2 rounded-xl border border-amber/35 bg-amber-soft/50 px-3 py-2.5 text-[12.5px] leading-snug text-ink-2">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber" />
              <span>
                Gmail isn&apos;t connected{gmail.data.configured ? " on this workspace yet" : " — the server has no Google OAuth credentials configured"}. You can still copy the
                draft into your own email client; sending from TaskPilot will be unavailable.
              </span>
            </div>
          ) : null}

          {/* What will be sent */}
          <dl className="grid grid-cols-[72px_minmax(0,1fr)] gap-x-3 gap-y-1.5 rounded-xl border border-line bg-surface-2/50 px-3 py-2.5 text-[13px]">
            <dt className="text-muted">From</dt>
            <dd className="truncate font-medium text-ink">{gmail.data?.connected && gmail.data.email ? gmail.data.email : "Your connected Gmail account"}</dd>
            <dt className="text-muted">To</dt>
            <dd className="truncate font-medium text-ink">{to.trim()}</dd>
            <dt className="text-muted">Subject</dt>
            <dd className="font-medium text-ink">{subject.trim()}</dd>
          </dl>

          <div className="max-h-[200px] overflow-y-auto whitespace-pre-wrap rounded-xl border border-line bg-surface px-3.5 py-3 text-[13px] leading-relaxed text-ink-2">
            {body}
          </div>

          {/* Error of the last try */}
          {sendError ? (
            <div className="rounded-xl border border-danger/30 bg-danger/5 px-3 py-2.5 text-[12.5px] leading-snug text-danger">
              <div className="font-medium">{sendError.message}</div>
              {sendError.code === "gmail_not_configured" || sendError.code === "gmail_not_connected" ? (
                <Button
                  variant="outline"
                  size="xs"
                  className="mt-2"
                  onClick={() => void copyText(draftToClipboard({ to_email: to.trim() || null, subject, body }), "Copied. Paste it into your email client to send.")}
                >
                  <ClipboardCopy className="h-3 w-3" /> Copy draft instead
                </Button>
              ) : null}
            </div>
          ) : null}

          {/* The send button stays disabled until this is ticked */}
          <label className="flex cursor-pointer items-start gap-2.5 rounded-xl border border-line px-3 py-2.5 text-[13px] text-ink">
            <input type="checkbox" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} className="mt-0.5 h-4 w-4 accent-[#D9482B]" />
            <span>
              I&apos;ve reviewed the recipient, subject and message, and I want TaskPilot to send it now.
            </span>
          </label>
        </div>
      </Modal>

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="Delete this draft?"
        description="The draft text is removed permanently. Sent emails are not affected."
        confirmLabel="Delete draft"
        loading={deleting}
        onConfirm={() => void remove()}
      />
    </>
  );
}

// ---------------------------------------------------------------------------
// Job detail sheet
// ---------------------------------------------------------------------------

/** Content of the sheet. Mounted with key={jobId}, so another job always starts with fresh state. */
function JobDetailInner({ jobId, onClose, onDeleted }: { jobId: string; onClose: () => void; onDeleted?: () => void }) {
  const qc = useQueryClient();
  const refresh = useRefreshTasks();
  const jobQuery = useJob(jobId);
  const job = jobQuery.data;
  const drafts = useDrafts({ job_id: jobId });
  const resumeRef = React.useRef<HTMLInputElement>(null);

  // Local copies of the editable fields, so typing doesn't wait for the server.
  const [stageBusy, setStageBusy] = React.useState(false);
  const [noteText, setNoteText] = React.useState("");
  const [addingNote, setAddingNote] = React.useState(false);
  const [notesText, setNotesText] = React.useState("");
  const [notesDirty, setNotesDirty] = React.useState(false);
  const [savingNotes, setSavingNotes] = React.useState(false);
  const [followUp, setFollowUp] = React.useState("");
  const [interview, setInterview] = React.useState("");
  const [applied, setApplied] = React.useState("");
  const [uploading, setUploading] = React.useState(false);
  // Settings for the next generated draft.
  const [purpose, setPurpose] = React.useState("follow_up");
  const [tone, setTone] = React.useState("professional");
  const [instructions, setInstructions] = React.useState("");
  const [generating, setGenerating] = React.useState(false);
  const [editingDraft, setEditingDraft] = React.useState<EmailDraft | null>(null);
  const [confirmDelete, setConfirmDelete] = React.useState(false);
  const [deleting, setDeleting] = React.useState(false);

  // Copy the job into the fields only once per job. Later refetches must not overwrite what the user is typing.
  const loadedId = React.useRef<string | null>(null);
  React.useEffect(() => {
    if (job && loadedId.current !== job.id) {
      loadedId.current = job.id;
      setNotesText(job.notes ?? "");
      setNotesDirty(false);
      setFollowUp(toDateTimeLocal(job.follow_up_at));
      setInterview(toDateTimeLocal(job.interview_at));
      setApplied(toDateTimeLocal(job.applied_at));
      setNoteText("");
      setInstructions("");
      setEditingDraft(null);
      setConfirmDelete(false);
      // Sensible default draft purpose from the current stage.
      setPurpose(job.stage === "to_apply" ? "application" : job.stage === "interview_scheduled" ? "interview_confirmation" : job.stage === "interview_completed" ? "thank_you" : job.stage === "offer_received" ? "negotiation" : "follow_up");
    }
  }, [job]);

  /** Reloads this job and every job list. */
  async function invalidateJob() {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ["job", jobId] }),
      qc.invalidateQueries({ queryKey: ["jobs"] }),
    ]);
  }

  /** Moves the job to another stage. The backend also logs it on the timeline and can set dates and reminders. */
  async function changeStage(stage: string) {
    if (!job || stage === job.stage) return;
    setStageBusy(true);
    try {
      const updated = await api.post<JobApplication>(`/jobs/${jobId}/stage`, { stage });
      qc.setQueryData(["job", jobId], updated);
      await invalidateJob();
      refresh();
      toast.success(`Moved to ${JOB_STAGE_LABEL[stage] || stage}.`);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setStageBusy(false);
    }
  }

  /** Saves some fields of the job. Errors are shown as a toast here and not passed on to the caller. */
  async function patchJob(body: Record<string, unknown>, okMessage?: string) {
    try {
      const updated = await api.patch<JobApplication>(`/jobs/${jobId}`, body);
      qc.setQueryData(["job", jobId], updated);
      await invalidateJob();
      if (okMessage) toast.success(okMessage);
    } catch (err) {
      toast.error(errorMessage(err));
      // Reload so the screen shows what is really stored.
      await invalidateJob();
    }
  }

  async function saveNotes() {
    if (!job || !notesDirty) return;
    setSavingNotes(true);
    await patchJob({ notes: notesText.trim() ? notesText : null });
    setSavingNotes(false);
    setNotesDirty(false);
    toast.success("Notes saved.");
  }

  /** Adds a note to the timeline. This is separate from the "Notes" field, which is one text that can be edited. */
  async function addNote(e?: React.FormEvent) {
    e?.preventDefault();
    const value = noteText.trim();
    if (!value) return;
    setAddingNote(true);
    try {
      await api.post(`/jobs/${jobId}/notes`, { note: value });
      setNoteText("");
      await invalidateJob();
      toast.success("Note added to the timeline.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setAddingNote(false);
    }
  }

  async function uploadResume(file: File) {
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append("file", file);
      await api.upload(`/jobs/${jobId}/resume`, fd);
      await invalidateJob();
      toast.success("Resume attached. Drafts will reference it.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setUploading(false);
    }
  }

  /** Asks the backend to write a draft and opens it in the editor. Nothing is sent. */
  async function generateDraft() {
    setGenerating(true);
    try {
      const draft = await api.post<EmailDraft>(`/jobs/${jobId}/drafts/generate`, {
        purpose,
        tone,
        instructions: instructions.trim() || undefined,
      });
      await qc.invalidateQueries({ queryKey: ["drafts"] });
      refresh();
      toast.success("Draft ready — review it before sending.");
      setEditingDraft(draft);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setGenerating(false);
    }
  }

  async function deleteDraft(id: string) {
    try {
      await api.del(`/emails/${id}`);
      await qc.invalidateQueries({ queryKey: ["drafts"] });
      toast.success("Draft deleted.");
    } catch (err) {
      toast.error(errorMessage(err));
    }
  }

  /** Deletes the application, then tells the parent and closes the sheet. */
  async function removeJob() {
    setDeleting(true);
    try {
      await api.del(`/jobs/${jobId}`);
      await invalidateJob();
      refresh();
      toast.success("Application deleted.");
      setConfirmDelete(false);
      onDeleted?.();
      onClose();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDeleting(false);
    }
  }

  // Loading and error states. The close button must work in both.
  if (jobQuery.isLoading || !job) {
    return (
      <>
        <div className="flex items-center justify-between border-b border-line px-5 py-3.5">
          <div className="eyebrow">{jobQuery.isError ? "Application" : "Loading application…"}</div>
          <button type="button" aria-label="Close job details" onClick={onClose} className="rounded-full p-1.5 text-muted hover:bg-surface-2 hover:text-ink">
            <X className="h-4 w-4" />
          </button>
        </div>
        {jobQuery.isError ? (
          <div className="p-5">
            <ErrorState message={errorMessage(jobQuery.error)} onRetry={() => void jobQuery.refetch()} />
          </div>
        ) : (
          <div className="space-y-4 p-5">
            <Skeleton className="h-8 w-2/3" />
            <Skeleton className="h-24 w-full" />
            <Skeleton className="h-40 w-full" />
          </div>
        )}
      </>
    );
  }

  const draftList = drafts.data ?? [];
  const events = job.events ?? [];

  return (
    <>
      {/* Header */}
      <div className="flex items-start justify-between gap-3 border-b border-line px-5 py-3.5">
        <div className="min-w-0">
          <div className="eyebrow !mb-1">Job application</div>
          <h2 className="truncate font-display text-[23px] leading-tight tracking-[-0.015em] text-ink">{job.company}</h2>
          <p className="mt-0.5 truncate text-[13.5px] text-ink-2">{job.role}</p>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <StageBadge stage={job.stage} label={job.stage_label} />
            {job.follow_up_overdue ? (
              <Badge tone="orange" className="!text-[10.5px]">
                <Clock className="h-3 w-3" /> Follow-up overdue
              </Badge>
            ) : null}
            {job.resume ? (
              <Badge tone="pine" className="!text-[10.5px]">
                <Paperclip className="h-3 w-3" /> Resume attached
              </Badge>
            ) : null}
            {job.linked_tasks_count > 0 ? (
              <Badge tone="slate" className="!text-[10.5px]">
                {job.linked_tasks_count} linked task{job.linked_tasks_count === 1 ? "" : "s"}
              </Badge>
            ) : null}
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-0.5">
          <Menu
            trigger={
              <button type="button" aria-label="Job actions" className="flex h-8 w-8 items-center justify-center rounded-full text-muted hover:bg-surface-2 hover:text-ink">
                <MoreHorizontal className="h-4 w-4" />
              </button>
            }
            items={[
              ...(job.application_link
                ? [{ label: "Open application link", icon: <ExternalLink />, onSelect: () => window.open(job.application_link as string, "_blank", "noopener,noreferrer") }]
                : []),
              { label: "Delete application", icon: <Trash2 />, danger: true, separatorBefore: true, onSelect: () => setConfirmDelete(true) },
            ]}
          />
          <button type="button" aria-label="Close job details" onClick={onClose} className="flex h-8 w-8 items-center justify-center rounded-full text-muted hover:bg-surface-2 hover:text-ink">
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-y-auto px-5 pb-8 pt-4">
        {/* Stage mover */}
        <section className="rounded-2xl border border-line bg-surface-2/50 p-3.5">
          <Label htmlFor="job-stage-move">Pipeline stage</Label>
          <Select id="job-stage-move" value={job.stage} disabled={stageBusy} onChange={(e) => void changeStage(e.target.value)}>
            {JOB_STAGES.map((s) => (
              <option key={s.value} value={s.value}>
                {s.label}
              </option>
            ))}
          </Select>
          <p className="mt-1.5 text-[11.5px] leading-snug text-muted">
            Moving to Applied, Interview Scheduled or Offer Received logs the date automatically and can create follow-up tasks. Every change is recorded on the timeline.
          </p>
        </section>

        {/* Facts */}
        <section className="mt-4 grid grid-cols-2 gap-3">
          <Field label="Follow up on" htmlFor="job-fu">
            <Input
              id="job-fu"
              type="datetime-local"
              value={followUp}
              onChange={(e) => {
                setFollowUp(e.target.value);
                void patchJob({ follow_up_at: fromDateTimeLocal(e.target.value) });
              }}
            />
          </Field>
          <Field label="Interview on" htmlFor="job-iv">
            <Input
              id="job-iv"
              type="datetime-local"
              value={interview}
              onChange={(e) => {
                setInterview(e.target.value);
                void patchJob({ interview_at: fromDateTimeLocal(e.target.value) });
              }}
            />
          </Field>
          <Field label="Applied on" htmlFor="job-ap">
            <Input
              id="job-ap"
              type="datetime-local"
              value={applied}
              onChange={(e) => {
                setApplied(e.target.value);
                void patchJob({ applied_at: fromDateTimeLocal(e.target.value) });
              }}
            />
          </Field>
          <div>
            <Label>Recruiter</Label>
            <div className="rounded-lg border border-line bg-surface px-3 py-1.5 text-[13px]">
              {job.recruiter_name || job.recruiter_email ? (
                <div className="min-w-0">
                  {job.recruiter_name ? <div className="truncate font-medium text-ink">{job.recruiter_name}</div> : null}
                  {job.recruiter_email ? (
                    <a href={`mailto:${job.recruiter_email}`} className="mono block truncate text-[11.5px] text-orange hover:underline">
                      {job.recruiter_email}
                    </a>
                  ) : null}
                </div>
              ) : (
                <span className="text-muted">Not added</span>
              )}
            </div>
          </div>
        </section>

        {/* Location, link and origin */}
        <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-muted">
          {job.location ? (
            <span className="inline-flex items-center gap-1">
              <MapPin className="h-3.5 w-3.5" /> {job.location}
            </span>
          ) : null}
          {job.application_link ? (
            <a href={job.application_link} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-medium text-orange hover:underline">
              <ExternalLink className="h-3.5 w-3.5" /> Application link
            </a>
          ) : null}
          <span className="inline-flex items-center gap-1">
            <Clock className="h-3.5 w-3.5" /> Added {formatDueShort(job.created_at)}
          </span>
          <span className="mono">source: {job.source}</span>
        </div>

        {/* Resume */}
        <section className="mt-5">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted">Resume</span>
            <Button variant="outline" size="xs" loading={uploading} onClick={() => resumeRef.current?.click()}>
              <Upload className="h-3 w-3" /> {job.resume ? "Replace resume" : "Upload resume"}
            </Button>
          </div>
          <input
            ref={resumeRef}
            type="file"
            accept=".pdf,.doc,.docx,.txt,.md,.rtf"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              // Clearing the input lets the user pick the same file again.
              e.target.value = "";
              if (f) void uploadResume(f);
            }}
          />
          {job.resume ? (
            <div className="flex items-center gap-2 rounded-xl border border-line bg-surface px-3 py-2">
              <FileText className="h-4 w-4 shrink-0 text-pine" />
              <a href={attachmentUrl(job.resume.id)} target="_blank" rel="noreferrer" className="min-w-0 flex-1 truncate text-[13px] font-medium text-ink hover:text-orange hover:underline">
                {job.resume.filename}
              </a>
              <span className="mono shrink-0 text-[10.5px] text-muted">{relativeTime(job.resume.created_at)}</span>
            </div>
          ) : (
            <p className="rounded-xl border border-dashed border-line-strong/70 px-3 py-3 text-[12.5px] text-muted">
              Attach the resume you submitted (PDF or DOCX). Generated emails mention it by name and stay grounded in this application&apos;s facts.
            </p>
          )}
        </section>

        {/* Email drafts */}
        <section className="mt-5">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[11px] font-semibold uppercase tracking-[0.12em] text-muted">Email drafts</span>
            <span className="mono text-[10.5px] text-muted">{draftList.length} saved</span>
          </div>

          {/* Purpose, tone and instructions for a new draft */}
          <div className="rounded-2xl border border-line bg-surface-2/50 p-3">
            <div className="grid grid-cols-2 gap-2">
              <div>
                <Label htmlFor="draft-purpose" className="!text-[11px]">Purpose</Label>
                <Select id="draft-purpose" value={purpose} onChange={(e) => setPurpose(e.target.value)} className="!h-8 !text-[12.5px]">
                  {DRAFT_PURPOSES.map((p) => (
                    <option key={p.value} value={p.value}>
                      {p.label}
                    </option>
                  ))}
                </Select>
              </div>
              <div>
                <Label htmlFor="draft-tone" className="!text-[11px]">Tone</Label>
                <Select id="draft-tone" value={tone} onChange={(e) => setTone(e.target.value)} className="!h-8 !text-[12.5px]">
                  {DRAFT_TONES.map((t) => (
                    <option key={t.value} value={t.value}>
                      {t.label}
                    </option>
                  ))}
                </Select>
              </div>
            </div>
            <Input
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              maxLength={2000}
              placeholder="Optional instructions, e.g. “mention my notice period is 30 days”"
              className="mt-2 !h-8 !text-[12.5px]"
              aria-label="Instructions for the draft"
            />
            <div className="mt-2 flex items-center justify-between gap-2">
              <span className="text-[11px] leading-snug text-muted">AI-drafted from this job&apos;s facts and your resume name. Never sent automatically.</span>
              <Button variant="signal" size="xs" loading={generating} onClick={() => void generateDraft()} data-testid="generate-draft">
                {!generating ? <Sparkles className="h-3 w-3" /> : null} Generate draft
              </Button>
            </div>
          </div>

          {/* Saved drafts */}
          {drafts.isLoading ? (
            <div className="mt-2 space-y-1.5">
              <Skeleton className="h-14 rounded-xl" />
              <Skeleton className="h-14 rounded-xl" />
            </div>
          ) : draftList.length === 0 ? (
            <p className="mt-2 text-[12.5px] text-muted">No drafts yet. Generate one above — it opens in an editor for you to review.</p>
          ) : (
            <ul className="mt-2 space-y-1.5">
              {draftList.map((d) => (
                <li key={d.id} className="group rounded-xl border border-line bg-surface transition-colors hover:border-line-strong">
                  <div className="flex items-start gap-2.5 p-3">
                    <button type="button" onClick={() => setEditingDraft(d)} className="flex min-w-0 flex-1 items-start gap-2.5 text-left">
                      <span className={cn("mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full", d.status === "sent" ? "bg-pine-soft text-pine" : "bg-surface-2 text-ink-2")}>
                        {d.status === "sent" ? <MailCheck className="h-3.5 w-3.5" /> : <Mail className="h-3.5 w-3.5" />}
                      </span>
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[13px] font-medium text-ink">{d.subject || "(no subject)"}</span>
                        <span className="mono mt-0.5 block truncate text-[11px] text-muted">
                          {DRAFT_PURPOSES.find((p) => p.value === d.purpose)?.label ?? d.purpose ?? "email"}
                          {d.to_email ? ` → ${d.to_email}` : " → no recipient yet"}
                        </span>
                        <span className="mt-0.5 line-clamp-1 block text-[12px] text-muted">{d.body.replace(/\s+/g, " ").slice(0, 140)}</span>
                      </span>
                    </button>
                    <div className="flex shrink-0 flex-col items-end gap-1.5">
                      <Badge tone={draftStatusTone(d.status)} className="!py-0 !text-[10px] capitalize">
                        {d.status}
                      </Badge>
                      <div className="flex items-center gap-0.5">
                        <button
                          type="button"
                          aria-label={`Copy draft ${d.subject}`}
                          title="Copy draft"
                          onClick={() => void copyText(draftToClipboard(d), "Draft copied to clipboard.")}
                          className="rounded-full p-1.5 text-muted hover:bg-surface-2 hover:text-ink"
                        >
                          <ClipboardCopy className="h-3.5 w-3.5" />
                        </button>
                        <button
                          type="button"
                          aria-label={`Delete draft ${d.subject}`}
                          title="Delete draft"
                          onClick={() => void deleteDraft(d.id)}
                          className="rounded-full p-1.5 text-muted hover:bg-danger/10 hover:text-danger"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  </div>
                  <div className="flex items-center justify-between border-t border-line/70 px-3 py-1.5 text-[11px] text-muted">
                    <span className="mono truncate">{d.generated_by ? `generated by ${d.generated_by}` : "manual"} · {relativeTime(d.created_at)}</span>
                    <button type="button" onClick={() => setEditingDraft(d)} className="shrink-0 font-medium text-orange hover:underline">
                      Open editor
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Notes */}
        <section className="mt-5">
          <div className="mb-2 flex items-center justify-between">
            <Label htmlFor="job-notes-edit" className="!mb-0">Notes</Label>
            <span className="text-[11px] text-muted">{savingNotes ? "Saving…" : notesDirty ? "Unsaved changes" : "Saved"}</span>
          </div>
          <Textarea
            id="job-notes-edit"
            value={notesText}
            onChange={(e) => {
              setNotesText(e.target.value);
              setNotesDirty(true);
            }}
            onBlur={() => void saveNotes()}
            rows={4}
            maxLength={20000}
            placeholder="Salary range, referral, interviewers, questions to ask…"
            className="min-h-[96px] resize-y bg-surface text-[13px] leading-relaxed"
          />
        </section>

        {/* Job description */}
        {job.job_description ? (
          <section className="mt-5">
            <details className="group rounded-2xl border border-line bg-surface">
              <summary className="flex cursor-pointer list-none items-center justify-between px-3.5 py-2.5 text-[12.5px] font-semibold text-ink-2 hover:text-ink">
                <span className="inline-flex items-center gap-1.5">
                  <Briefcase className="h-3.5 w-3.5" /> Job description
                </span>
                <span className="text-[11px] font-normal text-muted group-open:hidden">Show</span>
              </summary>
              <div className="max-h-[280px] overflow-y-auto whitespace-pre-wrap border-t border-line px-3.5 py-3 text-[12.5px] leading-relaxed text-ink-2">
                {job.job_description}
              </div>
            </details>
          </section>
        ) : null}

        {/* Timeline */}
        <section className="mt-5">
          <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.12em] text-muted">
            <History className="h-3.5 w-3.5" /> Timeline
          </div>
          <form
            className="mb-3 flex gap-2"
            onSubmit={(e) => {
              void addNote(e);
            }}
          >
            <Input
              value={noteText}
              onChange={(e) => setNoteText(e.target.value)}
              placeholder="Add a note — e.g. “Recruiter call went well, next round Friday”"
              maxLength={1000}
              aria-label="Add a note to the timeline"
            />
            <Button type="submit" variant="outline" size="sm" loading={addingNote} disabled={!noteText.trim()}>
              <Plus className="h-3.5 w-3.5" /> Add
            </Button>
          </form>
          {events.length === 0 ? (
            <p className="text-[12.5px] text-muted">No activity yet. Stage changes and notes will appear here.</p>
          ) : (
            <ol className="relative space-y-2.5 border-l border-line pl-4">
              {events.map((ev) => (
                <li key={ev.id} className="relative">
                  <span className="absolute -left-[21px] top-1.5 h-2 w-2 rounded-full border-2 border-surface bg-line-strong" />
                  <div className="flex items-baseline justify-between gap-3">
                    <span className="text-[12.5px] font-medium text-ink-2">
                      {ev.type === "stage_change" || ev.type === "stage" ? (
                        <>
                          {ev.from_stage ? `${JOB_STAGE_LABEL[ev.from_stage] ?? ev.from_stage} → ` : "Set to "}
                          {ev.to_stage ? JOB_STAGE_LABEL[ev.to_stage] ?? ev.to_stage : ""}
                        </>
                      ) : ev.type === "note" ? (
                        "Note"
                      ) : (
                        ev.type.replace(/_/g, " ")
                      )}
                    </span>
                    <span className="mono shrink-0 text-[10.5px] text-muted">{relativeTime(ev.created_at)}</span>
                  </div>
                  {ev.note ? <p className="mt-0.5 whitespace-pre-wrap text-[12.5px] leading-snug text-ink-2">{ev.note}</p> : null}
                </li>
              ))}
            </ol>
          )}
        </section>
      </div>

      {/* Sticky footer */}
      <div className="flex items-center justify-between gap-2 border-t border-line bg-surface px-5 py-3">
        <div className="flex items-center gap-1.5 text-[12px] text-muted">
          <UserRound className="h-3.5 w-3.5" />
          {job.recruiter_email ? "Recruiter on file" : "No recruiter contact yet"}
        </div>
        <Button variant="ghost" size="sm" className="text-danger hover:bg-danger/10" onClick={() => setConfirmDelete(true)}>
          <Trash2 className="h-3.5 w-3.5" /> Delete
        </Button>
      </div>

      {/* Draft editor + send approval */}
      <DraftEditorModal
        draft={editingDraft}
        onClose={() => setEditingDraft(null)}
        onChanged={() => {
          void qc.invalidateQueries({ queryKey: ["drafts"] }).then(async () => {
            const fresh = await qc.fetchQuery<EmailDraft[]>({
              queryKey: ["drafts", { job_id: jobId }],
              queryFn: () => api.get<EmailDraft[]>(`/emails?job_id=${jobId}`),
            });
            // Keep the editor open with freshly saved values.
            setEditingDraft((prev) => (prev ? fresh.find((d) => d.id === prev.id) ?? prev : prev));
          });
        }}
      />

      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title={`Delete the application at ${job.company}?`}
        description="The application, its timeline, resume attachment and drafts are permanently removed. Linked tasks stay in your task list."
        confirmLabel="Delete application"
        loading={deleting}
        onConfirm={() => void removeJob()}
      />
    </>
  );
}

export function JobDetailSheet({ jobId, onClose, onDeleted }: { jobId: string | null; onClose: () => void; onDeleted?: () => void }) {
  return (
    <Sheet open={!!jobId} onOpenChange={(open) => (open ? undefined : onClose())} ariaLabel="Job application details">
      {jobId ? <JobDetailInner key={jobId} jobId={jobId} onClose={onClose} onDeleted={onDeleted} /> : null}
    </Sheet>
  );
}
