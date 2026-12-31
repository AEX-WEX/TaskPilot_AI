"use client";

/**
 * "Add a job application" dialog. The user can paste a job description and let the AI fill in the fields, or type them.
 * Nothing is saved until the form is submitted.
 * No page imports this component at the moment; the jobs page has its own dialog (AddJobDialog in app/(app)/jobs/page.tsx).
 */

import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";
import { format } from "date-fns";
import { toast } from "sonner";
import { Briefcase, Sparkles, Wand2 } from "lucide-react";
import { api, errorMessage } from "@/lib/api";
import { useRefreshTasks } from "@/lib/hooks";
import type { JDExtract, JobApplication } from "@/lib/types";
import { JOB_STAGES } from "@/lib/constants";
import { cn, fromDateTimeLocal } from "@/lib/utils";
import { Button, Field, Input, Select, Textarea } from "@/components/ui";
import { Modal } from "@/components/ui/overlays";

/** A date some days from now at 09:00 local time, in the format of a datetime-local input. */
function addDaysLocal(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() + days);
  d.setHours(9, 0, 0, 0);
  return format(d, "yyyy-MM-dd'T'HH:mm");
}

function nowLocal(): string {
  return format(new Date(), "yyyy-MM-dd'T'HH:mm");
}

/** The dialog. `onCreated` gets the new job; closing the dialog is up to the parent. */
export function JobFormModal({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (job: JobApplication) => void;
}) {
  const qc = useQueryClient();
  const refresh = useRefreshTasks();
  // Pasted job description and what was read from it. `parsedWith` names the parser and is null if none ran.
  const [jd, setJd] = React.useState("");
  const [parsing, setParsing] = React.useState(false);
  const [parsedWith, setParsedWith] = React.useState<string | null>(null);
  const [skills, setSkills] = React.useState<string[]>([]);

  const [company, setCompany] = React.useState("");
  const [role, setRole] = React.useState("");
  const [stage, setStage] = React.useState("to_apply");
  const [location, setLocation] = React.useState("");
  const [link, setLink] = React.useState("");
  const [recruiterName, setRecruiterName] = React.useState("");
  const [recruiterEmail, setRecruiterEmail] = React.useState("");
  const [appliedAt, setAppliedAt] = React.useState("");
  const [followUpAt, setFollowUpAt] = React.useState("");
  const [interviewAt, setInterviewAt] = React.useState("");
  const [notes, setNotes] = React.useState("");
  const [saving, setSaving] = React.useState(false);
  const [errors, setErrors] = React.useState<{ company?: string; role?: string; email?: string }>({});

  React.useEffect(() => {
    if (!open) {
      // Reset everything once the dialog closes so the next open is a clean slate.
      setJd("");
      setParsing(false);
      setParsedWith(null);
      setSkills([]);
      setCompany("");
      setRole("");
      setStage("to_apply");
      setLocation("");
      setLink("");
      setRecruiterName("");
      setRecruiterEmail("");
      setAppliedAt("");
      setFollowUpAt("");
      setInterviewAt("");
      setNotes("");
      setSaving(false);
      setErrors({});
    }
  }, [open]);

  /**
   * Sends the pasted text to the backend, which reads out the company, role, contact and so on (AI model or built-in rules).
   * Only values that were found replace what is in the form.
   */
  async function parseJd() {
    const text = jd.trim();
    if (text.length < 20) {
      toast.error("Paste at least a couple of lines of the job description first.");
      return;
    }
    setParsing(true);
    try {
      const res = await api.post<JDExtract>("/jobs/parse-jd", { text });
      if (res.company) setCompany(res.company);
      if (res.role) setRole(res.role);
      if (res.location) setLocation(res.location);
      if (res.application_link) setLink(res.application_link);
      if (res.recruiter_name) setRecruiterName(res.recruiter_name);
      // An address copied from a sentence can end with punctuation.
      if (res.recruiter_email) setRecruiterEmail(res.recruiter_email.replace(/[.,;]+$/, ""));
      const followDays = res.suggested_follow_up_days ?? 7;
      setFollowUpAt(addDaysLocal(followDays));
      const noteParts: string[] = [];
      if (res.summary) noteParts.push(res.summary);
      if (res.notes && res.notes !== res.summary) noteParts.push(res.notes);
      // Never replace notes the user already wrote.
      if (noteParts.length) setNotes((prev) => (prev.trim() ? prev : noteParts.join("\n\n")));
      setSkills(res.skills ?? []);
      setParsedWith(res.provider === "rules" ? "built-in parser" : `${res.provider} AI`);
      toast.success("Job description parsed — review the fields and tweak anything that's off.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setParsing(false);
    }
  }

  /** Checks the required fields and creates the application. */
  async function submit(e?: React.FormEvent) {
    e?.preventDefault();
    const errs: typeof errors = {};
    if (!company.trim()) errs.company = "Company is required.";
    if (!role.trim()) errs.role = "Role is required.";
    if (recruiterEmail.trim() && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(recruiterEmail.trim())) errs.email = "Enter a valid email address or leave it blank.";
    setErrors(errs);
    if (Object.keys(errs).length) return;

    const payload: Record<string, unknown> = {
      company: company.trim(),
      role: role.trim(),
      stage,
      source: parsedWith ? "jd_parse" : "manual",
    };
    // Send only filled-in fields. Dates are converted from local time to UTC.
    if (location.trim()) payload.location = location.trim();
    if (link.trim()) payload.application_link = link.trim();
    if (recruiterName.trim()) payload.recruiter_name = recruiterName.trim();
    if (recruiterEmail.trim()) payload.recruiter_email = recruiterEmail.trim();
    if (jd.trim()) payload.job_description = jd.trim();
    if (notes.trim()) payload.notes = notes.trim();
    const applied = fromDateTimeLocal(appliedAt);
    const follow = fromDateTimeLocal(followUpAt);
    const interview = fromDateTimeLocal(interviewAt);
    if (applied) payload.applied_at = applied;
    if (follow) payload.follow_up_at = follow;
    if (interview) payload.interview_at = interview;
    if (skills.length) payload.ai_meta = { skills, parsed_with: parsedWith };

    setSaving(true);
    try {
      const job = await api.post<JobApplication>("/jobs", payload);
      await qc.invalidateQueries({ queryKey: ["jobs"] });
      refresh();
      toast.success(`Added ${job.company} — ${job.role}.`);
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
      className="!w-[760px]"
      eyebrow="Career pipeline"
      title="Add a job application"
      description="Paste the job description and let TaskPilot pull out the company, role, recruiter and a sensible follow-up date — or just fill in the basics."
      footer={
        <>
          <Button variant="outline" size="sm" onClick={() => onOpenChange(false)} disabled={saving}>
            Cancel
          </Button>
          <Button variant="signal" size="sm" loading={saving} onClick={() => void submit()} data-testid="create-job">
            <Briefcase className="h-3.5 w-3.5" /> Add application
          </Button>
        </>
      }
    >
      <form onSubmit={(e) => void submit(e)} className="space-y-4">
        {/* Job description and "Parse with AI" */}
        <div className="rounded-2xl border border-line bg-surface-2/40 p-3">
          <div className="mb-1.5 flex items-center justify-between gap-2">
            <span className="text-[12.5px] font-semibold text-ink">Job description</span>
            <div className="flex items-center gap-2">
              {parsedWith ? (
                <span className="mono inline-flex items-center gap-1 rounded-full bg-aster-soft px-2 py-0.5 text-[10.5px] text-aster">
                  <Sparkles className="h-2.5 w-2.5" /> parsed with {parsedWith}
                </span>
              ) : null}
              <Button type="button" variant="outline" size="xs" loading={parsing} onClick={() => void parseJd()} disabled={jd.trim().length < 20}>
                {!parsing ? <Wand2 className="h-3 w-3 text-orange" /> : null} Parse with AI
              </Button>
            </div>
          </div>
          <Textarea
            value={jd}
            onChange={(e) => setJd(e.target.value)}
            rows={4}
            maxLength={40000}
            placeholder="Paste the job posting here — responsibilities, requirements, recruiter contact, application link…"
            className="min-h-[92px] resize-y bg-surface text-[13px]"
            aria-label="Job description text"
          />
          {/* Skills found in the text, or a hint */}
          {skills.length ? (
            <div className="mt-2 flex flex-wrap gap-1">
              {skills.slice(0, 12).map((s) => (
                <span key={s} className="rounded-md border border-line bg-surface px-1.5 py-0.5 text-[11px] text-ink-2">
                  {s}
                </span>
              ))}
            </div>
          ) : (
            <p className="mt-1.5 text-[11.5px] text-muted">
              Optional. Parsing uses your local model when available and falls back to built-in extraction — no cloud call unless you&apos;ve enabled it.
            </p>
          )}
        </div>

        {/* Form fields */}
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Company" htmlFor="job-company">
            <Input id="job-company" value={company} onChange={(e) => setCompany(e.target.value)} maxLength={200} placeholder="e.g. Acme Robotics" className={cn(errors.company && "border-danger/60")} />
            {errors.company ? <p className="mt-1 text-[11.5px] text-danger">{errors.company}</p> : null}
          </Field>
          <Field label="Role" htmlFor="job-role">
            <Input id="job-role" value={role} onChange={(e) => setRole(e.target.value)} maxLength={200} placeholder="e.g. Senior Backend Engineer" className={cn(errors.role && "border-danger/60")} />
            {errors.role ? <p className="mt-1 text-[11.5px] text-danger">{errors.role}</p> : null}
          </Field>
          <Field label="Stage" htmlFor="job-stage">
            <Select id="job-stage" value={stage} onChange={(e) => setStage(e.target.value)}>
              {JOB_STAGES.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Location" htmlFor="job-location">
            <Input id="job-location" value={location} onChange={(e) => setLocation(e.target.value)} maxLength={160} placeholder="Remote · Bengaluru · Berlin" />
          </Field>
          <Field label="Application link" htmlFor="job-link">
            <Input id="job-link" value={link} onChange={(e) => setLink(e.target.value)} maxLength={1000} placeholder="https://…" />
          </Field>
          <Field label="Recruiter name" htmlFor="job-recname">
            <Input id="job-recname" value={recruiterName} onChange={(e) => setRecruiterName(e.target.value)} maxLength={160} placeholder="Optional" />
          </Field>
          <Field label="Recruiter email" htmlFor="job-recemail">
            <Input id="job-recemail" type="email" value={recruiterEmail} onChange={(e) => setRecruiterEmail(e.target.value)} placeholder="recruiter@company.com" className={cn(errors.email && "border-danger/60")} />
            {errors.email ? <p className="mt-1 text-[11.5px] text-danger">{errors.email}</p> : null}
          </Field>
          <Field label="Applied on" htmlFor="job-applied">
            <Input id="job-applied" type="datetime-local" value={appliedAt} onChange={(e) => setAppliedAt(e.target.value)} />
          </Field>
          <Field label="Follow up on" htmlFor="job-followup">
            <Input id="job-followup" type="datetime-local" value={followUpAt} onChange={(e) => setFollowUpAt(e.target.value)} />
          </Field>
          <Field label="Interview on" htmlFor="job-interview">
            <Input id="job-interview" type="datetime-local" value={interviewAt} onChange={(e) => setInterviewAt(e.target.value)} />
          </Field>
        </div>

        <Field label="Notes" htmlFor="job-notes" hint="Interviewers, salary range, referral, anything you want at hand.">
          <Textarea id="job-notes" value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} maxLength={20000} placeholder="Optional notes…" />
        </Field>

        {/* Allows Enter to submit the form */}
        <button type="submit" className="hidden" aria-hidden tabIndex={-1} />
        <p className="text-[11.5px] text-muted">
          Tip: after adding, TaskPilot can draft a grounded application or follow-up email and track every stage change on the job timeline.
        </p>
      </form>
    </Modal>
  );
}
