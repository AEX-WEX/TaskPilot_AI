"use client";

/**
 * "Add task" dialog, mounted once by the app shell and opened through stores/ui.
 * Two modes: "capture" sends free text to the AI pipeline, which can create several tasks;
 * "task" is a normal form that creates one task.
 */

import * as React from "react";
import { useMutation } from "@tanstack/react-query";
import { toast } from "sonner";
import { ArrowRight, CheckCircle2, CornerDownLeft, Plus, Sparkles, Wand2 } from "lucide-react";
import { api, errorMessage } from "@/lib/api";
import { useCategories, useRefreshTasks } from "@/lib/hooks";
import { fromDateTimeLocal, priorityMeta } from "@/lib/utils";
import type { CaptureOut, Task } from "@/lib/types";
import { Button, Field, Input, PriorityTicks, Segmented, Select, Textarea } from "@/components/ui";
import { Modal } from "@/components/ui/overlays";
import { PRIORITIES } from "@/lib/utils";
import { useUI } from "@/stores/ui";

type Mode = "capture" | "task";

/** The user's time zone, sent along so words like "tomorrow" mean the right day. */
function browserTimezone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
  } catch {
    return undefined;
  }
}

/** The dialog with both modes. */
export function QuickAdd() {
  const open = useUI((s) => s.quickAddOpen);
  const setOpen = useUI((s) => s.setQuickAddOpen);
  // The button or shortcut that opened the dialog decides the first mode. The user can switch after that.
  const requestedMode = useUI((s) => s.quickAddMode);
  const [mode, setMode] = React.useState<Mode>("capture");
  const [text, setText] = React.useState("");
  // Result of the last capture, shown under the text box. null means nothing to show.
  const [result, setResult] = React.useState<CaptureOut | null>(null);

  React.useEffect(() => {
    if (open) {
      setMode(requestedMode);
      setResult(null);
    }
  }, [open, requestedMode]);

  // quick-task fields
  const [title, setTitle] = React.useState("");
  const [taskDescription, setTaskDescription] = React.useState("");
  const [priority, setPriority] = React.useState<string>("auto");
  const [categoryId, setCategoryId] = React.useState<string>("");
  const [due, setDue] = React.useState("");
  const [tags, setTags] = React.useState("");
  const [estimate, setEstimate] = React.useState("");

  const refresh = useRefreshTasks();
  const categories = useCategories();
  // True if the text was pasted. Without an AI summary, the backend then keeps the whole text as the description.
  const pasted = React.useRef(false);
  const areaRef = React.useRef<HTMLTextAreaElement>(null);
  const titleRef = React.useRef<HTMLInputElement>(null);

  // Focus the right field when the dialog opens or the mode changes. The short wait lets the dialog finish opening first.
  React.useEffect(() => {
    if (!open) {
      setResult(null);
      return;
    }
    const t = window.setTimeout(() => {
      if (mode === "capture") areaRef.current?.focus();
      else titleRef.current?.focus();
    }, 60);
    return () => window.clearTimeout(t);
  }, [open, mode]);

  /** Free text to tasks. The backend uses an AI model, or built-in rules if none is available. */
  const capture = useMutation<CaptureOut, Error, string>({
    mutationFn: (value) => api.post<CaptureOut>("/assistant/capture", { text: value, pasted: pasted.current, timezone: browserTimezone() }),
    onSuccess: (data, value) => {
      setResult(data);
      pasted.current = false;
      setText("");
      refresh();
      if (data.created.length === 0) {
        toast.message(data.notes[0] || "No actionable task found in that text.");
      } else {
        toast.success(`${data.created.length} task${data.created.length === 1 ? "" : "s"} captured.`);
      }
      void value;
    },
    onError: (err) => toast.error(errorMessage(err)),
  });

  /** Creates one task from the form. Empty fields are left out so the backend can choose category and priority. */
  const create = useMutation<Task, Error, void>({
    mutationFn: () => {
      const payload: Record<string, unknown> = { title: title.trim() };
      if (taskDescription) payload.description = taskDescription;
      if (priority !== "auto") payload.priority = Number(priority);
      if (categoryId) payload.category_id = categoryId;
      const dueIso = due ? fromDateTimeLocal(due) : null;
      if (dueIso) payload.due_at = dueIso;
      if (estimate) payload.estimate_minutes = Math.max(1, Number(estimate));
      const tagList = tags
        .split(",")
        .map((t) => t.trim().replace(/^#/, "").toLowerCase())
        .filter(Boolean);
      if (tagList.length) payload.tags = tagList;
      return api.post<Task>("/tasks", payload);
    },
    onSuccess: (task) => {
      refresh();
      toast.success(`Added “${task.title}”${task.priority_override ? "" : ` · ${task.priority_code} ${task.priority_label}`}.`);
      setTitle("");
      setTaskDescription("");
      setDue("");
      setTags("");
      setEstimate("");
      setOpen(false);
    },
    onError: (err) => toast.error(errorMessage(err)),
  });

  function submitCapture(e?: React.FormEvent) {
    e?.preventDefault();
    const value = text.trim();
    // Same minimum as the submit button. Skip if a capture is already running.
    if (value.length < 2 || capture.isPending) return;
    capture.mutate(text);
  }

  function submitTask(e?: React.FormEvent) {
    e?.preventDefault();
    if (!title.trim() || create.isPending) return;
    create.mutate();
  }

  return (
    <Modal
      open={open}
      onOpenChange={setOpen}
      eyebrow={mode === "capture" ? "Quick capture" : "New task"}
      title={
        <span className="flex items-center gap-2">
          {mode === "capture" ? "Say it, and it's handled." : "Add a task"}
        </span>
      }
      description={
        mode === "capture"
          ? "One sentence becomes prioritised, categorised tasks — including dates, subtasks and dependencies."
          : "Give the essentials now; TaskPilot's priority engine fills in the rest."
      }
    >
      <Segmented<Mode>
        value={mode}
        onChange={(v) => {
          setMode(v);
          setResult(null);
        }}
        ariaLabel="Capture mode"
        className="mb-4"
        options={[
          { value: "capture", label: <><Wand2 className="h-3.5 w-3.5" /> Natural language</> },
          { value: "task", label: <><Plus className="h-3.5 w-3.5" /> Quick task</> },
        ]}
      />

      {/* Capture mode: free text, then a summary of what was created */}
      {mode === "capture" ? (
        <div>
          <form onSubmit={submitCapture}>
            <Textarea
              ref={areaRef}
              value={text}
              onPaste={() => { pasted.current = true; }}
              onChange={(e) => { if (!e.target.value) pasted.current = false; setText(e.target.value); }}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key === "Enter") submitCapture();
              }}
              rows={4}
              maxLength={6000}
              placeholder="e.g. Send my resume to Priya tomorrow morning, follow up with HR in 3 days, and prepare for the Python interview Friday at 3pm…"
              className="min-h-[112px] resize-none rounded-xl px-3.5 py-3 text-[15px] leading-relaxed"
              aria-label="Describe your tasks in natural language"
            />
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11.5px] text-muted">
              <span className="flex items-center gap-1.5">
                <Sparkles className="h-3.5 w-3.5 text-orange" />
                Uses your local model when available; falls back to built-in parsing.
              </span>
              <span className="inline-flex items-center gap-1">
                <kbd className="mono rounded border border-line bg-surface-2 px-1 text-[10px]">Ctrl</kbd>+
                <kbd className="mono rounded border border-line bg-surface-2 px-1 text-[10px]">Enter</kbd> to capture
              </span>
            </div>
            <div className="mt-4 flex justify-end gap-2">
              <Button type="button" variant="outline" size="sm" onClick={() => setOpen(false)}>
                Cancel
              </Button>
              <Button type="submit" variant="signal" size="md" loading={capture.isPending} disabled={text.trim().length < 2}>
                {capture.isPending ? "Reading your note…" : "Capture tasks"}
                {!capture.isPending ? <CornerDownLeft className="h-3.5 w-3.5" /> : null}
              </Button>
            </div>
          </form>

          {/* What the last capture created */}
          {result ? (
            <div className="mt-5 rounded-xl border border-line bg-surface-2/60 p-3.5 animate-rise">
              {result.created.length > 0 ? (
                <>
                  <div className="mb-2 flex items-center gap-2 text-[12px] font-medium text-pine">
                    <CheckCircle2 className="h-4 w-4" />
                    Created {result.created.length} task{result.created.length === 1 ? "" : "s"}
                  </div>
                  <ul className="space-y-1.5">
                    {result.created.map((t) => (
                      <li key={t.id} className="flex items-center justify-between gap-3 rounded-lg bg-surface px-2.5 py-2 text-sm">
                        <span className="flex min-w-0 items-center gap-2">
                          <PriorityTicks priority={t.priority} />
                          <span className="truncate font-medium text-ink">{t.title}</span>
                        </span>
                        <span className="mono shrink-0 text-[11px] text-muted">
                          {t.priority_code}
                          {t.category ? ` · ${t.category.name}` : ""}
                          {t.subtask_counts?.total ? ` · ${t.subtask_counts.total} subtasks` : ""}
                        </span>
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
              {result.notes.length > 0 ? (
                <ul className="mt-2 space-y-1 text-[12px] text-muted">
                  {result.notes.map((n, i) => (
                    <li key={i}>• {n}</li>
                  ))}
                </ul>
              ) : null}
              <div className="mt-3 flex items-center justify-between text-[11px] text-muted">
                <span>
                  Parsed with <span className="mono">{result.used_ai ? result.provider : "built-in rules"}</span>
                  {result.used_ai ? " (local AI)" : ""}
                </span>
                <div className="flex gap-2">
                  <Button variant="outline" size="xs" onClick={() => setResult(null)}>
                    Capture more
                  </Button>
                  <Button variant="primary" size="xs" onClick={() => setOpen(false)}>
                    Done
                  </Button>
                </div>
              </div>
            </div>
          ) : null}
        </div>
      ) : (
        <form onSubmit={submitTask} className="space-y-3.5">
          <Field label="Title" htmlFor="qa-title">
            <Input
              id="qa-title"
              ref={titleRef}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="What needs to get done?"
              maxLength={300}
              className="h-10 text-[15px]"
            />
          </Field>
          <Field label="Description" htmlFor="quick-description">
            <Textarea id="quick-description" value={taskDescription} onChange={(e) => setTaskDescription(e.target.value)}
              rows={3} maxLength={6000} placeholder="Paste the original text or add details" />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Priority" htmlFor="qa-priority" hint="Leave on Auto and the priority engine decides — you can override later.">
              <Select id="qa-priority" value={priority} onChange={(e) => setPriority(e.target.value)}>
                <option value="auto">Auto (recommended)</option>
                {PRIORITIES.map((p, i) => (
                  <option key={p.code} value={i}>
                    {p.code} · {p.label}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Category" htmlFor="qa-category">
              <Select id="qa-category" value={categoryId} onChange={(e) => setCategoryId(e.target.value)}>
                <option value="">Auto-classify</option>
                {(categories.data ?? []).map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </Select>
            </Field>
            <Field label="Due" htmlFor="qa-due">
              <Input id="qa-due" type="datetime-local" value={due} onChange={(e) => setDue(e.target.value)} />
            </Field>
            <Field label="Estimate (minutes)" htmlFor="qa-est">
              <Input id="qa-est" type="number" min={1} value={estimate} onChange={(e) => setEstimate(e.target.value)} placeholder="e.g. 45" />
            </Field>
          </div>
          <Field label="Tags" htmlFor="qa-tags" hint="Comma separated, e.g. deep-work, writing">
            <Input id="qa-tags" value={tags} onChange={(e) => setTags(e.target.value)} placeholder="deep-work, writing" />
          </Field>
          <div className="flex justify-end gap-2 pt-1">
            <Button type="button" variant="outline" size="sm" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="signal" size="md" loading={create.isPending} disabled={!title.trim()}>
              Add task <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          </div>
          {priority !== "auto" ? (
            <p className="text-[11.5px] text-muted">
              {priorityMeta(Number(priority)).description} Setting a priority manually overrides the engine for this task.
            </p>
          ) : null}
        </form>
      )}
    </Modal>
  );
}
