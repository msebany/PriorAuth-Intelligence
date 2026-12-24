// @vitest-environment node
import bcrypt from "bcryptjs"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { BackendSignInError } from "@/lib/server/accounts"
import { authorizeCredentials } from "@/lib/server/authorize"

const BACKEND = {
  BACKEND_URL: "http://backend.test:8080",
  BACKEND_API_KEY: "test-backend-key-0123456789",
} as unknown as NodeJS.ProcessEnv

let fetchMock: ReturnType<typeof vi.fn<(url: string, init: RequestInit) => Promise<Response>>>

beforeEach(() => {
  fetchMock = vi.fn(async () =>
    Response.json({
      id: "u_1",
      username: "reviewer1",
      display_name: "Rae Viewer",
      role: "viewer",
      session_version: 4,
    })
  )
  vi.stubGlobal("fetch", fetchMock)
})

afterEach(() => vi.unstubAllGlobals())

const request = (ip?: string) =>
  new Request("http://localhost:3000/api/auth/callback/credentials", {
    method: "POST",
    headers: ip ? { "x-forwarded-for": ip } : {},
  })

describe("authorizeCredentials", () => {
  it("returns the backend user with role and session version", async () => {
    const user = await authorizeCredentials(
      { username: " reviewer1 ", password: "pw" },
      request("198.51.100.4, 10.0.0.1"),
      BACKEND
    )
    expect(user).toEqual({
      id: "u_1",
      name: "reviewer1",
      displayName: "Rae Viewer",
      role: "viewer",
      sessionVersion: 4,
    })
    const [, init] = fetchMock.mock.calls[0]!
    expect(new Headers(init.headers).get("x-client-ip")).toBe("198.51.100.4")
    expect(JSON.parse(init.body as string).username).toBe("reviewer1")
  })

  it("passes the browser's user agent on and returns the session id (ACC-19)", async () => {
    fetchMock.mockResolvedValue(
      Response.json({
        id: "u_1",
        username: "reviewer1",
        display_name: "Rae Viewer",
        role: "viewer",
        session_version: 4,
        session_id: "ses_abc",
      })
    )
    const browser = new Request("http://localhost:3000/api/auth/callback/credentials", {
      method: "POST",
      headers: { "user-agent": "Mozilla/5.0 (iPhone) Safari/604.1" },
    })
    const user = await authorizeCredentials(
      { username: "reviewer1", password: "pw" },
      browser,
      BACKEND
    )
    expect(user?.sessionId).toBe("ses_abc")
    expect(new Headers(fetchMock.mock.calls[0]![1].headers).get("x-client-user-agent")).toBe(
      "Mozilla/5.0 (iPhone) Safari/604.1"
    )
  })

  it("returns null on the backend's 401, so the form shows today's message", async () => {
    fetchMock.mockResolvedValue(
      Response.json({ error: { code: "invalid_credentials", message: "x" } }, { status: 401 })
    )
    expect(await authorizeCredentials({ username: "a", password: "b" }, request(), BACKEND)).toBe(
      null
    )
  })

  it("throws when the backend cannot decide", async () => {
    fetchMock.mockResolvedValue(new Response("", { status: 503 }))
    await expect(
      authorizeCredentials({ username: "a", password: "b" }, request(), BACKEND)
    ).rejects.toBeInstanceOf(BackendSignInError)
  })

  it("never calls the backend for an invalid form", async () => {
    expect(await authorizeCredentials({ username: "", password: "" }, request(), BACKEND)).toBe(
      null
    )
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("never checks DEMO_USERS", async () => {
    fetchMock.mockResolvedValue(
      Response.json({ error: { code: "invalid_credentials", message: "x" } }, { status: 401 })
    )
    const env = {
      ...BACKEND,
      DEMO_USERS: `demo:${bcrypt.hashSync("pw", 4)}`,
    } as unknown as NodeJS.ProcessEnv
    expect(await authorizeCredentials({ username: "demo", password: "pw" }, request(), env)).toBe(
      null
    )
  })
})

describe("authorizeCredentials after the demo sign-in was removed (ACC-17)", () => {
  const leftover = {
    ...BACKEND,
    AUTH_SOURCE: "demo",
    DEMO_USERS: `reviewer1:${bcrypt.hashSync("pw", 4)}`,
  } as unknown as NodeJS.ProcessEnv

  it("asks the backend even with AUTH_SOURCE=demo and DEMO_USERS still set", async () => {
    fetchMock.mockResolvedValue(
      Response.json({ error: { code: "invalid_credentials", message: "x" } }, { status: 401 })
    )
    expect(
      await authorizeCredentials({ username: "reviewer1", password: "pw" }, request(), leftover)
    ).toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it("cannot sign in at all without a backend", async () => {
    const noBackend = { DEMO_USERS: leftover.DEMO_USERS } as unknown as NodeJS.ProcessEnv
    await expect(
      authorizeCredentials({ username: "reviewer1", password: "pw" }, request(), noBackend)
    ).rejects.toBeInstanceOf(BackendSignInError)
  })
})
