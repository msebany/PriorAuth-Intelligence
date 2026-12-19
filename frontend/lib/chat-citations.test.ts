import { describe, expect, it } from "vitest"

import { chatSegments, chatSource, factSource } from "@/lib/chat-citations"

const FACTS = [
  { name: "member_id", value: "CRH1", source: { file: "d2.jpg", page: 1, line: 4 } },
  { name: "therapy_weeks", value: 8, source: { file: "d1.pdf", page: 2, line: 11 } },
]

describe("chatSegments", () => {
  it("splits text and fact and clause markers in order", () => {
    expect(chatSegments("Therapy lasted 8 weeks [F2][C4.1]. Coverage is active [F1].")).toEqual([
      { kind: "text", text: "Therapy lasted 8 weeks " },
      { kind: "fact", id: "F2" },
      { kind: "clause", id: "C4.1" },
      { kind: "text", text: ". Coverage is active " },
      { kind: "fact", id: "F1" },
      { kind: "text", text: "." },
    ])
  })

  it("keeps brackets that are not citations as text", () => {
    expect(chatSegments("Read as written [sic] [C7].")).toEqual([
      { kind: "text", text: "Read as written [sic] " },
      { kind: "clause", id: "C7" },
      { kind: "text", text: "." },
    ])
  })

  it("returns plain text when there are no markers", () => {
    expect(chatSegments("No markers.")).toEqual([{ kind: "text", text: "No markers." }])
    expect(chatSegments("")).toEqual([])
  })
})

describe("factSource", () => {
  it("maps F<n> to the n-th fact's source", () => {
    expect(factSource("F2", FACTS)).toEqual({ file: "d1.pdf", page: 2, line: 11 })
    expect(factSource("f1", FACTS)).toEqual({ file: "d2.jpg", page: 1, line: 4 })
  })

  it("is null for a fact the case does not have", () => {
    expect(factSource("F3", FACTS)).toBeNull()
    expect(factSource("F0", FACTS)).toBeNull()
    expect(factSource("C4.1", FACTS)).toBeNull()
  })
})

describe("chatSource", () => {
  it("reads the backend's citation labels", () => {
    expect(chatSource("F3 d2.jpg, p.1, line 4")).toEqual({
      kind: "fact",
      id: "F3",
      label: "d2.jpg, p.1, line 4",
    })
    expect(chatSource("CRHP-RAD-014 §C4.1")).toEqual({
      kind: "clause",
      id: "C4.1",
      label: "CRHP-RAD-014 §C4.1",
    })
    expect(chatSource("something else")).toEqual({ kind: "other", label: "something else" })
  })
})
