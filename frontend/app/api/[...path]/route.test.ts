// @vitest-environment node
import { NextRequest } from "next/server"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

const authMock = vi.hoisted(() => vi.fn())
vi.mock("@/auth", () => ({ auth: authMock }))

import { GET, POST } from "./route"

const KEY = "test-backend-key-0123456789"

function ctx(path: string[]) {
  return { params: Promise.resolve({ path }) }
}

function req(url: string, init?: ConstructorParameters<typeof NextRequest>[1]) {
  return new NextRequest(new URL(url, "http://localhost:3000"), init)
}

let fetchMock: ReturnType<typeof vi.fn<(url: string, init: RequestInit) => Promise<Response>>>

beforeEach(() => {
  vi.stubEnv("BACKEND_URL", "http://backend.test:8080/")
  vi.stubEnv("BACKEND_API_KEY", KEY)
  authMock.mockResolvedValue({ user: { name: "reviewer1" } })
  fetchMock = vi.fn(async () => Response.json({ ok: true }))
  vi.stubGlobal("fetch", fetchMock)
})

afterEach(() => {
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  authMock.mockReset()
})

describe("/api proxy", () => {
  it("refuses requests without a session and never calls the backend", async () => {
    authMock.mockResolvedValue(null)
    const res = await GET(req("/api/cases"), ctx(["cases"]))
    expect(res.status).toBe(401)
    expect(await res.json()).toEqual({
      error: { code: "not_signed_in", message: "Please sign in again." },
    })
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("adds the API key and the reviewer, keeps the query, drops spoofed headers", async () => {
    await GET(
      req("/api/cases?page=2&q=case_00", {
        headers: {
          "X-API-Key": "from-the-browser",
          "X-Reviewer": "someone-else",
          cookie: "authjs.session-token=secret",
          accept: "application/json",
        },
      }),
      ctx(["cases"])
    )
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe("http://backend.test:8080/cases?page=2&q=case_00")
    const headers = new Headers(init.headers)
    expect(headers.get("x-api-key")).toBe(KEY)
    expect(headers.get("x-reviewer")).toBe("reviewer1")
    expect(headers.get("cookie")).toBeNull()
    expect(headers.get("accept")).toBe("application/json")
  })

  it("forwards a POST body", async () => {
    await POST(
      req("/api/cases/case_001/approval", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ decision: "approved" }),
      }),
      ctx(["cases", "case_001", "approval"])
    )
    const [url, init] = fetchMock.mock.calls[0]!
    expect(url).toBe("http://backend.test:8080/cases/case_001/approval")
    expect(init.method).toBe("POST")
    expect(await new Response(init.body).json()).toEqual({ decision: "approved" })
  })

  it.each([[[".."]], [["cases", "..", "health"]], [["auth", "session"]], [["uploads"]], [[]]])(
    "refuses the path %j",
    async (path) => {
      const res = await GET(req("/api/x"), ctx(path))
      expect(res.status).toBe(404)
      expect(fetchMock).not.toHaveBeenCalled()
    }
  )

  it("encodes each segment, so a segment cannot add path parts", async () => {
    await GET(req("/api/cases/a%2Fb"), ctx(["cases", "a/b?x=1"]))
    expect(fetchMock.mock.calls[0]![0]).toBe("http://backend.test:8080/cases/a%2Fb%3Fx%3D1")
  })

  it("passes backend errors through with their status", async () => {
    fetchMock.mockResolvedValue(
      Response.json({ error: { code: "case_not_found", message: "No case." } }, { status: 404 })
    )
    const res = await GET(req("/api/cases/x"), ctx(["cases", "x"]))
    expect(res.status).toBe(404)
    expect((await res.json()).error.code).toBe("case_not_found")
  })

  it("keeps a document's type, disposition and nosniff headers", async () => {
    fetchMock.mockResolvedValue(
      new Response("%PDF-1.7", {
        headers: {
          "content-type": "application/pdf",
          "content-disposition": 'inline; filename="d1.pdf"',
          "x-content-type-options": "nosniff",
          "cache-control": "private, no-store",
        },
      })
    )
    const res = await GET(req("/api/cases/x/documents/1"), ctx(["cases", "x", "documents", "1"]))
    expect(res.headers.get("content-type")).toBe("application/pdf")
    expect(res.headers.get("content-disposition")).toBe('inline; filename="d1.pdf"')
    expect(res.headers.get("x-content-type-options")).toBe("nosniff")
    expect(res.headers.get("cache-control")).toBe("private, no-store")
  })

  it("streams Server-Sent Events without waiting for the end", async () => {
    const encoder = new TextEncoder()
    let push!: ReadableStreamDefaultController<Uint8Array>
    const body = new ReadableStream<Uint8Array>({ start: (c) => void (push = c) })
    fetchMock.mockResolvedValue(
      new Response(body, {
        headers: { "content-type": "text/event-stream", "content-length": "999" },
      })
    )
    const res = await POST(
      req("/api/cases/case_001/runs", { method: "POST" }),
      ctx(["cases", "case_001", "runs"])
    )
    expect(res.headers.get("content-type")).toBe("text/event-stream")
    expect(res.headers.get("cache-control")).toBe("no-cache, no-transform")
    expect(res.headers.get("x-accel-buffering")).toBe("no")
    expect(res.headers.get("content-length")).toBeNull()

    const reader = res.body!.getReader()
    const decoder = new TextDecoder()
    push.enqueue(encoder.encode('event: run_started\ndata: {"case_id":"case_001"}\n\n'))
    // The first event is readable while the backend's stream is still open.
    const first = await reader.read()
    expect(decoder.decode(first.value)).toContain("run_started")
    push.enqueue(encoder.encode('event: finished\ndata: {"case_id":"case_001"}\n\n'))
    push.close()
    const second = await reader.read()
    expect(decoder.decode(second.value)).toContain("finished")
    expect((await reader.read()).done).toBe(true)
  })

  it("answers 502 when the backend is unreachable", async () => {
    fetchMock.mockRejectedValue(new TypeError("fetch failed"))
    const res = await GET(req("/api/cases"), ctx(["cases"]))
    expect(res.status).toBe(502)
    expect((await res.json()).error.code).toBe("backend_unreachable")
  })

  describe("on Vercel (P-41)", () => {
    const RELATED = JSON.stringify([
      {
        project: { id: "prj_api", name: "priorauth-api" },
        production: { alias: "priorauth-api.vercel.app", url: "priorauth-api-abc.vercel.app" },
        preview: { branch: "priorauth-api-git-feat-x-team.vercel.app" },
      },
    ])

    it("a preview calls the priorauth-api preview of the same branch", async () => {
      vi.stubEnv("VERCEL_ENV", "preview")
      vi.stubEnv("VERCEL_RELATED_PROJECTS", RELATED)
      await GET(req("/api/cases"), ctx(["cases"]))
      expect(fetchMock.mock.calls[0]![0]).toBe(
        "https://priorauth-api-git-feat-x-team.vercel.app/cases"
      )
    })

    it("a preview without a related API preview falls back to BACKEND_URL", async () => {
      vi.stubEnv("VERCEL_ENV", "preview")
      vi.stubEnv("VERCEL_RELATED_PROJECTS", "")
      await GET(req("/api/cases"), ctx(["cases"]))
      expect(fetchMock.mock.calls[0]![0]).toBe("http://backend.test:8080/cases")
    })

    it("production always uses BACKEND_URL, never a related project's host", async () => {
      vi.stubEnv("VERCEL_ENV", "production")
      vi.stubEnv("VERCEL_RELATED_PROJECTS", RELATED)
      await GET(req("/api/cases"), ctx(["cases"]))
      expect(fetchMock.mock.calls[0]![0]).toBe("http://backend.test:8080/cases")
    })

    it("sends the protection bypass secret only when it is configured", async () => {
      await GET(req("/api/cases"), ctx(["cases"]))
      expect(
        new Headers(fetchMock.mock.calls[0]![1].headers).has("x-vercel-protection-bypass")
      ).toBe(false)

      vi.stubEnv("BACKEND_PROTECTION_BYPASS", "bypass-secret-123")
      await GET(req("/api/cases"), ctx(["cases"]))
      expect(
        new Headers(fetchMock.mock.calls[1]![1].headers).get("x-vercel-protection-bypass")
      ).toBe("bypass-secret-123")
    })

    it("never forwards a bypass header sent by the browser", async () => {
      await GET(
        req("/api/cases", { headers: { "x-vercel-protection-bypass": "from-the-browser" } }),
        ctx(["cases"])
      )
      expect(
        new Headers(fetchMock.mock.calls[0]![1].headers).has("x-vercel-protection-bypass")
      ).toBe(false)
    })
  })

  it("answers 503 when BACKEND_URL or the key is missing", async () => {
    vi.stubEnv("BACKEND_API_KEY", "")
    const res = await GET(req("/api/cases"), ctx(["cases"]))
    expect(res.status).toBe(503)
    expect(await res.text()).not.toContain(KEY)
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
