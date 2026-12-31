"use client";

/**
 * The conversation view: messages, waiting plan, starter questions and the message box with voice typing.
 * Used by the docked panel (compact) and the /assistant page. The draft, attached tasks and "sending" state live in
 * stores/chat, so both places show the same chat. Sending, stopping and approving are done by useChatActions (lib/chat).
 */

import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import { toast } from "sonner";
import { Bot, Mic, Paperclip, Send, Sparkles, Square, X } from "lucide-react";
import { api, errorMessage } from "@/lib/api";
import { useChatActions } from "@/lib/chat";
import { useConversation } from "@/lib/hooks";
import { cn } from "@/lib/utils";
import { appendSpoken, useVoice, VOICE_LANGS, type VoiceLang } from "@/lib/voice";
import { Button, ErrorState, Skeleton, Spinner, Textarea } from "@/components/ui";
import { ApprovalCard, MessageBubble, UserBubble } from "@/components/chat/messages";
import { useChatStore } from "@/stores/chat";

/** A starter question. `kind` "plan" gets a sparkle icon. */
interface Suggestion {
  label: string;
  prompt: string;
  kind?: string;
}

// Used while the suggestions load or if that request fails.
const FALLBACK_SUGGESTIONS: Suggestion[] = [
  { label: "Plan my day", prompt: "Plan my day", kind: "plan" },
  { label: "What's overdue?", prompt: "What's overdue?", kind: "query" },
  { label: "What should I focus on?", prompt: "What should I focus on today?", kind: "query" },
  { label: "Summarize my week", prompt: "Give me an overview of my week", kind: "query" },
  { label: "Plan my week", prompt: "Plan my week and block time for my top priorities", kind: "plan" },
];

// Used instead when tasks are attached, because the question is then about those tasks.
const ATTACHED_SUGGESTIONS: Suggestion[] = [
  { label: "Plan these", prompt: "Plan these tasks", kind: "plan" },
  { label: "What should I do first?", prompt: "Which of these should I focus on first?", kind: "query" },
  { label: "Summarize these", prompt: "Give me an overview of these", kind: "query" },
];

const MAX_LENGTH = 6000;

