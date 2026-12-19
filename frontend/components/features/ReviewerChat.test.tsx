import { QueryClientProvider } from "@tanstack/react-query"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { makeQueryClient } from "@/components/features/QueryProvider"
import { ReviewerChat, suggestedQuestions } from "@/components/features/ReviewerChat"
import { caseKeys, useCase } from "@/hooks/use-cases"
import type { CaseDetail, ReviewerMessage } from "@/lib/api/client"
import type { SourceRef } from "@/lib/review-labels"
import { seriousAxeViolations } from "@/lib/test/axe"
import { REVIEW_CASE } from "@/lib/test/review-fixtures"

type FetchMock = ReturnType<typeof vi.fn<(input: Request) => Promise<Response>>>
let fetchMock: FetchMock

beforeEach(() => {
  fetchMock = vi.fn()
  vi.stubGlobal("fetch", fetchMock)
})
afterEach(() => vi.unstubAllGlobals())

const CASE: CaseDetail = {
  ...REVIEW_CASE,
  facts: [
    { name: "member_id", value: "CRH1", source: { file: "d2.jpg", page: 1, line: 4 } },
    { name: "therapy_weeks", value: 8, source: { file: "d1.pdf", page: 1, line: 7 } },
  ],
}

const ANSWER: ReviewerMessage = {
  role: "coordinator",
  content: "Therapy lasted 8 weeks [F2][C4.1].",
  citations: ["F2 d1.pdf, p.1, line 7", "CRHP-RAD-014 §C4.1"],
  at: "2026-12-16T10:05:00",
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })

/** The chat over the cached case, as CaseReview renders it (cache never refetched). */
function Harness({ onCite }: { onCite?: (ref: SourceRef) => void }) {
  const { data } = useCase("case_026")
  return data ? <ReviewerChat detail={data} onCite={onCite} /> : null
}

function setup(detail: CaseDetail = CASE, onCite?: (ref: SourceRef) => void) {
  const client = makeQueryClient()
  client.setDefaultOptions({ queries: { retry: false, staleTime: Infinity } })
  client.setQueryData(caseKeys.detail("case_026"), detail)
  const view = render(
    <QueryClientProvider client={client}>
      <Harness onCite={onCite} />
    </QueryClientProvider>
  )
  return { client, ...view }
}

const chatOf = (client: ReturnType<typeof makeQueryClient>) =>
  client.getQueryData<CaseDetail>(caseKeys.detail("case_026"))!.reviewer_chat

