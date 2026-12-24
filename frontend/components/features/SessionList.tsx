"use client"

import {
  CircleCheckIcon,
  Clock3Icon,
  LoaderCircleIcon,
  LogOutIcon,
  MonitorIcon,
} from "lucide-react"
import type { LucideIcon } from "lucide-react"
import { useState } from "react"
import { toast } from "sonner"

import { ErrorNotice } from "@/components/features/NewPasswordFields"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Skeleton } from "@/components/ui/skeleton"
import { useMySessions, useRevokeSession } from "@/hooks/use-account"
import { formatDateTime } from "@/lib/admin-users"
import type { UserSession } from "@/lib/api/client"
import { describeDevice } from "@/lib/sessions"
import { cn } from "@/lib/utils"

/**
 * My account's session list (Reviewer Accounts Guide ch. 10, ACC-19): every sign-in of mine,
 * newest first, with "This device" marked. Another active device can be signed out here: the
 * backend refuses it at its next request. This device is not offered: Sign out (user menu) or
 * Sign out everywhere does that.
 */

type Status = UserSession["status"]
type Look = { icon: LucideIcon; label: string; chip: string; iconColor: string }

/** Color + icon + words (never color alone). */
const LOOK: Record<Status, Look> = {
  active: {
    icon: CircleCheckIcon,
    label: "Active",
    chip: "bg-success-muted border-success/30",
    iconColor: "text-success",
  },
  expired: {
    icon: Clock3Icon,
    label: "Expired",
    chip: "bg-muted border-border",
    iconColor: "text-muted-foreground",
  },
  ended: {
    icon: LogOutIcon,
    label: "Signed out",
    chip: "bg-muted border-border",
    iconColor: "text-muted-foreground",
  },
}

function SessionStatusChip({ status }: { status: Status }) {
  const look = LOOK[status]
  const Icon = look.icon
  return (
    <span
      data-status={status}
      className={cn(
        "inline-flex h-6 shrink-0 items-center gap-1.5 rounded-md border px-2 text-xs font-medium whitespace-nowrap text-foreground",
        look.chip
      )}
    >
      <Icon aria-hidden className={cn("size-3.5", look.iconColor)} />
      {look.label}
    </span>
  )
}

export function SessionList() {
  const query = useMySessions()
  const [target, setTarget] = useState<UserSession | null>(null)

  if (query.isPending) {
    return (
      <div role="status" aria-busy className="flex flex-col gap-2">
        <span className="sr-only">Loading your sessions…</span>
        <Skeleton className="h-14" />
        <Skeleton className="h-14" />
      </div>
    )
  }
  if (query.isError) {
    return (
      <div role="alert" className="flex flex-col gap-2 text-sm">
        <ErrorNotice>
          Could not load your sessions. {query.error.message} Check your connection, then try again.
        </ErrorNotice>
        <div>
          <Button type="button" variant="outline" size="sm" onClick={() => void query.refetch()}>
            Retry
          </Button>
        </div>
      </div>
    )
  }
  if (query.data.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        No sessions recorded yet. Sessions appear here from your next sign-in.
      </p>
    )
  }

  return (
    <>
      <ul aria-label="Your sessions" className="flex flex-col divide-y rounded-lg border">
        {query.data.map((session) => (
          <SessionRow key={session.id} session={session} onSignOut={() => setTarget(session)} />
        ))}
      </ul>
      <RevokeDialog session={target} onClose={() => setTarget(null)} />
    </>
  )
}

function SessionRow({ session, onSignOut }: { session: UserSession; onSignOut: () => void }) {
  const device = describeDevice(session.user_agent)
  const canSignOut = session.status === "active" && !session.current
  return (
    <li className="flex flex-wrap items-start gap-x-3 gap-y-2 p-3">
      <MonitorIcon aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <p className="flex flex-wrap items-center gap-2 text-sm font-medium">
          <span className="break-words">{device}</span>
          {session.current ? (
            <span className="text-xs font-semibold text-primary">This device</span>
          ) : null}
        </p>
        <p className="text-xs text-muted-foreground">
          Signed in {formatDateTime(session.created_at)}
          {session.ip ? ` from ${session.ip}` : ""}
        </p>
        <p className="text-xs text-muted-foreground">
          Last active {session.current ? "now" : formatDateTime(session.last_seen_at)}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <SessionStatusChip status={session.status} />
        {canSignOut ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={onSignOut}
            aria-label={`Sign out ${device}, signed in ${formatDateTime(session.created_at)}`}
          >
            Sign out
          </Button>
        ) : null}
      </div>
    </li>
  )
}

function RevokeDialog({ session, onClose }: { session: UserSession | null; onClose: () => void }) {
  const revoke = useRevokeSession()
  const device = session ? describeDevice(session.user_agent) : ""

  const confirm = () => {
    if (!session) return
    revoke.mutate(session.id, {
      onSuccess: () => {
        toast.success(`${device} signed out`)
        onClose()
      },
    })
  }

  return (
    <Dialog
      open={session !== null}
      onOpenChange={(open) => {
        if (!open) {
          revoke.reset()
          onClose()
        }
      }}
    >
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Sign out {device}?</DialogTitle>
          <DialogDescription>
            That device is signed out at its next action and must sign in again with your password.
            This device stays signed in. If you do not recognise it, also change your password.
          </DialogDescription>
        </DialogHeader>
        {revoke.error ? <ErrorNotice>{revoke.error.message}</ErrorNotice> : null}
        <DialogFooter>
          <DialogClose asChild>
            <Button type="button" variant="outline">
              Cancel
            </Button>
          </DialogClose>
          <Button type="button" onClick={confirm} disabled={revoke.isPending}>
            {revoke.isPending ? <LoaderCircleIcon aria-hidden className="animate-spin" /> : null}
            Sign out device
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
