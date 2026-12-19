"use client"

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { useCallback, useEffect, useRef, useState } from "react"

import {
  api,
  API_BASE,
  ApiError,
  toApiError,
  unwrap,
  type ApprovalRequest,
  type CaseDetail,
  type CreateCaseRequest,
  type InjectionFlags,
  type ReviewerMessage,
} from "@/lib/api/client"
import type { operations } from "@/lib/api/schema"
import { readSse } from "@/lib/api/sse"

export type CaseListParams = NonNullable<operations["list_cases_cases_get"]["parameters"]["query"]>

export const caseKeys = {
  all: ["cases"] as const,
  lists: () => [...caseKeys.all, "list"] as const,
  list: (params: CaseListParams) => [...caseKeys.lists(), params] as const,
  // Under lists(): whatever refreshes the list (a new case, a decision) refreshes the cards.
  kpis: () => [...caseKeys.lists(), "kpis"] as const,
  status: (caseId: string) => [...caseKeys.all, "status", caseId] as const,
  detail: (caseId: string) => [...caseKeys.all, "detail", caseId] as const,
  // Not under detail(): refetching a case must not refetch the document text it cites.
  documentPage: (caseId: string, docId: number, page: number | null) =>
    [...caseKeys.all, "document-page", caseId, docId, page] as const,
  packet: (caseId: string) => [...caseKeys.all, "packet", caseId] as const,
  injection: (caseId: string) => [...caseKeys.all, "injection", caseId] as const,
}

/** GET /cases (filter by status, search q, page). */
export function useCases(params: CaseListParams = {}) {
  return useQuery({
    queryKey: caseKeys.list(params),
    queryFn: async ({ signal }) =>
      unwrap(await api.GET("/cases", { params: { query: params }, signal })),
  })
}

/** GET /cases/kpis: the dashboard's cards, counted over every case. */
export function useCaseKpis() {
  return useQuery({
    queryKey: caseKeys.kpis(),
    queryFn: async ({ signal }) => unwrap(await api.GET("/cases/kpis", { signal })),
  })
}

/** GET /cases/{id}. Disabled until there is an id. pollMs refetches it on a timer (used
 * while following a run another request is driving). */
export function useCase(caseId: string | undefined, { pollMs }: { pollMs?: number } = {}) {
  return useQuery({
    queryKey: caseKeys.detail(caseId ?? ""),
    enabled: !!caseId,
    refetchInterval: pollMs ?? false,
    queryFn: async ({ signal }) =>
      unwrap(await api.GET("/cases/{case_id}", { params: { path: { case_id: caseId! } }, signal })),
  })
}

/** GET /cases/{id}/status: where the case's run is (run_status) and the database status
 * ("running" while a request holds the run). Always read fresh: it decides whether a reloaded
 * page continues, follows or shows the review. */
export function useRunStatus(caseId: string, { pollMs }: { pollMs?: number } = {}) {
  return useQuery({
    queryKey: caseKeys.status(caseId),
    staleTime: 0,
    refetchInterval: pollMs ?? false,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET("/cases/{case_id}/status", { params: { path: { case_id: caseId } }, signal })
      ),
  })
}

/** GET /cases/{id}/documents/{doc_id}/text: one page of a document as numbered lines
 * (page null for a DOCX, which has none). A stored document never changes, so it is not
 * refetched while cached. Disabled until there is a document id. */
export function useDocumentPage(caseId: string, docId: number | undefined, page: number | null) {
  return useQuery({
    queryKey: caseKeys.documentPage(caseId, docId ?? 0, page),
    enabled: docId != null,
    staleTime: Infinity,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET("/cases/{case_id}/documents/{doc_id}/text", {
          params: {
            path: { case_id: caseId, doc_id: docId! },
            query: page == null ? {} : { page },
          },
          signal,
        })
      ),
  })
}

