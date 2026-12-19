import type { Schemas } from "@/lib/api/client"
import type { SourceRef } from "@/lib/review-labels"

type Fact = Schemas["Fact"]

/**
 * Reviewer chat answers (POST /cases/{id}/chat, agents/reviewer.py) end every sentence with
 * citation markers: fact IDs [F3] and policy clause IDs [C4.1], one ID per bracket after the
 * backend's check. F<n> is the case's n-th fact (number_facts: CaseDetail.facts[n - 1]).
 * Anything else in brackets ("[sic]") stays text.
 */
export type ChatSegment =
  { kind: "text"; text: string } | { kind: "fact"; id: string } | { kind: "clause"; id: string }

const MARKER = /\[(F\d+|C\d+(?:\.\d+)*)\]/gi

/** The answer as text and citation markers, in order. */
export function chatSegments(content: string): ChatSegment[] {
  const out: ChatSegment[] = []
  let last = 0
  for (const m of content.matchAll(MARKER)) {
    const start = m.index ?? 0
    if (start > last) out.push({ kind: "text", text: content.slice(last, start) })
    const id = m[1]!.toUpperCase()
    out.push(id.startsWith("F") ? { kind: "fact", id } : { kind: "clause", id })
    last = start + m[0].length
  }
  if (last < content.length) out.push({ kind: "text", text: content.slice(last) })
  return out
}

/** The source line of fact F<n>, or null when the case has no such fact. */
export function factSource(id: string, facts: Fact[]): SourceRef | null {
  const m = /^F(\d+)$/i.exec(id.trim())
  if (!m) return null
  return facts[Number(m[1]) - 1]?.source ?? null
}

/** One entry of a message's citations list: "F3 d2.jpg, p.1, line 4" or "CRHP-RAD-014 §C4.1". */
export type ChatSource =
  | { kind: "fact"; id: string; label: string }
  | { kind: "clause"; id: string; label: string }
  | { kind: "other"; label: string }

export function chatSource(citation: string): ChatSource {
  const text = citation.trim()
  const fact = /^(F\d+)\s+(.*)$/i.exec(text)
  if (fact) return { kind: "fact", id: fact[1]!.toUpperCase(), label: fact[2]! }
  const clause = /§\s*(C\d+(?:\.\d+)*)$/i.exec(text)
  if (clause) return { kind: "clause", id: clause[1]!.toUpperCase(), label: text }
  return { kind: "other", label: text }
}
