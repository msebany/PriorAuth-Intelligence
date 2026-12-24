import "server-only"

import { backendConfig, type BackendConfig } from "@/lib/server/backend"

/**
 * Server-to-server calls to FastAPI's sign-in routes (/internal/auth/*, ACC-05), used by
 * Auth.js. They carry X-API-Key, so they run on the Next.js server
 * only; the browser proxy refuses the "internal" segment. Passwords are sent once, in the
 * body, and never logged.
 */

export type BackendUser = {
  id: string
  username: string
  displayName: string
  role: string
  sessionVersion: number
  /** The backend's user_sessions row for this sign-in (ACC-19); absent from an older API. */
  sessionId?: string
}

export type SessionCheck =
  | { kind: "active"; role: string; displayName: string; username: string }
  | { kind: "revoked" }
  | { kind: "unavailable" }

/** Thrown when sign-in cannot be decided (backend down, misconfigured, rate limited). */
export class BackendSignInError extends Error {
  constructor(readonly status: number) {
    super(`Sign-in backend unavailable (HTTP ${status})`)
    this.name = "BackendSignInError"
  }
}

const TIMEOUT_MS = 10_000
const MAX_USER_AGENT = 200
function post(config: BackendConfig, path: string, body: unknown, ip?: string, userAgent?: string) {
  const headers: Record<string, string> = {
    "content-type": "application/json",
    accept: "application/json",
    "X-API-Key": config.apiKey,
  }
  if (ip) headers["X-Client-IP"] = ip
  // The browser's user agent, for the session list on My account (ACC-19); fetch's own
  // User-Agent would name Node.
  if (userAgent) headers["X-Client-User-Agent"] = userAgent.slice(0, MAX_USER_AGENT)
  // A Vercel preview API sits behind Vercel Authentication: without this header every
  // sign-in call would get Vercel's own 401 page instead of FastAPI (backend.ts).
  if (config.bypass) headers["x-vercel-protection-bypass"] = config.bypass
  return fetch(`${config.url}${path}`, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
    cache: "no-store",
    redirect: "manual",
    signal: AbortSignal.timeout(TIMEOUT_MS),
  })
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null
}

/** Is this 401 FastAPI's answer with this error code? Any other 401 (a wrong or missing
 * BACKEND_API_KEY, Vercel's protection page without the bypass) is a configuration fault:
 * reading it as "wrong password" or "session revoked" would hide it and sign everyone out. */
async function isRefusal(response: Response, code: string): Promise<boolean> {
  if (response.status !== 401) return false
  const body: unknown = await response.json().catch(() => null)
  return isRecord(body) && isRecord(body.error) && body.error.code === code
}

/** The user when the backend accepts the password; null for every refusal (one 401
 * invalid_credentials for all of them); throws BackendSignInError when it cannot say (so the form shows "not
 * available" instead of "incorrect"). */
export async function backendLogin(
  username: string,
  password: string,
  ip: string,
  env: NodeJS.ProcessEnv = process.env,
  userAgent?: string
): Promise<BackendUser | null> {
  const config = backendConfig(env)
  if (!config) throw new BackendSignInError(503)
  let response: Response
  try {
    response = await post(config, "/internal/auth/login", { username, password }, ip, userAgent)
  } catch {
    throw new BackendSignInError(502)
  }
  if (await isRefusal(response, "invalid_credentials")) return null
  if (!response.ok) throw new BackendSignInError(response.status)
  const body: unknown = await response.json().catch(() => null)
  if (
    !isRecord(body) ||
    typeof body.id !== "string" ||
    typeof body.username !== "string" ||
    typeof body.display_name !== "string" ||
    typeof body.role !== "string" ||
    typeof body.session_version !== "number"
  ) {
    throw new BackendSignInError(502)
  }
  const user: BackendUser = {
    id: body.id,
    username: body.username,
    displayName: body.display_name,
    role: body.role,
    sessionVersion: body.session_version,
  }
  if (typeof body.session_id === "string" && body.session_id) user.sessionId = body.session_id
  return user
}

/** Is this session still valid? "unavailable" when the backend cannot answer: the caller
 * keeps the session and asks again next time (every API call is checked by FastAPI anyway).
 * With a session id (ACC-19) the backend also refuses a signed-out device and records it as
 * seen. */
export async function checkSession(
  userId: string,
  sessionVersion: number,
  env: NodeJS.ProcessEnv = process.env,
  sessionId?: string
): Promise<SessionCheck> {
  const config = backendConfig(env)
  if (!config) return { kind: "unavailable" }
  let response: Response
  try {
    const body: Record<string, unknown> = { user_id: userId, session_version: sessionVersion }
    if (sessionId) body.session_id = sessionId
    response = await post(config, "/internal/auth/session", body)
  } catch {
    return { kind: "unavailable" }
  }
  if (await isRefusal(response, "session_revoked")) return { kind: "revoked" }
  if (!response.ok) return { kind: "unavailable" }
  const body: unknown = await response.json().catch(() => null)
  if (
    !isRecord(body) ||
    typeof body.role !== "string" ||
    typeof body.display_name !== "string" ||
    typeof body.username !== "string"
  ) {
    return { kind: "unavailable" }
  }
  return {
    kind: "active",
    role: body.role,
    displayName: body.display_name,
    username: body.username,
  }
}

