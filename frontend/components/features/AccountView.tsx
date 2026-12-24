"use client"

import { zodResolver } from "@hookform/resolvers/zod"
import { CircleAlertIcon, LoaderCircleIcon, LogOutIcon, UserCogIcon } from "lucide-react"
import { useRouter } from "next/navigation"
import { type ReactNode, useState } from "react"
import { useForm } from "react-hook-form"
import { toast } from "sonner"
import { z } from "zod"

import { endSessionAction, refreshSessionAction } from "@/app/(app)/actions"
import { EmptyState } from "@/components/features/EmptyState"
import { ErrorNotice, NewPasswordFields } from "@/components/features/NewPasswordFields"
import { SessionList } from "@/components/features/SessionList"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { Field, FieldDescription, FieldError, FieldGroup, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import {
  useChangePassword,
  useMe,
  useSignOutEverywhere,
  useUpdateProfile,
} from "@/hooks/use-account"
import { formatDateTime, ROLE_LABELS } from "@/lib/admin-users"
import type { ApiError, Me } from "@/lib/api/client"
import type { Role } from "@/lib/auth/roles"
import { cn } from "@/lib/utils"

/**
 * My account (Reviewer Accounts Guide ch. 10): every signed-in person changes their display
 * name and password and signs out of every device, without an admin. Username, role and email
 * are shown but not editable (an admin's decision). A password change or Sign out everywhere
 * ends this session too: the person goes to /login?reason=ended and signs in again. The
 * Sessions card lists every sign-in and can sign out one other device (ACC-19).
 */
export function AccountView() {
  const query = useMe()

  if (query.isPending) return <AccountSkeleton />
  if (query.isError) {
    if (query.error.code === "account_unavailable") {
      return (
        <EmptyState icon={UserCogIcon} title="My account is not available here">
          This sign-in has no user account behind it (demo sign-in). Ask your administrator for an
          invite to manage your own name and password.
        </EmptyState>
      )
    }
    return <LoadError error={query.error} onRetry={() => void query.refetch()} />
  }

  const me = query.data
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      <div className="flex min-w-0 flex-col gap-6">
        <Card id="profile" title="Profile">
          <ProfileForm key={me.display_name} me={me} />
        </Card>
        <Card id="password" title="Password">
          <PasswordForm me={me} />
        </Card>
      </div>
      <Card id="sessions" title="Sessions" className="lg:self-start">
        <Sessions me={me} />
      </Card>
    </div>
  )
}

function Card({
  id,
  title,
  className,
  children,
}: {
  id: string
  title: string
  className?: string
  children: ReactNode
}) {
  return (
    <section
      aria-labelledby={`${id}-heading`}
      className={cn("flex min-w-0 flex-col gap-4 rounded-lg border bg-card p-5", className)}
    >
      <h2 id={`${id}-heading`} className="text-base font-semibold">
        {title}
      </h2>
      {children}
    </section>
  )
}

// --- Profile --------------------------------------------------------------------------------

export const DISPLAY_NAME_MAX = 100

const profileSchema = z.object({
  displayName: z
    .string()
    .trim()
    .min(1, "Enter the name others see.")
    .max(DISPLAY_NAME_MAX, `Use at most ${DISPLAY_NAME_MAX} characters.`),
})
type ProfileValues = z.input<typeof profileSchema>

function ProfileForm({ me }: { me: Me }) {
  const router = useRouter()
  const update = useUpdateProfile()
  const form = useForm<ProfileValues>({
    resolver: zodResolver(profileSchema),
    defaultValues: { displayName: me.display_name },
  })
  const { errors, isDirty } = form.formState

  const onSubmit = form.handleSubmit((values) => {
    const displayName = values.displayName.trim()
    update.mutate(
      { display_name: displayName },
      {
        onSuccess: async () => {
          toast.success("Display name saved")
          // The user menu reads the session: refresh it now instead of within 5 minutes.
          try {
            await refreshSessionAction()
            router.refresh()
          } catch {
            // The next periodic re-check picks it up.
          }
        },
      }
    )
  })

  const facts: [string, string][] = [
    ["Username", me.username],
    ["Role", ROLE_LABELS[me.role as Role] ?? me.role],
    ["Email", me.email ?? "None"],
  ]

  return (
    <form onSubmit={onSubmit} noValidate>
      <FieldGroup>
        <Field data-invalid={!!errors.displayName}>
          <FieldLabel htmlFor="display-name">Display name</FieldLabel>
          <Input
            id="display-name"
            autoComplete="name"
            maxLength={DISPLAY_NAME_MAX + 20}
            aria-invalid={!!errors.displayName}
            aria-describedby="display-name-hint"
            {...form.register("displayName")}
          />
          <FieldDescription id="display-name-hint">
            Shown in the menu, on approvals and in the audit log.
          </FieldDescription>
          <FieldError errors={[errors.displayName]} />
        </Field>
        {update.error ? <ErrorNotice>{update.error.message}</ErrorNotice> : null}
        <dl className="grid grid-cols-[6rem_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
          {facts.map(([term, value]) => (
            <div key={term} className="contents">
              <dt className="text-muted-foreground">{term}</dt>
              <dd className="min-w-0 break-words">{value}</dd>
            </div>
          ))}
        </dl>
        <p className="text-sm text-muted-foreground">
          Ask an administrator to change your username, role or email.
        </p>
        <div>
          <Button type="submit" disabled={update.isPending || !isDirty}>
            {update.isPending ? <LoaderCircleIcon aria-hidden className="animate-spin" /> : null}
            Save name
          </Button>
        </div>
      </FieldGroup>
    </form>
  )
}

