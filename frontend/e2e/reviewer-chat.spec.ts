import { expect, test, type Page } from "@playwright/test"
import path from "node:path"

import type { CaseDetail, ReviewerMessage } from "../lib/api/client"
import { REVIEW_CASE } from "../lib/test/review-fixtures"

import { takeOwnAddress } from "./client-address"

/**
 * Reviewer chat on the review screen with the network mocked in the browser: starter questions,
 * a cited answer whose fact opens its line in the evidence viewer, and the rate-limit error with
 * Retry. Runs axe in light and dark mode at 1280 and 768 px.
 *
 * Needs the throwaway reviewer login described in e2e/new-case.spec.ts and README.md.
 * Screenshots go to SCREENSHOT_DIR when set, otherwise to the test's output folder.
 */

const USER = process.env.E2E_USER ?? ""
const PASSWORD = process.env.E2E_PASSWORD ?? ""
test.skip(!USER || !PASSWORD, "Set E2E_USER and E2E_PASSWORD (see the comment above).")

const AXE = path.resolve("node_modules/axe-core/axe.min.js")

const CASE: CaseDetail = {
  ...REVIEW_CASE,
  facts: [
    { name: "member_id", value: "CRH1", source: { file: "d2.jpg", page: 1, line: 4 } },
    { name: "therapy_weeks", value: 8, source: { file: "d1.pdf", page: 1, line: 7 } },
  ],
}

const ANSWER: ReviewerMessage = {
  role: "coordinator",
  content: "Nothing is missing [C7.1]. Therapy lasted 8 weeks [F2][C4.1].",
  citations: ["F2 d1.pdf, p.1, line 7", "CRHP-RAD-014 §C7.1", "CRHP-RAD-014 §C4.1"],
  at: "2026-12-16T10:05:00",
}

const PAGE_TEXT = {
  document_id: 1,
  name: "d1.pdf",
  page: 1,
  page_count: 1,
  lines: [
    { number: 6, text: "Patient: Test Patient", ocr: false },
    { number: 7, text: "Physical therapy 8 weeks, completed.", ocr: false },
  ],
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
  const file = `${name}-${width}.png`
  const dir = process.env.SCREENSHOT_DIR
  await page.screenshot({
    path: dir ? path.join(dir, file) : test.info().outputPath(file),
    fullPage: true,
  })
}

async function openReview(page: Page) {
  await page.route("**/api/cases/case_026", (r) => r.fulfill({ json: CASE }))
  await page.route("**/api/cases/case_026/injection-flags", (r) =>
    r.fulfill({ json: { case_id: "case_026", checked: 2, unread: 0, flags: [] } })
  )
  await page.route("**/api/cases/case_026/documents/1/text*", (r) => r.fulfill({ json: PAGE_TEXT }))
  await takeOwnAddress(page)
  await page.goto("/login?callbackUrl=%2Fcases%2Fcase_026")
  await page.getByLabel("Username").fill(USER)
  await page.getByLabel("Password").fill(PASSWORD)
  await page.getByRole("button", { name: "Sign in" }).click()
  await page.waitForURL("**/cases/case_026")
  await expect(page.getByRole("heading", { name: "Ask about this case" })).toBeVisible()
}

for (const colorScheme of ["light", "dark"] as const) {
  for (const width of [1280, 768]) {
    test.describe(`${colorScheme} at ${width} px`, () => {
      test.use({ viewport: { width, height: 900 }, colorScheme })

      test("asks, opens a cited fact's line, no serious axe issues", async ({ page }) => {
        await page.route("**/api/cases/case_026/chat", (r) => r.fulfill({ json: ANSWER }))
        await openReview(page)
        const chat = page.getByRole("region", { name: "Ask about this case" })
        await expect(chat.getByRole("button", { name: "What is missing?" })).toBeVisible()
        expect(await seriousViolations(page)).toEqual([])
        await shot(page, `chat-empty-${colorScheme}`)

        await chat.getByLabel("Your question").fill("What is missing?")
        await chat.getByLabel("Your question").press("Enter")
        const log = chat.getByRole("log", { name: "Conversation" })
        await expect(log).toContainText("Therapy lasted 8 weeks")
        await expect(log).toContainText("§C4.1")

        await log.getByRole("button", { name: "Show source F2", exact: true }).click()
        await expect(page.getByText("order.pdf, page 1, line 7")).toBeVisible()
        await expect(page.locator("li[aria-current=true]")).toContainText("Physical therapy")
        expect(await seriousViolations(page)).toEqual([])
        await shot(page, `chat-answer-${colorScheme}`)

        const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth)
        expect(scrollWidth).toBeLessThanOrEqual(width)
      })
    })
  }
}

test("a rate-limited question is taken back and can be retried", async ({ page }) => {
  let calls = 0
  await page.route("**/api/cases/case_026/chat", async (r) => {
    calls += 1
    if (calls === 1) {
      await r.fulfill({
        status: 429,
        json: { error: { code: "rate_limited", message: "Too many requests." } },
      })
    } else {
      await r.fulfill({ json: ANSWER })
    }
  })
  await openReview(page)
  const chat = page.getByRole("region", { name: "Ask about this case" })
  await chat.getByRole("button", { name: "What is missing?" }).click()

  const alert = chat.getByRole("alert")
  await expect(alert).toContainText("Too many questions in a short time.")
  await expect(chat.getByRole("log")).toBeHidden()

  await alert.getByRole("button", { name: "Retry" }).click()
  await expect(chat.getByRole("log", { name: "Conversation" })).toContainText(
    "Therapy lasted 8 weeks"
  )
  await expect(alert).toBeHidden()
})