/** GET /cases/{id}/packet: the approved packet (letter, claims, readiness). A case without
 * one answers 404 packet_not_found (an ApiError, not retried). */
export function usePacket(caseId: string) {
  return useQuery({
    queryKey: caseKeys.packet(caseId),
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET("/cases/{case_id}/packet", { params: { path: { case_id: caseId } }, signal })
      ),
  })
}

/** The approved packet's PDF, through the /api proxy (served as a download). */
export function packetPdfUrl(caseId: string): string {
  return `${API_BASE}/cases/${encodeURIComponent(caseId)}/packet.pdf`
}

/** POST /cases: a new case from uploaded Blob files or from a sample case (not both).
 * Resolves with {case_id}; the case list is refetched. */
export function useCreateCase() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: async (body: CreateCaseRequest) => unwrap(await api.POST("/cases", { body })),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: caseKeys.lists() })
    },
  })
}

/** GET /cases/{id}/injection-flags: document lines that read like instructions to an
 * automated system (they were ignored; the review screen warns the reviewer). Stored
 * documents never change, so it is not refetched while cached. */
export function useInjectionFlags(caseId: string) {
  return useQuery<InjectionFlags, ApiError>({
    queryKey: caseKeys.injection(caseId),
    staleTime: Infinity,
    queryFn: async ({ signal }) =>
      unwrap(
        await api.GET("/cases/{case_id}/injection-flags", {
          params: { path: { case_id: caseId } },
          signal,
        })
      ),
  })
}

/** The database status a decision leads to (service/cases.py run_status_name). */
const DECIDED_STATUS: Record<ApprovalRequest["decision"], string> = {
  approved: "saved",
  rejected: "rejected",
  changes_requested: "changes_requested",
}

/** The case as it will look once the decision is saved: shown at once (optimistic UI). */
export function decidedCase(detail: CaseDetail, body: ApprovalRequest): CaseDetail {
  return {
    ...detail,
    status: DECIDED_STATUS[body.decision],
    waiting_for_approval: false,
    approval: {
      ...detail.approval,
      decision: body.decision,
      note: body.note ?? null,
      decided_at: new Date().toISOString(),
    },
  }
}

/**
 * POST /cases/{id}/approval (approved, rejected or changes_requested, with an optional note).
 * The reviewer is added by the server proxy from the login. Optimistic: the cached case shows
 * the decision at once and is put back if the request fails; on success the returned case
 * replaces it and the list and the packet are refetched.
 */
export function useDecision(caseId: string) {
  const queryClient = useQueryClient()
  const key = caseKeys.detail(caseId)
  return useMutation<CaseDetail, ApiError, ApprovalRequest, { previous?: CaseDetail }>({
    mutationFn: async (body) =>
      unwrap(
        await api.POST("/cases/{case_id}/approval", {
          params: { path: { case_id: caseId } },
          body,
        })
      ),
    onMutate: async (body) => {
      await queryClient.cancelQueries({ queryKey: key })
      const previous = queryClient.getQueryData<CaseDetail>(key)
      if (previous) queryClient.setQueryData(key, decidedCase(previous, body))
      return { previous }
    },
    onError: (_error, _body, context) => {
      if (context?.previous) queryClient.setQueryData(key, context.previous)
    },
    onSuccess: (detail) => {
      queryClient.setQueryData(key, detail)
      void queryClient.invalidateQueries({ queryKey: caseKeys.lists() })
      void queryClient.invalidateQueries({ queryKey: caseKeys.packet(caseId) })
    },
  })
}

/** The case with the answer appended, unless it is already the last message (a refetch that
 * landed while the question was out already has it). */
function withAnswer(detail: CaseDetail, answer: ReviewerMessage): CaseDetail {
  const last = detail.reviewer_chat.at(-1)
  const already = !!last && last.content === answer.content && last.at === answer.at
  return already ? detail : { ...detail, reviewer_chat: [...detail.reviewer_chat, answer] }
}

