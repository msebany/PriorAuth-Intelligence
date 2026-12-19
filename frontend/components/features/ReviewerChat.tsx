"use client"

import { zodResolver } from "@hookform/resolvers/zod"
import { BotIcon, CircleAlertIcon, FileTextIcon, LockIcon, SendIcon, UserIcon } from "lucide-react"
import { cn } from "cn"
import { useEffect, useRef, useState, type KeyboardEvent } from "react"
import { useForm } from "react-hook-form"
import { z } from "zod"

import { Button } from "@/components/ui/button"
import { Field, FieldDescription, FieldError, FieldLabel } from "@/components/ui/field"
import { Skeleton } from "@/components/ui/skeleton"
import { Textarea } from "@/components/ui/textarea"
import { useAskReviewer } from "@/hooks/use-cases"
import type { ApiError, CaseDetail, ReviewerMessage } from "@/lib/api/client"
import { chatSegments, chatSource, factSource } from "@/lib/chat-citations"
import {
  citationSpoken,
  citationText,
  sameRef,
  type DocumentInfo,
  type SourceRef,
} from "@/lib/review-labels"

const QUESTION_MAX = 2000

const questionSchema = z.object({
  question: z
    .string()
    .trim()
    .min(1, "Type a question first.")
    .max(QUESTION_MAX, `Keep the question under ${QUESTION_MAX} characters.`),
})
type QuestionValues = z.infer<typeof questionSchema>

type Fact = CaseDetail["facts"][number]

/**
 * Reviewer chat (P-25 backend, POST /cases/{id}/chat): questions about a case waiting at the
 * approval gate. Every answer sentence cites a fact [F3] or policy clause [C4.1]; a fact opens
 * its source line in the evidence viewer. Asking changes nothing but the chat log, so it cannot
 * approve, skip a check or send anything. Message text (the reviewer's and the answer, which may
 * quote document values) is rendered as plain text only. Hidden when the case is not waiting and
 * has no conversation to show.
 */
export function ReviewerChat({
  detail,
  onCite,
  activeCite,
}: {
  detail: CaseDetail
  onCite?: (ref: SourceRef) => void
  activeCite?: SourceRef | null
}) {
  const ask = useAskReviewer(detail.case_id)
  const [failed, setFailed] = useState<string | null>(null)
  const messages = detail.reviewer_chat
  const canAsk = detail.waiting_for_approval
  const form = useForm<QuestionValues>({
    resolver: zodResolver(questionSchema),
    defaultValues: { question: "" },
  })
  const error = form.formState.errors.question
  const logRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const log = logRef.current
    if (log) log.scrollTop = log.scrollHeight
  }, [messages.length, ask.isPending])

  if (!canAsk && messages.length === 0) return null

  const send = (question: string) => {
    setFailed(null)
    ask.mutate(question, { onError: () => setFailed(question) })
  }

  const submit = form.handleSubmit(({ question }) => {
    send(question)
    form.reset()
  })

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault()
      if (!ask.isPending) void submit()
    }
  }

  return (
    <section aria-labelledby="chat-heading" className="rounded-lg border bg-card p-4 sm:p-6">
      <h2 id="chat-heading" className="text-base font-semibold">
        Ask about this case
      </h2>
      <p className="mt-1 flex gap-2 text-sm text-muted-foreground">
        <LockIcon aria-hidden className="mt-0.5 size-4 shrink-0" />
        <span>
          Answers use only this case&apos;s facts and the policy, and every sentence cites its
          source. Asking changes nothing: it cannot approve, skip a check or send anything.
        </span>
      </p>

      {messages.length > 0 || ask.isPending ? (
        <div
          ref={logRef}
          role="log"
          aria-label="Conversation"
          aria-busy={ask.isPending}
          tabIndex={0}
          className="mt-4 max-h-96 overflow-y-auto rounded-md focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
        >
          <ol className="flex flex-col gap-3">
            {messages.map((m, i) => (
              <Message
                key={`${m.at ?? ""}-${i}`}
                message={m}
                facts={detail.facts}
                documents={detail.documents}
                onCite={onCite}
                activeCite={activeCite}
              />
            ))}
            {ask.isPending ? (
              <li className="flex gap-2">
                <Avatar role="coordinator" />
                <div className="flex w-full max-w-sm flex-col gap-2 rounded-lg border bg-muted/40 p-3">
                  <span className="sr-only">Finding an answer…</span>
                  <Skeleton className="h-3 w-full" />
                  <Skeleton className="h-3 w-2/3" />
                </div>
              </li>
            ) : null}
          </ol>
        </div>
      ) : canAsk ? (
        <Suggestions detail={detail} disabled={ask.isPending} onAsk={send} />
      ) : null}

      {failed && ask.isError ? (
        <ChatError error={ask.error} onRetry={() => send(failed)} disabled={ask.isPending} />
      ) : null}

      {canAsk ? (
        <form onSubmit={submit} noValidate className="mt-4 flex flex-col gap-2">
          <Field data-invalid={!!error}>
            <FieldLabel htmlFor="chat-question">Your question</FieldLabel>
            <Textarea
              id="chat-question"
              rows={2}
              maxLength={QUESTION_MAX}
              placeholder="For example: why is C4 not met?"
              aria-invalid={!!error}
              aria-describedby={`chat-question-help${error ? " chat-question-error" : ""}`}
              onKeyDown={onKeyDown}
              {...form.register("question")}
            />
            <FieldDescription id="chat-question-help">
              Enter sends, Shift+Enter adds a line.
            </FieldDescription>
            <FieldError id="chat-question-error" errors={[error]} />
          </Field>
          <div className="flex justify-end">
            <Button type="submit" disabled={ask.isPending}>
              <SendIcon aria-hidden data-icon="inline-start" />
              {ask.isPending ? "Asking…" : "Ask"}
            </Button>
          </div>
        </form>
      ) : (
        <p className="mt-4 text-sm text-muted-foreground">
          Questions can be asked only while the case waits for a decision.
        </p>
      )}
    </section>
  )
}

