/**
 * Login page (/login): sign in and create an account, in one form with two modes.
 * On success the API sets an httpOnly session cookie, so this code never sees or stores a token.
 * Someone who is already signed in is sent straight to the dashboard.
 */
"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { ArrowRight, Check, Loader2, LockKeyhole, Sparkles } from "lucide-react";
import { api, errorMessage } from "@/lib/api";
import { Button, Field, Input } from "@/components/ui";
import type { User } from "@/lib/types";
import { useMe } from "@/lib/hooks";

// Used when the browser cannot list its timezones.
const FALLBACK_ZONES = [
  "UTC", "Asia/Kolkata", "Asia/Dubai", "Asia/Singapore", "Asia/Tokyo", "Europe/London", "Europe/Berlin",
  "Europe/Paris", "America/New_York", "America/Chicago", "America/Denver", "America/Los_Angeles",
  "America/Toronto", "America/Sao_Paulo", "Australia/Sydney", "Africa/Nairobi",
];

/** Timezone of this computer, or "UTC" when the browser does not tell. */
function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

/** All timezones for the select, with the user's own first. The Set removes the duplicate. */
function allTimezones(): string[] {
  try {
    const fn = (Intl as unknown as { supportedValuesOf?: (key: string) => string[] }).supportedValuesOf;
    const zones = fn ? fn("timeZone") : FALLBACK_ZONES;
    return Array.from(new Set([browserTimezone(), ...zones]));
  } catch {
    return FALLBACK_ZONES;
  }
}

// Selling points in the left panel.
const HIGHLIGHTS = [
  "Natural-language capture — one sentence becomes prioritised, categorised tasks.",
  "A LangGraph copilot that asks before it changes anything.",
  "Local models by default. Nothing leaves this machine unless you say so.",
  "Job-application tracker with grounded email drafts — never auto-sent.",
];

