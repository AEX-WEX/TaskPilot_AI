"use client";

/**
 * TanStack Query hooks: one per API resource, so every component shares the same cache entry.
 *
 * The first part of a query key names the resource, and `useRefreshTasks` relies on those names.
 * Defaults for staleTime and retries are in components/providers.tsx. Hooks that take an `id` do nothing
 * until it is set.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, errorMessage, qs } from "./api";
import type {
  AIUsage,
  AISettings,
  Analytics,
  Category,
  ConversationDetailOut,
  ConversationOut,
  Dashboard,
  EmailDraft,
  GmailStatus,
  JobApplication,
  JobListOut,
  NotificationListOut,
  Preferences,
  ProviderConfig,
  ProviderTestOut,
  SummaryOut,
  Task,
  TaskListOut,
  User,
} from "./types";
import { toast } from "sonner";

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

/** The signed-in user. AppShell uses its 401 error to send the visitor to the login page. */
export function useMe() {
  return useQuery<User>({
    queryKey: ["me"],
    queryFn: () => api.get<User>("/auth/me"),
    // Fail at once, so a signed-out visitor is redirected (or an unreachable server reported) without delay.
    retry: false,
    staleTime: 60_000,
  });
}

/** Dashboard data. Also feeds the counters in the menu, so it refreshes itself every two minutes. */
export function useDashboard() {
  return useQuery<Dashboard>({
    queryKey: ["dashboard"],
    queryFn: () => api.get<Dashboard>("/dashboard"),
    staleTime: 20_000,
    refetchInterval: 120_000,
  });
}

export interface TaskQueryParams {
  view?: string;
  search?: string;
  priority?: string;
  category?: string;
  tag?: string;
  sort?: string;
  status?: string;
  limit?: number;
}

/** A list of tasks. Empty filters become undefined, so "" and "not set" share one cache entry. */
export function useTasks(params: TaskQueryParams, enabled = true) {
  const clean: Record<string, string | number | undefined> = {
    view: params.view ?? "all",
    search: params.search || undefined,
    priority: params.priority || undefined,
    category: params.category || undefined,
    tag: params.tag || undefined,
    sort: params.sort || undefined,
    status: params.status || undefined,
    // 500 is the most the API allows.
    limit: params.limit ?? 500,
  };
  return useQuery<TaskListOut>({
    queryKey: ["tasks", clean],
    queryFn: () => api.get<TaskListOut>(`/tasks${qs(clean)}`),
    enabled,
    // Keep showing the old list while a new search or filter loads, so the page does not flicker.
    placeholderData: (prev) => prev,
  });
}

export function useTask(id: string | null) {
  return useQuery<Task>({
    queryKey: ["task", id],
    queryFn: () => api.get<Task>(`/tasks/${id}`),
    enabled: !!id,
  });
}

export function useCategories() {
  return useQuery<Category[]>({
    queryKey: ["categories"],
    queryFn: () => api.get<Category[]>("/categories"),
    staleTime: 60_000,
  });
}

export function useTags() {
  return useQuery<{ items: { id: string; name: string; count: number }[] }>({
    queryKey: ["tags"],
    queryFn: () => api.get("/tags"),
    staleTime: 60_000,
  });
}

/** Latest notifications, checked every minute. The server creates them in the background. */
export function useNotifications() {
  return useQuery<NotificationListOut>({
    queryKey: ["notifications"],
    queryFn: () => api.get<NotificationListOut>("/notifications?limit=30"),
    refetchInterval: 60_000,
    staleTime: 15_000,
  });
}

/** Past chats, without their messages. */
export function useConversations() {
  return useQuery<ConversationOut[]>({
    queryKey: ["conversations"],
    queryFn: () => api.get<ConversationOut[]>("/assistant/conversations"),
  });
}

/** One chat with its messages. lib/chat.ts also writes new replies straight into this cache entry. */
export function useConversation(id: string | null) {
  return useQuery<ConversationDetailOut>({
    queryKey: ["conversation", id],
    queryFn: () => api.get<ConversationDetailOut>(`/assistant/conversations/${id}`),
    enabled: !!id,
  });
}

export function useAISettings() {
  return useQuery<AISettings>({
    queryKey: ["ai", "settings"],
    queryFn: () => api.get<AISettings>("/ai/settings"),
  });
}