/**
 * POST /cases/{id}/chat: a reviewer question about a case waiting at the approval gate. The
 * answer cites a fact [F3] or policy clause [C4.1] in every sentence (agents/reviewer.py) and
 * changes nothing but the chat log. The question shows in the cached case at once and is taken
 * back if the request fails (the caller keeps it to retry); the answer is appended on success.
 * Errors: 409 not_waiting_for_approval or run_in_progress, 429 when asked too often.
 */
export function useAskReviewer(caseId: string) {
  const queryClient = useQueryClient()
  const key = caseKeys.detail(caseId)
  return useMutation<ReviewerMessage, ApiError, string, { previous?: CaseDetail }>({
    mutationFn: async (question) =>
      unwrap(
        await api.POST("/cases/{case_id}/chat", {
          params: { path: { case_id: caseId } },
          body: { question },
        })
      ),
    onMutate: async (question) => {
      await queryClient.cancelQueries({ queryKey: key })
      const previous = queryClient.getQueryData<CaseDetail>(key)
      if (previous) {
        const asked: ReviewerMessage = {
          role: "reviewer",
          content: question.trim(),
          citations: [],
          at: new Date().toISOString(),
        }
        queryClient.setQueryData(key, {
          ...previous,
          reviewer_chat: [...previous.reviewer_chat, asked],
        })
      }
      return { previous }
    },
    onError: (_error, _question, context) => {
      if (context?.previous) queryClient.setQueryData(key, context.previous)
    },
    onSuccess: (answer) => {
      const current = queryClient.getQueryData<CaseDetail>(key)
      if (current) queryClient.setQueryData(key, withAnswer(current, answer))
    },
  })
}

/** The approval call under its first name (same hook). */
export const useApprove = useDecision

// ---------------------------------------------------------------------------
// Runs (Server-Sent Events from POST /cases/{id}/runs; see api/routes/runs.py)
// ---------------------------------------------------------------------------

export type RunEvent =
  | { type: "run_started"; case_id: string; run_id: string; trace_url: string | null }
  | { type: "step_finished"; case_id: string; node: string }
  | { type: "awaiting_approval"; case_id: string }
  | { type: "finished"; case_id: string }
  | { type: "error"; case_id: string; message: string }

export type RunStatus = "idle" | "running" | "awaiting_approval" | "finished" | "error"

export type RunState = {
  status: RunStatus
  events: RunEvent[]
  /** When each event arrived (Date.now(), same index as events): live step durations. */
  receivedAt: number[]
  /** When start() was called (Date.now()), or null before. */
  startedAt: number | null
  traceUrl: string | null
  error: ApiError | null
}

const IDLE: RunState = {
  status: "idle",
  events: [],
  receivedAt: [],
  startedAt: null,
  traceUrl: null,
  error: null,
}
const RUN_TYPES = new Set([
  "run_started",
  "step_finished",
  "awaiting_approval",
  "finished",
  "error",
])
const STREAM_ENDED = "The connection closed before the run finished. Start it again to continue."

function toRunEvent(event: string, data: string): RunEvent | null {
  if (!RUN_TYPES.has(event)) return null
  try {
    return { type: event, ...(JSON.parse(data) as object) } as RunEvent
  } catch {
    return null
  }
}

/**
 * Starts (or continues) the case's run and follows its progress. `start()` resolves when the
 * stream ends; progress is in `status` and `events`. A run already in progress is a 409
 * ApiError ("run_in_progress"). The stream is cancelled on unmount or by `cancel()`; the
 * backend keeps every finished step, so starting again continues where it stopped.
 */
