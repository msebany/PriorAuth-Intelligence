import type { JWT } from "next-auth/jwt"

/**
 * What the Auth.js session token holds and when it ends (Reviewer Accounts Guide ch. 7, D8).
 * Pure logic with the clock and the backend check passed in, so it is tested without Auth.js.
 *
 * Token: sub = user id, name = username (sent as X-Reviewer), displayName, role (for menus
 * only; FastAPI reads the role from the database), sv = session version, sid = the backend's
 * session row (ACC-19: sent as X-Session-Id and on every re-check, so one signed-out device
 * ends), checkedAt and authTime (epoch seconds). No email, no hash. The cookie is encrypted
 * with AUTH_SECRET.
 */

export type SessionSettings = {
  /** How often a request re-checks the account with the backend (D8: 300 s). */
  recheckSeconds: number
  /** Absolute session life, whatever the activity (SHOULD: 12 h). */
  maxSessionHours: number
}

export const DEFAULT_RECHECK_SECONDS = 300
export const DEFAULT_MAX_SESSION_HOURS = 12

function positive(raw: string | undefined, fallback: number): number {
  const value = Number((raw ?? "").trim())
  return raw && Number.isFinite(value) && value > 0 ? value : fallback
}

export function sessionSettings(env: NodeJS.ProcessEnv = process.env): SessionSettings {
  return {
    recheckSeconds: positive(env.AUTH_SESSION_RECHECK_SECONDS, DEFAULT_RECHECK_SECONDS),
    maxSessionHours: positive(env.AUTH_MAX_SESSION_HOURS, DEFAULT_MAX_SESSION_HOURS),
  }
}

/** What authorize() returns: the backend's user. sessionVersion is optional only so a token
 * without one (e.g. from the demo sign-in removed in ACC-17) is recognised and ended. */
export type SignedInUser = {
  id: string
  name: string
  displayName: string
  role: string
  sessionVersion?: number
  sessionId?: string
}

/** The Auth.js user given to the jwt callback at sign-in, as a SignedInUser (or null). */
export function signedInUser(
  user:
    | {
        id?: string
        name?: string | null
        displayName?: string
        role?: string
        sessionVersion?: number
        sessionId?: string
      }
    | null
    | undefined
): SignedInUser | null {
  if (!user?.id || !user.name) return null
  return {
    id: user.id,
    name: user.name,
    displayName: user.displayName ?? user.name,
    role: user.role ?? "reviewer",
    sessionVersion: user.sessionVersion,
    sessionId: user.sessionId,
  }
}

export type SessionCheckResult =
  | { kind: "active"; role: string; displayName: string; username: string }
  | { kind: "revoked" }
  | { kind: "unavailable" }

export type NextTokenArgs = {
  token: JWT
  /** Set only on sign-in. */
  user?: SignedInUser | null
  /** Epoch seconds. */
  now: number
  settings: SessionSettings
  check: (userId: string, sessionVersion: number, sessionId?: string) => Promise<SessionCheckResult>
  /** Re-check now, inside the interval too: Auth.js's update() (My account after saving the
   * display name). Only the backend's answer goes into the token, never data from the client. */
  force?: boolean
}

export const nowSeconds = () => Math.floor(Date.now() / 1000)

/** The jwt callback: the token to keep, or null to end the session (Auth.js then clears
 * the cookie and the request has no session). */
export async function nextToken({
  token,
  user,
  now,
  settings,
  check,
  force = false,
}: NextTokenArgs): Promise<JWT | null> {
  if (user) {
    const signedIn: JWT = {
      ...token,
      sub: user.id,
      name: user.name,
      displayName: user.displayName,
      role: user.role,
      checkedAt: now,
      authTime: now,
    }
    if (user.sessionVersion !== undefined) signedIn.sv = user.sessionVersion
    else delete signedIn.sv
    if (user.sessionId) signedIn.sid = user.sessionId
    else delete signedIn.sid
    return signedIn
  }

  // A token without an id and version (e.g. from the demo sign-in removed in ACC-17) is not valid.
  if (typeof token.sub !== "string" || !token.sub || typeof token.sv !== "number") return null
  if (
    typeof token.authTime !== "number" ||
    now - token.authTime > settings.maxSessionHours * 3600
  ) {
    return null
  }
  if (
    !force &&
    typeof token.checkedAt === "number" &&
    now - token.checkedAt < settings.recheckSeconds
  ) {
    return token
  }

  // A token from before ACC-19 has no sid: checked by version alone until it expires.
  const sid = typeof token.sid === "string" && token.sid ? token.sid : undefined
  const result = sid ? await check(token.sub, token.sv, sid) : await check(token.sub, token.sv)
  if (result.kind === "revoked") return null
  // Backend down: keep the session and ask again on the next request. FastAPI still checks
  // the session version on every API call, so nothing is allowed that it would refuse.
  if (result.kind === "unavailable") return token
  return {
    ...token,
    name: result.username,
    displayName: result.displayName,
    role: result.role,
    checkedAt: now,
  }
}

/** The fields session.user gets from the token (server-side; also at /api/auth/session for
 * the user themselves: nothing secret, the backend still needs the API key). */
export function sessionUser(token: JWT) {
  const name = typeof token.name === "string" ? token.name : undefined
  return {
    id: typeof token.sub === "string" ? token.sub : undefined,
    name,
    displayName: typeof token.displayName === "string" ? token.displayName : name,
    role: typeof token.role === "string" ? token.role : "reviewer",
    sessionVersion: typeof token.sv === "number" ? token.sv : undefined,
    sessionId: typeof token.sid === "string" ? token.sid : undefined,
  }
}
