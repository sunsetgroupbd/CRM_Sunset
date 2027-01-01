"use client";

import { Send, Trash2 } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";

import { PermissionGate } from "@/components/auth/PermissionGate";
import { Button } from "@/components/ui/Button";
import { PageHeader } from "@/components/ui/PageHeader";
import { api, ApiError } from "@/lib/api";
import { cn } from "@/lib/cn";

type Message = { role: "user" | "assistant"; content: string };

const SUGGESTIONS = ["My overdue follow-ups", "Follow-ups due today", "My leads by stage"];

export default function AssistantPage() {
  return (
    <PermissionGate group="crm">
      <AssistantView />
    </PermissionGate>
  );
}

function AssistantView() {
  const [configured, setConfigured] = useState<boolean | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api
      .get<{ configured: boolean }>("/crm/assistant/status")
      .then((data) => setConfigured(data.configured))
      .catch(() => setError("The assistant could not be loaded."));
  }, []);

  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [messages, busy]);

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

  return (
    <>
      <PageHeader
        title="Assistant"
        actions={
          messages.length > 0 ? (
            <Button
              variant="secondary"
              leftIcon={<Trash2 className="h-4 w-4" aria-hidden="true" />}
              onClick={() => setMessages([])}
              disabled={busy}
            >
              Clear
            </Button>
          ) : undefined
        }
      />

      {configured === false && <p className="mb-3 text-sm text-muted">Assistant not connected yet.</p>}

      <div className="mx-auto max-w-3xl">
        {configured && messages.length === 0 && (
          <div className="mb-4 flex flex-wrap gap-2">
            {SUGGESTIONS.map((suggestion) => (
              <Button key={suggestion} variant="secondary" onClick={() => void ask(suggestion)}>
                {suggestion}
              </Button>
            ))}
          </div>
        )}

        <div className="space-y-3" aria-live="polite">
          {messages.map((message, index) => (
            <div key={index} className={cn("flex", message.role === "user" && "justify-end")}>
              <p
                className={cn(
                  "max-w-[85%] whitespace-pre-wrap break-words rounded-xl border px-3 py-2 text-sm text-ink",
                  message.role === "user" ? "border-accent/40 bg-surface" : "border-border bg-surface shadow-sm",
                )}
              >
                {message.content}
              </p>
            </div>
          ))}
          {busy && <p className="text-sm text-muted">Thinking…</p>}
        </div>

        {error && (
          <p className="mt-3 text-sm text-danger" role="alert">
            {error}
          </p>
        )}

        <form onSubmit={submit} className="mt-4 flex gap-2">
          <input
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
        <div ref={end} />
      </div>
    </>
  );
}