// --- invite and reset links (ACC-11, ACC-12) -----------------------------------------------
// The token comes from the link's fragment, read in the browser, and travels here in a server
// action's body; it goes to FastAPI in a JSON body, never in a URL, and is never logged.

export type InviteCheck =
  | { kind: "valid"; username: string; displayName: string }
  | { kind: "invalid" }
  | { kind: "rate_limited" }
  | { kind: "unavailable" }

export type InviteAccept =
  | { kind: "accepted" }
  | { kind: "invalid" }
  | { kind: "weak"; reason: string; message: string }
  | { kind: "rate_limited" }
  | { kind: "unavailable" }

type Failure = { kind: "invalid" } | { kind: "rate_limited" } | { kind: "unavailable" }

async function postLink(
  path: string,
  body: unknown,
  ip: string,
  env: NodeJS.ProcessEnv
): Promise<Response | Failure> {
  const config = backendConfig(env)
  if (!config) return { kind: "unavailable" }
  let response: Response
  try {
    response = await post(config, path, body, ip)
  } catch {
    return { kind: "unavailable" }
  }
  if (response.status === 400) return { kind: "invalid" } // one answer for every bad link
  if (response.status === 429) return { kind: "rate_limited" }
  return response
}

async function checkLink(
  path: string,
  token: string,
  ip: string,
  env: NodeJS.ProcessEnv
): Promise<InviteCheck> {
  const response = await postLink(path, { token }, ip, env)
  if (!(response instanceof Response)) return response
  if (!response.ok) return { kind: "unavailable" }
  const body: unknown = await response.json().catch(() => null)
  if (!isRecord(body) || typeof body.username !== "string" || typeof body.display_name !== "string")
    return { kind: "unavailable" }
  return { kind: "valid", username: body.username, displayName: body.display_name }
}

async function setPasswordFromLink(
  path: string,
  token: string,
  password: string,
  ip: string,
  env: NodeJS.ProcessEnv
): Promise<InviteAccept> {
  const response = await postLink(path, { token, password }, ip, env)
  if (!(response instanceof Response)) return response
  if (response.status === 204) return { kind: "accepted" }
  if (response.status === 422) {
    const body: unknown = await response.json().catch(() => null)
    const error = isRecord(body) && isRecord(body.error) ? body.error : null
    if (
      error?.code === "weak_password" &&
      typeof error.reason === "string" &&
      typeof error.message === "string"
    ) {
      return { kind: "weak", reason: error.reason, message: error.message }
    }
  }
  return { kind: "unavailable" }
}

/** Is this invite link usable? Returns the invited person's username and name if so. */
export function inviteCheck(
  token: string,
  ip: string,
  env: NodeJS.ProcessEnv = process.env
): Promise<InviteCheck> {
  return checkLink("/internal/auth/invite/check", token, ip, env)
}

/** Set the invited person's password. Never signs them in. */
export function inviteAccept(
  token: string,
  password: string,
  ip: string,
  env: NodeJS.ProcessEnv = process.env
): Promise<InviteAccept> {
  return setPasswordFromLink("/internal/auth/invite/accept", token, password, ip, env)
}

// --- forgot and reset password (ACC-12) ----------------------------------------------------
// Same rules as invite links: the reset token travels in JSON bodies only and is never logged.

export type ForgotPassword = { kind: "sent" } | { kind: "rate_limited" } | { kind: "unavailable" }

/** Ask for a reset link. FastAPI answers the same whether or not an account matches, so
 * "sent" says only that the request was taken, never that an account exists. */
export async function passwordForgot(
  usernameOrEmail: string,
  ip: string,
  env: NodeJS.ProcessEnv = process.env
): Promise<ForgotPassword> {
  const config = backendConfig(env)
  if (!config) return { kind: "unavailable" }
  let response: Response
  try {
    response = await post(
      config,
      "/internal/auth/password/forgot",
      { username_or_email: usernameOrEmail },
      ip
    )
  } catch {
    return { kind: "unavailable" }
  }
  if (response.status === 202) return { kind: "sent" }
  if (response.status === 429) return { kind: "rate_limited" }
  return { kind: "unavailable" }
}

/** Is this reset link usable? Returns the account's username and name if so. */
export function resetCheck(
  token: string,
  ip: string,
  env: NodeJS.ProcessEnv = process.env
): Promise<InviteCheck> {
  return checkLink("/internal/auth/password/reset/check", token, ip, env)
}

/** Set a new password from a reset link (ends every session). Never signs the person in. */
export function resetAccept(
  token: string,
  password: string,
  ip: string,
  env: NodeJS.ProcessEnv = process.env
): Promise<InviteAccept> {
  return setPasswordFromLink("/internal/auth/password/reset", token, password, ip, env)
}
