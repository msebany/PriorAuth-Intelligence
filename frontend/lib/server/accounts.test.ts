// @vitest-environment node
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import {
  backendLogin,
  BackendSignInError,
  checkSession,
  inviteAccept,
  inviteCheck,
  passwordForgot,
  resetAccept,
  resetCheck,
} from "@/lib/server/accounts"
import { clientIp } from "@/lib/server/backend"

const KEY = "test-backend-key-0123456789"
const ENV = {
  BACKEND_URL: "http://backend.test:8080/",
  BACKEND_API_KEY: KEY,
} as unknown as NodeJS.ProcessEnv

const USER = {
  id: "u_1",
  username: "reviewer1",
  display_name: "Rae Viewer",
  role: "reviewer",
  session_version: 2,
}

let fetchMock: ReturnType<typeof vi.fn<(url: string, init: RequestInit) => Promise<Response>>>

beforeEach(() => {
  fetchMock = vi.fn(async () => Response.json(USER))
  vi.stubGlobal("fetch", fetchMock)
})

afterEach(() => vi.unstubAllGlobals())

const invalid = () =>
  Response.json(
    { error: { code: "invalid_credentials", message: "Username or password is incorrect." } },
    { status: 401 }
  )

describe("backendLogin", () => {
  it("posts the credentials with the API key and the client address", async () => {
    const user = await backendLogin("reviewer1", "a long passphrase", "203.0.113.7", ENV)
    expect(user).toEqual({
      id: "u_1",
      username: "reviewer1",
      displayName: "Rae Viewer",
      role: "reviewer",
      sessionVersion: 2,
    })
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe("http://backend.test:8080/internal/auth/login")
    expect(init.method).toBe("POST")
    const headers = new Headers(init.headers)
    expect(headers.get("x-api-key")).toBe(KEY)
    expect(headers.get("x-client-ip")).toBe("203.0.113.7")
    expect(JSON.parse(init.body as string)).toEqual({
      username: "reviewer1",
      password: "a long passphrase",
    })
  })

  it("returns the new session id and sends the browser's user agent (ACC-19)", async () => {
    fetchMock.mockResolvedValue(Response.json({ ...USER, session_id: "ses_abc" }))
    const agent = "Mozilla/5.0 " + "x".repeat(400)
    const user = await backendLogin("reviewer1", "a long passphrase", "203.0.113.7", ENV, agent)
    expect(user?.sessionId).toBe("ses_abc")
    const headers = new Headers(fetchMock.mock.calls[0]![1].headers)
    expect(headers.get("x-client-user-agent")).toBe(agent.slice(0, 200))
  })

  it("sends no user agent header when the browser sent none", async () => {
    await backendLogin("reviewer1", "a long passphrase", "203.0.113.7", ENV)
    expect(new Headers(fetchMock.mock.calls[0]![1].headers).get("x-client-user-agent")).toBeNull()
  })

  it("returns null for the backend's one 401 (wrong password, locked, disabled, unknown)", async () => {
    fetchMock.mockResolvedValue(invalid())
    expect(await backendLogin("reviewer1", "wrong", "127.0.0.1", ENV)).toBeNull()
  })

  it.each([
    ["rate limited", () => Promise.resolve(new Response("", { status: 429 }))],
    ["server error", () => Promise.resolve(new Response("", { status: 500 }))],
    ["unreachable", () => Promise.reject(new TypeError("fetch failed"))],
    ["a malformed answer", () => Promise.resolve(Response.json({ id: "u_1" }))],
  ])("throws when it cannot decide (%s)", async (_label, answer) => {
    fetchMock.mockImplementation(answer)
    await expect(backendLogin("reviewer1", "pw", "127.0.0.1", ENV)).rejects.toBeInstanceOf(
      BackendSignInError
    )
  })

  it.each([
    [
      "a wrong BACKEND_API_KEY",
      () => Response.json({ error: { code: "invalid_api_key" } }, { status: 401 }),
    ],
    [
      "Vercel's protection page",
      () => new Response("<html>Authentication Required</html>", { status: 401 }),
    ],
  ])("throws on a 401 that is not invalid_credentials (%s)", async (_label, answer) => {
    fetchMock.mockResolvedValue(answer())
    await expect(backendLogin("reviewer1", "pw", "127.0.0.1", ENV)).rejects.toBeInstanceOf(
      BackendSignInError
    )
  })

  it("sends the protection bypass when configured (Vercel preview)", async () => {
    await backendLogin("reviewer1", "pw", "127.0.0.1", {
      ...ENV,
      BACKEND_PROTECTION_BYPASS: "bypass-0123",
    })
    expect(new Headers(fetchMock.mock.calls[0]![1].headers).get("x-vercel-protection-bypass")).toBe(
      "bypass-0123"
    )
  })

  it("sends no protection bypass header when none is configured", async () => {
    await backendLogin("reviewer1", "pw", "127.0.0.1", ENV)
    expect(new Headers(fetchMock.mock.calls[0]![1].headers).has("x-vercel-protection-bypass")).toBe(
      false
    )
  })

  it("throws without calling anything when the backend is not configured", async () => {
    await expect(
      backendLogin("a", "b", "127.0.0.1", {} as unknown as NodeJS.ProcessEnv)
    ).rejects.toThrow(BackendSignInError)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("never puts the password in the error", async () => {
    fetchMock.mockResolvedValue(new Response("", { status: 500 }))
    const error = await backendLogin("reviewer1", "s3cret-pass", "127.0.0.1", ENV).catch((e) => e)
    expect(String(error)).not.toContain("s3cret-pass")
  })
})

describe("checkSession", () => {
  it("sends the user id and version and returns the fresh role and name", async () => {
    fetchMock.mockResolvedValue(
      Response.json({ role: "viewer", display_name: "Rae", username: "reviewer1" })
    )
    expect(await checkSession("u_1", 2, ENV)).toEqual({
      kind: "active",
      role: "viewer",
      displayName: "Rae",
      username: "reviewer1",
    })
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe("http://backend.test:8080/internal/auth/session")
    expect(new Headers(init.headers).get("x-api-key")).toBe(KEY)
    expect(JSON.parse(init.body as string)).toEqual({ user_id: "u_1", session_version: 2 })
  })

  it("sends the session id when there is one (ACC-19)", async () => {
    fetchMock.mockResolvedValue(
      Response.json({ role: "viewer", display_name: "Rae", username: "reviewer1" })
    )
    await checkSession("u_1", 2, ENV, "ses_abc")
    expect(JSON.parse(fetchMock.mock.calls[0]![1].body as string)).toEqual({
      user_id: "u_1",
      session_version: 2,
      session_id: "ses_abc",
    })
  })

  it("reports a 401 as revoked", async () => {
    fetchMock.mockResolvedValue(
      Response.json({ error: { code: "session_revoked", message: "x" } }, { status: 401 })
    )
    expect(await checkSession("u_1", 2, ENV)).toEqual({ kind: "revoked" })
  })

  it("sends the protection bypass when configured (Vercel preview)", async () => {
    fetchMock.mockResolvedValue(
      Response.json({ role: "reviewer", display_name: "Rae", username: "reviewer1" })
    )
    await checkSession("u_1", 2, { ...ENV, BACKEND_PROTECTION_BYPASS: "bypass-0123" })
    expect(new Headers(fetchMock.mock.calls[0]![1].headers).get("x-vercel-protection-bypass")).toBe(
      "bypass-0123"
    )
  })

  it.each([
    [
      "a wrong BACKEND_API_KEY",
      () => Promise.resolve(Response.json({ error: { code: "invalid_api_key" } }, { status: 401 })),
    ],
    [
      "Vercel's protection page",
      () => Promise.resolve(new Response("<html></html>", { status: 401 })),
    ],
    ["server error", () => Promise.resolve(new Response("", { status: 503 }))],
    ["unreachable", () => Promise.reject(new TypeError("fetch failed"))],
    ["a malformed answer", () => Promise.resolve(Response.json({ role: 1 }))],
  ])("reports %s as unavailable", async (_label, answer) => {
    fetchMock.mockImplementation(answer)
    expect(await checkSession("u_1", 2, ENV)).toEqual({ kind: "unavailable" })
  })
})

describe("clientIp", () => {
  it("takes the first x-forwarded-for address", () => {
    expect(clientIp(new Headers({ "x-forwarded-for": " 203.0.113.7 , 10.0.0.1" }))).toBe(
      "203.0.113.7"
    )
  })

  it("falls back to loopback when missing, empty or too long", () => {
    expect(clientIp(new Headers())).toBe("127.0.0.1")
    expect(clientIp(undefined)).toBe("127.0.0.1")
    expect(clientIp(new Headers({ "x-forwarded-for": "" }))).toBe("127.0.0.1")
    expect(clientIp(new Headers({ "x-forwarded-for": "x".repeat(65) }))).toBe("127.0.0.1")
  })
})

const TOKEN = "t".repeat(43)
const badToken = () =>
  Response.json(
    { error: { code: "invalid_token", message: "This invite link is not valid any more." } },
    { status: 400 }
  )

describe("inviteCheck", () => {
  it("posts the token in the body with the API key and client address", async () => {
    fetchMock.mockResolvedValue(Response.json({ username: "cnew", display_name: "Carla New" }))
    expect(await inviteCheck(TOKEN, "203.0.113.7", ENV)).toEqual({
      kind: "valid",
      username: "cnew",
      displayName: "Carla New",
    })
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe("http://backend.test:8080/internal/auth/invite/check")
    expect(url).not.toContain(TOKEN)
    const headers = new Headers(init.headers)
    expect(headers.get("x-api-key")).toBe(KEY)
    expect(headers.get("x-client-ip")).toBe("203.0.113.7")
    expect(JSON.parse(init.body as string)).toEqual({ token: TOKEN })
  })

  it("maps 400 to invalid and 429 to rate_limited", async () => {
    fetchMock.mockResolvedValue(badToken())
    expect(await inviteCheck(TOKEN, "127.0.0.1", ENV)).toEqual({ kind: "invalid" })
    fetchMock.mockResolvedValue(new Response(null, { status: 429 }))
    expect(await inviteCheck(TOKEN, "127.0.0.1", ENV)).toEqual({ kind: "rate_limited" })
  })

  it("is unavailable when the backend cannot answer or answers oddly", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"))
    expect(await inviteCheck(TOKEN, "127.0.0.1", ENV)).toEqual({ kind: "unavailable" })
    fetchMock.mockResolvedValue(new Response(null, { status: 500 }))
    expect(await inviteCheck(TOKEN, "127.0.0.1", ENV)).toEqual({ kind: "unavailable" })
    fetchMock.mockResolvedValue(Response.json({ username: 1 }))
    expect(await inviteCheck(TOKEN, "127.0.0.1", ENV)).toEqual({ kind: "unavailable" })
    expect(await inviteCheck(TOKEN, "127.0.0.1", {} as NodeJS.ProcessEnv)).toEqual({
      kind: "unavailable",
    })
  })
})

describe("inviteAccept", () => {
  it("posts token and password and reports 204 as accepted", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    expect(await inviteAccept(TOKEN, "violet tractor sundial", "203.0.113.7", ENV)).toEqual({
      kind: "accepted",
    })
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe("http://backend.test:8080/internal/auth/invite/accept")
    expect(JSON.parse(init.body as string)).toEqual({
      token: TOKEN,
      password: "violet tractor sundial",
    })
  })

  it("passes on the failed password rule and its message", async () => {
    fetchMock.mockResolvedValue(
      Response.json(
        { error: { code: "weak_password", message: "Too common.", reason: "common" } },
        { status: 422 }
      )
    )
    expect(await inviteAccept(TOKEN, "passwordpassword123", "127.0.0.1", ENV)).toEqual({
      kind: "weak",
      reason: "common",
      message: "Too common.",
    })
  })

  it("maps 400 to invalid and anything unexpected to unavailable", async () => {
    fetchMock.mockResolvedValue(badToken())
    expect(await inviteAccept(TOKEN, "x", "127.0.0.1", ENV)).toEqual({ kind: "invalid" })
    fetchMock.mockResolvedValue(
      Response.json({ error: { code: "invalid_request", message: "x" } }, { status: 422 })
    )
    expect(await inviteAccept(TOKEN, "x", "127.0.0.1", ENV)).toEqual({ kind: "unavailable" })
    fetchMock.mockResolvedValue(new Response(null, { status: 503 }))
    expect(await inviteAccept(TOKEN, "x", "127.0.0.1", ENV)).toEqual({ kind: "unavailable" })
  })
})