describe("ReviewerChat", () => {
  it("offers starter questions the rule engine can answer while the case waits", () => {
    setup()
    expect(screen.getByRole("heading", { name: "Ask about this case" })).toBeInTheDocument()
    for (const q of suggestedQuestions(CASE)) {
      expect(screen.getByRole("button", { name: q })).toBeEnabled()
    }
    expect(screen.getByText(/Asking changes nothing/)).toBeInTheDocument()
  })

  it("posts the question, shows it at once and appends the cited answer", async () => {
    let answer!: (r: Response) => void
    fetchMock.mockReturnValue(new Promise<Response>((resolve) => (answer = resolve)))
    const { client } = setup()

    await userEvent.type(screen.getByLabelText("Your question"), "Why is C4 met?{Enter}")

    // onMutate awaits cancelQueries, so the request and the shown question come a tick later.
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    const request = fetchMock.mock.calls[0]![0]
    expect(new URL(request.url).pathname).toBe("/api/cases/case_026/chat")
    expect(await request.json()).toEqual({ question: "Why is C4 met?" })

    const log = await screen.findByRole("log", { name: "Conversation" })
    expect(within(log).getByText("Why is C4 met?")).toBeInTheDocument()
    expect(log).toHaveAttribute("aria-busy", "true")
    expect(screen.getByRole("button", { name: /Asking/ })).toBeDisabled()
    expect(screen.getByLabelText("Your question")).toHaveValue("")

    answer(json(ANSWER))
    expect(await within(log).findByText(/Therapy lasted 8 weeks/)).toBeInTheDocument()
    expect(chatOf(client).map((m) => m.role)).toEqual(["reviewer", "coordinator"])
    expect(within(log).getByText("§C4.1")).toBeInTheDocument()
    expect(within(log).getByText("CRHP-RAD-014 §C4.1")).toBeInTheDocument()
  })

  it("opens a cited fact's line in the evidence viewer", async () => {
    const onCite = vi.fn()
    setup({ ...CASE, reviewer_chat: [{ role: "reviewer", content: "Why?" }, ANSWER] }, onCite)

    await userEvent.click(screen.getByRole("button", { name: "Show source F2" }))
    expect(onCite).toHaveBeenLastCalledWith({ file: "d1.pdf", page: 1, line: 7 })

    // The sources list names the uploaded file, not the stored one.
    await userEvent.click(screen.getByRole("button", { name: "Show source F2 order.pdf p1 L7" }))
    expect(onCite).toHaveBeenCalledTimes(2)
  })

  it("renders message text as plain text, never as HTML", () => {
    const content = '<img src=x onerror="alert(1)"> Coverage is active [F1].'
    const { container } = setup({
      ...CASE,
      reviewer_chat: [{ role: "coordinator", content, citations: [] }],
    })
    expect(container.querySelector("img")).toBeNull()
    expect(screen.getByText(/<img src=x/)).toBeInTheDocument()
  })

  it("takes the question back on failure and retries it", async () => {
    fetchMock.mockResolvedValueOnce(
      json({ error: { code: "rate_limited", message: "Too many requests." } }, 429)
    )
    const { client } = setup()
    await userEvent.click(screen.getByRole("button", { name: "What is missing?" }))

    const alert = await screen.findByRole("alert")
    expect(alert).toHaveTextContent("Too many questions in a short time.")
    expect(alert).toHaveTextContent("Wait a minute, then try again.")
    expect(chatOf(client)).toEqual([])

    fetchMock.mockResolvedValueOnce(json(ANSWER))
    await userEvent.click(within(alert).getByRole("button", { name: "Retry" }))
    await waitFor(() => expect(chatOf(client)).toHaveLength(2))
    expect(await fetchMock.mock.calls[1]![0].json()).toEqual({ question: "What is missing?" })
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull())
  })

  it("explains a 409 when the case no longer waits for a decision", async () => {
    fetchMock.mockResolvedValueOnce(
      json({ error: { code: "not_waiting_for_approval", message: "x" } }, 409)
    )
    setup()
    await userEvent.click(screen.getByRole("button", { name: "What is missing?" }))
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Reload the page to see the case's current status."
    )
  })

  it("asks for a question instead of sending an empty one", async () => {
    setup()
    await userEvent.click(screen.getByRole("button", { name: "Ask" }))
    expect(await screen.findByText("Type a question first.")).toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("shows a decided case's conversation read-only", () => {
    setup({
      ...CASE,
      status: "saved",
      waiting_for_approval: false,
      reviewer_chat: [{ role: "reviewer", content: "Why?" }, ANSWER],
    })
    expect(screen.getByRole("log", { name: "Conversation" })).toBeInTheDocument()
    expect(screen.queryByLabelText("Your question")).toBeNull()
    expect(screen.getByText(/only while the case waits for a decision/)).toBeInTheDocument()
  })

  it("renders nothing for a decided case without a conversation", () => {
    const { container } = setup({ ...CASE, status: "saved", waiting_for_approval: false })
    expect(container).toBeEmptyDOMElement()
  })

  it("has no serious axe issues with a conversation", async () => {
    const { container } = setup({
      ...CASE,
      reviewer_chat: [{ role: "reviewer", content: "Why?" }, ANSWER],
    })
    expect(await seriousAxeViolations(container)).toEqual([])
  })
})
