// Domain types mirroring the FastAPI schemas (snake_case, so no mapping layer is needed).

export interface User {
  id: string;
  email: string;
  name: string;
  timezone: string;
  created_at: string;
}

export interface Category {
  id: string;
  name: string;
  slug: string;
  description: string;
  color: string;
  keywords: string[];
  is_system: boolean;
  base_weight: number;
  sort_order: number;
  active_count?: number;
  completed_count?: number;
  overdue_count?: number;
  total_count?: number;
  completion_rate?: number;
}

export interface Tag {
  id: string;
  name: string;
}

export interface Attachment {
  id: string;
  filename: string;
  content_type: string;
  size_bytes: number;
  kind: string;
  created_at: string;
  task_id?: string | null;
  job_application_id?: string | null;
}

export interface Subtask {
  id: string;
  title: string;
  status: string;
  priority: number;
  due_at: string | null;
  position: number;
  created_at: string;
  completed_at: string | null;
}

export interface DependencyRef {
  id: string;
  title: string;
  status: string;
  due_at: string | null;
  priority: number | null;
}

export interface Activity {
  id: string;
  task_id?: string | null;
  action: string;
  detail: string | null;
  meta?: Record<string, unknown> | null;
  created_at: string;
}

export interface PriorityFactor {
  label?: string;
  detail?: string;
  points?: number;
  delta?: number;
  [key: string]: unknown;
}

export interface Recurrence {
  freq: "daily" | "weekdays" | "weekly" | "monthly" | "yearly";
  interval: number;
  days?: number[];
  until?: string | null;
}

export interface Task {
  id: string;
  title: string;
  description: string | null;
  notes: string | null;
  status: "active" | "completed" | "archived" | string;
  priority: number;
  priority_code: string;
  priority_label: string;
  priority_source: "rule" | "ai" | "user" | string;
  priority_override: boolean;
  priority_score: number | null;
  priority_explanation: string | null;
  priority_factors: PriorityFactor[] | null;
  ai_suggested_priority: number | null;
  ai_priority_reason: string | null;
  suggested_due_at: string | null;
  suggested_due_reason: string | null;
  due_at: string | null;
  estimate_minutes: number | null;
  link?: string | null;
  recurrence: Recurrence | null;
  /** Times done in a row; only on repeating tasks. */
  streak?: { current: number; best: number } | null;
  category: Category | null;
  category_source: string;
  category_override: boolean;
  tags: Tag[];
  parent_id: string | null;
  position: number;
  job_application_id: string | null;
  job_application: { id: string; company: string; role: string; stage: string } | null;
  recurrence_parent_id: string | null;
  source: string;
  ai_meta: Record<string, any> | null;
  completed_at: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
  is_overdue: boolean;
  depends_on: DependencyRef[];
  blocks: DependencyRef[];
  blocked: boolean;
  subtasks: Subtask[];
  subtask_counts: { done: number; total: number };
  attachments: Attachment[];
  activity?: Activity[] | null;
}

export interface TaskListOut {
  items: Task[];
  total: number;
}

export interface ActivityFeedItem {
  id: string;
  task_id: string | null;
  task_title: string;
  action: string;
  detail: string | null;
  created_at: string | null;
}

export interface Dashboard {
  generated_at: string;
  timezone: string;
  greeting: string;
  counts: {
    active: number;
    overdue: number;
    due_today: number;
    upcoming: number;
    inbox: number;
    high_priority: number;
    completed_today: number;
    completed_total: number;
    suggested_due: number;
    focus_minutes_today: number;
  };
  runway: (Task & { time_label: string; overdue: boolean })[];
  today: Task[];
  overdue: Task[];
  high_priority: Task[];
  inbox: Task[];
  upcoming: Task[];
  completed_today: Task[];
  suggested_due: Task[];
  top_ranked: Task[];
  recent_activity: ActivityFeedItem[];
  categories: { id: string; name: string; slug: string; color: string; active: number; completed: number }[];
  copilot_brief: {
    headline: string;
    summary: string;
    title: string;
    bullets: string[];
    tone: "urgent" | "focus" | "clear" | string;
    provider: string;
    used_ai: boolean;
  };
}

export interface Analytics {
  period: { days: number; from: string; to: string; timezone: string };
  totals: {
    active: number;
    completed: number;
    archived: number;
    overdue: number;
    completed_in_window: number;
    created_in_window: number;
    completion_rate: number;
    on_time_rate: number | null;
    on_time_with_due_rate: number | null;
    current_streak_days: number;
    longest_streak_days: number;
    overdue_avg_days: number;
    active_without_due: number;
    completed_last_7_days: number;
    completed_previous_7_days: number;
  };
  daily: { date: string; completed: number; created: number }[];
  by_category: {
    id: string; name: string; slug: string; color: string;
    active: number; completed: number; overdue: number; total: number;
    completion_rate: number; avg_completion_hours: number | null;
  }[];
  by_priority: { priority: number; code: string; label: string; active: number; completed: number }[];
  by_hour: number[];
}

export interface SummaryOut {
  period: string;
  title: string;
  summary: string;
  provider: string;
  model?: string | null;
  used_ai: boolean;
  stats: Record<string, number>;
  generated_at: string;
}

