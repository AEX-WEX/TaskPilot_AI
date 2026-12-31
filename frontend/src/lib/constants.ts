// Fixed texts and option lists for the UI: page titles, job stages, AI modes, shortcuts.
// The `value` fields must match what the backend accepts; labels can be changed freely.

export const APP_NAME = "TaskPilot AI";

/** Title and intro text of each task page, by route name. */
export const TASK_VIEW_META: Record<string, { title: string; eyebrow: string; description: string }> = {
  dashboard: { title: "Today's Runway", eyebrow: "Overview", description: "What needs to move today, in the order it matters." },
  inbox: { title: "Inbox", eyebrow: "Unplanned", description: "Everything captured without a date, ready to schedule." },
  today: { title: "Today", eyebrow: "Due today", description: "Tasks due before midnight — plus anything overdue." },
  upcoming: { title: "Upcoming", eyebrow: "Ahead", description: "Scheduled for tomorrow and beyond." },
  "high-priority": { title: "High Priority", eyebrow: "P0 – P1", description: "The work with the highest leverage right now." },
  all: { title: "All Tasks", eyebrow: "Ledger", description: "Every open task across categories." },
  finished: { title: "Finished", eyebrow: "Archive of done", description: "Completed work — restore anything with one click." },
  archived: { title: "Archived", eyebrow: "Set aside", description: "Tasks you've archived, out of the way but not deleted." },
};

/** Route name to the `view` parameter of GET /tasks. Only "high-priority" is spelled differently. */
export const API_VIEW_BY_ROUTE: Record<string, string> = {
  inbox: "inbox",
  today: "today",
  upcoming: "upcoming",
  "high-priority": "high_priority",
  all: "all",
  finished: "finished",
  archived: "archived",
};

export interface JobStageMeta {
  value: string;
  label: string;
  short: string;
  tone: "slate" | "amber" | "pine" | "orange" | "aster";
}

/**
 * Stages of a job application, in pipeline order. The jobs board draws one column per stage in this order, and
 * the jobs page counts the first five as active, so the order matters.
 */
export const JOB_STAGES: JobStageMeta[] = [
  { value: "to_apply", label: "To Apply", short: "To apply", tone: "slate" },
  { value: "applied", label: "Applied", short: "Applied", tone: "slate" },
  { value: "follow_up_required", label: "Follow-up Required", short: "Follow-up", tone: "amber" },
  { value: "interview_scheduled", label: "Interview Scheduled", short: "Interview", tone: "pine" },
  { value: "interview_completed", label: "Interview Completed", short: "Interviewed", tone: "pine" },
  { value: "offer_received", label: "Offer Received", short: "Offer", tone: "orange" },
  { value: "rejected", label: "Rejected", short: "Rejected", tone: "slate" },
  { value: "withdrawn", label: "Withdrawn", short: "Withdrawn", tone: "slate" },
];

// Lookups by stage value, made from the list above.
export const JOB_STAGE_LABEL: Record<string, string> = Object.fromEntries(JOB_STAGES.map((s) => [s.value, s.label]));
export const JOB_STAGE_TONE: Record<string, JobStageMeta["tone"]> = Object.fromEntries(JOB_STAGES.map((s) => [s.value, s.tone]));

/** What an AI-written email is for, and its tone. Used on the jobs page. */
export const DRAFT_PURPOSES: { value: string; label: string }[] = [
  { value: "application", label: "Application" },
  { value: "follow_up", label: "Follow-up" },
  { value: "thank_you", label: "Thank you" },
  { value: "interview_confirmation", label: "Interview confirmation" },
  { value: "negotiation", label: "Offer discussion" },
];

export const DRAFT_TONES: { value: string; label: string }[] = [
  { value: "professional", label: "Professional" },
  { value: "warm", label: "Warm" },
  { value: "concise", label: "Concise" },
  { value: "enthusiastic", label: "Enthusiastic" },
];

/** Which AI providers may be used, and in which order. Cloud ones also need the user's consent. */
export const AI_MODES: { value: "local_only" | "cloud_preferred" | "local_preferred"; label: string; blurb: string }[] = [
  { value: "local_only", label: "Local only", blurb: "Ollama on this machine. No data ever leaves your computer." },
  { value: "local_preferred", label: "Local preferred", blurb: "Try the local model first; fall back to a cloud provider if one is configured and consented." },
  { value: "cloud_preferred", label: "Cloud preferred", blurb: "Use your configured cloud provider first; fall back to local." },
];

/** Local Ollama models suggested in Settings. Sizes are rough guides. */
export const RECOMMENDED_MODELS = [
  { model: "qwen3:4b", note: "Default. Best balance for 4 GB VRAM / 8 GB RAM (~2.6 GB download)." },
  { model: "llama3.2:3b", note: "Lighter and faster on modest laptops (~2 GB)." },
  { model: "qwen2.5:7b-instruct", note: "Stronger reasoning; wants ~8 GB VRAM or 16 GB RAM." },
  { model: "llama3:latest", note: "8B class — slower on 4 GB VRAM." },
];

/** Text for the shortcuts dialog. The keys themselves are handled in components/app-shell.tsx. */
export const SHORTCUTS: { keys: string; label: string }[] = [
  { keys: "Ctrl / ⌘ + K", label: "Open command palette" },
  { keys: "Ctrl / ⌘ + J", label: "Open or close chat" },
  { keys: "[", label: "Fold or unfold the menu" },
  { keys: "N", label: "New task" },
  { keys: "C", label: "Quick capture (natural language)" },
  { keys: "G then D", label: "Go to Today's Runway" },
  { keys: "G then I", label: "Go to Inbox" },
  { keys: "G then T", label: "Go to Today" },
  { keys: "G then U", label: "Go to Upcoming" },
  { keys: "G then H", label: "Go to High Priority" },
  { keys: "G then A", label: "Go to All tasks" },
  { keys: "G then C", label: "Go to Calendar" },
  { keys: "G then K", label: "Go to Categories" },
  { keys: "G then J", label: "Go to Job applications" },
  { keys: "G then S", label: "Go to AI Assistant" },
  { keys: "G then N", label: "Go to Analytics" },
  { keys: "G then F", label: "Go to Finished" },
  { keys: ",", label: "Go to Settings" },
  { keys: "/", label: "Focus search in the current view" },
  { keys: "?", label: "Show keyboard shortcuts" },
  { keys: "Esc", label: "Close panel or dialog" },
];

/** Index 0 is Sunday. Weekday numbers in the API are different: there 0 is Monday. */
export const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