function Avatar({ role }: { role: string }) {
  const Icon = role === "reviewer" ? UserIcon : BotIcon
  return (
    <span
      aria-hidden
      className={cn(
        "flex size-7 shrink-0 items-center justify-center rounded-full border",
        role === "reviewer" ? "bg-primary/10 text-primary" : "bg-muted text-muted-foreground"
      )}
    >
      <Icon className="size-4" />
    </span>
  )
}

function Message({
  message,
  facts,
  documents,
  onCite,
  activeCite,
}: {
  message: ReviewerMessage
  facts: Fact[]
  documents: DocumentInfo[]
  onCite?: (ref: SourceRef) => void
  activeCite?: SourceRef | null
}) {
  const mine = message.role === "reviewer"
  const sources = (message.citations ?? []).map(chatSource)
  return (
    <li className={cn("flex gap-2", mine && "flex-row-reverse")}>
      <Avatar role={message.role} />
      <div
        className={cn(
          "flex max-w-[85%] min-w-0 flex-col gap-2 rounded-lg border p-3 text-sm",
          mine ? "border-primary/30 bg-primary/5" : "bg-muted/40"
        )}
      >
        <span className="sr-only">{mine ? "You asked:" : "Answer:"}</span>
        <p className="leading-6 break-words whitespace-pre-wrap">
          {mine
            ? message.content
            : chatSegments(message.content).map((s, i) => {
                if (s.kind === "text") return <span key={i}>{s.text}</span>
                if (s.kind === "clause") {
                  return (
                    <span
                      key={i}
                      className="mx-0.5 rounded border px-1 text-xs text-muted-foreground tabular-nums"
                    >
                      <span className="sr-only">policy clause </span>§{s.id}
                    </span>
                  )
                }
                const ref = factSource(s.id, facts)
                return ref ? (
                  <FactButton
                    key={i}
                    label={s.id}
                    source={ref}
                    documents={documents}
                    onCite={onCite}
                    active={sameRef(ref, activeCite)}
                    className="mx-0.5 align-baseline"
                  />
                ) : (
                  <span key={i} className="mx-0.5 text-xs text-muted-foreground">
                    {s.id}
                  </span>
                )
              })}
        </p>
        {!mine && sources.length > 0 ? (
          <div className="flex flex-wrap items-center gap-1.5 border-t pt-2">
            <span className="text-xs text-muted-foreground">Sources:</span>
            {sources.map((src, i) => {
              if (src.kind === "fact") {
                const ref = factSource(src.id, facts)
                if (ref) {
                  return (
                    <FactButton
                      key={i}
                      label={`${src.id} ${citationText(ref, documents)}`}
                      source={ref}
                      documents={documents}
                      onCite={onCite}
                      active={sameRef(ref, activeCite)}
                    />
                  )
                }
              }
              return (
                <span key={i} className="text-xs text-muted-foreground tabular-nums">
                  {src.kind === "fact" ? `${src.id} ${src.label}` : src.label}
                </span>
              )
            })}
          </div>
        ) : null}
      </div>
    </li>
  )
}

