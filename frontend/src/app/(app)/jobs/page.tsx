/**
 * Job Applications page (/jobs): a board with one column per stage, plus everything needed for one application.
 *
 * - AddJobDialog: new application, optionally filled in from a pasted job description.
 * - JobSheet: side sheet for one application (details, stage, documents, email drafts, timeline).
 * - DraftCard: edit one email draft and send it through Gmail.
 *
 * Key rule: an email is only sent after the user confirms it in a separate dialog. The API checks this too.
 */
"use client";

import * as React from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { addDays, format } from "date-fns";
import { toast } from "sonner";
import {
  ArrowRight,
  BriefcaseBusiness,
  Building2,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileText,
  History,
  Mail,
  MapPin,
  Plus,
  Save,
  Search,
  Send,
  Sparkles,
  StickyNote,
  Trash2,
  TriangleAlert,
  X,
} from "lucide-react";
import { api, errorMessage } from "@/lib/api";
import { useDrafts, useGmailStatus, useJob, useJobs, useRefreshTasks } from "@/lib/hooks";
import { useTrashedToast } from "@/lib/trash";
import { useSelection } from "@/lib/use-selection";
import type { Attachment, EmailDraft, JDExtract, JobApplication } from "@/lib/types";
import {
  cn,
  formatDueShort,
  fromDateTimeLocal,
  humanizeAction,
  relativeTime,
  toDateTimeLocal,
} from "@/lib/utils";
import {
  DRAFT_PURPOSES,
  DRAFT_TONES,
  JOB_STAGES,
  JOB_STAGE_LABEL,
  JOB_STAGE_TONE,
  type JobStageMeta,
} from "@/lib/constants";
import { Badge, Button, EmptyState, ErrorState, Field, Input, Label, Select, Skeleton, Textarea } from "@/components/ui";
import { DocumentLibrary, documentKinds, documentLabel, useDocumentLibrary, type DocumentSelection } from "@/components/document-library";
import { JobDocuments } from "@/components/job-documents";
import { ConfirmDialog, Modal, Sheet } from "@/components/ui/overlays";
import { BULK_SELECT_CLASS, BulkBar, BulkButton, SelectAllBar, SelectBox } from "@/components/selection";

/** Coloured label for a stage. An unknown stage still gets a readable name. */
function StageBadge({ stage }: { stage: string }) {
  const tone = (JOB_STAGE_TONE[stage] ?? "slate") as JobStageMeta["tone"];
  return <Badge tone={tone}>{JOB_STAGE_LABEL[stage] ?? humanizeAction(stage)}</Badge>;
}

/** Trims a form value. Empty becomes null, which the API stores as "not set". */
function clean(v: string): string | null {
  const t = v.trim();
  return t ? t : null;
}

// ---------------------------------------------------------------------------
// Add job dialog with optional JD parse
// ---------------------------------------------------------------------------

// All values are strings, because they are bound to inputs. submit() turns them into what the API expects.
const EMPTY_JOB = {
  company: "", role: "", stage: "to_apply", location: "", recruiter_name: "", recruiter_email: "",
  application_link: "", job_description: "", notes: "", follow_up_at: "", interview_at: "", applied_at: "",
};

type JobForm = typeof EMPTY_JOB;

