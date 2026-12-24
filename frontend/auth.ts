import NextAuth, { type NextAuthConfig } from "next-auth"
import Credentials from "next-auth/providers/credentials"

import { authorizedResponse } from "@/lib/auth/authorized"
import {
  nextToken,
  nowSeconds,
  sessionSettings,
  sessionUser,
  signedInUser,
} from "@/lib/auth/session-token"
import { checkSession } from "@/lib/server/accounts"
import { authorizeCredentials } from "@/lib/server/authorize"

/**
 * Auth.js v5, JWT sessions in an encrypted cookie (AUTH_SECRET). Sign-in asks FastAPI's
 * /internal/auth/login (lib/server/authorize.ts); the token carries the user id and session
 * version and is re-checked every AUTH_SESSION_RECHECK_SECONDS (lib/auth/session-token.ts). The /api
 * proxy sends the identity to FastAPI as headers; the browser never sees BACKEND_API_KEY.
 */
export const authConfig = {
  pages: { signIn: "/login" },
  session: { strategy: "jwt", maxAge: 8 * 60 * 60 },
  trustHost: true,
  providers: [
    Credentials({
      credentials: {
        username: { label: "Username" },
        password: { label: "Password", type: "password" },
      },
      authorize: (credentials, request) => authorizeCredentials(credentials, request),
    }),
  ],
  callbacks: {
    // Returning null ends the session: Auth.js clears the cookie (revoked, too old, or a
    // token without an id and version, such as one from the demo sign-in removed in ACC-17).
    // trigger "update" (updateSession, after My account saves the display name): re-check now.
    // The data passed to update() is ignored; only the backend's answer reaches the token.
    jwt: ({ token, user, trigger }) =>
      nextToken({
        token,
        user: signedInUser(user),
        now: nowSeconds(),
        settings: sessionSettings(),
        check: (userId, sessionVersion, sessionId) =>
          checkSession(userId, sessionVersion, process.env, sessionId),
        force: trigger === "update",
      }),
    session: ({ session, token }) => {
      Object.assign(session.user, sessionUser(token))
      return session
    },
    // Used by proxy.ts (lib/auth/authorized.ts): sign-in for every page but /login, 401 JSON
    // for API calls without a session, role admin for /admin pages.
    authorized: ({ auth, request }) => authorizedResponse(auth?.user, request.nextUrl),
  },
} satisfies NextAuthConfig

export const {
  handlers,
  auth,
  signIn,
  signOut,
  unstable_update: updateSession,
} = NextAuth(authConfig)
