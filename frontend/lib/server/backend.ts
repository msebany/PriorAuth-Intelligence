import "server-only"

import { withRelatedProject } from "@vercel/related-projects"

/**
 * The server side of the /api proxy (app/api/[...path]/route.ts). BACKEND_URL and
 * BACKEND_API_KEY are read here only, on the server, per request; the browser never sees them.
 *
 * On a Vercel preview deployment the backend is the priorauth-api preview built from the same
 * branch (Related Projects, frontend/vercel.json), so a PR is tested against its own API.
 * Previews are behind Vercel Authentication: BACKEND_PROTECTION_BYPASS (Preview only) is the
 * API project's "Protection Bypass for Automation" secret, sent as x-vercel-protection-bypass.
 */

/** Request headers the browser may pass on. Everything else (cookies, X-API-Key, X-Reviewer,
 * X-User-Id, X-Session-Version, X-Session-Id, X-Client-IP, X-Role, forwarded-for...) is dropped: the proxy
 * sets the backend's headers itself. */
const FORWARD_REQUEST_HEADERS = ["accept", "content-type"] as const

/** Response headers passed back. Content-Length / Content-Encoding are dropped: fetch has
 * already decoded the body, and a stream has no fixed length. */
const FORWARD_RESPONSE_HEADERS = [
  "cache-control",
  "content-disposition",
  "content-type",
  "retry-after",
  "x-accel-buffering",
  "x-content-type-options", // nosniff on documents: the browser never guesses another type
] as const

/** Path segments the proxy never forwards: Next.js's own route handlers (auth, uploads) and
 * FastAPI's server-to-server sign-in routes (/internal/auth/*), which a browser must never
 * reach with the API key added. */
const REFUSED_FIRST_SEGMENTS = new Set(["auth", "uploads", "internal"])

/** The Vercel project name of the backend (Related Projects looks it up by name). */
export const BACKEND_PROJECT = "priorauth-api"

export type BackendConfig = { url: string; apiKey: string; bypass?: string }

/** The backend base URL: on a preview the matching priorauth-api preview when Vercel provides
 * one (VERCEL_RELATED_PROJECTS), else BACKEND_URL. Production and local always use BACKEND_URL,
 * so the production backend is exactly what the project's settings say. */
function backendUrl(env: NodeJS.ProcessEnv): string {
  const configured = (env.BACKEND_URL ?? "").trim()
  if (env.VERCEL_ENV !== "preview") return configured
  // withRelatedProject reads VERCEL_ENV and VERCEL_RELATED_PROJECTS from process.env itself.
  return withRelatedProject({ projectName: BACKEND_PROJECT, defaultHost: configured })
}

export function backendConfig(env: NodeJS.ProcessEnv = process.env): BackendConfig | null {
  const url = backendUrl(env).replace(/\/+$/, "")
  const apiKey = (env.BACKEND_API_KEY ?? "").trim()
  if (!url || !apiKey) return null
  const bypass = (env.BACKEND_PROTECTION_BYPASS ?? "").trim()
  return bypass ? { url, apiKey, bypass } : { url, apiKey }
}

export function errorResponse(status: number, code: string, message: string): Response {
  return Response.json({ error: { code, message } }, { status })
}

/** The backend path for the catch-all segments, or null if they are not allowed. Each
 * segment is encoded, so "?" or "#" inside one can never change the path.
 *
 * Next.js splits the URL on "/" before decoding, so "/api/internal%2Fauth/x" arrives as the
 * segment "internal/auth". Encoded again it would be "internal%2Fauth", which uvicorn decodes
 * back to "/internal/auth" before routing: a way past REFUSED_FIRST_SEGMENTS (ACC-16). So a
 * segment holding "/", "\" or "%" (a double-encoded separator) is refused outright. */
export function backendPath(segments: readonly string[]): string | null {
  if (segments.length === 0) return null
  if (REFUSED_FIRST_SEGMENTS.has(segments[0]!)) return null
  for (const s of segments) {
    if (s === "" || s === "." || s === "..") return null
    if (/[/\\%]/.test(s)) return null
  }
  return "/" + segments.map(encodeURIComponent).join("/")
}

/** Who is calling, from the session (never from a browser header). userId and
 * sessionVersion come from the session; FastAPI then loads the role itself. */
export type Identity = {
  reviewer: string
  userId?: string
  sessionVersion?: number
  /** The backend's session row (ACC-19); absent on a token from before it. */
  sessionId?: string
  clientIp: string
}

const LOOPBACK = "127.0.0.1"
const MAX_IP_LENGTH = 64

/** The browser's address: the first x-forwarded-for value (Vercel sets it), else loopback. */
export function clientIp(headers: Headers | null | undefined): string {
  const first = (headers?.get("x-forwarded-for") ?? "").split(",")[0]?.trim() ?? ""
  return first && first.length <= MAX_IP_LENGTH ? first : LOOPBACK
}

export function upstreamHeaders(
  incoming: Headers,
  config: BackendConfig,
  identity: Identity
): Headers {
  const headers = new Headers()
  for (const name of FORWARD_REQUEST_HEADERS) {
    const value = incoming.get(name)
    if (value) headers.set(name, value)
  }
  headers.set("X-API-Key", config.apiKey)
  headers.set("X-Reviewer", identity.reviewer)
  // Both or neither: a demo session has no version (and its id is just the username).
  if (identity.userId && identity.sessionVersion !== undefined) {
    headers.set("X-User-Id", identity.userId)
    headers.set("X-Session-Version", String(identity.sessionVersion))
    if (identity.sessionId) headers.set("X-Session-Id", identity.sessionId)
  }
  headers.set("X-Client-IP", identity.clientIp)
  if (config.bypass) headers.set("x-vercel-protection-bypass", config.bypass)
  return headers
}

/** The backend's response as a streamed Response: the body is passed on as it arrives,
 * never read into memory, so Server-Sent Events reach the browser one by one. */
export function passThrough(upstream: Response): Response {
  const headers = new Headers()
  for (const name of FORWARD_RESPONSE_HEADERS) {
    const value = upstream.headers.get(name)
    if (value) headers.set(name, value)
  }
  if ((headers.get("content-type") ?? "").startsWith("text/event-stream")) {
    headers.set("Cache-Control", "no-cache, no-transform")
    headers.set("X-Accel-Buffering", "no")
  }
  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers,
  })
}
