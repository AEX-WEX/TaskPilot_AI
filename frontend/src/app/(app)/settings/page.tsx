/**
 * Settings page (/settings): one long page with five sections, each a component that loads and saves its own data.
 *
 * - AccountSection: name, timezone, password.
 * - AISection: AI mode, local model, cloud consent.
 * - ProvidersSection: model providers, their keys and health, and usage.
 * - PreferencesSection: working hours, reminders, summaries, focus categories.
 * - DataSection: export, import, clearing finished tasks, Gmail connection.
 *
 * Key rules: cloud providers are only used with the user's consent, and API keys never come back from the server in full.
 */
"use client";

import * as React from "react";
import { useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  Bell,
  Bot,
  CheckCircle2,
  Cloud,
  Database,
  Download,
  HardDrive,
  KeyRound,
  Keyboard,
  Loader2,
  Mail,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  UserRound,
  XCircle,
  Zap,
} from "lucide-react";
import { api, errorMessage } from "@/lib/api";
import {
  refreshProviderHealth,
  testProvider,
  useAISettings,
  useAIUsage,
  useCategories,
  useGmailStatus,
  useMe,
  usePreferences,
  useProviders,
  useRefreshTasks,
} from "@/lib/hooks";
import type { AISettings, GmailStatus, ImportOut, Preferences, ProviderConfig, ProviderTestOut } from "@/lib/types";
import { AI_MODES, RECOMMENDED_MODELS, WEEKDAYS } from "@/lib/constants";
import { cn, relativeTime } from "@/lib/utils";
import { Badge, Button, ErrorState, Field, Input, Label, Select, Skeleton, Toggle } from "@/components/ui";
import { ConfirmDialog, Modal, Tip } from "@/components/ui/overlays";
import { PageHeader } from "@/components/page-header";
import { useUI } from "@/stores/ui";

// ---------------------------------------------------------------------------
// Small helpers
// ---------------------------------------------------------------------------

