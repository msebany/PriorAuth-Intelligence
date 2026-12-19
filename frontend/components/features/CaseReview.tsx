"use client"

import {
  CircleAlertIcon,
  CircleCheckIcon,
  CircleDashedIcon,
  ExternalLinkIcon,
  FileTextIcon,
  InfoIcon,
  RouteIcon,
} from "lucide-react"
import Link from "next/link"
import { useSearchParams } from "next/navigation"
import { useState } from "react"

import { ApprovalActions } from "@/components/features/ApprovalActions"
import { CaseRunProgress } from "@/components/features/CaseRunProgress"
import { CriteriaChecklist } from "@/components/features/CriteriaChecklist"
import { EvidenceViewer } from "@/components/features/EvidenceViewer"
import { InjectionWarning } from "@/components/features/InjectionWarning"
import { MissingDocuments } from "@/components/features/MissingDocuments"
import { PageHeader } from "@/components/features/PageHeader"
import { ReviewerChat } from "@/components/features/ReviewerChat"
import { RiskCard } from "@/components/features/RiskCard"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { useCase } from "@/hooks/use-cases"
import type { CaseDetail } from "@/lib/api/client"
import { ROUTE_LABELS, type SourceRef } from "@/lib/review-labels"

export const DISCLAIMER =
  "Administrative support only. This tool prepares a packet for your review; it does not make a medical decision and sends nothing to a payer."

/**
 * Case review (wireframe 4): criteria, missing documents and return risk from GET /cases/{id},
 * the prompt-injection warning, the reviewer chat and the decision (approve, request changes,
 * reject).
 * Before the criteria are checked it shows the run's progress instead (and starts the run
 * when opened with ?start=1); the run's end refetches the case, which switches to the review.
 */
export function CaseReview({ caseId }: { caseId: string }) {
  const query = useCase(caseId)
  // Remembered for the page's life: CaseRunProgress drops ?start=1 from the URL at once.
  const wantStart = useSearchParams().get("start") === "1"
  const [startedHere] = useState(wantStart)
  const reviewable = isReviewable(query.data)

  // A run this page started stays on screen until the case is ready: switching away would
  // unmount its stream mid-run (a refetch can see readiness before the run ends).
  if (startedHere && !reviewable) return <RunProgress caseId={caseId} />

  if (query.isPending) return <ReviewSkeleton />

  if (query.isError) {
    return (
      <div
        role="alert"
        className="flex flex-col gap-3 rounded-lg border border-destructive/30 bg-destructive-muted p-4 text-sm"
      >
        <p className="flex gap-2">
          <CircleAlertIcon aria-hidden className="mt-0.5 size-4 shrink-0 text-destructive" />
          <span className="flex flex-col gap-1">
            <span className="font-medium">Could not load {caseId}.</span>
            <span>{query.error.message}</span>
            <span>Check your connection, then try again.</span>
          </span>
        </p>
        <div>
          <Button type="button" variant="outline" onClick={() => void query.refetch()}>
            Retry
          </Button>
        </div>
      </div>
    )
  }

  // Not reviewable yet (no criteria, or the run is still going or stopped part way): the
  // progress screen follows or continues the run.
  if (!reviewable) return <RunProgress caseId={caseId} />

  return <Review detail={query.data} />
}

/** Statuses whose run has not reached the gate or an end (service/cases.py run_status_name). */
const IN_RUN = new Set(["new", "running", "error"])

/** The review shows once the criteria are checked and the run has stopped at the gate or ended. */
export function isReviewable(detail: CaseDetail | undefined): boolean {
  return !!detail?.readiness && !IN_RUN.has(detail.status)
}

function Review({ detail }: { detail: CaseDetail }) {
  const [cite, setCite] = useState<SourceRef | null>(null)
  const readiness = detail.readiness!
  const conflictCount = readiness.criteria.reduce((n, c) => n + (c.conflicts?.length ?? 0), 0)

  return (
    <>
      <PageHeader
        title={detail.case_id}
        description={<ReviewMeta detail={detail} />}
        actions={
          detail.trace_url || detail.packet_saved ? (
            <>
              {detail.trace_url ? (
                <Button asChild variant="outline">
                  <a href={detail.trace_url} target="_blank" rel="noreferrer">
                    View trace
                    <ExternalLinkIcon aria-hidden data-icon="inline-end" />
                  </a>
                </Button>
              ) : null}
              {detail.packet_saved ? (
                <Button asChild>
                  <Link href={`/cases/${encodeURIComponent(detail.case_id)}/packet`}>
                    <FileTextIcon aria-hidden data-icon="inline-start" />
                    View packet
                  </Link>
                </Button>
              ) : null}
            </>
          ) : null
        }
      />

      <p className="mb-6 flex gap-2 rounded-lg border border-info/30 bg-info-muted px-3 py-2 text-sm">
        <InfoIcon aria-hidden className="mt-0.5 size-4 shrink-0 text-info" />
        {DISCLAIMER}
      </p>

      <InjectionWarning caseId={detail.case_id} onCite={setCite} />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
        <div className="flex min-w-0 flex-col gap-4">
          <CriteriaChecklist
            criteria={readiness.criteria}
            documents={detail.documents}
            onCite={setCite}
            activeCite={cite}
          />
          <MissingDocuments missing={readiness.missing_documents} conflictCount={conflictCount} />
        </div>
        <div className="flex min-w-0 flex-col gap-4">
          <EvidenceViewer caseId={detail.case_id} cite={cite} documents={detail.documents} />
          <ReviewerChat detail={detail} onCite={setCite} activeCite={cite} />
          <RiskCard risk={readiness.risk} />
        </div>
      </div>

      <ApprovalActions detail={detail} disclaimer={DISCLAIMER} />
    </>
  )
}

function ReviewMeta({ detail }: { detail: CaseDetail }) {
  const route = detail.readiness!.route
  const qa = detail.packet?.qa
  const QaIcon = !qa ? CircleDashedIcon : qa.passed ? CircleCheckIcon : CircleAlertIcon
  const qaTone = !qa ? "" : qa.passed ? "text-success" : "text-destructive"
  return (
    <span className="flex flex-wrap items-center gap-x-4 gap-y-1">
      <span className="inline-flex items-center gap-1.5">
        <RouteIcon aria-hidden className="size-4" />
        Route: <span className="font-medium text-foreground">{ROUTE_LABELS[route]}</span>
      </span>
      <span className="inline-flex items-center gap-1.5">
        <QaIcon aria-hidden className={`size-4 ${qaTone}`} />
        <span className="text-foreground">
          {!qa ? "QA not run yet" : qa.passed ? "QA passed" : "QA found issues"}
        </span>
      </span>
    </span>
  )
}

function RunProgress({ caseId }: { caseId: string }) {
  return (
    <div className="mx-auto w-full max-w-4xl">
      <CaseRunProgress caseId={caseId} />
    </div>
  )
}

function ReviewSkeleton() {
  return (
    <div className="flex flex-col gap-4" aria-busy="true" aria-label="Loading case">
      <Skeleton className="h-8 w-48" />
      <Skeleton className="h-4 w-72" />
      <div className="grid gap-6 lg:grid-cols-[1.35fr_1fr]">
        <Skeleton className="h-96 w-full" />
        <Skeleton className="h-64 w-full" />
      </div>
    </div>
  )
}
