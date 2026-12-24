import { screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { AdminUserDetail } from "@/components/features/AdminUserDetail"
import { adminUser } from "@/lib/test/admin-fixtures"
import { apiError, json, renderAsAdmin, routeFetch, type FetchMock } from "@/lib/test/admin-render"
import { seriousAxeViolations } from "@/lib/test/axe"

let fetchMock: FetchMock
beforeEach(() => {
  fetchMock = vi.fn()
  vi.stubGlobal("fetch", fetchMock)
})
afterEach(() => vi.unstubAllGlobals())

const noActivity = () => json({ items: [], total: 0, offset: 0, limit: 5 })

describe("AdminUserDetail", () => {
  it("shows the profile, role and actions, and asks before saving a new role", async () => {
    routeFetch(fetchMock, {
      "GET /admin/users/u-reviewer1": () => json(adminUser()),
      "GET /admin/users/admin-id": () =>
        json(adminUser({ id: "admin-id", username: "admin1", role: "admin" })),
      "GET /admin/audit": () =>
        json({
          items: [
            {
              id: 7,
              at: "2026-12-16T15:02:00Z",
              action: "case.decided",
              actor_id: "u-reviewer1",
              actor_username: "reviewer1",
              target_type: "case",
              target_id: "case_7cba",
              target_label: "case_7cba",
              outcome: "success",
              ip: null,
              user_agent: null,
              details: {},
            },
          ],
          total: 1,
          offset: 0,
          limit: 5,
        }),
    })
    const { container } = renderAsAdmin(<AdminUserDetail userId="u-reviewer1" />)
    expect(
      await screen.findByRole("heading", { level: 1, name: "A. Reviewer" })
    ).toBeInTheDocument()
    expect(screen.getByText("a.reviewer@example.org")).toBeInTheDocument()
    expect(await screen.findByText(/by admin1$/)).toBeInTheDocument()
    expect(await screen.findByText("Decided case case_7cba")).toBeInTheDocument()
    // View all opens the audit log filtered to this person (actor or target).
    expect(
      screen.getByRole("link", { name: "View all activity in the audit log" })
    ).toHaveAttribute("href", "/admin/audit?user=u-reviewer1")
    for (const name of [
      "Send password reset link",
      "Sign out everywhere",
      "Disable",
      "Delete account…",
    ]) {
      expect(screen.getByRole("button", { name })).toBeInTheDocument()
    }
    expect(await seriousAxeViolations(container)).toEqual([])

    const save = screen.getByRole("button", { name: "Save role" })
    expect(save).toBeDisabled()
    await userEvent.selectOptions(screen.getByLabelText("Role"), "admin")
    await userEvent.click(save)
    expect(
      screen.getByRole("dialog", { name: "Make A. Reviewer (reviewer1) an admin?" })
    ).toBeInTheDocument()
  })

  it("offers no role change, sign-out, disable or delete on the admin's own page", async () => {
    routeFetch(fetchMock, {
      "GET /admin/users/admin-id": () =>
        json(
          adminUser({ id: "admin-id", username: "admin1", display_name: "B. Admin", role: "admin" })
        ),
      "GET /admin/audit": noActivity,
    })
    renderAsAdmin(<AdminUserDetail userId="admin-id" />)
    expect(
      await screen.findByRole("heading", { level: 1, name: "B. Admin (you)" })
    ).toBeInTheDocument()
    expect(screen.getByLabelText("Role")).toBeDisabled()
    expect(screen.queryByRole("button", { name: "Save role" })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Delete account…" })).not.toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Disable" })).not.toBeInTheDocument()
    expect(screen.getByText(/cannot lock yourself out/)).toBeInTheDocument()
  })

  it("shows a deleted account as closed, with no actions", async () => {
    routeFetch(fetchMock, {
      "GET /admin/users/u-reviewer1": () =>
        json(adminUser({ status: "deleted", email: null, deleted_at: "2026-12-17T08:00:00Z" })),
      "GET /admin/audit": noActivity,
    })
    renderAsAdmin(<AdminUserDetail userId="u-reviewer1" />)
    expect(await screen.findByText(/reviewer1 \(account closed\)/)).toBeInTheDocument()
    expect(screen.getByText("Removed")).toBeInTheDocument() // delete emptied the email
    expect(screen.queryByRole("heading", { name: "Actions" })).not.toBeInTheDocument()
    await waitFor(() => expect(screen.getByText("Nothing recorded yet.")).toBeInTheDocument())
  })

  it("says None, not Removed, for an account that never had an email (imported)", async () => {
    routeFetch(fetchMock, {
      "GET /admin/users/u-reviewer1": () => json(adminUser({ email: null })),
      "GET /admin/audit": noActivity,
    })
    renderAsAdmin(<AdminUserDetail userId="u-reviewer1" />)
    expect(await screen.findByText("None")).toBeInTheDocument()
    expect(screen.queryByText("Removed")).not.toBeInTheDocument()
  })

  it("says when the user does not exist", async () => {
    routeFetch(fetchMock, {
      "GET /admin/users/nope": () => apiError(404, "user_not_found", "No user with this id."),
    })
    renderAsAdmin(<AdminUserDetail userId="nope" />)
    const empty = await screen.findByRole("heading", { name: "This user does not exist" })
    expect(empty).toBeInTheDocument()
    expect(within(document.body).getByRole("link", { name: "Back to users" })).toHaveAttribute(
      "href",
      "/admin/users"
    )
  })
})