function FactButton({
  label,
  source,
  documents,
  onCite,
  active,
  className,
}: {
  label: string
  source: SourceRef
  documents: DocumentInfo[]
  onCite?: (ref: SourceRef) => void
  active: boolean
  className?: string
}) {
  return (
    <Button
      type="button"
      variant="outline"
      size="xs"
      title={citationSpoken(source, documents)}
      aria-pressed={active}
      onClick={() => onCite?.(source)}
      className={cn(
        "tabular-nums aria-pressed:border-primary aria-pressed:bg-primary/10",
        className
      )}
    >
      <FileTextIcon aria-hidden />
      {/* The name must contain the visible text (WCAG 2.5.3), so no aria-label. */}
      <span className="sr-only">Show source</span> {label}
    </Button>
  )
}

/** Starter questions the rule engine can answer even without Gemini (agents/reviewer.py). */
export function suggestedQuestions(detail: CaseDetail): string[] {
  const criteria = detail.readiness?.criteria ?? []
  const open = criteria.find((c) => c.status === "not_met" || c.status === "unknown") ?? criteria[0]
  const out = ["Why is the route what it is?", "What is missing?"]
  if (open) out.push(`Why does ${open.criterion} have its status?`)
  return out
}

function Suggestions({
  detail,
  disabled,
  onAsk,
}: {
  detail: CaseDetail
  disabled: boolean
  onAsk: (question: string) => void
}) {
  return (
    <div className="mt-4 flex flex-col gap-2">
      <p className="text-sm text-muted-foreground">No questions yet. Try one of these:</p>
      <ul className="flex flex-wrap gap-2">
        {suggestedQuestions(detail).map((q) => (
          <li key={q}>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={disabled}
              onClick={() => onAsk(q)}
            >
              {q}
            </Button>
          </li>
        ))}
      </ul>
    </div>
  )
}

function chatErrorText(error: ApiError): { message: string; fix: string } {
  if (error.status === 429) {
    return {
      message: "Too many questions in a short time.",
      fix: "Wait a minute, then try again.",
    }
  }
  if (error.code === "run_in_progress") {
    return {
      message: "Another request is working on this case.",
      fix: "Try again in a few seconds.",
    }
  }
  if (error.code === "not_waiting_for_approval") {
    return {
      message: "Questions can be asked only while the case waits for a decision.",
      fix: "Reload the page to see the case's current status.",
    }
  }
  return { message: error.message, fix: "Check your connection, then try again." }
}

function ChatError({
  error,
  onRetry,
  disabled,
}: {
  error: ApiError
  onRetry: () => void
  disabled: boolean
}) {
  const text = chatErrorText(error)
  return (
    <div
      role="alert"
      className="mt-4 flex flex-col gap-3 rounded-lg border border-destructive/30 bg-destructive-muted p-3 text-sm"
    >
      <p className="flex gap-2">
        <CircleAlertIcon aria-hidden className="mt-0.5 size-4 shrink-0 text-destructive" />
        <span className="flex flex-col gap-1">
          <span className="font-medium">The question was not answered. {text.message}</span>
          <span>{text.fix}</span>
        </span>
      </p>
      <div>
        <Button type="button" variant="outline" size="sm" onClick={onRetry} disabled={disabled}>
          Retry
        </Button>
      </div>
    </div>
  )
}
