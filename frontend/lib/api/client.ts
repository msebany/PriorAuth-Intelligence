import createClient from "openapi-fetch"

import type { components, paths } from "./schema"

/**
 * The browser's only way to the backend: typed calls to the Next.js /api route handlers
 * (app/api/[...path]/route.ts), which add the API key and the reviewer on the server.
 * Types come from schema.d.ts (npm run gen:api); never call BACKEND_URL from the browser.
 */
export const API_BASE = "/api"

/** 401 codes that mean the signed-in session is over: FastAPI's session_revoked (disabled,
 * deleted, signed out everywhere, role or password changed) and the proxy's not_signed_in
 * (Auth.js ended the session at its periodic re-check, or the cookie expired). */
const SESSION_ENDED_CODES: ReadonlySet<string> = new Set(["session_revoked", "not_signed_in"])

export function isSessionEnded(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401 && SESSION_ENDED_CODES.has(error.code)
}

let sessionEndedHandler: (() => void) | null = null

/** Called once per ended-session response (QueryProvider signs out and opens
 * /login?reason=ended). Returns a function that removes the handler. */
export function onSessionEnded(handler: () => void): () => void {
  sessionEndedHandler = handler
  return () => {
    if (sessionEndedHandler === handler) sessionEndedHandler = null
  }
}

async function reportSessionEnded(response: Response): Promise<void> {
  if (response.status !== 401 || !sessionEndedHandler) return
  const body: unknown = await response
    .clone()
    .json()
    .catch(() => null)
  if (isSessionEnded(toApiError(response, body))) sessionEndedHandler?.()
}

/** fetch for every browser call to /api (typed client, uploads): an ended session is
 * reported to the handler, and the response is returned unchanged for the caller. */
export async function apiFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  // Looked up per call (not captured once at import), so tests can stub fetch.
  const response = await globalThis.fetch(input, init)
  await reportSessionEnded(response)
  return response
}

// openapi-fetch builds a Request, and Node's Request (tests, SSR) refuses relative URLs, so
// "/api" is resolved against the page's own origin when there is one. Same origin either way.
export const api = createClient<paths>({
  baseUrl: typeof window === "undefined" ? API_BASE : `${window.location.origin}${API_BASE}`,
  fetch: (request) => apiFetch(request),
})

export type Schemas = components["schemas"]
export type CaseList = Schemas["CaseList"]
export type CaseSummary = Schemas["CaseSummary"]
export type CaseKpis = Schemas["CaseKpis"]
export type RunStatusResponse = Schemas["RunStatusResponse"]
export type CaseDetail = Schemas["CaseDetail"]
export type ApprovalRequest = Schemas["ApprovalRequest"]
export type CreateCaseRequest = Schemas["CreateCaseRequest"]
export type InjectionFlags = Schemas["InjectionFlags"]
export type InjectionFlag = Schemas["InjectionFlag"]
export type AdminUser = Schemas["AdminUser"]
export type AdminUserList = Schemas["AdminUserList"]
export type AdminUserLink = Schemas["AdminUserLink"]
export type InviteRequest = Schemas["InviteRequest"]
export type UserStatus = AdminUser["status"]
export type AuditEvent = Schemas["AuditEvent"]
export type AuditEventList = Schemas["AuditEventList"]
export type Me = Schemas["Me"]
export type ProfileRequest = Schemas["ProfileRequest"]
export type PasswordChangeRequest = Schemas["PasswordChangeRequest"]
export type UserSession = Schemas["UserSession"]
export type UserSessionList = Schemas["UserSessionList"]

/** Every backend (and proxy) error is {"error": {"code", "message"}} (api/errors.py). */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string
  ) {
    super(message)
    this.name = "ApiError"
  }
}

/** An ApiError from a failed response and its parsed body (whatever shape it has). */
export function toApiError(response: Response, body: unknown): ApiError {
  const err = (body as { error?: { code?: unknown; message?: unknown } } | null)?.error
  if (err && typeof err.code === "string" && typeof err.message === "string") {
    return new ApiError(response.status, err.code, err.message)
  }
  return new ApiError(
    response.status,
    "http_error",
    `The request failed (HTTP ${response.status}). Please try again.`
  )
}

/** openapi-fetch result → data, or throw an ApiError (for TanStack Query). */
export function unwrap<T>(result: { data?: T; error?: unknown; response: Response }): T {
  if (result.error !== undefined || !result.response.ok) {
    throw toApiError(result.response, result.error)
  }
  return result.data as T
}