describe("passwordForgot", () => {
  it("posts what was typed in the body and reports 202 as sent", async () => {
    fetchMock.mockResolvedValue(
      Response.json({ message: "If an account matches..." }, { status: 202 })
    )
    expect(await passwordForgot("vera@example.org", "203.0.113.7", ENV)).toEqual({ kind: "sent" })
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe("http://backend.test:8080/internal/auth/password/forgot")
    expect(url).not.toContain("vera")
    const headers = new Headers(init.headers)
    expect(headers.get("x-api-key")).toBe(KEY)
    expect(headers.get("x-client-ip")).toBe("203.0.113.7")
    expect(JSON.parse(init.body as string)).toEqual({ username_or_email: "vera@example.org" })
  })

  it("maps 429 to rate_limited and failures to unavailable", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 429 }))
    expect(await passwordForgot("vera", "127.0.0.1", ENV)).toEqual({ kind: "rate_limited" })
    fetchMock.mockResolvedValue(new Response(null, { status: 500 }))
    expect(await passwordForgot("vera", "127.0.0.1", ENV)).toEqual({ kind: "unavailable" })
    fetchMock.mockRejectedValue(new TypeError("fetch failed"))
    expect(await passwordForgot("vera", "127.0.0.1", ENV)).toEqual({ kind: "unavailable" })
    expect(await passwordForgot("vera", "127.0.0.1", {} as NodeJS.ProcessEnv)).toEqual({
      kind: "unavailable",
    })
  })
})