// --- Password -------------------------------------------------------------------------------

const passwordSchema = z
  .object({
    current: z.string().min(1, "Enter your current password."),
    password: z.string().min(1, "Enter a password."),
    confirm: z.string().min(1, "Repeat the password."),
  })
  .refine((v) => v.password === v.confirm, {
    message: "The passwords do not match.",
    path: ["confirm"],
  })
type PasswordValues = z.infer<typeof passwordSchema>

export const WRONG_CURRENT =
  "Your current password is not right, or the account is locked for a while after too many tries."

function PasswordForm({ me }: { me: Me }) {
  const change = useChangePassword()
  const [formError, setFormError] = useState<string | null>(null)
  const form = useForm<PasswordValues>({
    resolver: zodResolver(passwordSchema),
    defaultValues: { current: "", password: "", confirm: "" },
  })
  const { errors } = form.formState

  const onSubmit = form.handleSubmit((values) => {
    setFormError(null)
    change.mutate(
      { current_password: values.current, new_password: values.password },
      {
        onSuccess: async () => {
          form.reset() // drop the passwords before leaving
          await endSessionAction()
        },
        onError: (error) => {
          if (error.code === "invalid_credentials") {
            form.setValue("current", "")
            form.setError("current", { message: WRONG_CURRENT }, { shouldFocus: true })
          } else if (error.code === "weak_password") {
            form.setValue("confirm", "")
            form.setError("password", { message: error.message }, { shouldFocus: true })
          } else {
            setFormError(error.message)
          }
        },
      }
    )
  })

  return (
    <form onSubmit={onSubmit} noValidate>
      <FieldGroup>
        {formError ? <ErrorNotice>{formError}</ErrorNotice> : null}
        <Field data-invalid={!!errors.current}>
          <FieldLabel htmlFor="current-password">Current password</FieldLabel>
          <Input
            id="current-password"
            type="password"
            autoComplete="current-password"
            aria-invalid={!!errors.current}
            {...form.register("current")}
          />
          <FieldError errors={[errors.current]} />
        </Field>
        <NewPasswordFields form={form} username={me.username} displayName={me.display_name} />
        <p className="text-sm text-muted-foreground">
          Every device signed in to your account is signed out, this one too. Sign in again with the
          new password.
        </p>
        <div>
          <Button type="submit" disabled={change.isPending}>
            {change.isPending ? <LoaderCircleIcon aria-hidden className="animate-spin" /> : null}
            Change password
          </Button>
        </div>
      </FieldGroup>
    </form>
  )
}

// --- Sessions -------------------------------------------------------------------------------

function Sessions({ me }: { me: Me }) {
  const signOut = useSignOutEverywhere()
  const [open, setOpen] = useState(false)
  const when = formatDateTime(me.last_login_at)

  const confirm = () =>
    signOut.mutate(undefined, {
      onSuccess: async () => {
        setOpen(false)
        await endSessionAction()
      },
    })

  return (
    <>
      <div className="flex flex-col gap-1">
        <p className="text-sm text-muted-foreground">Last sign-in</p>
        <p className="text-lg font-semibold">{when ?? "No sign-in recorded yet"}</p>
        {when && me.last_login_ip ? (
          <p className="text-sm text-muted-foreground">from {me.last_login_ip}</p>
        ) : null}
      </div>
      <SessionList />
      <p className="text-sm text-muted-foreground">
        Not you, or still signed in on a shared or lost device? Sign it out above, or sign out
        everywhere, then change your password.
      </p>
      <Dialog
        open={open}
        onOpenChange={(next) => {
          setOpen(next)
          if (!next) signOut.reset()
        }}
      >
        <DialogTrigger asChild>
          <Button type="button" variant="outline" className="self-start">
            <LogOutIcon aria-hidden data-icon="inline-start" />
            Sign out everywhere
          </Button>
        </DialogTrigger>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Sign out everywhere?</DialogTitle>
            <DialogDescription>
              Every device signed in to your account is signed out, this one too. You then sign in
              again with your password.
            </DialogDescription>
          </DialogHeader>
          {signOut.error ? <ErrorNotice>{signOut.error.message}</ErrorNotice> : null}
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancel
              </Button>
            </DialogClose>
            <Button type="button" onClick={confirm} disabled={signOut.isPending}>
              {signOut.isPending ? <LoaderCircleIcon aria-hidden className="animate-spin" /> : null}
              Sign out everywhere
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

// --- loading and error ----------------------------------------------------------------------

function AccountSkeleton() {
  return (
    <div
      className="grid gap-6 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]"
      aria-busy
      aria-label="Loading your account"
    >
      <span className="sr-only">Loading your account…</span>
      <div className="flex flex-col gap-6">
        <Skeleton className="h-64" />
        <Skeleton className="h-80" />
      </div>
      <Skeleton className="h-48" />
    </div>
  )
}

function LoadError({ error, onRetry }: { error: ApiError; onRetry: () => void }) {
  return (
    <div
      role="alert"
      className="flex flex-col gap-3 rounded-lg border border-destructive/30 bg-destructive-muted p-4 text-sm"
    >
      <p className="flex gap-2">
        <CircleAlertIcon aria-hidden className="mt-0.5 size-4 shrink-0 text-destructive" />
        <span className="flex flex-col gap-1">
          <span className="font-medium">Could not load your account.</span>
          <span>{error.message}</span>
          <span>Check your connection and that the service is running, then try again.</span>
        </span>
      </p>
      <div>
        <Button type="button" variant="outline" onClick={onRetry}>
          Retry
        </Button>
      </div>
    </div>
  )
}
