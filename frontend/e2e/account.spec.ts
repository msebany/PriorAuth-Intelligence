import { expect, test, type Page } from "@playwright/test"
import path from "node:path"

import { takeOwnAddress } from "./client-address"

/**
 * My account (ACC-13, guide ch. 10): reached from the user menu; Profile, Password and Sessions
 * with GET /api/me and GET /api/me/sessions (ACC-19) mocked in the browser; the Sign out
 * everywhere dialog. Runs axe in light and
 * dark mode at 1280 and 768 px. The real endpoints are covered by tests/api/test_me.py and the
 * account e2e job (ACC-15).
 *
 * Needs the throwaway reviewer login described in e2e/new-case.spec.ts and README.md.
 * Screenshots go to SCREENSHOT_DIR when set, otherwise to the test's output folder.
 */

const USER = process.env.E2E_USER ?? ""
const PASSWORD = process.env.E2E_PASSWORD ?? ""
test.skip(!USER || !PASSWORD, "Set E2E_USER and E2E_PASSWORD (see the comment above).")

const AXE = path.resolve("node_modules/axe-core/axe.min.js")
const ME = {
  id: "u-reviewer1",
  username: "reviewer1",
  display_name: "A. Reviewer",
  email: "a.reviewer@example.org",
  role: "reviewer",
  last_login_at: "2026-12-17T09:12:00Z",
  last_login_ip: "198.51.100.4",
  password_changed_at: null,
}

type AxeResult = {
  violations: { id: string; impact: string | null; nodes: { target: string[] }[] }[]
}

async function seriousViolations(page: Page): Promise<string[]> {
  await page.addScriptTag({ path: AXE })
  const result = await page.evaluate(
    () =>
      (window as unknown as { axe: { run: (o: object) => Promise<AxeResult> } }).axe.run({
        runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "best-practice"],
      }) as Promise<AxeResult>
  )
  return result.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .flatMap((v) => v.nodes.map((n) => `${v.id}: ${n.target.join(" ")}`))
}

async function shot(page: Page, name: string) {
  const width = page.viewportSize()?.width ?? 0
  const scheme = await page.evaluate(() =>
    window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"
  )
  const file = `${name}-${scheme}-${width}.png`
  const dir = process.env.SCREENSHOT_DIR
  await page.screenshot({
    path: dir ? path.join(dir, file) : test.info().outputPath(file),
    fullPage: true,
  })
}

const SESSIONS = [
  {
    id: "ses_this",
    created_at: "2026-12-17T09:12:00Z",
    last_seen_at: "2026-12-17T09:40:00Z",
    ip: "198.51.100.4",
    user_agent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0 Safari/537.36",
    status: "active",
    current: true,
  },
  {
    id: "ses_phone",
    created_at: "2026-12-15T18:30:00Z",
    last_seen_at: "2026-12-15T19:02:00Z",
    ip: "203.0.113.9",
    user_agent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) Version/18.1 Safari/604.1",
    status: "active",
    current: false,
  },
]

async function signIn(page: Page) {
  await takeOwnAddress(page)
  await page.goto("/login")
  await page.getByLabel("Username").fill(USER)
  await page.getByLabel("Password").fill(PASSWORD)
  await page.getByRole("button", { name: "Sign in" }).click()
  await page.waitForURL((url) => url.pathname === "/")
}

for (const colorScheme of ["light", "dark"] as const) {
  for (const width of [1280, 768]) {
    test.describe(`${colorScheme} at ${width} px`, () => {
      test.use({ viewport: { width, height: 900 }, colorScheme })

      test("opens from the user menu and shows the account, no serious axe issues", async ({
        page,
      }) => {
        await page.route("**/api/me", (r) => r.fulfill({ json: ME }))
        await page.route("**/api/me/sessions", (r) => r.fulfill({ json: { items: SESSIONS } }))
        await page.route("**/api/cases**", (r) =>
          r.fulfill({ json: { items: [], total: 0, offset: 0, limit: 25 } })
        )
        await signIn(page)

        await page.getByRole("button", { name: /^Account:/ }).click()
        await page.getByRole("menuitem", { name: "My account" }).click()
        await page.waitForURL("**/account")

        await expect(page.getByRole("heading", { name: "My account", level: 1 })).toBeVisible()
        await expect(page.getByLabel("Display name")).toHaveValue("A. Reviewer")
        await expect(page.getByText("from 198.51.100.4")).toBeVisible()
        const sessions = page.getByRole("list", { name: "Your sessions" })
        await expect(sessions.getByRole("listitem")).toHaveCount(2)
        await expect(sessions.getByText("This device")).toBeVisible()
        expect(await seriousViolations(page)).toEqual([])
        await shot(page, "account")

        await page.getByRole("button", { name: "Sign out everywhere" }).click()
        const dialog = page.getByRole("dialog", { name: "Sign out everywhere?" })
        await expect(dialog).toBeVisible()
        expect(await seriousViolations(page)).toEqual([])
        await shot(page, "account-sign-out-dialog")
        await dialog.getByRole("button", { name: "Cancel" }).click()
        await expect(dialog).toBeHidden()
      })
    })
  }
}