/** Frame shared by all sections: icon, title, description and optional buttons on the right. */
function Card({
  id,
  icon,
  eyebrow,
  title,
  description,
  children,
  actions,
}: {
  id?: string;
  icon: React.ReactNode;
  eyebrow: string;
  title: string;
  description?: string;
  children: React.ReactNode;
  actions?: React.ReactNode;
}) {
  return (
    <section id={id} className="card scroll-mt-20 p-4 sm:p-5" aria-label={title}>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-3">
        <div className="flex items-start gap-3">
          <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-surface-2 text-ink-2 [&_svg]:h-4 [&_svg]:w-4">{icon}</span>
          <div>
            <div className="eyebrow !mb-0.5">{eyebrow}</div>
            <h2 className="font-display text-[22px] leading-tight tracking-[-0.01em] text-ink">{title}</h2>
            {description ? <p className="mt-1 max-w-2xl text-[13px] leading-relaxed text-muted">{description}</p> : null}
          </div>
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}

/** Timezones for the select. Always includes the saved one, even if this browser does not know it. */
function timezoneList(current?: string): string[] {
  let list: string[] = [];
  try {
    const fn = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf;
    if (typeof fn === "function") list = fn("timeZone");
  } catch {
    list = [];
  }
  // Older browsers cannot list timezones, so offer common ones.
  if (!list.length) {
    list = [
      "UTC", "Asia/Kolkata", "Asia/Dubai", "Asia/Singapore", "Asia/Tokyo", "Europe/London", "Europe/Berlin", "Europe/Paris",
      "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles", "Australia/Sydney",
    ];
  }
  if (current && !list.includes(current)) list = [current, ...list];
  return list;
}

// ---------------------------------------------------------------------------
// Account
// ---------------------------------------------------------------------------

/** Name, timezone and password. The email is shown but cannot be changed. */
function AccountSection() {
  const me = useMe();
  const qc = useQueryClient();
  const [name, setName] = React.useState("");
  const [timezone, setTimezone] = React.useState("UTC");
  // True once the form was filled from the server, so a later refetch does not overwrite what the user is typing.
  const [loaded, setLoaded] = React.useState(false);
  const [saving, setSaving] = React.useState(false);
  const [curPw, setCurPw] = React.useState("");
  const [newPw, setNewPw] = React.useState("");
  const [confirmPw, setConfirmPw] = React.useState("");
  const [changing, setChanging] = React.useState(false);

  React.useEffect(() => {
    if (me.data && !loaded) {
      setName(me.data.name);
      setTimezone(me.data.timezone || "UTC");
      setLoaded(true);
    }
  }, [me.data, loaded]);

  const zones = React.useMemo(() => timezoneList(me.data?.timezone), [me.data?.timezone]);
  const dirty = !!me.data && (name.trim() !== me.data.name || timezone !== me.data.timezone);

  /** Saves name and timezone, and puts the updated user in the cache so the whole app sees it. */
  async function saveProfile() {
    if (!name.trim()) {
      toast.error("Name can't be empty.");
      return;
    }
    setSaving(true);
    try {
      const updated = await api.patch("/auth/me", { name: name.trim(), timezone });
      qc.setQueryData(["me"], updated);
      toast.success("Profile updated.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  /** Changes the password. The server checks the current one. The fields are emptied only on success. */
  async function changePassword() {
    if (newPw.length < 8) {
      toast.error("New password must be at least 8 characters.");
      return;
    }
    if (newPw !== confirmPw) {
      toast.error("The new passwords don't match.");
      return;
    }
    setChanging(true);
    try {
      await api.post("/auth/change-password", { current_password: curPw, new_password: newPw });
      toast.success("Password changed.");
      setCurPw("");
      setNewPw("");
      setConfirmPw("");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setChanging(false);
    }
  }

  return (
    <Card icon={<UserRound />} eyebrow="Profile" title="Account" description="Your name, sign-in email and the timezone used for “today”, deadlines and reminders.">
      {me.isLoading ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <Skeleton className="h-16" />
          <Skeleton className="h-16" />
        </div>
      ) : (
        <div className="grid gap-5 lg:grid-cols-2">
          {/* Profile */}
          <div className="space-y-3.5">
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Name" htmlFor="acc-name">
                <Input id="acc-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
              </Field>
              <Field label="Email" htmlFor="acc-email" hint="Used to sign in.">
                <Input id="acc-email" value={me.data?.email ?? ""} disabled readOnly />
              </Field>
            </div>
            <Field label="Timezone" htmlFor="acc-tz" hint="Deadlines and “Today” are calculated in this timezone.">
              <Select id="acc-tz" value={timezone} onChange={(e) => setTimezone(e.target.value)}>
                {zones.map((z) => (
                  <option key={z} value={z}>
                    {z}
                  </option>
                ))}
              </Select>
            </Field>
            <Button variant="primary" size="sm" loading={saving} disabled={!dirty} onClick={() => void saveProfile()}>
              Save profile
            </Button>
          </div>

          {/* Password. A real form, so Enter works and password managers recognise it. */}
          <form
            className="space-y-3 rounded-2xl border border-line bg-surface-2/40 p-4"
            onSubmit={(e) => {
              e.preventDefault();
              void changePassword();
            }}
          >
            <div className="flex items-center gap-2 text-[13px] font-semibold text-ink">
              <KeyRound className="h-4 w-4 text-muted" /> Change password
            </div>
            <Field label="Current password" htmlFor="pw-cur">
              <Input id="pw-cur" type="password" autoComplete="current-password" value={curPw} onChange={(e) => setCurPw(e.target.value)} />
            </Field>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="New password" htmlFor="pw-new">
                <Input id="pw-new" type="password" autoComplete="new-password" value={newPw} onChange={(e) => setNewPw(e.target.value)} placeholder="At least 8 characters" />
              </Field>
              <Field label="Confirm new password" htmlFor="pw-confirm">
                <Input id="pw-confirm" type="password" autoComplete="new-password" value={confirmPw} onChange={(e) => setConfirmPw(e.target.value)} />
              </Field>
            </div>
            <Button type="submit" variant="outline" size="sm" loading={changing} disabled={!curPw || !newPw || !confirmPw}>
              Update password
            </Button>
          </form>
        </div>
      )}
    </Card>
  );
}

// ---------------------------------------------------------------------------
// AI settings
// ---------------------------------------------------------------------------

/** How the copilot picks a model, its limits, and whether cloud providers may be used at all. */
function AISection() {
  const qc = useQueryClient();
  const ai = useAISettings();
  // Local copy of the settings while editing. null until they are loaded.
  const [form, setForm] = React.useState<AISettings | null>(null);
  const [saving, setSaving] = React.useState(false);

  React.useEffect(() => {
    if (ai.data && !form) setForm(ai.data);
  }, [ai.data, form]);

  /** Saves the settings, then reloads all AI data, because the active providers depend on them. */
  async function save(patch: Partial<AISettings>, message = "AI settings saved.") {
    setSaving(true);
    try {
      const updated = await api.patch<AISettings>("/ai/settings", patch);
      setForm(updated);
      qc.setQueryData(["ai", "settings"], updated);
      await qc.invalidateQueries({ queryKey: ["ai"] });
      toast.success(message);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  if (ai.isLoading || !form) {
    return (
      <Card icon={<Bot />} eyebrow="Copilot" title="AI mode & local model">
        <Skeleton className="h-48" />
      </Card>
    );
  }
  if (ai.isError) {
    return (
      <Card icon={<Bot />} eyebrow="Copilot" title="AI mode & local model">
        <ErrorState message={errorMessage(ai.error)} onRetry={() => void ai.refetch()} />
      </Card>
    );
  }

  const dirty = JSON.stringify(form) !== JSON.stringify(ai.data);
  // The chosen mode can use the cloud, but consent is off. The backend then stays local, so say it clearly.
  const needsConsent = form.mode !== "local_only" && !form.cloud_consent;
  const cloudModes = form.mode === "cloud_preferred";

  return (
    <Card
      icon={<Bot />}
      eyebrow="Copilot"
      title="AI mode & local model"
      description="TaskPilot runs on your own machine by default. Choose how the copilot picks a model, tune timeouts, and decide explicitly whether cloud providers may ever be used."
    >
      {/* AI mode */}
      <div className="mb-4 grid gap-2.5 md:grid-cols-3" role="radiogroup" aria-label="AI mode">
        {AI_MODES.map((m) => {
          const active = form.mode === m.value;
          return (
            <button
              key={m.value}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => setForm({ ...form, mode: m.value })}
              className={cn(
                "rounded-2xl border p-3.5 text-left transition-all",
                active ? "border-orange bg-orange-soft/40 ring-2 ring-orange/20" : "border-line bg-surface hover:border-line-strong",
              )}
            >
              <div className="flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-[13.5px] font-semibold text-ink">
                  {m.value === "local_only" ? <HardDrive className="h-3.5 w-3.5" /> : <Cloud className="h-3.5 w-3.5" />}
                  {m.label}
                </span>
                <span className={cn("flex h-4 w-4 items-center justify-center rounded-full border-2", active ? "border-orange bg-orange" : "border-line-strong")}>
                  {active ? <span className="h-1.5 w-1.5 rounded-full bg-white" /> : null}
                </span>
              </div>
              <p className="mt-1.5 text-[12px] leading-snug text-ink-2">{m.blurb}</p>
            </button>
          );
        })}
      </div>

      {needsConsent ? (
        <div className="mb-4 flex items-start gap-2 rounded-xl border border-amber/35 bg-amber-soft/50 px-3 py-2.5 text-[12.5px] leading-snug text-ink-2">
          <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber" />
          <span>
            {cloudModes ? "Cloud-preferred" : "Local-preferred"} mode will only send data to a cloud provider after you switch on{" "}
            <span className="font-medium text-ink">cloud consent</span> below. Until then, everything stays on this machine or uses the built-in rules.
          </span>
        </div>
      ) : null}

      {/* Local model and call limits */}
      <div className="grid gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Local model (Ollama)" htmlFor="ai-model" hint="Exact Ollama tag, e.g. qwen3:4b." className="sm:col-span-2">
          <Input id="ai-model" list="ai-model-list" value={form.local_model} onChange={(e) => setForm({ ...form, local_model: e.target.value })} maxLength={160} />
          <datalist id="ai-model-list">
            {RECOMMENDED_MODELS.map((m) => (
              <option key={m.model} value={m.model} />
            ))}
          </datalist>
        </Field>
        <Field label="Temperature" htmlFor="ai-temp" hint="0 = deterministic, 1.5 = creative.">
          <Input id="ai-temp" type="number" min={0} max={1.5} step={0.1} value={form.temperature} onChange={(e) => setForm({ ...form, temperature: Number(e.target.value) })} />
        </Field>
        <Field label="Timeout (seconds)" htmlFor="ai-timeout" hint="Per model call.">
          <Input id="ai-timeout" type="number" min={5} max={300} value={form.timeout_seconds} onChange={(e) => setForm({ ...form, timeout_seconds: Number(e.target.value) })} />
        </Field>
        <Field label="Max output tokens" htmlFor="ai-maxtok" hint="Cap on each response.">
          <Input id="ai-maxtok" type="number" min={64} max={32000} value={form.max_tokens} onChange={(e) => setForm({ ...form, max_tokens: Number(e.target.value) })} />
        </Field>
      </div>

      {/* Suggestions; a click fills in the model name */}
      <div className="mt-3 rounded-xl border border-line bg-surface-2/50 px-3.5 py-2.5">
        <div className="eyebrow !mb-1 !text-[10px]">Recommended models</div>
        <ul className="grid gap-1 md:grid-cols-2">
          {RECOMMENDED_MODELS.map((m) => (
            <li key={m.model} className="text-[12px] leading-snug text-ink-2">
              <button type="button" className="mono font-semibold text-ink hover:text-orange hover:underline" onClick={() => setForm({ ...form, local_model: m.model })}>
                {m.model}
              </button>{" "}
              — {m.note}
            </li>
          ))}
        </ul>
      </div>

      {/* Switches: fallback, cloud consent, semantic search */}
      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <div className="flex items-start justify-between gap-3 rounded-xl border border-line p-3">
          <div>
            <div className="text-[13px] font-medium text-ink">Fallback chain</div>
            <p className="mt-0.5 text-[11.5px] leading-snug text-muted">If the first provider fails, try the next configured one before using built-in rules.</p>
          </div>
          <Toggle label="Fallback chain" checked={form.fallback_enabled} onChange={(v) => setForm({ ...form, fallback_enabled: v })} />
        </div>
        <div className="flex items-start justify-between gap-3 rounded-xl border border-line p-3">
          <div>
            <div className="text-[13px] font-medium text-ink">Cloud consent</div>
            <p className="mt-0.5 text-[11.5px] leading-snug text-muted">Explicit permission to send task text to the cloud providers you configured.</p>
          </div>
          <Toggle label="Cloud consent" checked={form.cloud_consent} onChange={(v) => setForm({ ...form, cloud_consent: v })} />
        </div>
        <div className="flex items-start justify-between gap-3 rounded-xl border border-line p-3">
          <div>
            <div className="text-[13px] font-medium text-ink">Semantic search</div>
            <p className="mt-0.5 text-[11.5px] leading-snug text-muted">Local embeddings for assistant context retrieval. No network calls.</p>
          </div>
          <Toggle label="Semantic search" checked={form.embedding_enabled} onChange={(v) => setForm({ ...form, embedding_enabled: v })} />
        </div>
      </div>

      {/* Nothing above is saved until this button is pressed */}
      <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
        {dirty ? (
          <Button variant="ghost" size="sm" onClick={() => setForm(ai.data ?? null)} disabled={saving}>
            Discard changes
          </Button>
        ) : null}
        <Button variant="signal" size="sm" loading={saving} disabled={!dirty} onClick={() => void save(form)}>
          Save AI settings
        </Button>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Providers
// ---------------------------------------------------------------------------

/**
 * State of the provider dialog. Numbers are kept as text, so an empty field can mean "use the global setting".
 * apiKey only holds a newly typed key. The saved key is never loaded; "masked" is a shortened version to show.
 */
interface ProviderForm {
  provider: string;
  label: string;
  enabled: boolean;
  model: string;
  baseUrl: string;
  apiKey: string;
  clearKey: boolean;
  temperature: string;
  timeout: string;
  maxTokens: string;
  hasKey: boolean;
  masked: string | null;
  requiresKey: boolean;
  isLocal: boolean;
  defaultBaseUrl: string | null;
  suggestedModel: string | null;
  knownModels: string[];
}

/** Badge colour for a provider's health status. Not used at the moment. */
function statusTone(status?: string): "pine" | "orange" | "amber" | "slate" | "aster" {
  if (status === "ok" || status === "healthy" || status === "online") return "pine";
  if (status === "error" || status === "unhealthy" || status === "unreachable") return "orange";
  if (status === "unconfigured") return "slate";
  if (status === "degraded") return "amber";
  return "slate";
}

/** List of model providers with health and test buttons, the usage overview, and the dialog to configure one. */
function ProvidersSection() {
  const qc = useQueryClient();
  const providers = useProviders();
  const usage = useAIUsage(30);
  const [refreshing, setRefreshing] = React.useState(false);
  // The provider being tested, and the last test result of each. Results are not kept after leaving the page.
  const [testing, setTesting] = React.useState<string | null>(null);
  const [results, setResults] = React.useState<Record<string, ProviderTestOut>>({});
  // The provider open in the dialog; null = closed.
  const [editing, setEditing] = React.useState<ProviderForm | null>(null);
  const [saving, setSaving] = React.useState(false);

  /** Asks the server to check every provider again instead of using its cached answers. */
  async function refresh() {
    setRefreshing(true);
    try {
      const fresh = await refreshProviderHealth();
      // Same key as useProviders() uses, so the list below updates without another request.
      qc.setQueryData(["ai", "providers", false], fresh);
      toast.success("Provider health refreshed.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setRefreshing(false);
    }
  }

  /** Tests the connection with the saved configuration. Does not ask the model to write anything. */
  async function runTest(p: ProviderConfig) {
    setTesting(p.provider);
    try {
      const res = await testProvider(p.provider, {});
      setResults((prev) => ({ ...prev, [p.provider]: res }));
      if (res.ok) toast.success(`${p.label}: ${res.detail}`);
      else toast.error(`${p.label}: ${res.detail}`);
      await qc.invalidateQueries({ queryKey: ["ai", "providers"] });
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setTesting(null);
    }
  }

  /** Opens the dialog, filled with the saved values. */
  function openEdit(p: ProviderConfig) {
    setEditing({
      provider: p.provider,
      label: p.label,
      enabled: p.enabled,
      model: p.model ?? "",
      baseUrl: p.base_url ?? "",
      apiKey: "",
      clearKey: false,
      temperature: p.temperature !== null && p.temperature !== undefined ? String(p.temperature) : "",
      timeout: p.timeout_seconds !== null && p.timeout_seconds !== undefined ? String(p.timeout_seconds) : "",
      maxTokens: p.max_tokens !== null && p.max_tokens !== undefined ? String(p.max_tokens) : "",
      hasKey: p.has_api_key,
      masked: p.api_key_masked,
      requiresKey: p.requires_api_key,
      isLocal: p.is_local,
      defaultBaseUrl: p.default_base_url,
      suggestedModel: p.suggested_model,
      knownModels: p.health?.models ?? [],
    });
  }

  /** Saves the provider. The server encrypts the key and checks the health again. */
  async function saveProvider() {
    if (!editing) return;
    const f = editing;
    if (f.requiresKey && !f.isLocal && !f.hasKey && !f.apiKey.trim()) {
      toast.error(`${f.label} needs an API key before it can be enabled.`);
      return;
    }
    // null clears a value, so the provider falls back to its default.
    const body: Record<string, unknown> = {
      enabled: f.enabled,
      model: f.model.trim() || null,
      base_url: f.baseUrl.trim() || null,
      temperature: f.temperature.trim() === "" ? null : Number(f.temperature),
      timeout_seconds: f.timeout.trim() === "" ? null : Number(f.timeout),
      max_tokens: f.maxTokens.trim() === "" ? null : Number(f.maxTokens),
    };
    // Only send a key when a new one was typed. Leaving it out keeps the stored key.
    if (f.apiKey.trim()) body.api_key = f.apiKey.trim();
    if (f.clearKey) body.clear_api_key = true;
    setSaving(true);
    try {
      await api.put(`/ai/providers/${f.provider}`, body);
      await qc.invalidateQueries({ queryKey: ["ai"] });
      toast.success(`${f.label} saved.${f.isLocal ? "" : " The key is encrypted at rest."}`);
      setEditing(null);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card
      icon={<Zap />}
      eyebrow="Model routing"
      title="AI providers"
      description="Ollama is the free local default. Cloud providers are optional — add a key, test the connection, and they only enter the chain when your AI mode and consent allow it."
      actions={
        <Button variant="outline" size="sm" loading={refreshing} onClick={() => void refresh()}>
          {!refreshing ? <RefreshCw className="h-3.5 w-3.5" /> : null} Refresh health
        </Button>
      }
    >
      {providers.isLoading ? (
        <div className="space-y-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-20 rounded-2xl" />
          ))}
        </div>
      ) : providers.isError ? (
        <ErrorState message={errorMessage(providers.error)} onRetry={() => void providers.refetch()} />
      ) : (
        <div className="space-y-2">
          {/* One card per provider. "In active chain" means the router may use it with the current mode and consent. */}
          {(providers.data ?? []).map((p) => {
            const health = p.health ?? {};
            const res = results[p.provider];
            const circuitState = p.circuit?.state ?? "closed";
            return (
              <article
                key={p.provider}
                className={cn(
                  "rounded-2xl border p-3.5 transition-colors",
                  p.in_active_chain ? "border-pine/35 bg-pine-soft/20" : "border-line bg-surface",
                )}
              >
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="flex h-7 w-7 items-center justify-center rounded-full bg-surface-2 text-ink-2">
                        {p.is_local ? <HardDrive className="h-3.5 w-3.5" /> : <Cloud className="h-3.5 w-3.5" />}
                      </span>
                      <span className="text-[14px] font-semibold text-ink">{p.label}</span>
                      <Badge tone={p.is_local ? "pine" : "slate"} className="!py-0 !text-[10px]">
                        {p.is_local ? "Local · free" : "Cloud"}
                      </Badge>
                      {p.in_active_chain ? (
                        <Badge tone="pine" className="!py-0 !text-[10px]">
                          <CheckCircle2 className="h-2.5 w-2.5" /> In active chain
                        </Badge>
                      ) : null}
                      {!p.enabled ? (
                        <Badge tone="slate" className="!py-0 !text-[10px]">
                          Disabled
                        </Badge>
                      ) : null}
                    </div>
                    {/* Model and address */}
                    <div className="mono mt-1.5 truncate text-[11.5px] text-ink-2">
                      {p.model || p.suggested_model || "no model set"}
                      <span className="text-muted"> · {p.base_url || p.default_base_url || "default endpoint"}</span>
                    </div>
                    {/* Health, stored key, circuit breaker and last test */}
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11.5px]">
                      <span className="inline-flex items-center gap-1">
                        {health.status === "ok" || health.status === "healthy" || health.status === "online" ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-pine" />
                        ) : health.status === "unconfigured" ? (
                          <KeyRound className="h-3.5 w-3.5 text-muted" />
                        ) : health.status ? (
                          <XCircle className="h-3.5 w-3.5 text-orange" />
                        ) : (
                          <span className="h-3.5 w-3.5 rounded-full border border-line" />
                        )}
                        <span className="text-ink-2">{health.status || "not checked"}</span>
                        {health.detail ? <span className="text-muted">— {String(health.detail).slice(0, 90)}</span> : null}
                      </span>
                      {typeof health.latency_ms === "number" && health.latency_ms !== null ? (
                        <span className="mono text-muted">{Math.round(health.latency_ms)} ms</span>
                      ) : null}
                      {p.has_api_key ? (
                        <span className="mono inline-flex items-center gap-1 text-muted">
                          <ShieldCheck className="h-3 w-3 text-pine" /> key {p.api_key_masked || "stored"}
                        </span>
                      ) : null}
                      {/* After repeated failures the router stops using a provider for a while; the circuit is then not "closed". */}
                      {circuitState !== "closed" && circuitState !== "ok" ? (
                        <span className="mono inline-flex items-center gap-1 text-amber">circuit {circuitState}</span>
                      ) : null}
                      {res ? (
                        <span className={cn("mono inline-flex items-center gap-1", res.ok ? "text-pine" : "text-orange")}>
                          test: {res.ok ? "ok" : res.status}
                          {res.latency_ms ? ` · ${res.latency_ms} ms` : ""}
                        </span>
                      ) : null}
                    </div>
                    {res?.detail ? <p className={cn("mt-1 text-[11.5px]", res.ok ? "text-muted" : "text-orange")}>{res.detail}</p> : null}
                    {res?.models?.length ? (
                      <p className="mono mt-0.5 truncate text-[10.5px] text-muted">models: {res.models.slice(0, 8).join(", ")}</p>
                    ) : null}
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    <Button variant="outline" size="xs" loading={testing === p.provider} onClick={() => void runTest(p)}>
                      Test
                    </Button>
                    <Button variant="subtle" size="xs" onClick={() => openEdit(p)}>
                      Configure
                    </Button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {/* Usage */}
      <div className="mt-4 rounded-2xl border border-line bg-surface-2/40 p-3.5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="eyebrow !mb-0">Usage · last 30 days</div>
          {usage.data ? <span className="mono text-[11px] text-muted">{usage.data.total_tokens.toLocaleString()} tokens · avg {Math.round(usage.data.avg_latency_ms)} ms</span> : null}
        </div>
        {usage.data && <div className="mt-2 text-xs text-muted">
          {usage.data.approval_rate == null ? "No assistant decisions yet" :
            `${usage.data.approval_rate}% approved across ${usage.data.approval_count} assistant decisions`}
          {!!usage.data.workflow_costs?.length && <details className="mt-2">
            <summary className="cursor-pointer font-medium text-ink">Estimated API cost by workflow</summary>
            {usage.data.workflow_costs.map((cost) => (
              <div key={cost.workflow} className="mt-1 flex justify-between gap-2">
                <span>{cost.workflow.replaceAll("_", " ")}</span>
                <span>{cost.unpriced ? `Incomplete (${cost.unpriced} unpriced calls)` : `$${cost.usd.toFixed(6)}`}</span>
              </div>
            ))}
          </details>}
        </div>}
        {usage.isLoading ? (
          <Skeleton className="mt-2 h-12" />
        ) : usage.data ? (
          usage.data.total_calls === 0 ? (
            <p className="mt-1.5 text-[12.5px] text-muted">No model calls yet. Built-in rules handled everything so far — free and instant.</p>
          ) : (
            <div className="mt-2 space-y-1.5">
              <div className="mono flex flex-wrap gap-x-4 gap-y-1 text-[11.5px] text-ink-2">
                <span>{usage.data.total_calls} calls</span>
                <span className="text-pine">{usage.data.successful_calls} ok</span>
                <span className={usage.data.failed_calls ? "text-orange" : "text-muted"}>{usage.data.failed_calls} failed</span>
                <span className="text-muted">{usage.data.fallback_calls} fallbacks</span>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {usage.data.p50_latency_ms != null && (
                  <div className="w-full text-xs text-muted">
                    Successful calls &middot; p50 {usage.data.p50_latency_ms} ms &middot; p95 {usage.data.p95_latency_ms} ms &middot; {usage.data.tokens_per_success} tokens per call
                  </div>
                )}
                {usage.data.by_provider.map((b) => (
                  <span key={b.provider} className="mono rounded-full border border-line bg-surface px-2 py-0.5 text-[11px] text-ink-2">
                    {b.provider}: {b.calls} calls
                    {b.calls > 0 && typeof b.success === "number" && ` / ${((b.calls - b.success) * 100 / b.calls).toFixed(1)}% failed`}
                    {typeof b.failed === "number" && b.failed > 0 ? ` (${b.failed} failed)` : ""}
                  </span>
                ))}
              </div>
              {usage.data.recent?.length ? (
                <details className="pt-1">
                  <summary className="cursor-pointer text-[12px] font-medium text-muted hover:text-ink">Recent calls</summary>
                  <ul className="mt-1.5 space-y-1">
                    {usage.data.recent.slice(0, 8).map((r, i) => (
                      <li key={i} className="mono flex flex-wrap items-center gap-x-2 text-[11px] text-muted">
                        <span className="text-ink-2">{String(r.provider ?? "")}</span>
                        <span>{String(r.model ?? "")}</span>
                        <span>{String(r.task_type ?? r.kind ?? "")}</span>
                        <span className={r.ok === false || r.success === false ? "text-orange" : "text-pine"}>{r.ok === false || r.success === false ? "failed" : "ok"}</span>
                        {r.latency_ms ? <span>{Math.round(Number(r.latency_ms))} ms</span> : null}
                        <span>{relativeTime(String(r.created_at ?? ""))}</span>
                      </li>
                    ))}
                  </ul>
                </details>
              ) : null}
            </div>
          )
        ) : null}
      </div>

      {/* Provider edit modal */}
      <Modal
        open={!!editing}
        onOpenChange={(open) => {
          if (!open) setEditing(null);
        }}
        eyebrow="Provider configuration"
        title={editing ? editing.label : "Provider"}
        description={
          editing?.isLocal
            ? "Point TaskPilot at your local Ollama instance and pick the model to use. No API key or payment needed."
            : "Cloud providers are optional. Keys are encrypted at rest and never sent back to the browser in full."
        }
        className="!w-[600px]"
        footer={
          <>
            <Button variant="outline" size="sm" onClick={() => setEditing(null)} disabled={saving}>
              Cancel
            </Button>
            <Button variant="signal" size="sm" loading={saving} onClick={() => void saveProvider()}>
              Save provider
            </Button>
          </>
        }
      >
        {editing ? (
          <div className="space-y-3.5">
            <div className="flex items-center justify-between rounded-xl border border-line bg-surface-2/50 px-3 py-2.5">
              <div>
                <div className="text-[13px] font-medium text-ink">Enabled</div>
                <div className="text-[11.5px] text-muted">Allow this provider to be used when the mode and consent permit it.</div>
              </div>
              <Toggle label="Enabled" checked={editing.enabled} onChange={(v) => setEditing({ ...editing, enabled: v })} />
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Model" htmlFor="pv-model" hint={editing.suggestedModel ? `Suggested: ${editing.suggestedModel}` : undefined}>
                <Input id="pv-model" list="pv-models" value={editing.model} onChange={(e) => setEditing({ ...editing, model: e.target.value })} placeholder={editing.suggestedModel || "model name"} />
                <datalist id="pv-models">
                  {[editing.suggestedModel, ...editing.knownModels].filter(Boolean).map((m) => (
                    <option key={m as string} value={m as string} />
                  ))}
                </datalist>
              </Field>
              <Field label="Base URL" htmlFor="pv-url" hint={editing.defaultBaseUrl ? `Default: ${editing.defaultBaseUrl}` : "Leave blank for the default endpoint."}>
                <Input id="pv-url" value={editing.baseUrl} onChange={(e) => setEditing({ ...editing, baseUrl: e.target.value })} placeholder={editing.defaultBaseUrl || "https://…"} />
              </Field>
            </div>

            {/* Local models need no key, so show how to install one instead */}
            {!editing.isLocal ? (
              <Field
                label="API key"
                htmlFor="pv-key"
                hint={
                  editing.hasKey
                    ? `A key is stored (${editing.masked || "hidden"}). Leave blank to keep it, or type a new one to replace it.`
                    : editing.requiresKey
                      ? "Required. Stored encrypted with Fernet; never shown again after saving."
                      : "Optional for this provider."
                }
              >
                <Input
                  id="pv-key"
                  type="password"
                  autoComplete="off"
                  value={editing.apiKey}
                  onChange={(e) => setEditing({ ...editing, apiKey: e.target.value, clearKey: false })}
                  placeholder={editing.hasKey ? "•••••••• (stored)" : "Paste your API key"}
                  disabled={editing.clearKey}
                />
                {/* Removing the stored key and typing a new one exclude each other */}
                {editing.hasKey ? (
                  <label className="mt-1.5 inline-flex cursor-pointer items-center gap-1.5 text-[12px] text-ink-2">
                    <input
                      type="checkbox"
                      checked={editing.clearKey}
                      onChange={(e) => setEditing({ ...editing, clearKey: e.target.checked, apiKey: "" })}
                      className="accent-[#D9482B]"
                    />
                    Remove the stored key
                  </label>
                ) : null}
              </Field>
            ) : (
              <p className="rounded-xl border border-pine/25 bg-pine-soft/40 px-3 py-2 text-[12px] leading-snug text-ink-2">
                Local models run on your hardware through Ollama — free, private, and no key needed. Install with{" "}
                <code className="mono rounded bg-surface px-1">ollama pull {editing.model || editing.suggestedModel || "qwen3:4b"}</code>.
              </p>
            )}

            {/* Limits for this provider only */}
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Temperature" htmlFor="pv-temp" hint="Overrides the global default.">
                <Input id="pv-temp" type="number" min={0} max={1.5} step={0.1} value={editing.temperature} onChange={(e) => setEditing({ ...editing, temperature: e.target.value })} placeholder="default" />
              </Field>
              <Field label="Timeout (s)" htmlFor="pv-timeout">
                <Input id="pv-timeout" type="number" min={5} max={300} value={editing.timeout} onChange={(e) => setEditing({ ...editing, timeout: e.target.value })} placeholder="default" />
              </Field>
              <Field label="Max tokens" htmlFor="pv-max">
                <Input id="pv-max" type="number" min={16} max={32000} value={editing.maxTokens} onChange={(e) => setEditing({ ...editing, maxTokens: e.target.value })} placeholder="default" />
              </Field>
            </div>
          </div>
        ) : null}
      </Modal>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Preferences + notifications
// ---------------------------------------------------------------------------

/** Working hours, reminder time, daily and weekly summaries, browser notifications and focus categories. */
function PreferencesSection() {
  const qc = useQueryClient();
  const prefs = usePreferences();
  const categories = useCategories();
  const [form, setForm] = React.useState<Preferences | null>(null);
  const [saving, setSaving] = React.useState(false);
  // What the browser allows. This is separate from the saved on/off setting; both are needed to show a notification.
  const [permission, setPermission] = React.useState<NotificationPermission | "unsupported">("default");

  React.useEffect(() => {
    if (prefs.data && !form) setForm(prefs.data);
  }, [prefs.data, form]);

  // Read in an effect, because the server that renders the page first has no Notification object.
  React.useEffect(() => {
    if (typeof window === "undefined") return;
    if (!("Notification" in window)) setPermission("unsupported");
    else setPermission(Notification.permission);
  }, []);

  /** Saves only the fields shown here. Priority weights belong to the same record but are left alone. */
  async function save() {
    if (!form) return;
    setSaving(true);
    try {
      const updated = await api.patch<Preferences>("/settings/preferences", {
        focus_categories: form.focus_categories,
        reminder_lead_minutes: Number(form.reminder_lead_minutes),
        daily_summary_enabled: form.daily_summary_enabled,
        daily_summary_time: form.daily_summary_time,
        weekly_summary_enabled: form.weekly_summary_enabled,
        weekly_summary_day: Number(form.weekly_summary_day),
        weekly_summary_time: form.weekly_summary_time,
        browser_notifications: form.browser_notifications,
        work_start: form.work_start,
        work_end: form.work_end,
        workdays: form.workdays,
      });
      setForm(updated);
      qc.setQueryData(["preferences"], updated);
      toast.success("Preferences saved. Reminders and summaries will follow these settings.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  if (prefs.isLoading || !form) {
    return (
      <Card icon={<Bell />} eyebrow="Rhythm" title="Planning preferences & reminders">
        <Skeleton className="h-48" />
      </Card>
    );
  }
  if (prefs.isError) {
    return (
      <Card icon={<Bell />} eyebrow="Rhythm" title="Planning preferences & reminders">
        <ErrorState message={errorMessage(prefs.error)} onRetry={() => void prefs.refetch()} />
      </Card>
    );
  }

  const dirty = JSON.stringify(form) !== JSON.stringify(prefs.data);
  const cats = categories.data ?? [];

  /** Shows the browser's permission question. If the user says no, reminders still appear inside the app. */
  async function askPermission() {
    if (typeof window === "undefined" || !("Notification" in window)) return;
    const res = await Notification.requestPermission();
    setPermission(res);
    if (res === "granted") toast.success("Browser notifications enabled.");
    else toast.message("Browser notifications were not granted — in-app notifications still work.");
  }

  /** Adds or removes a working day. The number is the position in WEEKDAYS. */
  function toggleWorkday(i: number) {
    setForm((prev) => {
      if (!prev) return prev;
      const has = prev.workdays.includes(i);
      return { ...prev, workdays: has ? prev.workdays.filter((d) => d !== i) : [...prev.workdays, i].sort() };
    });
  }

  function toggleFocus(slug: string) {
    setForm((prev) => {
      if (!prev) return prev;
      const has = prev.focus_categories.includes(slug);
      return { ...prev, focus_categories: has ? prev.focus_categories.filter((s) => s !== slug) : [...prev.focus_categories, slug] };
    });
  }

  return (
    <Card
      icon={<Bell />}
      eyebrow="Rhythm"
      title="Planning preferences & reminders"
      description="Working hours shape suggested time slots, reminder lead time drives due-soon notifications, and focus categories get extra weight in the prioritisation mix."
    >
      {/* Working hours and reminder time */}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="space-y-3.5 rounded-2xl border border-line p-3.5">
          <div className="text-[13px] font-semibold text-ink">Working hours</div>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Start" htmlFor="pr-start">
              <Input id="pr-start" type="time" value={form.work_start} onChange={(e) => setForm({ ...form, work_start: e.target.value })} />
            </Field>
            <Field label="End" htmlFor="pr-end">
              <Input id="pr-end" type="time" value={form.work_end} onChange={(e) => setForm({ ...form, work_end: e.target.value })} />
            </Field>
          </div>
          <div>
            <Label>Workdays</Label>
            <div className="flex flex-wrap gap-1">
              {WEEKDAYS.map((d, i) => (
                <button
                  key={d}
                  type="button"
                  aria-pressed={form.workdays.includes(i)}
                  onClick={() => toggleWorkday(i)}
                  className={cn(
                    "mono h-7 rounded-full border px-2 text-[11px] font-medium transition-colors",
                    form.workdays.includes(i) ? "border-ink bg-ink text-paper" : "border-line bg-surface text-muted hover:text-ink",
                  )}
                >
                  {d}
                </button>
              ))}
            </div>
          </div>
          <Field label="Remind me before a deadline (minutes)" htmlFor="pr-lead" hint="Due-soon reminders are generated once per task and never duplicated.">
            <Input
              id="pr-lead"
              type="number"
              min={0}
              max={10080}
              value={form.reminder_lead_minutes}
              onChange={(e) => setForm({ ...form, reminder_lead_minutes: Number(e.target.value) })}
            />
          </Field>
        </div>

        {/* Summaries and browser notifications */}
        <div className="space-y-3.5 rounded-2xl border border-line p-3.5">
          <div className="text-[13px] font-semibold text-ink">Summaries & notifications</div>
          <div className="flex items-center justify-between gap-3">
            <div>
              <div className="text-[13px] text-ink">Daily summary</div>
              <div className="text-[11.5px] text-muted">A morning brief notification.</div>
            </div>
            <div className="flex items-center gap-2">
              <Input
                type="time"
                aria-label="Daily summary time"
                className="!h-8 !w-[110px]"
                value={form.daily_summary_time}
                onChange={(e) => setForm({ ...form, daily_summary_time: e.target.value })}
              />
              <Toggle label="Daily summary" checked={form.daily_summary_enabled} onChange={(v) => setForm({ ...form, daily_summary_enabled: v })} />
            </div>
          </div>
          <div className="flex items-center justify-between gap-3">
            <div>
              <div className="text-[13px] text-ink">Weekly review</div>
              <div className="text-[11.5px] text-muted">A recap of what moved and what&apos;s next.</div>
            </div>
            <div className="flex items-center gap-2">
              <Select
                aria-label="Weekly summary day"
                className="!h-8 !w-[92px] !text-[12px]"
                value={form.weekly_summary_day}
                onChange={(e) => setForm({ ...form, weekly_summary_day: Number(e.target.value) })}
              >
                {WEEKDAYS.map((d, i) => (
                  <option key={d} value={i}>
                    {d}
                  </option>
                ))}
              </Select>
              <Input
                type="time"
                aria-label="Weekly summary time"
                className="!h-8 !w-[100px]"
                value={form.weekly_summary_time}
                onChange={(e) => setForm({ ...form, weekly_summary_time: e.target.value })}
              />
              <Toggle label="Weekly summary" checked={form.weekly_summary_enabled} onChange={(v) => setForm({ ...form, weekly_summary_enabled: v })} />
            </div>
          </div>
          <div className="flex items-start justify-between gap-3 border-t border-line pt-3">
            <div>
              <div className="text-[13px] text-ink">Browser notifications</div>
              <div className="mt-0.5 text-[11.5px] leading-snug text-muted">
                {permission === "granted"
                  ? "Permission granted. New reminders appear as desktop notifications while TaskPilot is open."
                  : permission === "denied"
                    ? "Blocked in your browser settings. In-app notifications still work."
                    : permission === "unsupported"
                      ? "This browser doesn't support desktop notifications."
                      : "Allow notifications to see reminders even when this tab is in the background."}
              </div>
              {permission !== "granted" && permission !== "unsupported" && permission !== "denied" ? (
                <Button variant="outline" size="xs" className="mt-2" onClick={() => void askPermission()}>
                  Enable browser notifications
                </Button>
              ) : null}
            </div>
            <Toggle label="Browser notifications" checked={form.browser_notifications} onChange={(v) => setForm({ ...form, browser_notifications: v })} />
          </div>
        </div>
      </div>

      {/* Focus categories: they raise the priority score of their tasks */}
      <div className="mt-4">
        <Label>Focus categories</Label>
        <p className="mb-2 text-[11.5px] text-muted">Selected categories get extra weight when the priority engine scores tasks.</p>
        <div className="flex flex-wrap gap-1.5">
          {cats.map((c) => {
            const active = form.focus_categories.includes(c.slug);
            return (
              <button
                key={c.id}
                type="button"
                aria-pressed={active}
                onClick={() => toggleFocus(c.slug)}
                className={cn(
                  "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[12px] font-medium transition-colors",
                  active ? "border-ink bg-ink text-paper" : "border-line bg-surface text-ink-2 hover:border-line-strong hover:text-ink",
                )}
              >
                <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: active ? "#fff" : c.color }} />
                {c.name}
              </button>
            );
          })}
        </div>
      </div>

      {/* Save or discard */}
      <div className="mt-4 flex flex-wrap items-center justify-end gap-2">
        {dirty ? (
          <Button variant="ghost" size="sm" onClick={() => setForm(prefs.data ?? null)} disabled={saving}>
            Discard changes
          </Button>
        ) : null}
        <Button variant="signal" size="sm" loading={saving} disabled={!dirty} onClick={() => void save()}>
          Save preferences
        </Button>
      </div>
    </Card>
  );
}

// ---------------------------------------------------------------------------
// Data, Gmail, shortcuts
// ---------------------------------------------------------------------------

/** Export and import, clearing finished tasks, and the Gmail connection used to send email drafts. */
function DataSection() {
  const qc = useQueryClient();
  const refresh = useRefreshTasks();
  const gmail = useGmailStatus();
  const setShortcutsOpen = useUI((s) => s.setShortcutsOpen);
  const fileRef = React.useRef<HTMLInputElement>(null);
  const [exporting, setExporting] = React.useState(false);
  // A chosen file is read and kept here first. It is only sent after the user has seen what is in it.
  const [importData, setImportData] = React.useState<Record<string, unknown> | null>(null);
  const [importName, setImportName] = React.useState("");
  const [importMode, setImportMode] = React.useState<"merge" | "replace">("merge");
  const [importing, setImporting] = React.useState(false);
  const [confirmClear, setConfirmClear] = React.useState(false);
  const [clearing, setClearing] = React.useState(false);

  // Gmail OAuth callback lands on /settings?gmail=connected|error
  React.useEffect(() => {
    if (typeof window === "undefined") return;
    const sp = new URLSearchParams(window.location.search);
    const g = sp.get("gmail");
    if (!g) return;
    if (g === "connected") toast.success("Gmail connected. You can now send drafts with explicit approval.");
    else toast.error(`Gmail connection failed${sp.get("reason") ? `: ${sp.get("reason")}` : "."}`);
    // Clean the address, so a page refresh does not show the message again.
    sp.delete("gmail");
    sp.delete("reason");
    const q = sp.toString();
    window.history.replaceState({}, "", `${window.location.pathname}${q ? `?${q}` : ""}`);
  }, []);

  /** Downloads all data as one JSON file. The file is made in the browser with a temporary link. */
  async function exportData() {
    setExporting(true);
    try {
      const data = await api.get<Record<string, unknown>>("/settings/export");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `taskpilot-export-${new Date().toISOString().slice(0, 10)}.json`;
      a.click();
      URL.revokeObjectURL(url);
      toast.success("Export downloaded. Keep it somewhere safe — it contains all your tasks and job applications.");
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setExporting(false);
    }
  }

  /** Reads the chosen file and checks that it is a JSON object. The server checks its content on import. */
  function pickImport(file: File) {
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = JSON.parse(String(reader.result));
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("Expected a TaskPilot export object.");
        setImportData(parsed as Record<string, unknown>);
        setImportName(file.name);
      } catch (err) {
        toast.error(`That file couldn't be read as JSON: ${errorMessage(err)}`);
      }
    };
    reader.onerror = () => toast.error("Couldn't read that file.");
    reader.readAsText(file);
  }

  /**
   * Sends the file to the server. "merge" adds to the current data; "replace" deletes the current data first.
   * Afterwards every query is reloaded, because an import can change anything.
   */
  async function runImport() {
    if (!importData) return;
    setImporting(true);
    try {
      const res = await api.post<ImportOut>("/settings/import", { data: importData, mode: importMode });
      const parts = Object.entries(res.imported)
        .filter(([, n]) => n > 0)
        .map(([k, n]) => `${n} ${k.replace(/_/g, " ")}`);
      toast.success(parts.length ? `Imported ${parts.join(", ")}.` : "Nothing new to import.");
      for (const w of res.warnings ?? []) toast.message(w);
      await qc.invalidateQueries();
      refresh();
      setImportData(null);
      setImportName("");
      // Empty the input, otherwise choosing the same file again would not trigger a change event.
      if (fileRef.current) fileRef.current.value = "";
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setImporting(false);
    }
  }

  /** Moves all finished tasks to the trash. */
  async function clearCompleted() {
    setClearing(true);
    try {
      const res = await api.post<{ deleted: number }>("/tasks/clear-completed");
      toast.success(`Cleared ${res.deleted} finished task${res.deleted === 1 ? "" : "s"}.`);
      refresh();
      setConfirmClear(false);
    } catch (err) {
      toast.error(errorMessage(err));
    } finally {
      setClearing(false);
    }
  }

  /** Leaves the app for Google's consent page. Google sends the user back to this page (see the effect above). */
  async function connectGmail() {
    try {
      const res = await api.get<{ auth_url: string | null; configured: boolean }>("/integrations/gmail/connect");
      if (res.auth_url) window.location.href = res.auth_url;
      else toast.error("Gmail OAuth isn't configured on the server. Drafts still work — copy them into your email client.");
    } catch (err) {
      toast.error(errorMessage(err));
    }
  }

  /** Makes the server forget the Gmail tokens. Drafts are kept. */
  async function disconnectGmail() {
    try {
      await api.del("/integrations/gmail");
      await qc.invalidateQueries({ queryKey: ["gmail"] });
      toast.success("Gmail disconnected. Drafts remain, but sending is off.");
    } catch (err) {
      toast.error(errorMessage(err));
    }
  }

  const g: GmailStatus | undefined = gmail.data;

  return (
    <>
      <div className="grid gap-4 lg:grid-cols-2">
        {/* Export, import, clear */}
        <Card
          icon={<Database />}
          eyebrow="Portability"
          title="Data, export & import"
          description="Everything you create belongs to you. Export a complete JSON backup, restore it into this or another workspace, or clear finished tasks."
        >
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="outline" size="sm" loading={exporting} onClick={() => void exportData()}>
                <Download className="h-3.5 w-3.5" /> Export all data
              </Button>
              {/* The styled button opens the real file input, which is not shown */}
              <Button variant="outline" size="sm" onClick={() => fileRef.current?.click()}>
                <Upload className="h-3.5 w-3.5" /> Choose export file…
              </Button>
              <input
                ref={fileRef}
                type="file"
                accept="application/json,.json"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) pickImport(f);
                }}
              />
              <Button variant="danger" size="sm" onClick={() => setConfirmClear(true)}>
                <Trash2 className="h-3.5 w-3.5" /> Clear finished tasks
              </Button>
            </div>

            {/* Preview of the chosen file, with the choice between merge and replace */}
            {importData ? (
              <div className="animate-rise rounded-2xl border border-orange/35 bg-orange-soft/30 p-3.5">
                <div className="text-[13px] font-semibold text-ink">Ready to import {importName}</div>
                <p className="mt-0.5 text-[12px] leading-snug text-muted">
                  Found {Array.isArray(importData.tasks) ? (importData.tasks as unknown[]).length : 0} tasks,{" "}
                  {Array.isArray(importData.categories) ? (importData.categories as unknown[]).length : 0} categories and{" "}
                  {Array.isArray(importData.job_applications) ? (importData.job_applications as unknown[]).length : 0} job applications.
                </p>
                <div className="mt-2.5 flex flex-wrap items-center gap-3 text-[12.5px]">
                  <label className="inline-flex cursor-pointer items-center gap-1.5">
                    <input type="radio" name="import-mode" checked={importMode === "merge"} onChange={() => setImportMode("merge")} className="accent-[#D9482B]" />
                    <span className="text-ink">Merge with existing data</span>
                  </label>
                  <label className="inline-flex cursor-pointer items-center gap-1.5">
                    <input type="radio" name="import-mode" checked={importMode === "replace"} onChange={() => setImportMode("replace")} className="accent-[#D9482B]" />
                    <span className="text-ink">Replace workspace contents</span>
                  </label>
                </div>
                {importMode === "replace" ? (
                  <p className="mt-1.5 text-[11.5px] text-orange">
                    Replace removes your current tasks, categories, jobs and drafts first. Export a backup before choosing this if you&apos;re unsure.
                  </p>
                ) : null}
                <div className="mt-3 flex gap-2">
                  <Button variant="signal" size="sm" loading={importing} onClick={() => void runImport()}>
                    <Upload className="h-3.5 w-3.5" /> Import {importMode === "merge" ? "(merge)" : "(replace)"}
                  </Button>
                  <Button
                    variant="outline"
                    size="sm"
                    disabled={importing}
                    onClick={() => {
                      setImportData(null);
                      setImportName("");
                      if (fileRef.current) fileRef.current.value = "";
                    }}
                  >
                    Cancel
                  </Button>
                </div>
              </div>
            ) : (
              <p className="text-[12.5px] leading-relaxed text-muted">
                Exports include tasks, subtasks, categories, tags, job applications, drafts and settings — but never API keys or passwords. To back up the database itself, use{" "}
                <code className="mono rounded bg-surface-2 px-1">scripts/backup.ps1</code>.
              </p>
            )}
          </div>
        </Card>

        {/* Gmail */}
        <Card
          icon={<Mail />}
          eyebrow="Optional integration"
          title="Gmail sending"
          description="Drafting works without Gmail. Connecting a Google account lets you send a reviewed draft after an explicit confirmation step — TaskPilot never sends silently."
        >
          <div className="flex flex-wrap items-center gap-2">
            {gmail.isLoading ? (
              <Skeleton className="h-8 w-48" />
            ) : g?.connected ? (
              <Badge tone="pine">
                <CheckCircle2 className="h-3 w-3" /> Connected as {g.email || "your Google account"}
              </Badge>
            ) : g?.configured ? (
              <Badge tone="amber">OAuth configured — not connected</Badge>
            ) : (
              <Badge tone="slate">Not configured on the server</Badge>
            )}
          </div>
          <p className="mt-2.5 text-[12.5px] leading-relaxed text-muted">
            {g?.connected
              ? "You can send drafts from the Job Applications page. Every send asks you to confirm the recipient, subject and body first."
              : g?.configured
                ? "Connect your Google account to enable sending. Only the gmail.send scope is requested."
                : "To enable sending, add Gmail OAuth credentials (GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GMAIL_REDIRECT_URI) to backend/.env. Until then, copy drafts into your email client."}
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            {g?.connected ? (
              <Button variant="outline" size="sm" onClick={() => void disconnectGmail()}>
                Disconnect Gmail
              </Button>
            ) : (
              <Button variant="outline" size="sm" disabled={!g?.can_connect && !g?.configured} onClick={() => void connectGmail()}>
                <Mail className="h-3.5 w-3.5" /> Connect Gmail
              </Button>
            )}
            <Button variant="ghost" size="sm" onClick={() => setShortcutsOpen(true)}>
              <Keyboard className="h-3.5 w-3.5" /> Keyboard shortcuts
            </Button>
          </div>
        </Card>
      </div>

      <ConfirmDialog
        open={confirmClear}
        onOpenChange={setConfirmClear}
        title="Clear all finished tasks?"
        description="Completed tasks move to Trash with their subtasks and attachments, and you can restore them for 30 days. Open and archived tasks are untouched."
        confirmLabel="Clear finished tasks"
        loading={clearing}
        onConfirm={() => void clearCompleted()}
      />
    </>
  );
}

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

// Links at the top of the page. Each id matches a wrapper below.
const SECTIONS = [
  { id: "account", label: "Account" },
  { id: "ai", label: "AI & local model" },
  { id: "providers", label: "Providers" },
  { id: "preferences", label: "Planning & reminders" },
  { id: "data", label: "Data & Gmail" },
];

export default function SettingsPage() {
  return (
    <div>
      <PageHeader
        eyebrow="Workspace"
        title="Settings"
        description="You own the whole stack: your account, which models run (and where), how your day is planned, and a complete export of your data."
      />

      <nav aria-label="Settings sections" className="mb-5 flex flex-wrap gap-1.5">
        {SECTIONS.map((s) => (
          <a
            key={s.id}
            href={`#${s.id}`}
            className="rounded-full border border-line bg-surface px-3 py-1 text-[12.5px] font-medium text-ink-2 transition-colors hover:border-line-strong hover:text-ink"
          >
            {s.label}
          </a>
        ))}
      </nav>

      <div className="space-y-4">
        <div id="account" className="scroll-mt-20">
          <AccountSection />
        </div>
        <div id="ai" className="scroll-mt-20">
          <AISection />
        </div>
        <div id="providers" className="scroll-mt-20">
          <ProvidersSection />
        </div>
        <div id="preferences" className="scroll-mt-20">
          <PreferencesSection />
        </div>
        <div id="data" className="scroll-mt-20">
          <DataSection />
        </div>
      </div>

      <p className="mt-6 flex items-center gap-1.5 text-[11.5px] text-muted">
        <Sparkles className="h-3.5 w-3.5" /> TaskPilot AI is free to run locally with Ollama. Cloud keys are optional and encrypted at rest.
      </p>
    </div>
  );
}
