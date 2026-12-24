"use client"

import {
  BanIcon,
  ChevronRightIcon,
  CircleAlertIcon,
  KeyRoundIcon,
  LockOpenIcon,
  LogOutIcon,
  MailIcon,
  Trash2Icon,
  UserCheckIcon,
  UserXIcon,
} from "lucide-react"
import type { LucideIcon } from "lucide-react"
import Link from "next/link"
import { useState } from "react"

import { AccountActionDialogs, type ActionTarget } from "@/components/features/AccountActionDialogs"
import { EmptyState } from "@/components/features/EmptyState"
import { SELECT_CLASS } from "@/components/features/InviteUserDialog"
import { useSessionPerson } from "@/components/features/SessionRoleProvider"
import { LockedChip, UserStatusChip } from "@/components/features/UserStatusChip"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { useAdminUser, useUserActivity } from "@/hooks/use-admin"
import {
  availableActions,
  canChangeRole,
  formatDate,
  formatDateTime,
  inviteExpiry,
  ROLE_HINTS,
  ROLE_LABELS,
  type AccountAction,
} from "@/lib/admin-users"
import type { AdminUser } from "@/lib/api/client"
import { activityLine, userAuditHref } from "@/lib/audit-labels"
import { ROLES, type Role } from "@/lib/auth/roles"

const ACTION_BUTTONS: Record<AccountAction, { label: string; icon: LucideIcon }> = {
  invite: { label: "New invite link", icon: MailIcon },
  "password-reset": { label: "Send password reset link", icon: KeyRoundIcon },
  unlock: { label: "Unlock", icon: LockOpenIcon },
  "sign-out": { label: "Sign out everywhere", icon: LogOutIcon },
  disable: { label: "Disable", icon: BanIcon },
  enable: { label: "Enable", icon: UserCheckIcon },
  delete: { label: "Delete account…", icon: Trash2Icon },
}

/**
 * One user (guide ch. 4, /admin/users/[id]): profile, role (select + Save role), status and
 * lock, the actions their status allows (each behind a confirm dialog naming the person),
 * and their recent activity from the audit log. The admin's own account offers no role
 * change, disable, sign-out or delete (the server refuses them: cannot_change_self).
 */