/** Dialog for a new application. Calls onCreated with the saved job; the page then closes the dialog and opens the job. */
function AddJobDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onCreated: (job: JobApplication) => void;
}) {
  // The user's document library is only loaded while the dialog is open.
  const library = useDocumentLibrary(open);
  // Default resume and cover letter, plus what the user changed here. null means "none on purpose".
  const [overrides, setOverrides] = React.useState<DocumentSelection>({});
  const selection = { ...library.data?.defaults, ...overrides };
  const [form, setForm] = React.useState<JobForm>(EMPTY_JOB);
  const [jdText, setJdText] = React.useState("");
  const [parsing, setParsing] = React.useState(false);
  // Set after a successful parse. It is shown to the user, and submit() also uses it to record where the job came from.
  const [parseNote, setParseNote] = React.useState<string | null>(null);
  const [saving, setSaving] = React.useState(false);
  const [showJd, setShowJd] = React.useState(false);

  // The dialog stays mounted, so clear the last entry every time it opens.
  React.useEffect(() => {
    if (open) {
      setForm(EMPTY_JOB);
      setOverrides({});
      setJdText("");
      setParseNote(null);
      setShowJd(false);
      setParsing(false);
      setSaving(false);
    }
  }, [open]);

  const set = <K extends keyof JobForm>(key: K, value: JobForm[K]) => setForm((f) => ({ ...f, [key]: value }));

  /**
   * Sends the pasted text to the API, which reads it with AI or, if that fails, with built-in rules.
   * Only fills the form; nothing is saved.
   */
  async function parseJd() {
    if (jdText.trim().length < 20 || parsing) return;
    setParsing(true);
    setParseNote(null);
    try {
      const parsed = await api.post<JDExtract>("/jobs/parse-jd", { text: jdText.trim() });
      setForm((f) => ({
        ...f,
        // Facts found in the text replace what is in the form...
        company: parsed.company || f.company,
        role: parsed.role || f.role,
        location: parsed.location || f.location,
        recruiter_name: parsed.recruiter_name || f.recruiter_name,
        recruiter_email: parsed.recruiter_email || f.recruiter_email,
        application_link: parsed.application_link || f.application_link,
        // ...but a description, notes or date the user already entered is kept.
        job_description: f.job_description || jdText,
        notes: f.notes || [parsed.summary, parsed.skills?.length ? `Skills: ${parsed.skills.join(", ")}` : "", parsed.notes].filter(Boolean).join("\n\n"),
        follow_up_at: f.follow_up_at || (parsed.suggested_follow_up_days ? format(addDays(new Date(), parsed.suggested_follow_up_days), "yyyy-MM-dd'T'HH:mm") : ""),
      }));
      setParseNote(
        `Parsed with ${parsed.provider === "rules" ? "built-in rules" : parsed.provider}. Review every field before saving.` +
          (parsed.suggested_follow_up_days ? ` Suggested follow-up: ${parsed.suggested_follow_up_days} days.` : ""),
      );
      toast.success("Job description parsed. Check the autofilled fields.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setParsing(false);
    }
  }

  /** Saves the application. The API copies the chosen library documents to it and sets its reminders. */
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!form.company.trim() || !form.role.trim() || saving) return;
    if (form.recruiter_email.trim() && !/^\S+@\S+\.\S+$/.test(form.recruiter_email.trim())) {
      toast.error("Recruiter email doesn't look like a valid address.");
      return;
    }
    setSaving(true);
    try {
      // original_text keeps the pasted text as it was, even if the description is edited later.
      const payload: Record<string, unknown> = {
        document_selection: selection,
        company: form.company.trim(),
        role: form.role.trim(),
        stage: form.stage,
        location: clean(form.location),
        recruiter_name: clean(form.recruiter_name),
        recruiter_email: clean(form.recruiter_email),
        application_link: clean(form.application_link),
        job_description: form.job_description || jdText || null,
        original_text: jdText || form.job_description || null,
        notes: clean(form.notes),
        source: parseNote ? "jd_parse" : "manual",
      };
      // The date inputs hold local time without a zone. Convert to UTC, and leave out dates that are empty or invalid.
      const follow = fromDateTimeLocal(form.follow_up_at);
      const interview = fromDateTimeLocal(form.interview_at);
      const applied = fromDateTimeLocal(form.applied_at);
      if (follow) payload.follow_up_at = follow;
      if (interview) payload.interview_at = interview;
      if (applied) payload.applied_at = applied;
      // Past "To Apply" without a date: assume it was sent now.
      if (!applied && form.stage !== "to_apply") payload.applied_at = new Date().toISOString();
      const job = await api.post<JobApplication>("/jobs", payload);
      toast.success(`${job.company} added to your pipeline.`);
      onCreated(job);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      eyebrow="Job application"
      title="Add an opportunity"
      description="Paste a job description to autofill the details, or enter them yourself."
      className="!w-[760px]"
    >
      <form onSubmit={submit} className="space-y-4">
        {/* Optional: paste a job description and let it fill in the form */}
        <div className="rounded-xl border border-line bg-surface-2/45 p-3">
          <div className="mb-2 flex items-center justify-between gap-2">
            <div>
              <div className="text-[12.5px] font-semibold text-ink">Parse a job description</div>
              <div className="text-[11.5px] text-muted">Optional. Local Ollama is used when available; the built-in parser is the fallback.</div>
            </div>
            <Badge tone="aster"><Sparkles className="h-3 w-3" /> AI-assisted</Badge>
          </div>
          <Textarea
            value={jdText}
            onChange={(e) => setJdText(e.target.value)}
            rows={3}
            placeholder="Paste the full job description, recruiter name and application details here…"
            aria-label="Job description text to parse"
            className="min-h-[80px] resize-y bg-surface text-[13px]"
          />
          <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
            <span className="text-[11px] text-muted">Nothing is saved until you press Add application.</span>
            <Button type="button" variant="primary" size="sm" loading={parsing} disabled={jdText.trim().length < 20} onClick={() => void parseJd()}>
              <Sparkles className="h-3.5 w-3.5" /> {parsing ? "Reading the role…" : "Parse & autofill"}
            </Button>
          </div>
          {parseNote ? <p className="mt-2 rounded-lg border border-pine/25 bg-pine-soft/45 px-2.5 py-1.5 text-[11.5px] leading-snug text-pine">{parseNote}</p> : null}
        </div>

        {/* Main fields */}
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Company" htmlFor="job-company" hint="Required">
            <Input id="job-company" value={form.company} onChange={(e) => set("company", e.target.value)} placeholder="Acme Robotics" maxLength={200} required />
          </Field>
          <Field label="Role" htmlFor="job-role" hint="Required">
            <Input id="job-role" value={form.role} onChange={(e) => set("role", e.target.value)} placeholder="Senior Backend Engineer" maxLength={200} required />
          </Field>
          <Field label="Stage" htmlFor="job-stage">
            <Select id="job-stage" value={form.stage} onChange={(e) => set("stage", e.target.value)}>
              {JOB_STAGES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
            </Select>
          </Field>
          <Field label="Location" htmlFor="job-location">
            <Input id="job-location" value={form.location} onChange={(e) => set("location", e.target.value)} placeholder="Bengaluru · Hybrid" maxLength={160} />
          </Field>
          <Field label="Recruiter name" htmlFor="job-recruiter">
            <Input id="job-recruiter" value={form.recruiter_name} onChange={(e) => set("recruiter_name", e.target.value)} placeholder="Priya Sharma" maxLength={160} />
          </Field>
          <Field label="Recruiter email" htmlFor="job-recruiter-email">
            <Input id="job-recruiter-email" type="email" value={form.recruiter_email} onChange={(e) => set("recruiter_email", e.target.value)} placeholder="priya@acme.example" />
          </Field>
          <Field label="Application link" htmlFor="job-link">
            <Input id="job-link" value={form.application_link} onChange={(e) => set("application_link", e.target.value)} placeholder="https://…" />
          </Field>
          <Field label="Follow-up date" htmlFor="job-followup" hint="Reminders are persisted and shown in-app.">
            <Input id="job-followup" type="datetime-local" value={form.follow_up_at} onChange={(e) => set("follow_up_at", e.target.value)} />
          </Field>
          <Field label="Applied on" htmlFor="job-applied" hint="Defaults to now when you start beyond To Apply.">
            <Input id="job-applied" type="datetime-local" value={form.applied_at} onChange={(e) => set("applied_at", e.target.value)} />
          </Field>
          <Field label="Interview at" htmlFor="job-interview">
            <Input id="job-interview" type="datetime-local" value={form.interview_at} onChange={(e) => set("interview_at", e.target.value)} />
          </Field>
        </div>
        {/* Full description, closed by default to keep the dialog short */}
        <div>
          <button type="button" onClick={() => setShowJd((v) => !v)} className="text-[12px] font-medium text-muted underline-offset-4 hover:text-orange hover:underline">
            {showJd ? "Hide full job description" : "Paste / review full job description manually"}
          </button>
          {showJd ? (
            <Textarea value={form.job_description} onChange={(e) => set("job_description", e.target.value)} rows={5} placeholder="Full job description…" className="mt-2 text-[13px]" aria-label="Full job description" />
          ) : null}
        </div>
        {/* Which library documents to copy to this application */}
        <fieldset className="rounded-xl border border-line p-3">
          <legend className="px-1 text-sm font-semibold">Application documents</legend>
          {library.isError && <ErrorState message={errorMessage(library.error)} onRetry={() => void library.refetch()} />}
          <div className="grid gap-3 sm:grid-cols-2">
            {documentKinds.map((kind) => <label key={kind} className="text-xs font-medium">{documentLabel[kind]}
              <Select disabled={!library.isSuccess} value={selection[kind] ?? ""} onChange={(e) => setOverrides((s) => ({ ...s, [kind]: e.target.value || null }))}>
                <option value="">No {documentLabel[kind].toLowerCase()}</option>
                {library.data?.items?.filter((f) => f.kind === "library_" + kind).map((f) => <option value={f.id} key={f.id}>{f.filename}</option>)}
              </Select>
            </label>)}
          </div>
        </fieldset>
        <Field label="Notes" htmlFor="job-notes" hint="Context, contacts, salary range, anything worth remembering.">
          <Textarea id="job-notes" value={form.notes} onChange={(e) => set("notes", e.target.value)} rows={2} placeholder="Optional notes…" maxLength={20000} />
        </Field>
        <div className="flex justify-end gap-2 border-t border-line pt-3">
          <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button type="submit" variant="signal" size="sm" loading={saving} disabled={!form.company.trim() || !form.role.trim() || !library.isSuccess}>
            <Plus className="h-3.5 w-3.5" /> Add application
          </Button>
        </div>
      </form>
    </Modal>
  );
}

// ---------------------------------------------------------------------------
// Draft editor with explicit send confirmation
// ---------------------------------------------------------------------------

/**
 * One email draft: edit, save, discard, and send after a separate confirmation.
 * A draft that was sent or discarded is shown read-only. onChanged reloads the job and its drafts.
 */
function DraftCard({
  draft,
  gmail,
  onChanged,
}: {
  draft: EmailDraft;
  gmail: { configured: boolean; connected: boolean; email: string | null; can_connect: boolean } | undefined;
  onChanged: () => Promise<void>;
}) {
  const [to, setTo] = React.useState(draft.to_email ?? "");
  const [subject, setSubject] = React.useState(draft.subject ?? "");
  const [body, setBody] = React.useState(draft.body ?? "");
  const [saving, setSaving] = React.useState(false);
  const [sendOpen, setSendOpen] = React.useState(false);
  // The job's files are only needed in the send dialog. Same cache key as JobDocuments, so new uploads show up here.
  const files = useQuery({
    queryKey: ["job", draft.job_application_id, "documents"],
    queryFn: () => api.get<Attachment[]>(`/jobs/${draft.job_application_id}/attachments`),
    enabled: sendOpen && !!draft.job_application_id,
  });
  // null = the user has not touched the checkboxes, so use the default: for an application email, the first file
  // of each kind (cover letter, resume); for other emails, no files.
  const [chosen, setChosen] = React.useState<string[] | null>(null);
  const defaultFiles = documentKinds.flatMap((kind) => files.data?.find((f) => f.kind === kind)?.id ?? []);
  const attachmentIds = chosen ?? (draft.purpose === "application" ? defaultFiles : []);
  const [sending, setSending] = React.useState(false);
  const [markTaskDone, setMarkTaskDone] = React.useState(true);
  const [discarding, setDiscarding] = React.useState(false);

  // Reload the fields only when the draft was saved on the server. A normal refetch must not wipe unsaved typing.
  React.useEffect(() => {
    setTo(draft.to_email ?? "");
    setSubject(draft.subject ?? "");
    setBody(draft.body ?? "");
  }, [draft.id, draft.updated_at]);

  const isDraft = draft.status === "draft";
  const canSend = Boolean(isDraft && gmail?.configured && gmail?.connected && to.trim());

  async function save() {
    if (saving) return;
    if (!to.trim() || !subject.trim() || !body.trim()) {
      toast.error("Add a recipient, subject and body before saving.");
      return;
    }
    setSaving(true);
    try {
      await api.patch<EmailDraft>(`/emails/${draft.id}`, { to_email: to.trim(), subject: subject.trim(), body });
      toast.success("Draft saved.");
      await onChanged();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  /** Discards the draft on the server. There is no question first. */
  async function discard() {
    setDiscarding(true);
    try {
      await api.del(`/emails/${draft.id}`);
      toast.success("Draft discarded.");
      await onChanged();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDiscarding(false);
    }
  }

  /**
   * Really sends the email. Only called from the confirmation dialog.
   * Saves first, because the server sends its stored copy: this way what goes out is what the user just reviewed.
   */
  async function sendNow() {
    if (sending) return;
    setSending(true);
    try {
      await api.patch<EmailDraft>(`/emails/${draft.id}`, { to_email: to.trim(), subject: subject.trim(), body });
      await api.post<EmailDraft>(`/emails/${draft.id}/send`, { confirm: true, mark_task_done: markTaskDone, attachment_ids: attachmentIds });
      toast.success(`Sent to ${to.trim()}.`);
      setSendOpen(false);
      await onChanged();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setSending(false);
    }
  }

  const purposeLabel = DRAFT_PURPOSES.find((p) => p.value === draft.purpose)?.label ?? humanizeAction(draft.purpose ?? "Email");
  return (
    <article className="rounded-xl border border-line bg-surface p-3.5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge tone={draft.status === "sent" ? "pine" : draft.status === "discarded" ? "slate" : "aster"}>{humanizeAction(draft.status)}</Badge>
            <span className="text-[11.5px] text-muted">{purposeLabel} · {relativeTime(draft.created_at)}</span>
          </div>
          {draft.provider ? <div className="mt-1 text-[10.5px] text-muted">Written with <span className="mono">{draft.provider === "rules" || draft.generated_by === "rules" ? "built-in rules" : draft.provider}</span> · grounded in this job's saved details.</div> : null}
        </div>
        {isDraft ? (
          <button type="button" onClick={() => void discard()} disabled={discarding} aria-label="Discard draft" className="rounded-full p-1.5 text-muted hover:bg-danger/10 hover:text-danger disabled:opacity-50">
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        ) : null}
      </div>
      {/* Editable fields */}
      <div className="mt-3 space-y-2">
        <Field label="To" htmlFor={`draft-to-${draft.id}`}>
          <Input id={`draft-to-${draft.id}`} type="email" value={to} onChange={(e) => setTo(e.target.value)} disabled={!isDraft} placeholder="recruiter@company.com" />
        </Field>
        <Field label="Subject" htmlFor={`draft-subject-${draft.id}`}>
          <Input id={`draft-subject-${draft.id}`} value={subject} onChange={(e) => setSubject(e.target.value)} disabled={!isDraft} maxLength={400} />
        </Field>
        <Field label="Body" htmlFor={`draft-body-${draft.id}`}>
          <Textarea id={`draft-body-${draft.id}`} value={body} onChange={(e) => setBody(e.target.value)} disabled={!isDraft} rows={9} className="text-[13px] leading-relaxed" />
        </Field>
      </div>
      {draft.status === "sent" ? (
        <p className="mt-2 flex items-center gap-1.5 text-[11.5px] text-pine"><CheckCircle2 className="h-3.5 w-3.5" /> Sent {relativeTime(draft.sent_at)} via Gmail.</p>
      ) : null}
      {draft.error ? <p className="mt-2 text-[11.5px] text-danger">{draft.error}</p> : null}
      {/* Actions. "Review & send" only opens the dialog, and starts again from the default attachments. */}
      {isDraft ? (
        <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-3">
          <Button variant="outline" size="sm" loading={saving} onClick={() => void save()}><Save className="h-3.5 w-3.5" /> Save draft</Button>
          <Button variant="signal" size="sm" disabled={!to.trim() || !subject.trim() || !body.trim()} onClick={() => { setChosen(null); setSendOpen(true); }}>
            <Send className="h-3.5 w-3.5" /> Review &amp; send…
          </Button>
          <span className="text-[11px] text-muted">Nothing sends until you confirm in the next step.</span>
        </div>
      ) : null}

      {/* Confirmation dialog. It cannot be closed while the email is being sent. */}
      <Modal
        open={sendOpen}
        onOpenChange={(v) => { if (!sending) setSendOpen(v); }}
        eyebrow="Explicit approval"
        title="Send this email?"
        description="This is a separate, deliberate confirmation. Review exactly what will go out."
        footer={
          <>
            <Button variant="outline" size="sm" disabled={sending} onClick={() => setSendOpen(false)}>Cancel</Button>
            <Button variant="signal" size="sm" loading={sending} disabled={!canSend || (!!draft.job_application_id && !files.isSuccess)} onClick={() => void sendNow()}>
              <Send className="h-3.5 w-3.5" /> Send now
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          {/* Gmail state: not set up on the server, not connected by this user, or ready */}
          {!gmail?.configured ? (
            <div className="rounded-xl border border-amber/35 bg-amber-soft/60 p-3 text-[12.5px] leading-relaxed text-amber">
              <p className="flex items-center gap-1.5 font-medium"><TriangleAlert className="h-4 w-4" /> Gmail sending is not configured</p>
              <p className="mt-1">TaskPilot never sends without Gmail OAuth. Copy this draft into your email client, or add Google OAuth credentials and connect Gmail in Settings.</p>
              <Link href="/settings" className="mt-2 inline-block font-medium underline underline-offset-4">Open Settings → Gmail</Link>
            </div>
          ) : !gmail.connected ? (
            <div className="rounded-xl border border-amber/35 bg-amber-soft/60 p-3 text-[12.5px] leading-relaxed text-amber">
              <p className="flex items-center gap-1.5 font-medium"><TriangleAlert className="h-4 w-4" /> Gmail is not connected</p>
              <p className="mt-1">Connect your Google account in Settings before sending from TaskPilot.</p>
              <Link href="/settings" className="mt-2 inline-block font-medium underline underline-offset-4">Open Settings → Gmail</Link>
            </div>
          ) : (
            <div className="rounded-xl border border-pine/25 bg-pine-soft/50 p-3 text-[12.5px] text-pine">
              Sending from <span className="mono">{gmail.email || "your connected Gmail account"}</span>.
            </div>
          )}
          {/* Preview. Text between ** is shown bold, as it will be in the email. Built from elements, never as raw HTML. */}
          <div className="rounded-xl border border-line bg-surface-2/50 p-3.5">
            <div className="grid grid-cols-[52px_minmax(0,1fr)] gap-x-2 gap-y-1.5 text-[13px]">
              <span className="eyebrow !text-[9.5px] pt-0.5">To</span><span className="break-all font-medium text-ink">{to || "—"}</span>
              <span className="eyebrow !text-[9.5px] pt-0.5">Subject</span><span className="font-medium text-ink">{subject || "—"}</span>
            </div>
            <div className="mt-3 max-h-[220px] overflow-y-auto whitespace-pre-wrap border-t border-line pt-3 text-[13px] leading-relaxed text-ink-2">{body.split(/(\*\*[^*\n]+\*\*)/g).map((part, index) =>
              index % 2 ? <strong key={index}>{part.slice(2, -2)}</strong> : part
            )}</div>
          </div>
          {/* Files to attach. Sending waits until this list has loaded. */}
          {draft.job_application_id && <fieldset className="space-y-1 rounded-xl border border-line p-3">
            <legend className="px-1 text-sm font-semibold">Attachments to send</legend>
            {files.isError ? <ErrorState message={errorMessage(files.error)} onRetry={() => void files.refetch()} /> :
              files.isPending ? <p>Loading files?</p> : files.data?.length ? files.data.map((f) => (
                <label key={f.id} className="flex items-center gap-2 text-sm">
                  <input type="checkbox" disabled={sending} checked={attachmentIds.includes(f.id)}
                    onChange={(e) => setChosen(e.target.checked ? [...attachmentIds, f.id] : attachmentIds.filter((id) => id !== f.id))} /> {f.filename}
                </label>
              )) : <p className="text-sm text-muted">No application files.</p>}
          </fieldset>}
          {draft.task_id ? (
            <label className="flex items-center gap-2 text-[12.5px] text-ink-2">
              <input type="checkbox" checked={markTaskDone} onChange={(e) => setMarkTaskDone(e.target.checked)} className="h-3.5 w-3.5 accent-[var(--orange)]" />
              Mark the linked task done after sending
            </label>
          ) : null}
        </div>
      </Modal>
    </article>
  );
}

// ---------------------------------------------------------------------------
// Job detail sheet
// ---------------------------------------------------------------------------

/**
 * Side sheet for one application. jobId null means closed.
 * The parts that change data reload the job afterwards, so the timeline and the board stay correct.
 */
function JobSheet({ jobId, onClose }: { jobId: string | null; onClose: () => void }) {
  const qc = useQueryClient();
  const refreshTasks = useRefreshTasks();
  const jobQuery = useJob(jobId);
  const draftsQuery = useDrafts(jobId ? { job_id: jobId } : {});
  const gmail = useGmailStatus();
  const job = jobQuery.data;
  // Form values. They are copied from the job once (see the effect below) and then belong to the user.
  const [stage, setStage] = React.useState("");
  const [stageNote, setStageNote] = React.useState("");
  const [moving, setMoving] = React.useState(false);
  const [note, setNote] = React.useState("");
  const [addingNote, setAddingNote] = React.useState(false);
  const [section, setSection] = React.useState("Overview");
  const [purpose, setPurpose] = React.useState("follow_up");
  const [tone, setTone] = React.useState("professional");
  const [instructions, setInstructions] = React.useState("");
  const [generating, setGenerating] = React.useState(false);
  const [confirmDelete, setConfirmDelete] = React.useState(false);
  const [deleting, setDeleting] = React.useState(false);
  const [details, setDetails] = React.useState({
    location: "", recruiter_name: "", recruiter_email: "", application_link: "", follow_up_at: "", interview_at: "", job_description: "", notes: "",
  });
  const [savingDetails, setSavingDetails] = React.useState(false);
  const [showDescription, setShowDescription] = React.useState(true);
  // Id of the job the form was filled from.
  const loadedJobId = React.useRef<string | null>(null);

  // Fill the form when another job is opened. Skipped when the same job is only refetched,
  // for example after adding a note, so unsaved edits are not lost.
  React.useEffect(() => {
    if (!job || loadedJobId.current === job.id) return;
    loadedJobId.current = job.id;
    setSection("Overview");
    setStage(job.stage);
    setStageNote("");
    setNote("");
    // Suggest the kind of email that fits the current stage.
    setPurpose(job.stage === "applied" || job.stage === "follow_up_required" ? "follow_up" : job.stage === "interview_completed" ? "thank_you" : job.stage === "interview_scheduled" ? "interview_confirmation" : job.stage === "offer_received" ? "negotiation" : "application");
    setTone("professional");
    setInstructions("");
    setDetails({
      location: job.location ?? "",
      recruiter_name: job.recruiter_name ?? "",
      recruiter_email: job.recruiter_email ?? "",
      application_link: job.application_link ?? "",
      follow_up_at: toDateTimeLocal(job.follow_up_at),
      interview_at: toDateTimeLocal(job.interview_at),
      job_description: job.job_description ?? "",
      notes: job.notes ?? "",
    });
  }, [job]);

  /** Reloads this job (with its documents), the board, its drafts and the dashboard. */
  async function refreshJob() {
    if (!jobId) return;
    await Promise.all([
      qc.invalidateQueries({ queryKey: ["job", jobId] }),
      qc.invalidateQueries({ queryKey: ["jobs"] }),
      qc.invalidateQueries({ queryKey: ["drafts", { job_id: jobId }] }),
      qc.invalidateQueries({ queryKey: ["dashboard"] }),
    ]);
  }

  /** Moves the job to the chosen stage. The API records it in the timeline and updates the reminders. */
  async function moveStage() {
    if (!job || !stage || stage === job.stage || moving) return;
    setMoving(true);
    try {
      await api.post<JobApplication>(`/jobs/${job.id}/stage`, { stage, note: clean(stageNote) });
      toast.success(`Moved to ${JOB_STAGE_LABEL[stage] ?? humanizeAction(stage)}.`);
      setStageNote("");
      await refreshJob();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setMoving(false);
    }
  }

  async function addNote() {
    if (!job || !note.trim() || addingNote) return;
    setAddingNote(true);
    try {
      await api.post(`/jobs/${job.id}/notes`, { note: note.trim() });
      setNote("");
      toast.success("Note added.");
      await refreshJob();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setAddingNote(false);
    }
  }

  /** Saves the Details form. All fields are sent, so clearing one removes its value. */
  async function saveDetails() {
    if (!job || savingDetails) return;
    if (details.recruiter_email.trim() && !/^\S+@\S+\.\S+$/.test(details.recruiter_email.trim())) {
      toast.error("Recruiter email doesn't look like a valid address.");
      return;
    }
    setSavingDetails(true);
    try {
      const payload: Record<string, unknown> = {
        location: clean(details.location),
        recruiter_name: clean(details.recruiter_name),
        recruiter_email: clean(details.recruiter_email),
        application_link: clean(details.application_link),
        job_description: details.job_description || null,
        notes: clean(details.notes),
        follow_up_at: fromDateTimeLocal(details.follow_up_at),
        interview_at: fromDateTimeLocal(details.interview_at),
      };
      await api.patch<JobApplication>(`/jobs/${job.id}`, payload);
      toast.success("Application details saved.");
      await refreshJob();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setSavingDetails(false);
    }
  }

  /** Asks the API to write a draft from the saved job, resume and instructions. Only creates a draft; nothing is sent. */
  async function generateDraft() {
    if (!job || generating) return;
    setGenerating(true);
    try {
      await api.post<EmailDraft>(`/jobs/${job.id}/drafts/generate`, { purpose, tone, instructions: clean(instructions) });
      toast.success("Draft generated from this job's saved details. Review it before sending.");
      setInstructions("");
      await refreshJob();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setGenerating(false);
    }
  }

  const trashed = useTrashedToast();

  /** Moves the job to the trash and offers Undo. Tasks linked to it are kept. */
  async function deleteJob() {
    if (!job) return;
    setDeleting(true);
    try {
      await api.del(`/jobs/${job.id}`);
      trashed(`${job.company} moved to Trash.`, { job_ids: [job.id] });
      setConfirmDelete(false);
      await Promise.all([
        qc.invalidateQueries({ queryKey: ["jobs"] }),
        qc.invalidateQueries({ queryKey: ["dashboard"] }),
        qc.invalidateQueries({ queryKey: ["tasks"] }),
      ]);
      refreshTasks();
      onClose();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setDeleting(false);
    }
  }

  const drafts = draftsQuery.data ?? [];

  return (
    <Sheet open={!!jobId} onOpenChange={(v) => { if (!v) onClose(); }} ariaLabel="Job application details">
      {jobQuery.isLoading || !job ? (
        <div className="flex h-full flex-col">
          <div className="flex items-center justify-between border-b border-line px-5 py-4">
            <span className="eyebrow">Application</span>
            <button type="button" aria-label="Close job details" onClick={onClose} className="rounded-full p-1.5 text-muted hover:bg-surface-2"><X className="h-4 w-4" /></button>
          </div>
          {jobQuery.isError ? (
            <div className="p-5"><ErrorState message={errorMessage(jobQuery.error)} onRetry={() => void jobQuery.refetch()} /></div>
          ) : (
            <div className="space-y-3 p-5">{Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-10 w-full" />)}</div>
          )}
        </div>
      ) : (
        <>
          {/* Header: role, company, stage, delete and close */}
          <header className="shrink-0 border-b border-line px-5 pb-4 pt-4">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="eyebrow flex items-center gap-1.5"><BriefcaseBusiness className="h-3.5 w-3.5" /> Application workspace</div>
                <h2 className="mt-1 truncate font-display text-[26px] leading-tight tracking-[-0.015em]">{job.role}</h2>
                <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-ink-2">
                  <span className="flex items-center gap-1.5 font-medium"><Building2 className="h-3.5 w-3.5 text-muted" /> {job.company}</span>
                  {job.location ? <span className="flex items-center gap-1 text-muted"><MapPin className="h-3.5 w-3.5" /> {job.location}</span> : null}
                  <StageBadge stage={job.stage} />
                  {job.follow_up_overdue ? <Badge tone="orange"><Clock className="h-3 w-3" /> Follow-up overdue</Badge> : null}
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <button type="button" aria-label="Delete application" onClick={() => setConfirmDelete(true)} className="rounded-full p-2 text-muted hover:bg-danger/10 hover:text-danger"><Trash2 className="h-4 w-4" /></button>
                <button type="button" aria-label="Close job details" onClick={onClose} className="rounded-full p-2 text-muted hover:bg-surface-2 hover:text-ink"><X className="h-4 w-4" /></button>
              </div>
            </div>
            {job.application_link ? (
              <a href={job.application_link} target="_blank" rel="noopener noreferrer" className="mt-2 inline-flex max-w-full items-center gap-1.5 truncate text-[12px] font-medium text-orange underline-offset-4 hover:underline">
                <ExternalLink className="h-3.5 w-3.5 shrink-0" /> <span className="truncate">{job.application_link}</span>
              </a>
            ) : null}
          </header>

          {/* Section tabs */}
          <nav aria-label="Application workspace" className="flex shrink-0 gap-1 overflow-x-auto border-b border-line px-4">
            {["Overview", "Documents", "Email drafts", "Timeline"].map((item) => (
              <button type="button" key={item} aria-current={section === item ? "page" : undefined} onClick={() => setSection(item)}
                className={cn("shrink-0 border-b-2 px-2 py-3 text-xs font-semibold", section === item ? "border-orange text-orange" : "border-transparent text-muted hover:text-ink")}>
                {item}
              </button>
            ))}
          </nav>
          <div className="min-h-0 flex-1 overflow-y-auto px-5 py-5">
            <div className="space-y-6">
              {/* The other sections stay mounted and are only not shown, so typed text survives a tab change. */}
              {section === "Documents" && <>
                <JobDocuments jobId={job.id} />
                <Button variant="outline" size="sm" onClick={() => { setPurpose("application"); setSection("Email drafts"); }}>
                  <Mail className="h-4 w-4" /> Prepare application email
                </Button>
              </>}
              <section hidden={section !== "Overview"} aria-label="Move stage">
                <div className="eyebrow mb-2">Pipeline</div>
                <div className="flex flex-wrap items-end gap-2 rounded-xl border border-line bg-surface-2/45 p-3">
                  <div className="min-w-[160px] flex-1">
                    <Label htmlFor="job-move-stage">Move to stage</Label>
                    <Select id="job-move-stage" value={stage} onChange={(e) => setStage(e.target.value)}>
                      {JOB_STAGES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                    </Select>
                  </div>
                  <div className="min-w-[160px] flex-[1.4]">
                    <Label htmlFor="job-move-note">Note (optional)</Label>
                    <Input id="job-move-note" value={stageNote} onChange={(e) => setStageNote(e.target.value)} placeholder="e.g. Recruiter call booked for Tuesday" maxLength={1000} />
                  </div>
                  <Button variant="primary" size="sm" disabled={stage === job.stage} loading={moving} onClick={() => void moveStage()}>
                    <ArrowRight className="h-3.5 w-3.5" /> Move stage
                  </Button>
                </div>
                <div className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-4">
                  {JOB_STAGES.map((s) => {
                    const active = s.value === job.stage;
                    return (
                      <div key={s.value} className={cn("flex items-center gap-2 rounded-lg px-2 py-1 text-[11.5px]", active ? "bg-surface-2 font-medium text-ink" : "text-muted")}>
                        <span className={cn("h-1.5 w-1.5 rounded-full", active ? "bg-orange" : "bg-line-strong")} />
                        {s.label}
                      </div>
                    );
                  })}
                </div>
              </section>

              {/* Editable details */}
              <section hidden={section !== "Overview"} aria-label="Application details">
                <div className="mb-2 eyebrow">Details</div>
                <div className="grid gap-3 sm:grid-cols-2">
                  <Field label="Location" htmlFor="jd-location"><Input id="jd-location" value={details.location} onChange={(e) => setDetails((d) => ({ ...d, location: e.target.value }))} /></Field>
                  <Field label="Recruiter name" htmlFor="jd-recruiter"><Input id="jd-recruiter" value={details.recruiter_name} onChange={(e) => setDetails((d) => ({ ...d, recruiter_name: e.target.value }))} /></Field>
                  <Field label="Recruiter email" htmlFor="jd-remail"><Input id="jd-remail" type="email" value={details.recruiter_email} onChange={(e) => setDetails((d) => ({ ...d, recruiter_email: e.target.value }))} /></Field>
                  <Field label="Application link" htmlFor="jd-link"><Input id="jd-link" value={details.application_link} onChange={(e) => setDetails((d) => ({ ...d, application_link: e.target.value }))} /></Field>
                  <Field label="Follow-up at" htmlFor="jd-followup"><Input id="jd-followup" type="datetime-local" value={details.follow_up_at} onChange={(e) => setDetails((d) => ({ ...d, follow_up_at: e.target.value }))} /></Field>
                  <Field label="Interview at" htmlFor="jd-interview"><Input id="jd-interview" type="datetime-local" value={details.interview_at} onChange={(e) => setDetails((d) => ({ ...d, interview_at: e.target.value }))} /></Field>
                </div>
                <div className="mt-3 grid gap-3">
                  <Field label="Notes" htmlFor="jd-notes"><Textarea id="jd-notes" value={details.notes} onChange={(e) => setDetails((d) => ({ ...d, notes: e.target.value }))} rows={3} placeholder="Context, salary range, contacts…" /></Field>
                  <div>
                    <button type="button" onClick={() => setShowDescription((v) => !v)} className="mb-1.5 text-[12px] font-medium text-muted underline-offset-4 hover:text-orange hover:underline">
                      {showDescription ? "Hide job description" : "Show job description"}
                    </button>
                    {showDescription ? (
                      <Textarea value={details.job_description} onChange={(e) => setDetails((d) => ({ ...d, job_description: e.target.value }))} rows={6} placeholder="Full job description…" aria-label="Job description" className="text-[12.5px] leading-relaxed" />
                    ) : null}
                  </div>
                </div>
                {/* The text the job was first created from, for reference */}
                {job.original_text && <details className="mt-3 rounded-xl border border-line px-3 py-2">
                  <summary className="cursor-pointer text-sm font-medium">Context</summary>
                  <div className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap break-words text-sm text-ink-2">{job.original_text}</div>
                </details>}
                <div className="mt-3 flex justify-end">
                  <Button variant="outline" size="sm" loading={savingDetails} onClick={() => void saveDetails()}><Save className="h-3.5 w-3.5" /> Save details</Button>
                </div>
              </section>

              {/* Email drafts: options for a new one, then the existing ones */}
              <section hidden={section !== "Email drafts"} aria-label="Email drafts">
                <div className="mb-2 flex flex-wrap items-end justify-between gap-2">
                  <div><div className="eyebrow">Grounded drafts</div><h3 className="mt-0.5 font-display text-[21px] tracking-tight">Emails for this role</h3></div>
                  <span className="mono text-[10px] uppercase tracking-[0.12em] text-muted">{drafts.length} draft{drafts.length === 1 ? "" : "s"}</span>
                </div>
                <div className="rounded-xl border border-line bg-surface-2/45 p-3">
                  <div className="grid gap-2 sm:grid-cols-2">
                    <div><Label htmlFor="draft-purpose">Purpose</Label><Select id="draft-purpose" value={purpose} onChange={(e) => setPurpose(e.target.value)}>{DRAFT_PURPOSES.map((p) => <option key={p.value} value={p.value}>{p.label}</option>)}</Select></div>
                    <div><Label htmlFor="draft-tone">Tone</Label><Select id="draft-tone" value={tone} onChange={(e) => setTone(e.target.value)}>{DRAFT_TONES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}</Select></div>
                  </div>
                  <div className="mt-2"><Label htmlFor="draft-instructions">Extra instructions (optional)</Label><Input id="draft-instructions" value={instructions} onChange={(e) => setInstructions(e.target.value)} placeholder="e.g. Mention my notice period and available start dates" maxLength={2000} /></div>
                  <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2">
                    <p className="max-w-sm text-[11.5px] leading-snug text-muted">{purpose === "application" ? (job.resume ? `Uses the saved job description and ${job.resume.filename}. Check figures before sending.` : "Add a resume in Documents to include measurable results.") : "Uses saved application details."}</p>
                    <Button variant="signal" size="sm" loading={generating} onClick={() => void generateDraft()}><Sparkles className="h-3.5 w-3.5" /> {generating ? "Writing from job facts…" : "Generate draft"}</Button>
                  </div>
                </div>
                {draftsQuery.isLoading ? (
                  <div className="mt-3 space-y-2"><Skeleton className="h-28 w-full rounded-xl" /><Skeleton className="h-28 w-full rounded-xl" /></div>
                ) : drafts.length === 0 ? (
                  <p className="mt-3 text-center text-[12.5px] text-muted">No drafts yet. Pick a purpose and generate one.</p>
                ) : (
                  <div className="mt-3 space-y-3">
                    {drafts.map((d) => <DraftCard key={d.id} draft={d} gmail={gmail.data} onChanged={async () => { await refreshJob(); refreshTasks(); }} />)}
                  </div>
                )}
              </section>

              <section hidden={section !== "Timeline"} aria-label="Add a note">
                <div className="mb-2 eyebrow">Add a note</div>
                <div className="flex items-start gap-2">
                  <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} placeholder="What happened? A call, feedback, a next step…" aria-label="New note" />
                  <Button variant="outline" size="sm" loading={addingNote} disabled={!note.trim()} onClick={() => void addNote()}><StickyNote className="h-3.5 w-3.5" /> Add</Button>
                </div>
              </section>

              <section hidden={section !== "Timeline"} aria-label="Application activity">
                <div className="mb-2 flex items-center gap-1.5 eyebrow"><History className="h-3.5 w-3.5" /> Activity</div>
                {job.events.length === 0 ? (
                  <p className="text-[12.5px] text-muted">No activity recorded yet.</p>
                ) : (
                  <ol className="ml-1 space-y-0 border-l border-line pl-4">
                    {job.events.map((ev) => (
                      <li key={ev.id} className="relative pb-3.5 last:pb-0">
                        <span className="absolute -left-[21px] top-1 h-2.5 w-2.5 rounded-full border-2 border-surface bg-line-strong" />
                        <div className="flex flex-wrap items-baseline justify-between gap-2">
                          <span className="text-[12.5px] font-medium text-ink">{humanizeAction(ev.type)}{ev.from_stage || ev.to_stage ? ` · ${JOB_STAGE_LABEL[ev.from_stage ?? ""] ?? "—"} → ${JOB_STAGE_LABEL[ev.to_stage ?? ""] ?? "—"}` : ""}</span>
                          <span className="mono text-[10.5px] text-muted">{relativeTime(ev.created_at)}</span>
                        </div>
                        {ev.note ? <p className="mt-0.5 whitespace-pre-wrap text-[12.5px] leading-snug text-muted">{ev.note}</p> : null}
                      </li>
                    ))}
                  </ol>
                )}
              </section>

              <section className="rounded-xl border border-line bg-surface-2/35 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2 text-[12px] text-muted">
                  <span>Created {formatDueShort(job.created_at)} · Updated {relativeTime(job.updated_at)} · {job.linked_tasks_count} linked task{job.linked_tasks_count === 1 ? "" : "s"}</span>
                  <Link href="/settings" className="font-medium text-muted underline-offset-4 hover:text-orange hover:underline">Gmail settings</Link>
                </div>
              </section>
            </div>
          </div>
        </>
      )}

      {/* Delete question */}
      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title="Move this application to Trash?"
        description={<><span className="font-medium text-ink">{job?.company} — {job?.role}</span>, its stage history, documents and drafts will move to Trash. You can restore it for 30 days. Linked tasks stay in your task list.</>}
        confirmLabel="Move to Trash"
        loading={deleting}
        onConfirm={deleteJob}
      />
    </Sheet>
  );
}

// ---------------------------------------------------------------------------
// Pipeline page
// ---------------------------------------------------------------------------

/** The page itself: header numbers, document library, search, the stage board and bulk actions. */
export default function JobsPage() {
  const qc = useQueryClient();
  // The input updates at once; the request uses the debounced copy, 250 ms after the last key.
  const [search, setSearch] = React.useState("");
  const [debounced, setDebounced] = React.useState("");
  const [activeOnly, setActiveOnly] = React.useState(false);
  const [addOpen, setAddOpen] = React.useState(false);
  // The job open in the side sheet.
  const [selectedId, setSelectedId] = React.useState<string | null>(null);
  const jobsQuery = useJobs({ search: debounced || undefined, active_only: activeOnly });

  React.useEffect(() => {
    const t = window.setTimeout(() => setDebounced(search.trim()), 250);
    return () => window.clearTimeout(t);
  }, [search]);

  const jobs = jobsQuery.data?.items ?? [];
  // Counts from the server cover all applications. They ignore the search and the "active only" switch.
  const counts = jobsQuery.data?.stage_counts ?? {};

  // Sort the jobs into columns. Late follow-ups come first, then the saved order.
  const byStage = React.useMemo(() => {
    const map: Record<string, JobApplication[]> = {};
    for (const s of JOB_STAGES) map[s.value] = [];
    for (const job of jobs) (map[job.stage] ??= []).push(job);
    for (const list of Object.values(map)) list.sort((a, b) => Number(b.follow_up_overdue) - Number(a.follow_up_overdue) || a.position - b.position);
    return map;
  }, [jobs]);

  // Ids in screen order, column by column, so selecting a range with Shift matches what the user sees.
  const selection = useSelection(JOB_STAGES.flatMap((s) => byStage[s.value] ?? []).map((j) => j.id));
  const trashed = useTrashedToast();
  const refreshTasks = useRefreshTasks();
  const [confirmBulk, setConfirmBulk] = React.useState(false);
  const [bulkBusy, setBulkBusy] = React.useState(false);

  /** Applies one action to all selected jobs. Deleting moves them to the trash and offers Undo. */
  async function runBulk(action: "delete" | "stage", stage?: string) {
    const ids = selection.ids;
    setBulkBusy(true);
    try {
      const { affected } = await api.post<{ affected: number }>("/jobs/bulk", { ids, action, stage });
      const label = `${affected} application${affected === 1 ? "" : "s"}`;
      if (action === "delete") trashed(`${label} moved to Trash.`, { job_ids: ids });
      else toast.success(`${label} moved to ${JOB_STAGE_LABEL[stage ?? ""]}.`);
      selection.clear();
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      refreshTasks();
      setBulkBusy(false);
      setConfirmBulk(false);
    }
  }

  /** After adding a job: reload the board and open the new job. */
  async function onCreated(job: JobApplication) {
    setAddOpen(false);
    await qc.invalidateQueries({ queryKey: ["jobs"] });
    await qc.invalidateQueries({ queryKey: ["dashboard"] });
    setSelectedId(job.id);
  }

  // The first five stages are the ones still running; offers, rejections and withdrawals come after them.
  const activeCount = JOB_STAGES.slice(0, 5).reduce((n, s) => n + (counts[s.value] ?? 0), 0);
  const offerCount = counts.offer_received ?? 0;
  // Counts only the jobs now on screen, unlike the two numbers above.
  const followUps = jobs.filter((j) => j.follow_up_overdue).length;

  return (
    <div className="space-y-5">
      {/* Title and key numbers */}
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="eyebrow flex items-center gap-2"><BriefcaseBusiness className="h-3.5 w-3.5 text-orange" /> Pipeline ledger</div>
          <h1 className="mt-1 font-display text-[clamp(22px,2.2vw,27px)] leading-[1.05] tracking-[-0.02em]">Job Applications</h1>
          <p className="mt-2 max-w-2xl text-[14px] leading-relaxed text-muted">Open an application to manage its resumes, cover letters, interview dates, and email drafts.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="hidden items-end gap-5 md:flex">
            <div><div className="eyebrow !text-[9px]">Active</div><div className="mono mt-0.5 text-[24px] font-medium leading-none">{activeCount}</div></div>
            <div><div className="eyebrow !text-[9px]">Offers</div><div className="mono mt-0.5 text-[24px] font-medium leading-none text-pine">{offerCount}</div></div>
            <div><div className="eyebrow !text-[9px]">Late follow-ups</div><div className={cn("mono mt-0.5 text-[24px] font-medium leading-none", followUps ? "text-orange" : "text-ink")}>{followUps}</div></div>
          </div>
          <Button variant="signal" size="sm" onClick={() => setAddOpen(true)}><Plus className="h-3.5 w-3.5" /> Add application</Button>
        </div>
      </header>

      <DocumentLibrary />

      {/* Search and stage switch. data-page-search lets the "/" shortcut find the input. */}
      <div className="card flex flex-wrap items-center gap-2 p-2.5 sm:p-3">
        <div className="relative min-w-[220px] flex-1 sm:max-w-[360px]">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
          <Input data-page-search value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search company, role, recruiter…" aria-label="Search job applications" className="h-8 rounded-full pl-8 text-[13px]" />
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={activeOnly}
          onClick={() => setActiveOnly((v) => !v)}
          className={cn("flex h-8 items-center gap-2 rounded-full border px-3 text-[12.5px] font-medium transition-colors", activeOnly ? "border-ink bg-ink text-paper" : "border-line bg-surface text-ink-2 hover:bg-surface-2")}
        >
          <span className={cn("h-1.5 w-1.5 rounded-full", activeOnly ? "bg-paper" : "bg-line-strong")} />
          Active stages only
        </button>
        <span className="text-[11.5px] text-muted">Pending stages: To Apply, Applied, Follow-up Required, Interview Scheduled.</span>
        <span className="mono ml-auto text-[11px] text-muted">{jobs.length} shown</span>
      </div>

      {jobsQuery.isError ? (
        <ErrorState message={errorMessage(jobsQuery.error)} onRetry={() => void jobsQuery.refetch()} />
      ) : jobsQuery.isLoading ? (
        <div className="grid auto-cols-[270px] grid-flow-col gap-3 overflow-x-auto pb-2">
          {Array.from({ length: 4 }).map((_, i) => <Skeleton key={i} className="h-[360px] rounded-2xl" />)}
        </div>
      ) : jobs.length === 0 ? (
        <EmptyState
          icon={<BriefcaseBusiness className="h-5 w-5" />}
          title={debounced || activeOnly ? "No applications match" : "Your pipeline is empty"}
          description={debounced || activeOnly ? "Try a different search, or switch off “Active stages only” to see every application." : "Add the first role you're chasing. Paste the job description and let TaskPilot autofill the details."}
          action={
            debounced || activeOnly ? (
              <Button variant="outline" size="sm" onClick={() => { setSearch(""); setActiveOnly(false); }}>Clear filters</Button>
            ) : (
              <Button variant="signal" size="sm" onClick={() => setAddOpen(true)}><Plus className="h-3.5 w-3.5" /> Add your first application</Button>
            )
          }
        />
      ) : (
        <>
        <SelectAllBar selection={selection} shown={jobs.length} noun="application" />
        {/* The board: one column per stage, scrolls sideways */}
        <div className="grid auto-cols-[276px] grid-flow-col gap-3 overflow-x-auto pb-3" role="region" aria-label="Application pipeline">
          {JOB_STAGES.map((s) => {
            const items = byStage[s.value] ?? [];
            const toneBorder = s.tone === "orange" ? "border-t-orange" : s.tone === "pine" ? "border-t-pine" : s.tone === "amber" ? "border-t-amber" : s.tone === "aster" ? "border-t-aster" : "border-t-slate";
            return (
              <section key={s.value} aria-label={`${s.label} column`} className={cn("flex min-h-[280px] flex-col rounded-2xl border border-t-[3px] border-line bg-paper-2/55", toneBorder)}>
                <header className="flex items-center justify-between gap-2 px-3 py-3">
                  <span className="flex items-center gap-2 text-[12.5px]">
                    <span className={cn("h-2 w-2 rounded-full", s.tone === "orange" ? "bg-orange" : s.tone === "pine" ? "bg-pine" : s.tone === "amber" ? "bg-amber" : s.tone === "aster" ? "bg-aster" : "bg-slate")} />
                    <span className="font-medium text-ink-2">{s.label}</span>
                  </span>
                  <span className="mono rounded-full bg-surface px-2 py-0.5 text-[10.5px] text-muted">{counts[s.value] ?? items.length}</span>
                </header>
                <div className="flex-1 space-y-2 px-2.5 pb-3">
                  {items.length === 0 ? (
                    <div className="rounded-xl border border-dashed border-line px-3 py-8 text-center text-[11.5px] text-muted">Nothing here yet.</div>
                  ) : (
                    items.map((job) => (
                      <div key={job.id} className="relative">
                      {/* Next to the card button, not inside it: a button must not contain another control. */}
                      <SelectBox checked={selection.selected.has(job.id)} label={`Select ${job.company}`} onToggle={(shift) => selection.toggle(job.id, shift)} className="absolute right-3 top-3 z-10" />
                      <button type="button" onClick={() => setSelectedId(job.id)} className={cn(selection.selected.has(job.id) && "!border-orange/60 !bg-orange-soft/40", "group block w-full rounded-xl border border-line bg-surface p-3 text-left transition-all hover:-translate-y-0.5 hover:border-line-strong hover:shadow-[var(--shadow-card)]")}>
                        <div className="flex items-start justify-between gap-2 pr-6">
                          <span className="flex min-w-0 items-center gap-2">
                            <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-surface-2 text-[11px] font-semibold text-ink-2">{job.company.slice(0, 2).toUpperCase()}</span>
                            <span className="min-w-0">
                              <span className="block truncate text-[12.5px] font-semibold text-ink group-hover:text-orange">{job.company}</span>
                              <span className="block truncate text-[11px] text-muted">{job.location || "Location not set"}</span>
                            </span>
                          </span>
                          {job.follow_up_overdue ? <span title="Follow-up overdue" className="mt-1 h-2 w-2 shrink-0 animate-pulse rounded-full bg-orange" /> : null}
                        </div>
                        <p className="mt-2 line-clamp-2 text-[13px] font-medium leading-snug text-ink-2">{job.role}</p>
                        <div className="mt-2.5 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[10.5px] text-muted">
                          {job.follow_up_at ? <span className={cn("mono inline-flex items-center gap-1", job.follow_up_overdue && "font-semibold text-orange")}><Clock className="h-3 w-3" /> {formatDueShort(job.follow_up_at)}</span> : null}
                          {job.interview_at ? <span className="mono inline-flex items-center gap-1"><Mail className="h-3 w-3" /> {formatDueShort(job.interview_at)}</span> : null}
                          {job.resume ? <span className="inline-flex items-center gap-1"><FileText className="h-3 w-3" /> Resume</span> : null}
                          {(job.linked_tasks_count ?? 0) > 0 ? <span className="mono">{job.linked_tasks_count} task{job.linked_tasks_count === 1 ? "" : "s"}</span> : null}
                        </div>
                      </button>
                      </div>
                    ))
                  )}
                </div>
              </section>
            );
          })}
        </div>
        </>
      )}

      {/* Actions for the selected applications */}
      <BulkBar selection={selection}>
        <Select value="" aria-label="Move selected applications to a stage" disabled={bulkBusy} onChange={(e) => (e.target.value ? void runBulk("stage", e.target.value) : undefined)} className={BULK_SELECT_CLASS}>
          <option value="" className="text-ink">Move to stage…</option>
          {JOB_STAGES.map((s) => <option key={s.value} value={s.value} className="text-ink">{s.label}</option>)}
        </Select>
        <BulkButton icon={<Trash2 className="h-3.5 w-3.5" />} onClick={() => setConfirmBulk(true)} disabled={bulkBusy} danger>Delete</BulkButton>
      </BulkBar>
      <ConfirmDialog
        open={confirmBulk}
        onOpenChange={setConfirmBulk}
        title={`Move ${selection.count} application${selection.count === 1 ? "" : "s"} to Trash?`}
        description="Notes, résumés and history go with them. You can restore everything from Trash for 30 days."
        confirmLabel="Move to Trash"
        loading={bulkBusy}
        onConfirm={() => void runBulk("delete")}
      />

      {/* Always mounted; they open and close through their props. */}
      <AddJobDialog open={addOpen} onOpenChange={setAddOpen} onCreated={(job) => void onCreated(job)} />
      <JobSheet jobId={selectedId} onClose={() => setSelectedId(null)} />
    </div>
  );
}
