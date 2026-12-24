import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { SessionList } from "@/components/features/SessionList"
import type { UserSession } from "@/lib/api/client"
import { apiError, json, renderAsAdmin, routeFetch, type FetchMock } from "@/lib/test/admin-render"
import { seriousAxeViolations } from "@/lib/test/axe"

const { toastSuccess } = vi.hoisted(() => ({ toastSuccess: vi.fn() }))
vi.mock("sonner", () => ({ toast: { success: toastSuccess } }))

const CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36"
const SAFARI = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) Version/18.1 Safari/604.1"

function session(overrides: Partial<UserSession>): UserSession {
  return {
    id: "ses_1",
    created_at: "2026-12-17T09:12:00Z",
    last_seen_at: "2026-12-17T09:40:00Z",
    ip: "198.51.100.4",
    user_agent: CHROME,
    status: "active",
    current: false,
    ...overrides,
  }
}

const THIS = session({ id: "ses_this", current: true })
const PHONE = session({
  id: "ses_phone",
  user_agent: SAFARI,
  ip: "203.0.113.9",
  created_at: "2026-12-15T18:30:00Z",
})
const OLD = session({ id: "ses_old", status: "ended", created_at: "2026-12-10T08:00:00Z" })
const IDLE = session({ id: "ses_idle", status: "expired", created_at: "2026-12-12T08:00:00Z" })

let fetchMock: FetchMock
beforeEach(() => {
  fetchMock = vi.fn()
  vi.stubGlobal("fetch", fetchMock)
  vi.clearAllMocks()
})
afterEach(() => vi.unstubAllGlobals())

describe("SessionList", () => {
  it("lists devices newest first, marks this one and shows status in words", async () => {
    routeFetch(fetchMock, { "GET /me/sessions": () => json({ items: [THIS, PHONE, IDLE, OLD] }) })
    const { baseElement } = renderAsAdmin(<SessionList />)
    const list = await screen.findByRole("list", { name: "Your sessions" })
    const rows = within(list).getAllByRole("listitem")
    expect(rows).toHaveLength(4)
    expect(within(rows[0]!).getByText("Chrome on Windows")).toBeInTheDocument()
    expect(within(rows[0]!).getByText("This device")).toBeInTheDocument()
    expect(within(rows[0]!).getByText("Last active now")).toBeInTheDocument()
    expect(within(rows[1]!).getByText("Safari on iPhone")).toBeInTheDocument()
    expect(within(rows[1]!).getByText(/from 203\.0\.113\.9/)).toBeInTheDocument()
    expect(within(rows[2]!).getByText("Expired")).toBeInTheDocument()
    expect(within(rows[3]!).getByText("Signed out")).toBeInTheDocument()
    expect(await seriousAxeViolations(baseElement)).toEqual([])
  })

  it("offers Sign out only for other active devices", async () => {
    routeFetch(fetchMock, { "GET /me/sessions": () => json({ items: [THIS, PHONE, IDLE, OLD] }) })
    renderAsAdmin(<SessionList />)
    await screen.findByRole("list", { name: "Your sessions" })
    const buttons = screen.getAllByRole("button", { name: /^Sign out / })
    expect(buttons).toHaveLength(1)
    expect(buttons[0]).toHaveAccessibleName(/Sign out Safari on iPhone/)
  })

  it("confirms in a dialog naming the device, then signs it out and reloads the list", async () => {
    let items = [THIS, PHONE]
    routeFetch(fetchMock, {
      "GET /me/sessions": () => json({ items }),
      "POST /me/sessions/ses_phone/revoke": () => {
        items = [THIS, { ...PHONE, status: "ended" }]
        return new Response(null, { status: 204 })
      },
    })
    const user = userEvent.setup()
    renderAsAdmin(<SessionList />)
    await user.click(await screen.findByRole("button", { name: /Sign out Safari on iPhone/ }))
    const dialog = await screen.findByRole("dialog", { name: "Sign out Safari on iPhone?" })
    expect(within(dialog).getByText(/This device stays signed in/)).toBeInTheDocument()
    await user.click(within(dialog).getByRole("button", { name: "Sign out device" }))
    await waitFor(() => expect(toastSuccess).toHaveBeenCalledWith("Safari on iPhone signed out"))
    expect(await screen.findByText("Signed out")).toBeInTheDocument()
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: /^Sign out / })).not.toBeInTheDocument()
  })

  it("shows the error in the dialog when signing out fails", async () => {
    routeFetch(fetchMock, {
      "GET /me/sessions": () => json({ items: [THIS, PHONE] }),
      "POST /me/sessions/ses_phone/revoke": () =>
        apiError(404, "session_not_found", "No such session on your account."),
    })
    const user = userEvent.setup()
    renderAsAdmin(<SessionList />)
    await user.click(await screen.findByRole("button", { name: /Sign out Safari on iPhone/ }))
    const dialog = await screen.findByRole("dialog")
    await user.click(within(dialog).getByRole("button", { name: "Sign out device" }))
    expect(await within(dialog).findByText("No such session on your account.")).toBeInTheDocument()
  })

  it("says when no sessions are recorded yet", async () => {
    routeFetch(fetchMock, { "GET /me/sessions": () => json({ items: [] }) })
    renderAsAdmin(<SessionList />)
    expect(await screen.findByText(/No sessions recorded yet/)).toBeInTheDocument()
  })

  it("shows an error with Retry", async () => {
    let fail = true
    routeFetch(fetchMock, {
      "GET /me/sessions": () =>
        fail ? apiError(503, "database_not_configured", "Down.") : json({ items: [THIS] }),
    })
    const user = userEvent.setup()
    renderAsAdmin(<SessionList />)
    expect(await screen.findByText(/Could not load your sessions/)).toBeInTheDocument()
    fail = false
    await user.click(screen.getByRole("button", { name: "Retry" }))
    expect(await screen.findByText("This device")).toBeInTheDocument()
  })
})