/** AI providers and their health. `refresh` makes the server check them again instead of using saved results. */
export function useProviders(refresh = false) {
  return useQuery<ProviderConfig[]>({
    queryKey: ["ai", "providers", refresh],
    queryFn: () => api.get<ProviderConfig[]>(`/ai/providers${refresh ? "?refresh=true" : ""}`),
    staleTime: 30_000,
  });
}

export function useAIUsage(days = 30) {
  return useQuery<AIUsage>({
    queryKey: ["ai", "usage", days],
    queryFn: () => api.get<AIUsage>(`/ai/usage?days=${days}`),
  });
}

export function usePreferences() {
  return useQuery<Preferences>({
    queryKey: ["preferences"],
    queryFn: () => api.get<Preferences>("/settings/preferences"),
  });
}

export function useAnalytics(days: number) {
  return useQuery<Analytics>({
    queryKey: ["analytics", days],
    queryFn: () => api.get<Analytics>(`/analytics?days=${days}`),
    placeholderData: (prev) => prev,
  });
}

/** Summary text for a period. With `ai` a model writes it, which is slower; otherwise it is built from rules. */
export function useSummary(period: string, ai: boolean) {
  return useQuery<SummaryOut>({
    queryKey: ["summary", period, ai],
    queryFn: () => api.get<SummaryOut>(`/analytics/summary?period=${period}&ai=${ai ? "true" : "false"}`),
    staleTime: 30_000,
  });
}

export function useJobs(params: { stage?: string; search?: string; active_only?: boolean } = {}) {
  return useQuery<JobListOut>({
    queryKey: ["jobs", params],
    queryFn: () => api.get<JobListOut>(`/jobs${qs(params)}`),
  });
}

export function useJob(id: string | null) {
  return useQuery<JobApplication>({
    queryKey: ["job", id],
    queryFn: () => api.get<JobApplication>(`/jobs/${id}`),
    enabled: !!id,
  });
}

export function useDrafts(params: { job_id?: string; status?: string } = {}) {
  return useQuery<EmailDraft[]>({
    queryKey: ["drafts", params],
    queryFn: () => api.get<EmailDraft[]>(`/emails${qs(params)}`),
  });
}

export function useGmailStatus() {
  return useQuery<GmailStatus>({
    queryKey: ["gmail", "status"],
    queryFn: () => api.get<GmailStatus>("/integrations/gmail/status"),
    staleTime: 60_000,
  });
}

// ---------------------------------------------------------------------------
// Cache invalidation + tiny mutation helpers
// ---------------------------------------------------------------------------

/**
 * Returns a function that invalidates every query that can display task data. Jobs are included because they
 * show linked tasks. If you add a query with task data, add its key here.
 */
export function useRefreshTasks() {
  const qc = useQueryClient();
  return () => {
    for (const key of [["tasks"], ["task"], ["dashboard"], ["categories"], ["analytics"], ["summary"], ["tags"], ["jobs"], ["job"], ["trash"]]) {
      qc.invalidateQueries({ queryKey: key });
    }
  };
}

/**
 * Mutation for a single task action: runs `fn`, refreshes task data and shows a toast.
 * `success` can be a function that returns null, for callers that show their own toast (e.g. with Undo).
 */
export function useTaskAction<TArgs = unknown, TResult = Task>(
  fn: (args: TArgs) => Promise<TResult>,
  options: { success?: string | ((result: TResult, args: TArgs) => string | null); error?: string } = {},
) {
  const refresh = useRefreshTasks();
  const qc = useQueryClient();
  return useMutation<TResult, Error, TArgs>({
    mutationFn: fn,
    onSuccess: (result, args) => {
      refresh();
      const msg = typeof options.success === "function" ? options.success(result, args) : options.success;
      if (msg) toast.success(msg);
    },
    onError: (err) => {
      toast.error(options.error ? `${options.error}: ${errorMessage(err)}` : errorMessage(err));
    },
    onSettled: () => {
      // Task actions can also change reminders. Reloaded after a failure too.
      qc.invalidateQueries({ queryKey: ["notifications"] });
    },
  });
}

/** Asks the server to check all AI providers now. A plain call, because Settings runs it from a button. */
export async function refreshProviderHealth() {
  return api.get<ProviderConfig[]>("/ai/providers?refresh=true");
}

/** Makes a test call to one AI provider and reports whether it works. */
export async function testProvider(provider: string, body: Record<string, unknown> = {}) {
  return api.post<ProviderTestOut>(`/ai/providers/${provider}/test`, body);
}