export function useStartRun(caseId: string) {
  const queryClient = useQueryClient()
  const [state, setState] = useState<RunState>(IDLE)
  const abortRef = useRef<AbortController | null>(null)

  useEffect(() => () => abortRef.current?.abort(), [])

  const cancel = useCallback(() => abortRef.current?.abort(), [])

  const start = useCallback(async () => {
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    setState({ ...IDLE, status: "running", startedAt: Date.now() })

    const fail = (error: ApiError) => setState((s) => ({ ...s, status: "error", error }))

    try {
      const { response, data, error } = await api.POST("/cases/{case_id}/runs", {
        params: { path: { case_id: caseId } },
        parseAs: "stream",
        signal: controller.signal,
      })
      if (!response.ok || !data) {
        fail(toApiError(response, error))
        return
      }
      let ended = false
      for await (const message of readSse(data, controller.signal)) {
        const event = toRunEvent(message.event, message.data)
        if (!event) continue
        setState((s) => {
          const next: RunState = {
            ...s,
            events: [...s.events, event],
            receivedAt: [...s.receivedAt, Date.now()],
          }
          if (event.type === "run_started") next.traceUrl = event.trace_url ?? null
          if (event.type === "awaiting_approval" || event.type === "finished") {
            next.status = event.type
          }
          if (event.type === "error") {
            next.status = "error"
            next.error = new ApiError(200, "run_failed", event.message)
          }
          return next
        })
        if (
          event.type === "awaiting_approval" ||
          event.type === "finished" ||
          event.type === "error"
        ) {
          ended = true
        }
      }
      if (!ended && !controller.signal.aborted) {
        fail(new ApiError(0, "stream_ended", STREAM_ENDED))
      }
    } catch (e) {
      if (controller.signal.aborted) return
      fail(e instanceof ApiError ? e : new ApiError(0, "network_error", STREAM_ENDED))
    } finally {
      if (abortRef.current === controller) abortRef.current = null
      if (!controller.signal.aborted) {
        void queryClient.invalidateQueries({ queryKey: caseKeys.detail(caseId) })
        void queryClient.invalidateQueries({ queryKey: caseKeys.lists() })
      }
    }
  }, [caseId, queryClient])

  return { ...state, isRunning: state.status === "running", start, cancel }
}

// ---------------------------------------------------------------------------
// A case's run as the processing screen shows it: stream, follow or continue
// ---------------------------------------------------------------------------

/** How this window takes part in the case's run. */
export type RunMode =
  | "checking" // reading GET /status before deciding
  | "idle" // nothing to do until the reviewer starts it
  | "streaming" // this window's POST /runs stream is open
  | "following" // another request holds the run: poll until it lets go
  | "stopped" // the stream failed; the reviewer can start again
  | "done" // at the approval gate or finished

const FOLLOW_POLL_MS = 2000
const MAX_AUTO_CONTINUES = 2
const REFETCH_THROTTLE_MS = 1000

/**
 * Starts, follows or continues a case's run, so a reload never loses it:
 * - autoStart (the New case screen's ?start=1) starts the stream at once (the caller calls
 *   start(); see CaseRunProgress);
 * - otherwise GET /cases/{id}/status decides: a run with steps left that no request holds
 *   (it was interrupted) is continued from its checkpoint, once, by itself; a run another
 *   request holds (the stream from before a reload, which the server finishes) is followed
 *   by polling the case and its status every 2 s; a 409 from start() is followed the same way.
 * Each finished step refetches the case (throttled), for its saved steps, facts and tokens.
 */
