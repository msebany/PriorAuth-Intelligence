import "server-only"

import { loginSchema } from "@/lib/auth/login-schema"
import type { SignedInUser } from "@/lib/auth/session-token"
import { backendLogin } from "@/lib/server/accounts"
import { clientIp } from "@/lib/server/backend"

/**
 * The Credentials provider's check: FastAPI /internal/auth/login (users table, lockout, rate
 * limit by X-Client-IP). Returns null for a wrong username or password, which Auth.js turns
 * into CredentialsSignin (the form's "incorrect" message); throws when the backend cannot
 * decide (the form's "not available" message). There is no other sign-in: the DEMO_USERS
 * list was removed in ACC-17, and a leftover DEMO_USERS or AUTH_SOURCE variable is ignored.
 */
export async function authorizeCredentials(
  credentials: unknown,
  request: Request | undefined,
  env: NodeJS.ProcessEnv = process.env
): Promise<SignedInUser | null> {
  const parsed = loginSchema.safeParse(credentials)
  if (!parsed.success) return null
  const { username, password } = parsed.data

  const user = await backendLogin(
    username,
    password,
    clientIp(request?.headers),
    env,
    request?.headers.get("user-agent") ?? undefined
  )
  if (!user) return null
  return {
    id: user.id,
    name: user.username,
    displayName: user.displayName,
    role: user.role,
    sessionVersion: user.sessionVersion,
    sessionId: user.sessionId,
  }
}