export default function LoginPage() {
  const router = useRouter();
  const qc = useQueryClient();
  const me = useMe();
  const [mode, setMode] = React.useState<"login" | "register">("login");
  const [name, setName] = React.useState("");
  const [email, setEmail] = React.useState("");
  const [password, setPassword] = React.useState("");
  // Start with values the server can also render. The real timezone is filled in by the effect below,
  // otherwise the server and browser HTML could differ.
  const [timezone, setTimezone] = React.useState("UTC");
  const [zones, setZones] = React.useState<string[]>(FALLBACK_ZONES);

  React.useEffect(() => {
    setTimezone(browserTimezone());
    setZones(allTimezones());
  }, []);

  // Already signed in: skip the form.
  React.useEffect(() => {
    if (me.data?.id && !me.isError) router.replace("/dashboard");
  }, [me.data?.id, me.isError, router]);

  // One mutation for both modes. The user from the reply goes into the cache, so the app does not have to ask for it.
  const auth = useMutation<User, Error, void>({
    mutationFn: () =>
      mode === "login"
        ? api.post<User>("/auth/login", { email: email.trim(), password })
        : api.post<User>("/auth/register", { email: email.trim(), name: name.trim(), password, timezone }),
    onSuccess: (user) => {
      qc.setQueryData(["me"], user);
      toast.success(mode === "login" ? `Welcome back, ${user.name.split(" ")[0]}.` : `Welcome aboard, ${user.name.split(" ")[0]}.`);
      router.replace("/dashboard");
    },
    onError: (err) => toast.error(errorMessage(err)),
  });

  /** Checks the fields a new account needs, then sends the form. The server checks everything again. */
  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (auth.isPending) return;
    if (mode === "register" && name.trim().length < 1) {
      toast.error("Tell us your name so the briefs feel human.");
      return;
    }
    if (password.length < 8 && mode === "register") {
      toast.error("Passwords need at least 8 characters.");
      return;
    }
    auth.mutate();
  }

  return (
    <main className="relative z-10 grid min-h-screen lg:grid-cols-[1.05fr_1fr]">
      {/* Editorial left panel */}
      <section className="relative hidden overflow-hidden border-r border-line bg-paper-2 lg:flex lg:flex-col lg:justify-between">
        <div className="dot-grid absolute inset-0 opacity-60" aria-hidden />
        <div className="relative p-10 xl:p-14">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-ink text-paper">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
                <path d="M3 17 21 7l-7 14-2.6-6.2L3 17Z" fill="currentColor" />
              </svg>
            </span>
            <span className="font-display text-[19px] font-semibold tracking-tight">TaskPilot AI</span>
          </div>

          <div className="mt-20 max-w-[540px] xl:mt-28">
            <div className="eyebrow mb-4">Local-first · Free · Private by default</div>
            <h1 className="font-display text-[52px] font-medium leading-[1.02] tracking-[-0.025em] text-ink xl:text-[64px]">
              Your day,
              <br />
              <em className="text-orange">cleared for takeoff.</em>
            </h1>
            <p className="mt-6 max-w-md text-[15px] leading-relaxed text-ink-2">
              TaskPilot turns scattered to-dos into a runway: capture in plain language, see what truly matters first,
              and let a careful copilot plan with you — never without you.
            </p>

            <ul className="mt-9 space-y-3">
              {HIGHLIGHTS.map((item) => (
                <li key={item} className="flex items-start gap-3 text-sm text-ink-2">
                  <span className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full bg-pine-soft text-pine">
                    <Check className="h-2.5 w-2.5" strokeWidth={3} />
                  </span>
                  {item}
                </li>
              ))}
            </ul>
          </div>
        </div>

        <div className="relative px-10 pb-10 xl:px-14">
          <div className="ledger-rule flex items-center justify-between pt-4">
            <span className="mono text-[11px] uppercase tracking-[0.16em] text-muted">Runway · 001</span>
            <span className="flex items-center gap-1.5 text-xs text-ink-2">
              <Sparkles className="h-3.5 w-3.5 text-orange" /> Ollama · qwen3:4b ready
            </span>
          </div>
        </div>
      </section>

      {/* Form panel */}
      <section className="flex flex-col justify-center px-6 py-12 sm:px-12 lg:px-16">
        <div className="mx-auto w-full max-w-[400px]">
          {/* Logo for small screens, where the left panel is not shown */}
          <div className="mb-8 flex items-center gap-2.5 lg:hidden">
            <span className="flex h-8 w-8 items-center justify-center rounded-full bg-ink text-paper">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden>
                <path d="M3 17 21 7l-7 14-2.6-6.2L3 17Z" fill="currentColor" />
              </svg>
            </span>
            <span className="font-display text-[19px] font-semibold">TaskPilot AI</span>
          </div>

          <div className="eyebrow mb-2">{mode === "login" ? "Welcome back" : "Create your workspace"}</div>
          <h2 className="font-display text-[34px] leading-tight tracking-[-0.02em]">
            {mode === "login" ? "Sign in to your runway" : "Start flying in under a minute"}
          </h2>
          <p className="mt-2 text-sm text-muted">
            {mode === "login"
              ? "Your tasks, briefs and conversations are waiting."
              : "No credit card, no cloud requirement — your data stays in your local database."}
          </p>

          <form onSubmit={submit} className="mt-7 space-y-4">
            {/* Name and timezone are only asked for a new account */}
            {mode === "register" ? (
              <Field label="Your name" htmlFor="name">
                <Input
                  id="name"
                  name="name"
                  autoComplete="name"
                  placeholder="Ada Lovelace"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  autoFocus
                />
              </Field>
            ) : null}

            <Field label="Email" htmlFor="email">
              <Input
                id="email"
                name="email"
                type="email"
                autoComplete="email"
                required
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoFocus={mode === "login"}
              />
            </Field>

            <Field
              label="Password"
              htmlFor="password"
              hint={mode === "register" ? "At least 8 characters. Stored as an Argon2 hash, never in plain text." : undefined}
            >
              <Input
                id="password"
                name="password"
                type="password"
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                required
                minLength={mode === "login" ? 1 : 8}
                placeholder="••••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
            </Field>

            {mode === "register" ? (
              <Field label="Timezone" htmlFor="timezone" hint="Used for “today”, deadlines and reminders.">
                <select
                  id="timezone"
                  className="h-9 w-full rounded-lg border border-line bg-surface px-3 text-sm text-ink focus:border-orange/60 focus:outline-none focus:ring-2 focus:ring-orange/15"
                  value={timezone}
                  onChange={(e) => setTimezone(e.target.value)}
                >
                  {zones.map((z) => (
                    <option key={z} value={z}>
                      {z}
                    </option>
                  ))}
                </select>
              </Field>
            ) : null}

            <Button type="submit" variant="signal" size="lg" className="mt-2 w-full" loading={auth.isPending}>
              {mode === "login" ? "Sign in" : "Create my workspace"}
              {!auth.isPending ? <ArrowRight className="h-4 w-4" /> : null}
            </Button>
          </form>

          {/* Switch between the two modes. What was typed stays; an old error is cleared. */}
          <div className="mt-6 flex items-center justify-between text-sm">
            <span className="text-muted">{mode === "login" ? "New to TaskPilot?" : "Already have an account?"}</span>
            <button
              type="button"
              className="font-medium text-orange underline-offset-4 hover:underline"
              onClick={() => {
                setMode(mode === "login" ? "register" : "login");
                auth.reset();
              }}
            >
              {mode === "login" ? "Create an account" : "Sign in instead"}
            </button>
          </div>

          {/* Privacy note */}
          <div className="mt-8 flex items-start gap-2.5 rounded-xl border border-line bg-surface/70 px-3.5 py-3 text-[12px] leading-relaxed text-muted">
            <LockKeyhole className="mt-0.5 h-3.5 w-3.5 shrink-0 text-pine" />
            <span>
              Sessions use an httpOnly cookie. AI runs on your local <span className="mono">Ollama</span> instance by default;
              cloud providers are opt-in and require your explicit consent.
            </span>
          </div>
        </div>
      </section>
    </main>
  );
}