export function useCaseRun(caseId: string, { autoStart }: { autoStart: boolean }) {
  const queryClient = useQueryClient()
  const run = useStartRun(caseId)
  const { start } = run
  const [following, setFollowing] = useState(false)
  // When following began: only a status read after it may end the follow.
  const [followSince, setFollowSince] = useState(0)
  const [reconnected, setReconnected] = useState(false)
  const continues = useRef(0) // automatic continues on this page (bounded: no retry loop)
  const [handledConflict, setHandledConflict] = useState<number | null>(null)
  const pollMs = following ? FOLLOW_POLL_MS : undefined
  const status = useRunStatus(caseId, { pollMs })
  const detail = useCase(caseId, { pollMs })

  // Saved steps when this window's stream started: later saved steps are the live ones.
  const [liveBase, setLiveBase] = useState(0)
  const begin = useCallback(async () => {
    setFollowing(false)
    setLiveBase(queryClient.getQueryData<CaseDetail>(caseKeys.detail(caseId))?.steps?.length ?? 0)
    await start()
  }, [queryClient, caseId, start])

  const conflict = run.status === "error" && run.error?.code === "run_in_progress"
  const s = status.isFetchedAfterMount ? status.data : undefined
  const fresh = !!s && (!following || status.dataUpdatedAt > followSince)

  useEffect(() => {
    if (run.isRunning) return
    let act: (() => void) | null = null
    if (conflict && handledConflict !== run.startedAt) {
      // Another request holds the run: follow it, deciding again from fresh reads.
      act = () => {
        setHandledConflict(run.startedAt)
        setFollowSince(Date.now())
        setFollowing(true)
      }
    } else if (fresh && (following || (run.status === "idle" && !autoStart))) {
      if (s.run_status === "running" && s.status === "running") {
        if (!following) {
          act = () => {
            setFollowSince(Date.now())
            setFollowing(true)
          }
        }
      } else if (s.run_status === "running" && continues.current < MAX_AUTO_CONTINUES) {
        // Steps are left and no request holds the run: it was interrupted. Continue it.
        act = () => {
          continues.current += 1
          setReconnected(true)
          void begin()
        }
      } else if (following) {
        act = () => {
          setFollowing(false)
          void queryClient.invalidateQueries({ queryKey: caseKeys.detail(caseId) })
          void queryClient.invalidateQueries({ queryKey: caseKeys.lists() })
        }
      }
    }
    if (!act) return
    const timer = setTimeout(act, 0) // React's development double effect acts once
    return () => clearTimeout(timer)
  }, [
    run.isRunning,
    run.status,
    run.startedAt,
    autoStart,
    conflict,
    handledConflict,
    following,
    fresh,
    s,
    begin,
    queryClient,
    caseId,
  ])

  // Refetch the case as steps finish (at most once a second, and once more at the end).
  const stepCount = run.events.filter((e) => e.type === "step_finished").length
  const lastRefetch = useRef(0)
  useEffect(() => {
    if (stepCount === 0) return
    const wait = Math.max(0, lastRefetch.current + REFETCH_THROTTLE_MS - Date.now())
    const timer = setTimeout(() => {
      lastRefetch.current = Date.now()
      void queryClient.invalidateQueries({ queryKey: caseKeys.detail(caseId) })
    }, wait)
    return () => clearTimeout(timer)
  }, [stepCount, queryClient, caseId])

  const live = run.events.flatMap((e, i) => {
    if (e.type !== "step_finished") return []
    const prev = i > 0 ? run.receivedAt[i - 1] : run.startedAt
    const at = run.receivedAt[i]
    return [{ node: e.node, durationMs: prev != null && at != null ? at - prev : null }]
  })

  const atGate =
    run.status === "awaiting_approval" ||
    (!run.isRunning && s?.run_status === "awaiting_approval") ||
    !!detail.data?.waiting_for_approval
  const finished = run.status === "finished" || (!run.isRunning && s?.run_status === "finished")

  let mode: RunMode
  if (run.isRunning) mode = "streaming"
  else if (following || (conflict && handledConflict !== run.startedAt)) mode = "following"
  else if (atGate || finished) mode = "done"
  else if (run.status === "error") mode = "stopped"
  else if (run.status === "idle" && (autoStart || (!s && !status.isError))) mode = "checking"
  else mode = "idle"

  return {
    mode,
    run,
    status: s,
    detail: detail.data,
    live,
    liveBase,
    atGate,
    reconnected,
    traceUrl: run.traceUrl ?? detail.data?.trace_url ?? null,
    start: begin,
  }
}
