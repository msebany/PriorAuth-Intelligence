import type { JWT } from "next-auth/jwt"
import { describe, expect, it, vi } from "vitest"

import {
  nextToken,
  sessionSettings,
  sessionUser,
  signedInUser,
  type NextTokenArgs,
  type SessionCheckResult,
  type SessionSettings,
} from "@/lib/auth/session-token"

const NOW = 1_800_000_000
const BACKEND: SessionSettings = { recheckSeconds: 300, maxSessionHours: 12 }

const SIGNED_IN: JWT = {
  sub: "u_123",
  name: "reviewer1",
  displayName: "Rae Viewer",
  role: "reviewer",
  sv: 3,
  checkedAt: NOW - 10,
  authTime: NOW - 10,
}

function run(overrides: Partial<NextTokenArgs> & { result?: SessionCheckResult } = {}) {
  const check = vi.fn<NextTokenArgs["check"]>(async () => overrides.result ?? { kind: "revoked" })
  const promise = nextToken({
    token: SIGNED_IN,
    now: NOW,
    settings: BACKEND,
    check,
    ...overrides,
  })
  return { promise, check }
}

describe("nextToken at sign-in", () => {
  it("stores id, username, display name, role, session version and both times", async () => {
    const { promise, check } = run({
      token: { name: "x", email: "never@example.test" },
      user: {
        id: "u_1",
        name: "admin",
        displayName: "Ada Admin",
        role: "admin",
        sessionVersion: 7,
      },
    })
    expect(await promise).toEqual({
      name: "admin",
      email: "never@example.test",
      sub: "u_1",
      displayName: "Ada Admin",
      role: "admin",
      sv: 7,
      checkedAt: NOW,
      authTime: NOW,
    })
    expect(check).not.toHaveBeenCalled()
  })

  it("never keeps an old session version for a user without one", async () => {
    const { promise } = run({
      settings: BACKEND,
      token: { sv: 9 },
      user: { id: "reviewer1", name: "reviewer1", displayName: "reviewer1", role: "reviewer" },
    })
    const token = await promise
    expect(token?.sv).toBeUndefined()
    expect(token?.role).toBe("reviewer")
  })
})

describe("nextToken with AUTH_SOURCE=backend", () => {
  it("does not ask the backend within the re-check interval", async () => {
    const token: JWT = { ...SIGNED_IN, checkedAt: NOW - 299 }
    const { promise, check } = run({ token })
    expect(await promise).toBe(token)
    expect(check).not.toHaveBeenCalled()
  })

  it("re-checks inside the interval when forced (update()), with the backend's answer only", async () => {
    const { promise, check } = run({
      token: { ...SIGNED_IN, checkedAt: NOW - 10 },
      force: true,
      result: { kind: "active", role: "reviewer", displayName: "New Name", username: "reviewer1" },
    })
    expect(await promise).toMatchObject({ displayName: "New Name", checkedAt: NOW })
    expect(check).toHaveBeenCalledOnce()
  })

  it("re-checks after the interval and refreshes role and display name", async () => {
    const { promise, check } = run({
      token: { ...SIGNED_IN, checkedAt: NOW - 300 },
      result: { kind: "active", role: "viewer", displayName: "Rae V.", username: "reviewer1" },
    })
    const token = await promise
    expect(check).toHaveBeenCalledWith("u_123", 3)
    expect(token).toMatchObject({ role: "viewer", displayName: "Rae V.", checkedAt: NOW, sv: 3 })
  })

  it("ends the session (null) when the backend says it was revoked", async () => {
    const { promise } = run({
      token: { ...SIGNED_IN, checkedAt: NOW - 301 },
      result: { kind: "revoked" },
    })
    expect(await promise).toBeNull()
  })

  it("keeps the session and asks again next time when the backend cannot answer", async () => {
    const token: JWT = { ...SIGNED_IN, checkedAt: NOW - 400 }
    const { promise } = run({ token, result: { kind: "unavailable" } })
    const kept = await promise
    expect(kept).toEqual(token)
    expect(kept?.checkedAt).toBe(NOW - 400)
  })

  it("re-checks a token that has no checkedAt", async () => {
    const { promise, check } = run({
      token: { ...SIGNED_IN, checkedAt: undefined },
      result: { kind: "active", role: "reviewer", displayName: "R", username: "reviewer1" },
    })
    await promise
    expect(check).toHaveBeenCalledOnce()
  })

  it.each([
    ["no user id", { sub: undefined }],
    ["an empty user id", { sub: "" }],
    ["no session version", { sv: undefined }],
    ["a session version that is not a number", { sv: "3" as unknown as number }],
    ["no authTime", { authTime: undefined }],
  ])("ends a token with %s (e.g. from the demo sign-in)", async (_label, change) => {
    const { promise, check } = run({ token: { ...SIGNED_IN, ...change } })
    expect(await promise).toBeNull()
    expect(check).not.toHaveBeenCalled()
  })

  it("ends a session older than AUTH_MAX_SESSION_HOURS, however active", async () => {
    const over = run({ token: { ...SIGNED_IN, authTime: NOW - 12 * 3600 - 1 } })
    expect(await over.promise).toBeNull()
    const atLimit = run({ token: { ...SIGNED_IN, authTime: NOW - 12 * 3600 } })
    expect(await atLimit.promise).not.toBeNull()
  })
})