export interface ConversationOut {
  id: string;
  title: string;
  last_message_at: string | null;
  created_at: string;
  updated_at: string;
  preview?: string | null;
  message_count?: number;
}

export interface MessageOut {
  id: string;
  conversation_id: string;
  role: "user" | "assistant" | string;
  content: string;
  meta?: Record<string, any> | null;
  created_at: string;
}

export interface ApprovalAction {
  type: string;
  label?: string;
  title?: string;
  reason?: string | null;
  task_id?: string;
  due_at?: string | null;
  subtasks?: string[];
  [key: string]: unknown;
}

export interface PendingApproval {
  type: string;
  title: string;
  summary: string;
  actions: ApprovalAction[];
  warnings: string[];
}

export interface ConversationDetailOut {
  id: string;
  title: string;
  messages: MessageOut[];
  pending_approval: PendingApproval | null;
  created_at: string;
  last_message_at: string | null;
}

export interface MessageSendOut {
  conversation_id: string;
  messages: MessageOut[];
  pending_approval: PendingApproval | null;
  meta?: Record<string, any> | null;
}

export interface CaptureOut {
  created: Task[];
  provider: string;
  used_ai: boolean;
  notes: string[];
}

export interface AISettings {
  mode: "local_only" | "cloud_preferred" | "local_preferred";
  active_model?: string | null;
  local_model: string;
  temperature: number;
  timeout_seconds: number;
  max_tokens: number;
  fallback_enabled: boolean;
  cloud_consent: boolean;
  provider_order: string[];
  embedding_enabled: boolean;
}

export interface ProviderConfig {
  provider: string;
  label: string;
  is_local: boolean;
  enabled: boolean;
  configured: boolean;
  model: string | null;
  base_url: string | null;
  has_api_key: boolean;
  api_key_masked: string | null;
  temperature: number | null;
  timeout_seconds: number | null;
  max_tokens: number | null;
  requires_api_key: boolean;
  default_base_url: string | null;
  suggested_model: string | null;
  health: { status?: string; detail?: string; checked_at?: string; latency_ms?: number | null; models?: string[]; [key: string]: any };
  circuit: { state?: string; failures?: number; opened_at?: string | null; [key: string]: any };
  in_active_chain: boolean;
}

export interface ProviderTestOut {
  provider: string;
  ok: boolean;
  status: string;
  detail: string;
  latency_ms: number | null;
  models: string[];
  checked_at: string;
}

export interface AIUsage {
  total_calls: number;
  successful_calls: number;
  failed_calls: number;
  fallback_calls: number;
  total_tokens: number;
  avg_latency_ms: number;
  by_provider: { provider: string; calls: number; failed?: number; tokens?: number; avg_latency_ms?: number; [key: string]: any }[];
  by_task: { task_type: string; calls: number; [key: string]: any }[];
  recent: Record<string, any>[];
  circuit_states: Record<string, any>;
}

export interface Preferences {
  focus_categories: string[];
  weights: { deadline: number; impact: number; urgency: number };
  reminder_lead_minutes: number;
  daily_summary_enabled: boolean;
  daily_summary_time: string;
  weekly_summary_enabled: boolean;
  weekly_summary_day: number;
  weekly_summary_time: string;
  browser_notifications: boolean;
  work_start: string;
  work_end: string;
  workdays: number[];
}

export interface Notification {
  id: string;
  kind: string;
  title: string;
  body: string;
  link: string | null;
  entity_type: string | null;
  entity_id: string | null;
  read_at: string | null;
  created_at: string;
}

export interface NotificationListOut {
  items: Notification[];
  unread_count: number;
}

export interface JobEvent {
  id: string;
  type: string;
  from_stage: string | null;
  to_stage: string | null;
  note: string | null;
  meta?: Record<string, any> | null;
  created_at: string;
}

export interface JobApplication {
  id: string;
  company: string;
  role: string;
  stage: string;
  stage_label: string;
  recruiter_name: string | null;
  recruiter_email: string | null;
  job_description: string | null;
  application_link: string | null;
  location: string | null;
  applied_at: string | null;
  follow_up_at: string | null;
  interview_at: string | null;
  notes: string | null;
  position: number;
  source: string;
  created_at: string;
  updated_at: string;
  events: JobEvent[];
  original_text?: string | null;
  resume: Attachment | null;
  linked_tasks_count: number;
  follow_up_overdue: boolean;
}

export interface JobListOut {
  items: JobApplication[];
  total: number;
  stage_counts: Record<string, number>;
}

export interface JDExtract {
  company: string | null;
  role: string | null;
  recruiter_name: string | null;
  recruiter_email: string | null;
  application_link: string | null;
  location: string | null;
  summary: string | null;
  skills: string[];
  suggested_follow_up_days: number | null;
  notes: string | null;
  provider: string;
}

export interface EmailDraft {
  id: string;
  job_application_id: string | null;
  task_id: string | null;
  to_email: string | null;
  subject: string;
  body: string;
  purpose: string | null;
  status: string;
  provider: string | null;
  sent_at: string | null;
  message_id: string | null;
  error: string | null;
  generated_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface GmailStatus {
  configured: boolean;
  connected: boolean;
  email: string | null;
  can_connect: boolean;
}

export interface ImportOut {
  imported: Record<string, number>;
  mode: string;
  warnings: string[];
}
