"use client";

import { Bot, Send, Trash2, X } from "lucide-react";
import { usePathname } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { useAuth } from "@/components/auth/AuthProvider";
import { Button } from "@/components/ui/Button";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";

type Message = { role: "user" | "assistant"; content: string };

const SUGGESTIONS = ["My overdue follow-ups", "Follow-ups due today", "My leads by stage"];
const ICON_BUTTON =
  "flex h-11 w-11 items-center justify-center rounded-lg text-muted hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent disabled:opacity-40";

/** Small chat window in the bottom-right corner, on every signed-in page. */
export function AssistantWidget() {
  const { can } = useAuth();
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const [configured, setConfigured] = useState<boolean | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const allowed = can("crm", "view");

  useEffect(() => {
    if (!open || configured !== null) return;
    setError(null);
    api
      .get<{ configured: boolean }>("/crm/assistant/status")
      .then((data) => setConfigured(data.configured))
      .catch(() => setError("The assistant could not be loaded."));
  }, [open, configured]);

  useEffect(() => {
    if (open) end.current?.scrollIntoView({ block: "end" });
  }, [open, messages, busy, error]);

  useEffect(() => {
    if (open && configured) input.current?.focus();
  }, [open, configured]);

  if (!allowed) return null;

  // The Dynamic Assign page has its own bar along the bottom.
  const raised = pathname === "/settings/users/assign";

  async function ask(question: string) {
    const content = question.trim();
    if (!content || busy || !configured) return;
    const next: Message[] = [...messages, { role: "user", content }];
    setMessages(next);
    setText("");
    setError(null);
    setBusy(true);
    try {
      // The last 19 messages, starting at one of the user's own.
      let recent = next.slice(-19);
      if (recent[0].role !== "user") recent = recent.slice(1);
      const data = await api.post<{ reply: string }>("/crm/assistant/chat", { messages: recent });
      setMessages([...next, { role: "assistant", content: data.reply }]);
    } catch (caught) {
      // Give the question back so it can be sent again.
      setMessages(messages);
      setText(content);
      setError(caught instanceof ApiError ? caught.message : "The assistant could not answer.");
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void ask(text);
  }

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label="Open assistant"
        title="Assistant"
        className={cn(
          "fixed right-4 z-30 flex h-14 w-14 items-center justify-center rounded-full bg-accent text-white shadow-pop focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-accent",
          raised ? "bottom-24" : "bottom-4",
        )}
      >
        <Bot className="h-6 w-6" aria-hidden="true" />
      </button>
    );
  }

  return (
    <section
      role="dialog"
      aria-label="Assistant"
      onKeyDown={(event) => event.key === "Escape" && setOpen(false)}
      className="pop-in fixed inset-x-2 bottom-2 z-30 flex h-[75dvh] flex-col overflow-hidden rounded-2xl border border-border bg-surface shadow-pop sm:inset-x-auto sm:bottom-4 sm:right-4 sm:h-[32rem] sm:max-h-[calc(100dvh-6rem)] sm:w-[22rem]"
    >
      <header className="flex items-center gap-2 border-b border-border py-1 pl-3 pr-1">
        <Bot className="h-5 w-5 text-accent" aria-hidden="true" />
        <h2 className="flex-1 text-sm font-bold text-ink">Assistant</h2>
        <button
          type="button"
          className={ICON_BUTTON}
          onClick={() => setMessages([])}
          disabled={busy || messages.length === 0}
          aria-label="Clear chat"
          title="Clear chat"
        >
          <Trash2 className="h-4 w-4" aria-hidden="true" />
        </button>
        <button type="button" className={ICON_BUTTON} onClick={() => setOpen(false)} aria-label="Close assistant" title="Close">
          <X className="h-5 w-5" aria-hidden="true" />
        </button>
      </header>

      <div className="flex-1 space-y-2 overflow-y-auto p-3" aria-live="polite">
        {configured === false && <p className="text-sm text-muted">Assistant not connected yet.</p>}
        {configured && messages.length === 0 && (
          <div className="flex flex-col items-start gap-2">
            {SUGGESTIONS.map((suggestion) => (
              <Button key={suggestion} variant="secondary" onClick={() => void ask(suggestion)}>
                {suggestion}
              </Button>
            ))}
          </div>
        )}
        {messages.map((message, index) => (
          <div key={index} className={cn("flex", message.role === "user" && "justify-end")}>
            <p
              className={cn(
                "max-w-[85%] whitespace-pre-wrap break-words rounded-xl border px-3 py-2 text-sm text-ink",
                message.role === "user" ? "border-accent/40" : "border-border shadow-sm",
              )}
            >
              {message.content}
            </p>
          </div>
        ))}
        {busy && <p className="text-sm text-muted">Thinking…</p>}
        {error && (
          <p className="text-sm text-danger" role="alert">
            {error}
          </p>
        )}
        <div ref={end} />
      </div>

      <form onSubmit={submit} className="flex gap-2 border-t border-border p-2">
        <input
          ref={input}
          value={text}
          onChange={(event) => setText(event.target.value)}
          maxLength={2000}
          disabled={!configured}
          aria-label="Your question"
          placeholder="Ask about your leads"
          className="min-h-11 min-w-0 flex-1 rounded-lg border border-border bg-surface px-3 text-base text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent disabled:opacity-60"
        />
        <Button type="submit" disabled={!configured || busy || !text.trim()} aria-label="Send">
          <Send className="h-4 w-4" aria-hidden="true" />
        </Button>
      </form>
    </section>
  );
}