describe("resetCheck and resetAccept", () => {
  it("check posts the token to the reset route and returns the account", async () => {
    fetchMock.mockResolvedValue(Response.json({ username: "vera", display_name: "Vera P" }))
    expect(await resetCheck(TOKEN, "203.0.113.7", ENV)).toEqual({
      kind: "valid",
      username: "vera",
      displayName: "Vera P",
    })
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe("http://backend.test:8080/internal/auth/password/reset/check")
    expect(url).not.toContain(TOKEN)
    expect(JSON.parse(init.body as string)).toEqual({ token: TOKEN })
    fetchMock.mockResolvedValue(badToken())
    expect(await resetCheck(TOKEN, "127.0.0.1", ENV)).toEqual({ kind: "invalid" })
  })

  it("accept posts token and password and maps the answers", async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    expect(await resetAccept(TOKEN, "violet tractor sundial", "203.0.113.7", ENV)).toEqual({
      kind: "accepted",
    })
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe("http://backend.test:8080/internal/auth/password/reset")
    expect(JSON.parse(init.body as string)).toEqual({
      token: TOKEN,
      password: "violet tractor sundial",
    })
    fetchMock.mockResolvedValue(
      Response.json(
        { error: { code: "weak_password", message: "Too short.", reason: "too_short" } },
        { status: 422 }
      )
    )
    expect(await resetAccept(TOKEN, "short", "127.0.0.1", ENV)).toEqual({
      kind: "weak",
      reason: "too_short",
      message: "Too short.",
    })
    fetchMock.mockResolvedValue(badToken())
    expect(await resetAccept(TOKEN, "x", "127.0.0.1", ENV)).toEqual({ kind: "invalid" })
    fetchMock.mockResolvedValue(new Response(null, { status: 429 }))
    expect(await resetAccept(TOKEN, "x", "127.0.0.1", ENV)).toEqual({ kind: "rate_limited" })
  })
})