/** Messages plus the message box. Fills a flex column; used by the side panel and the full page. */
export function ChatThread({ compact = false }: { compact?: boolean }) {
  const { activeId, input, pasted, attached, sending, deciding, focusTick, setInput, detach } = useChatStore();
  const { send, stop, decide } = useChatActions();
  const detail = useConversation(activeId);
  const scroller = React.useRef<HTMLDivElement>(null);
  const textarea = React.useRef<HTMLTextAreaElement>(null);

  // What was in the box when the microphone was switched on; spoken words go after it.
  const typed = React.useRef("");
  const voice = useVoice({
    onText: (spoken) => setInput(appendSpoken(typed.current, spoken).slice(0, MAX_LENGTH)),
    onError: (message) => toast.error(message),
  });
  const listening = voice.status === "listening";

  /** Starts or stops the microphone. Focus goes back to the box so the user can check the text. */
  function toggleVoice() {
    if (voice.status === "idle") {
      typed.current = input;
      void voice.start();
    } else void voice.stop();
    textarea.current?.focus();
  }

  async function submit() {
    // Only one message can be in flight at a time, in any conversation.
    if (sending) return;
    // Wait for the last spoken words before sending.
    if (voice.status !== "idle") await voice.stop();
    // Read the store again: the last spoken words were added after this render.
    const { input: text, pasted: wasPasted } = useChatStore.getState();
    if (text.trim()) void send(text, wasPasted);
  }

  const suggestions = useQuery<{ items: Suggestion[] }>({
    queryKey: ["assistant", "suggestions"],
    queryFn: () => api.get<{ items: Suggestion[] }>("/assistant/suggestions"),
    staleTime: 300_000,
  });
  const chips = attached.length ? ATTACHED_SUGGESTIONS : suggestions.data?.items?.length ? suggestions.data.items : FALLBACK_SUGGESTIONS;

  const messages = detail.data?.messages ?? [];
  const approval = detail.data?.pending_approval ?? null;
  // A reply may be running in another conversation, so only show "Thinking…" in its own one.
  const sendingHere = sending && sending.conversationId === activeId ? sending : null;
  // Show the sent text as a preview until the stored message arrives, so it never appears twice.
  const showPreview = !!sendingHere && messages.filter((m) => m.role === "user").length <= sendingHere.userMessagesBefore;
  const empty = !activeId && !sendingHere;

  // Keep the newest message in view.
  React.useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages.length, approval, sendingHere, activeId]);

  // focusTick goes up each time something (e.g. opening the chat) wants the message box to take focus.
  React.useEffect(() => {
    textarea.current?.focus();
  }, [focusTick]);

  // Grow with the text, up to the CSS max height.
  React.useEffect(() => {
    const el = textarea.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight + 2}px`;
  }, [input]);

  return (
    <>
      <div ref={scroller} className={cn("min-h-0 flex-1 space-y-4 overflow-y-auto px-3 py-4", !compact && "sm:px-5")}>
        {empty ? (
          <div className="flex min-h-full flex-col items-center justify-center px-2 py-6 text-center">
            <span className="mb-3 flex h-11 w-11 items-center justify-center rounded-full bg-orange-soft text-orange">
              <Sparkles className="h-5 w-5" />
            </span>
            <h3 className={cn("font-display leading-tight tracking-[-0.015em] text-ink", compact ? "text-[20px]" : "text-[24px]")}>
              {attached.length ? `What should we do with ${attached.length === 1 ? "this task" : `these ${attached.length} tasks`}?` : "How can I help?"}
            </h3>
            <p className="mt-1.5 max-w-md text-[13px] leading-relaxed text-muted">
              {attached.length
                ? "I'll only look at the tasks you attached. Nothing changes until you approve it."
                : "Ask about your tasks, deadlines and job applications, or ask for a plan. Plans wait for your approval."}
            </p>
            <div className="mt-5 flex max-w-lg flex-wrap justify-center gap-2">
              {chips.map((s) => (
                <button
                  key={s.prompt}
                  type="button"
                  disabled={!!sending}
                  onClick={() => void send(s.prompt)}
                  className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1.5 text-[12.5px] font-medium text-ink-2 transition-colors hover:border-orange/50 hover:bg-orange-soft/40 hover:text-ink disabled:opacity-50"
                >
                  {s.kind === "plan" ? <Sparkles className="h-3 w-3 text-orange" /> : null}
                  {s.label}
                </button>
              ))}
            </div>
          </div>
        ) : detail.isLoading ? (
          <div className="space-y-4">
            <Skeleton className="ml-auto h-12 w-2/3 rounded-2xl" />
            <Skeleton className="h-28 w-5/6 rounded-2xl" />
          </div>
        ) : detail.isError ? (
          <ErrorState message={errorMessage(detail.error)} onRetry={() => void detail.refetch()} />
        ) : (
          <>
            {messages.map((m) => (
              <MessageBubble key={m.id} message={m} />
            ))}
            {showPreview ? <UserBubble content={sendingHere.content} taskCount={sendingHere.tasks.length} /> : null}
            {sendingHere ? (
              <div className="flex items-start gap-2.5" role="status">
                <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-orange-soft text-orange">
                  <Bot className="h-3.5 w-3.5" />
                </span>
                <div className="flex items-center gap-2 rounded-2xl rounded-tl-md border border-line bg-surface px-3.5 py-2.5 text-[13px] text-muted">
                  <Spinner className="h-3.5 w-3.5" /> {sendingHere.stopping ? "Stopping…" : "Thinking…"}
                </div>
              </div>
            ) : null}
            {approval && !sendingHere ? <ApprovalCard approval={approval} busy={deciding} onDecision={(ok, remove) => void decide(ok, remove)} /> : null}
          </>
        )}
      </div>

      {/* Message box area */}
      <div className="border-t border-line bg-surface p-3">
        {sending && !sendingHere ? (
          <p className="mb-2 px-1 text-[12px] text-muted">Still answering in another conversation. You can send here when it finishes.</p>
        ) : null}
        {attached.length ? (
          <div className="mb-2 flex">
            <span
              className="inline-flex items-center gap-1.5 rounded-full bg-orange-soft py-1 pl-2.5 pr-1 text-[12px] font-medium text-orange"
              title={attached.map((t) => t.title).join("\n")}
            >
              <Paperclip className="h-3 w-3" /> {attached.length} task{attached.length === 1 ? "" : "s"} attached
              <button type="button" onClick={detach} aria-label="Remove attached tasks" className="flex h-5 w-5 items-center justify-center rounded-full hover:bg-orange/15">
                <X className="h-3 w-3" />
              </button>
            </span>
          </div>
        ) : null}
        {/* Text, microphone, and send or stop */}
        <form
          className="flex items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <Textarea
            ref={textarea}
            onPaste={() => { useChatStore.setState({ pasted: true }); }}
            value={input}
            onChange={(e) => {
              voice.cancel(); // editing by hand takes over from the microphone
              setInput(e.target.value);
            }}
            onKeyDown={(e) => {
              // isComposing: Enter that confirms a word in an input method (e.g. Hindi or Japanese) must not send.
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void submit();
              }
            }}
            rows={1}
            maxLength={MAX_LENGTH}
            placeholder={listening ? "Listening… speak now" : approval ? "Approve above, or say what to change…" : attached.length ? "Ask about the attached tasks…" : "Ask about your tasks…"}
            aria-label="Message the assistant"
            className="max-h-36 min-h-[42px] flex-1 resize-none rounded-xl py-2.5 text-[14px]"
          />
          <Button
            type="button"
            variant="outline"
            size="icon"
            className={cn("!h-[42px] !w-[42px] shrink-0", listening && "!border-orange !bg-orange-soft !text-orange")}
            aria-label={voice.status === "idle" ? "Speak instead of typing" : "Stop voice typing"}
            aria-pressed={voice.status !== "idle"}
            title={voice.status === "idle" ? "Speak instead of typing" : "Stop voice typing"}
            disabled={voice.status === "finishing" || (!!sending && voice.status === "idle")}
            onClick={toggleVoice}
          >
            {voice.status === "loading" || voice.status === "finishing" ? <Spinner className="h-4 w-4" /> : <Mic className={cn("h-4 w-4", listening && "animate-pulse")} />}
          </Button>
          {sending ? (
            <Button
              type="button"
              variant="outline"
              size="icon"
              className="!h-[42px] !w-[42px] shrink-0"
              aria-label="Stop"
              title="Stop"
              disabled={sending.stopping}
              onClick={() => void stop()}
            >
              <Square className="h-3.5 w-3.5 fill-current" />
            </Button>
          ) : (
            <Button type="submit" variant="signal" size="icon" className="!h-[42px] !w-[42px] shrink-0" aria-label="Send message" disabled={!input.trim()}>
              <Send className="h-4 w-4" />
            </Button>
          )}
        </form>
        {/* Voice status and language */}
        <div className="mt-1.5 flex items-center justify-between gap-2 px-1 text-[11px] text-muted">
          <span role="status">
            {voice.status === "loading"
              ? voice.progress === null
                ? "Getting voice typing ready…"
                : `Downloading the voice model, first time only… ${voice.progress}%`
              : listening
                ? "Listening. Click the mic to stop, then check the text."
                : voice.status === "finishing"
                  ? "Finishing…"
                  : compact
                    ? null
                    : "Enter to send · Shift+Enter for a new line"}
          </span>
          <label className="flex shrink-0 items-center gap-1">
            Voice:
            <select
              value={voice.lang}
              disabled={voice.status !== "idle"}
              onChange={(e) => voice.setLang(e.target.value as VoiceLang)}
              aria-label="Voice language"
              className="rounded bg-surface py-0.5 text-[11px] text-ink-2 focus:outline-none focus:ring-2 focus:ring-orange/30 disabled:opacity-60"
            >
              {VOICE_LANGS.map((l) => (
                <option key={l.value} value={l.value}>
                  {l.label}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>
    </>
  );
}