describe("nextToken with a session id (ACC-19)", () => {
  it("stores the backend's session id at sign-in as sid", async () => {
    const { promise } = run({
      token: {},
      user: {
        id: "u_1",
        name: "admin",
        displayName: "Ada Admin",
        role: "admin",
        sessionVersion: 7,
        sessionId: "ses_abc",
      },
    })
    expect(await promise).toMatchObject({ sub: "u_1", sv: 7, sid: "ses_abc" })
  })

  it("never keeps an old sid when the new sign-in has none", async () => {
    const { promise } = run({
      token: { sid: "ses_old" },
      user: { id: "u_1", name: "admin", displayName: "A", role: "admin", sessionVersion: 1 },
    })
    expect((await promise)?.sid).toBeUndefined()
  })

  it("sends the sid with every re-check, and a signed-out device ends", async () => {
    const { promise, check } = run({
      token: { ...SIGNED_IN, sid: "ses_abc", checkedAt: NOW - 300 },
      result: { kind: "revoked" },
    })
    expect(await promise).toBeNull()
    expect(check).toHaveBeenCalledWith("u_123", 3, "ses_abc")
  })

  it("exposes the sid to the server-side session (for the proxy's X-Session-Id)", () => {
    expect(sessionUser({ ...SIGNED_IN, sid: "ses_abc" })).toMatchObject({ sessionId: "ses_abc" })
    expect(sessionUser(SIGNED_IN).sessionId).toBeUndefined()
  })
})

describe("nextToken after the demo sign-in was removed (ACC-17)", () => {
  it("ends a demo-era token even when AUTH_SOURCE=demo is still set", async () => {
    const token: JWT = { sub: "reviewer1", name: "reviewer1" }
    const settings = sessionSettings({ AUTH_SOURCE: "demo" } as unknown as NodeJS.ProcessEnv)
    const { promise, check } = run({ settings, token })
    expect(await promise).toBeNull()
    expect(check).not.toHaveBeenCalled()
  })
})

describe("settings", () => {
  it("reads the intervals, falling back to 300 s and 12 h", () => {
    expect(sessionSettings({} as unknown as NodeJS.ProcessEnv)).toEqual({
      recheckSeconds: 300,
      maxSessionHours: 12,
    })
    const env = {
      AUTH_SOURCE: "backend",
      AUTH_SESSION_RECHECK_SECONDS: "60",
      AUTH_MAX_SESSION_HOURS: "abc",
    } as unknown as NodeJS.ProcessEnv
    expect(sessionSettings(env)).toEqual({
      recheckSeconds: 60,
      maxSessionHours: 12,
    })
    expect(
      sessionSettings({ AUTH_SESSION_RECHECK_SECONDS: "0" } as unknown as NodeJS.ProcessEnv)
        .recheckSeconds
    ).toBe(300)
  })
})

describe("signedInUser and sessionUser", () => {
  it("needs an id and a name", () => {
    expect(signedInUser(undefined)).toBeNull()
    expect(signedInUser({ id: "u_1" })).toBeNull()
    expect(signedInUser({ id: "u_1", name: "ann" })).toEqual({
      id: "u_1",
      name: "ann",
      displayName: "ann",
      role: "reviewer",
      sessionVersion: undefined,
    })
  })

  it("exposes id, username, display name, role and version, never the times", () => {
    expect(sessionUser(SIGNED_IN)).toEqual({
      id: "u_123",
      name: "reviewer1",
      displayName: "Rae Viewer",
      role: "reviewer",
      sessionVersion: 3,
    })
    expect(sessionUser({ name: "demo" })).toMatchObject({ role: "reviewer", displayName: "demo" })
  })
})
