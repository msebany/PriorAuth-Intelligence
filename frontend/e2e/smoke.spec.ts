import { expect, test, type Page } from "@playwright/test"
import { readFile } from "node:fs/promises"
import path from "node:path"

/**
 * Smoke test of a live deployment (P-41; .github/workflows/smoke.yml runs it after every
 * production deploy). Runs only when BASE_URL points at a deployed web app, with a reviewer
 * account that exists in that deployment's DEMO_USERS (E2E_USER, E2E_PASSWORD).
 *
 * Default checks are read-only: login, the dashboard, and GET /api/cases through the signed-in
 * proxy (web → API → database). SMOKE_FULL=1 adds the full flow: upload case_001's documents
 * → run → approve → packet PDF. It writes a case and uses the deployment's Gemini quota, so it
 * runs only when started by hand.
 *
 *   BASE_URL=https://priorauth-web.vercel.app E2E_USER=... E2E_PASSWORD=... \
 *     npx playwright test e2e/smoke.spec.ts [SMOKE_FULL=1]
 */

const BASE_URL = process.env.BASE_URL ?? ""
const USER = process.env.E2E_USER ?? ""
const PASSWORD = process.env.E2E_PASSWORD ?? ""
test.skip(!BASE_URL || !USER || !PASSWORD, "Set BASE_URL, E2E_USER and E2E_PASSWORD.")
test.describe.configure({ mode: "serial" })

const CASE_001 = path.resolve("..", "data", "cases", "case_001", "documents")
const DOCUMENTS = [
  "referral_order.pdf",
  "therapy_record.pdf",
  "clinical_note.docx",
  "insurance_card.png",
]

async function signIn(page: Page, callbackUrl: string) {
  await page.goto(`/login?callbackUrl=${encodeURIComponent(callbackUrl)}`)
  await page.getByLabel("Username").fill(USER)
  await page.getByLabel("Password").fill(PASSWORD)
  await page.getByRole("button", { name: "Sign in" }).click()
  await page.waitForURL(`**${callbackUrl}`)
}

test("login, dashboard and the API behind the proxy answer", async ({ page }) => {
  // A cold container can take a while to start on the first request.
  test.setTimeout(120_000)
  await signIn(page, "/")
  await expect(page.getByRole("heading", { name: "Cases", level: 1 })).toBeVisible()

  const cases = await page.request.get("/api/cases", { timeout: 90_000 })
  expect(cases.status()).toBe(200)
  expect(Array.isArray((await cases.json()).items)).toBe(true)
})

test("full flow: upload → run → approve → PDF", async ({ page }) => {
  test.skip(process.env.SMOKE_FULL !== "1", "Set SMOKE_FULL=1 (writes a case, uses Gemini).")
  test.setTimeout(300_000)

  await signIn(page, "/cases/new")
  await page.getByTestId("file-input").setInputFiles(DOCUMENTS.map((d) => path.join(CASE_001, d)))
  await page.getByLabel("Request date (as of)").fill("2026-12-01")
  await page.getByRole("button", { name: "Start preparation" }).click()

  await page.waitForURL(/\/cases\/case_[0-9a-f]+(\?|$)/, { timeout: 120_000 })
  const caseId = new URL(page.url()).pathname.split("/").at(-1)!
  await expect(page.getByRole("region", { name: "Decision" })).toBeVisible({ timeout: 240_000 })

  await page.getByRole("button", { name: "Approve packet" }).click()
  const dialog = page.getByRole("dialog", { name: `Approve the packet for ${caseId}?` })
  await dialog.getByRole("button", { name: "Approve packet" }).click()

  await page.waitForURL(`**/cases/${caseId}/packet`)
  const download = page.waitForEvent("download")
  await page.getByRole("link", { name: "Download PDF" }).click()
  const bytes = await readFile((await (await download).path())!)
  expect(bytes.subarray(0, 5).toString("latin1")).toBe("%PDF-")
})