export function AdminUserDetail({ userId }: { userId: string }) {
  const me = useSessionPerson()
  const query = useAdminUser(userId)
  const [target, setTarget] = useState<ActionTarget | null>(null)

  if (query.isPending) return <AdminUserDetailSkeleton />
  if (query.isError) {
    if (query.error.code === "user_not_found") {
      return (
        <>
          <Breadcrumb name="Not found" />
          <EmptyState
            icon={UserXIcon}
            title="This user does not exist"
            action={
              <Button asChild variant="outline">
                <Link href="/admin/users">Back to users</Link>
              </Button>
            }
          >
            The link may be wrong. Find the person in the users list.
          </EmptyState>
        </>
      )
    }
    return (
      <>
        <Breadcrumb name="User" />
        <div
          role="alert"
          className="flex flex-col gap-3 rounded-lg border border-destructive/30 bg-destructive-muted p-4 text-sm"
        >
          <p className="flex gap-2">
            <CircleAlertIcon aria-hidden className="mt-0.5 size-4 shrink-0 text-destructive" />
            <span className="flex flex-col gap-1">
              <span className="font-medium">Could not load this user.</span>
              <span>{query.error.message}</span>
              <span>Check your connection and that the service is running, then try again.</span>
            </span>
          </p>
          <div>
            <Button type="button" variant="outline" onClick={() => void query.refetch()}>
              Retry
            </Button>
          </div>
        </div>
      </>
    )
  }

  const user = query.data
  const isSelf = !!me?.id && me.id === user.id
  const actions = availableActions(user, isSelf)
  const name = user.display_name || user.username

  return (
    <>
      <Breadcrumb name={name} />
      <div className="mb-6 flex flex-wrap items-center gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">
          {name}
          {isSelf ? (
            <>
              {" "}
              <span className="font-normal text-muted-foreground">(you)</span>
            </>
          ) : null}
        </h1>
        <UserStatusChip status={user.status} />
        {user.locked ? <LockedChip /> : null}
      </div>

      {user.status === "deleted" ? (
        <p className="mb-6 flex gap-2 rounded-lg border bg-muted p-3 text-sm">
          <UserXIcon aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
          <span>
            This account was closed
            {user.deleted_at ? ` on ${formatDate(user.deleted_at)}` : ""}. It can never sign in
            again. Its approvals stay on record under &ldquo;{user.username} (account
            closed)&rdquo;.
          </span>
        </p>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <section aria-labelledby="profile-heading" className="rounded-lg border bg-card p-5">
          <h2 id="profile-heading" className="mb-4 text-base font-semibold">
            Profile
          </h2>
          <Profile user={user} />
        </section>

        <section
          aria-labelledby="access-heading"
          className="flex flex-col gap-5 rounded-lg border bg-card p-5"
        >
          <h2 id="access-heading" className="text-base font-semibold">
            Access
          </h2>
          <RoleForm
            key={`${user.id}-${user.role}`}
            user={user}
            isSelf={isSelf}
            onSave={(role) => setTarget({ user, action: "role", role })}
          />
          {actions.length > 0 ? (
            <div className="flex flex-col gap-2">
              <h3 className="text-sm font-medium">Actions</h3>
              <div className="flex flex-wrap gap-2">
                {actions.map((action) => {
                  const { label, icon: Icon } = ACTION_BUTTONS[action]
                  return (
                    <Button
                      key={action}
                      type="button"
                      variant={
                        action === "delete" || action === "disable" ? "destructive" : "outline"
                      }
                      size="sm"
                      onClick={() => setTarget({ user, action })}
                    >
                      <Icon aria-hidden data-icon="inline-start" />
                      {label}
                    </Button>
                  )
                })}
              </div>
            </div>
          ) : null}
          {isSelf ? (
            <p className="text-sm text-muted-foreground">
              Your own role, sign-out, disable and delete are not offered here, so you cannot lock
              yourself out. Ask another admin.
            </p>
          ) : null}
        </section>
      </div>

      <RecentActivity userId={user.id} />

      <AccountActionDialogs target={target} onClose={() => setTarget(null)} />
    </>
  )
}

function Breadcrumb({ name }: { name: string }) {
  return (
    <nav aria-label="Breadcrumb" className="mb-3 text-sm text-muted-foreground">
      <ol className="flex flex-wrap items-center gap-1">
        <li>Admin</li>
        <li aria-hidden>
          <ChevronRightIcon className="size-3.5" />
        </li>
        <li>
          <Link
            href="/admin/users"
            className="rounded-sm text-primary underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
          >
            Users
          </Link>
        </li>
        <li aria-hidden>
          <ChevronRightIcon className="size-3.5" />
        </li>
        <li aria-current="page" className="text-foreground">
          {name}
        </li>
      </ol>
    </nav>
  )
}

function Profile({ user }: { user: AdminUser }) {
  // created_by is an account id: show that account's username once it is loaded.
  const creator = useAdminUser(user.created_by).data?.username
  const rows: [string, string][] = [
    ["Username", user.username],
    // Delete empties the email; an imported account never had one.
    ["Email", user.email ?? (user.status === "deleted" ? "Removed" : "None")],
    ["Created", `${formatDate(user.created_at) ?? "Unknown"}${creator ? ` by ${creator}` : ""}`],
    ["Last sign-in", formatDateTime(user.last_login_at) ?? "Never"],
    ["Password changed", formatDate(user.password_changed_at) ?? "Never"],
    [
      "Failed sign-ins",
      `${user.failed_attempts}${
        user.locked
          ? `, locked until ${formatDateTime(user.locked_until) ?? "later"}`
          : ", not locked"
      }`,
    ],
  ]
  if (user.status === "invited") {
    rows.push([
      "Invite",
      `${inviteExpiry(user.invite_expires_at) ?? "no open link"}${
        user.invite_expires_at ? ` (${formatDateTime(user.invite_expires_at)})` : ""
      }`,
    ])
  }
  return (
    <dl className="grid grid-cols-1 gap-x-6 gap-y-3 text-sm sm:grid-cols-[10rem_minmax(0,1fr)]">
      {rows.map(([term, value]) => (
        <div key={term} className="contents">
          <dt className="text-muted-foreground">{term}</dt>
          <dd className="min-w-0 break-words">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

function RoleForm({
  user,
  isSelf,
  onSave,
}: {
  user: AdminUser
  isSelf: boolean
  onSave: (role: Role) => void
}) {
  const [role, setRole] = useState<Role>(user.role)
  const editable = canChangeRole(user, isSelf)
  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault()
        if (role !== user.role) onSave(role)
      }}
    >
      <label htmlFor="user-role-select" className="text-sm font-medium">
        Role
      </label>
      <div className="flex gap-2">
        <select
          id="user-role-select"
          className={SELECT_CLASS}
          value={role}
          disabled={!editable}
          aria-describedby="user-role-hint"
          onChange={(e) => setRole(e.target.value as Role)}
        >
          {ROLES.map((r) => (
            <option key={r} value={r}>
              {ROLE_LABELS[r]}
            </option>
          ))}
        </select>
        {editable ? (
          <Button type="submit" variant="outline" disabled={role === user.role}>
            Save role
          </Button>
        ) : null}
      </div>
      <p id="user-role-hint" className="text-sm text-muted-foreground">
        {ROLE_HINTS[role]}
      </p>
    </form>
  )
}

function RecentActivity({ userId }: { userId: string }) {
  const activity = useUserActivity(userId)
  return (
    <section aria-labelledby="activity-heading" className="mt-6 rounded-lg border bg-card p-5">
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h2 id="activity-heading" className="text-base font-semibold">
          Recent activity
        </h2>
        <Link
          href={userAuditHref(userId)}
          className="rounded-sm text-sm text-primary underline-offset-4 outline-none hover:underline focus-visible:ring-3 focus-visible:ring-ring/50"
        >
          View all <span className="sr-only">activity in the audit log</span>
        </Link>
      </div>
      {activity.isPending ? (
        <div className="flex flex-col gap-2" aria-busy="true" aria-label="Loading activity">
          <Skeleton className="h-4 w-64" />
          <Skeleton className="h-4 w-56" />
        </div>
      ) : activity.isError ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 text-sm">
          <span className="flex gap-2">
            <CircleAlertIcon aria-hidden className="mt-0.5 size-4 shrink-0 text-destructive" />
            Could not load the activity. {activity.error.message}
          </span>
          <Button type="button" variant="outline" size="sm" onClick={() => void activity.refetch()}>
            Retry
          </Button>
        </div>
      ) : activity.data.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing recorded yet.</p>
      ) : (
        <ol className="flex flex-col gap-2 text-sm">
          {activity.data.map((event) => (
            <li key={event.id} className="flex flex-col gap-0.5 sm:flex-row sm:gap-4">
              <time
                dateTime={event.at}
                className="shrink-0 text-muted-foreground tabular-nums sm:w-44"
              >
                {formatDateTime(event.at)}
              </time>
              <span>
                {activityLine(event, userId)}
                {event.outcome !== "success" ? (
                  <span className="text-muted-foreground"> ({event.outcome})</span>
                ) : null}
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}

export function AdminUserDetailSkeleton() {
  return (
    <div className="flex flex-col gap-4" aria-busy="true" aria-label="Loading user">
      <Skeleton className="h-4 w-40" />
      <Skeleton className="h-8 w-56" />
      <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Skeleton className="h-56 w-full" />
        <Skeleton className="h-56 w-full" />
      </div>
    </div>
  )
}
