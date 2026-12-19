# PriorAuth Intelligence: web app

Next.js (App Router) front end for the reviewer. Administrative support only; synthetic data only.
Rules for this folder: [CLAUDE.md](CLAUDE.md). Design tokens: [app/globals.css](app/globals.css).

## Run locally

```bash
npm ci
npm run dev   # http://localhost:3000 (sign in with an account from the backend, below)
```

Set these in `frontend/.env.local` (git-ignored). All are server-only: never prefix them with
`NEXT_PUBLIC_`.

| Variable                       | Purpose                                                                                                                                                                                                                                                                                                    |
| ------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `AUTH_SECRET`                  | Auth.js cookie encryption key. Generate with `npx auth secret`.                                                                                                                                                                                                                                            |
| `BACKEND_URL`                  | FastAPI backend, e.g. `http://localhost:8080` (used by the `/api` proxy).                                                                                                                                                                                                                                  |
| `BACKEND_API_KEY`              | Sent to the backend as `X-API-Key` by the proxy.                                                                                                                                                                                                                                                           |
| `BLOB_READ_WRITE_TOKEN`        | Vercel Blob store token; `/api/uploads` uses it to issue short-lived client-upload tokens.                                                                                                                                                                                                                 |
| `BACKEND_PROTECTION_BYPASS`    | Vercel Preview only: priorauth-api's Protection Bypass for Automation secret, sent as `x-vercel-protection-bypass` by the proxy and by the sign-in calls. On a preview the Next.js server calls the priorauth-api preview of the same branch (Related Projects, `vercel.json`); see docs/deploy/vercel.md. |
| `AUTH_SESSION_RECHECK_SECONDS` | How often a request re-checks the account with the backend (default `300`). A disabled user or an old session version then ends the session.                                                                                                                                                               |
| `AUTH_MAX_SESSION_HOURS`       | Absolute session life, whatever the activity (default `12`).                                                                                                                                                                                                                                               |

### Sign-in

Every sign-in goes through FastAPI's `/internal/auth/login` (users table, roles, lockout). The
old `DEMO_USERS` list and the `AUTH_SOURCE` switch were removed in ACC-17; a leftover value of
either is ignored.

1. Start the API with a `DATABASE_URL` (see the root `CLAUDE.md`).
2. Create your first account, in a shell with the same `DATABASE_URL` (the password is typed
   twice, hidden):
   ```bash
   uv run python -m priorauth.accounts create-admin --username <name> --display-name "<name>" --password-prompt
   ```
   More people: Admin → Users → Invite user.
3. `npm run dev` and sign in.

The session cookie holds the user id, username, display name, role and session version
(`lib/auth/session-token.ts`). Every `AUTH_SESSION_RECHECK_SECONDS` Auth.js asks
`/internal/auth/session`; a 401 ends the session. When the backend cannot answer, the session is
kept and checked again on the next request (FastAPI still checks the version on every API call).
An API answer `401 session_revoked` or `not_signed_in` signs the browser out and opens
`/login?reason=ended` ("Your session has ended."). `/admin/*` pages need role `admin` (others go
to `/forbidden`); FastAPI checks every admin call again.

## Scripts

| Script                            | What it does                                                                     |
| --------------------------------- | -------------------------------------------------------------------------------- |
| `npm run dev` / `build` / `start` | Next.js dev server, production build, production server                          |
| `npm run lint`                    | ESLint (Next.js core-web-vitals + TypeScript rules)                              |
| `npm run typecheck`               | `next typegen` + `tsc --noEmit` (strict)                                         |
| `npm test`                        | Vitest + Testing Library (jsdom)                                                 |
| `npm run test:e2e`                | Playwright (`npx playwright install chromium` once)                              |
| `npm run test:e2e:accounts`       | Account e2e against the real backend (after `npm run build`; see below)          |
| `npm run format` / `format:check` | Prettier with the Tailwind class-sorting plugin                                  |
| `npm run gen:openapi`             | Export the backend's OpenAPI to `openapi.json` (needs `uv` and the backend venv) |
| `npm run gen:api`                 | Generate `lib/api/schema.d.ts` from `openapi.json` (openapi-typescript)          |
| `npm run gen:api:check`           | Fail if `lib/api/schema.d.ts` does not match `openapi.json` (CI)                 |
| `npm run test:bundle`             | After a build: fail if a server secret is in `.next/static` or prerendered pages |
| `npm run clean`                   | Delete `.next` (clears read-only flags OneDrive can leave; a build then works)   |

After changing a backend response model: `npm run gen:openapi && npm run gen:api`, then commit
both files.

## Talking to the backend

The browser never calls the backend. Everything goes through the Next.js server:

- `lib/api/client.ts`: openapi-fetch client typed from `schema.d.ts`, base URL `/api`.
- `app/api/[...path]/route.ts`: GET/POST proxy to `BACKEND_URL`. Needs a session (401 JSON
  otherwise), adds `X-API-Key`, `X-Reviewer` (the login name), `X-Client-IP` (first
  `x-forwarded-for` value), `X-User-Id` and `X-Session-Version`;
  drops any such headers sent by the browser (the role is never sent: FastAPI reads it from the
  database); refuses `auth`, `uploads` and `internal` paths; and streams the response back
  unbuffered (Server-Sent Events for runs).
- `app/api/uploads/route.ts`: Vercel Blob client-upload tokens for signed-in users whose role may
  create cases (admin, reviewer; a viewer gets 403 `forbidden`, since this route never reaches
  FastAPI) (PDF, DOCX, PNG, JPEG; 10 MB; limits in `lib/uploads.ts`). The backend checks every
  file again.
- `hooks/use-cases.ts`: TanStack Query hooks `useCases`, `useCase`, `useCreateCase`,
  `useDecision` (alias `useApprove`; optimistic, rolled back on error), `useInjectionFlags`,
  `usePacket` (GET /cases/{id}/packet; `packetPdfUrl` for the PDF download), and
  `useStartRun` (reads the run's SSE events). `QueryProvider` wraps the
  signed-in pages.

Bundle secret check, as CI runs it (throwaway values, never real ones):

```bash
export BACKEND_API_KEY=bundle-sentinel-0123456789 BACKEND_URL=http://backend.invalid
npm run build && npm run test:bundle
```

## New case (upload)

`/cases/new` (wireframe 2, `components/features/NewCaseForm.tsx`):

- Files are checked in the browser first (`lib/upload-validation.ts`, Zod: type, 10 MB, 10 files,
  duplicates), then again by `/api/uploads` and by the backend's magic-byte check.
- "Start preparation" uploads each file straight to Vercel Blob (`lib/blob-upload.ts`: token from
  `/api/uploads`, then a private client `put`), three at a time with per-file progress; a failed
  file can be retried alone. Then `POST /cases`, a toast, and `/cases/{id}?start=1`.
- "Use a sample case" creates a case from `case_001`, `case_026` or `case_008` (no insurance
  card); the list is in `lib/samples.ts`.
- It lands on `/cases/{id}?start=1`, the processing screen (below), which starts the run once.

## Dashboard

`/` (wireframe 1, `components/features/CasesDashboard.tsx`) shows:

- four queue counts from `GET /cases/kpis` (awaiting review, missing documents, high return risk,
  approved), counted over every case; each count filters the list and shows as pressed while on;
- status, route and risk filters;
- the case list from `GET /cases`, 20 a page. Its headers sort it (`aria-sort`). Member names
  arrive masked from the API (`J. D•••`); the full name never reaches the browser.

Filters, sort, page and the top bar's search are kept in the URL (`lib/case-list.ts`), so a reload
or a shared link shows the same view. While loading it shows skeleton rows. With no cases it says
"No cases yet" and offers New case. When filters match nothing it says so and offers to clear
them.

## Processing

`/cases/{id}` shows the processing screen (wireframe 3, `components/features/CaseRunProgress.tsx`)
until the run reaches the approval gate, then the review. Each step appears as it finishes, from
the Server-Sent Events of `POST /cases/{id}/runs`. A finished step shows:

- its duration, from the saved step times, or the browser's clock until the case is refetched;
- a one-line result, in counts only.

The page also shows the tokens used against the budget and **View trace** (when tracing is on).
Only the newest change is announced (`aria-live`).

A reload never loses the run (`useCaseRun` in `hooks/use-cases.ts` reads `GET /cases/{id}/status`):

- **Interrupted** (steps left, no request holds the case): the page continues the run from its
  checkpoint by itself (at most twice per page) and says "Reconnected".
- **Held by another request** (`status` is `running`): the page follows it, polling the case
  every 2 s, without starting a second run. A `409 run_in_progress` is followed the same way.

Locally, closing the stream stops the run part way, so a reload usually takes the first path.

## Reviewer chat

On the review screen, **Ask about this case** (`components/features/ReviewerChat.tsx`, under the
evidence viewer) sends questions to `POST /cases/{id}/chat` (`useAskReviewer` in
`hooks/use-cases.ts`). Each answer sentence ends with fact markers `[F3]` and clause markers
`[C4.1]` (parsed in `lib/chat-citations.ts`). Here is how they show:

- `F<n>` is the case's n-th fact. It becomes a button that opens that line in the evidence viewer.
- A clause shows as `§C4.1`.
- A **Sources** row under the answer lists the uploaded file names.

Message text is rendered as plain text only. The question shows at once and is taken back if the
request fails. The error then says why (429 too many questions, 409 case busy or no longer
waiting) and offers **Retry**.

With no conversation yet, the panel offers three starter questions (route, missing, one
criterion). The rule engine can answer these without a Gemini key. Asking changes nothing but the
chat log. After a decision, the conversation stays visible read-only, and you can't ask new
questions.

## Packet

`/cases/{id}/packet` (wireframe 5, `components/features/PacketPreview.tsx`): the approved letter
as a page, each cited claim followed by a footnote marker that links to its citation (placement
rule in `lib/packet-footnotes.ts`, the same as the PDF's), the disclaimer, and **Download PDF**
(`/api/cases/{id}/packet.pdf`, which also holds the readiness checklist, source index and approval
record). Before approval the backend answers 404 and the page says to review and approve the case
first. The case review links here once `packet_saved` is true.

## Evaluation

`/evaluation` (P-36, `components/features/EvaluationView.tsx`) shows `GET /evaluation/summary`:
one card per proposal metric (value, target, and Met / Close to target / Not met / Not measured,
graded by the backend from the committed `reports/*.json`), a rules only vs rules + Gemini bar
chart (with a screen-reader table), the dev route misses, and the LangSmith experiment comparison
link (backend setting `LANGSMITH_COMPARE_URL`; without it the page says so). A miss links to
`/cases/new?sample=<case>`, which offers that dataset case and creates nothing until "Use this
sample" is clicked. `e2e/evaluation.spec.ts` checks every card against
`e2e/fixtures/evaluation_dev.json`, the API's real answer for the committed reports
(`scripts/make_e2e_evaluation_fixture.py`; a backend test fails when it is out of date).

## Admin users and role-aware UI

`/admin/users` (ACC-10, `components/features/AdminUsersView.tsx`) lists accounts from
`GET /admin/users`: debounced search, role and status filters (deleted accounts only when the
status filter includes them), sortable columns, 25 a page, and a row menu. "Invite user"
(`InviteUserDialog.tsx`, React Hook Form + Zod in `lib/invite-schema.ts`) shows the one-time
invite link once, with a Copy button and whether the email was sent. `/admin/users/[id]`
(`AdminUserDetail.tsx`) shows the profile, the role select, the actions the status allows and
recent activity (`GET /admin/audit` by actor and target). Every action has a confirm dialog that
names the person (`AccountActionDialogs.tsx`); Delete needs the username typed. The admin's own
account offers no role change, sign-out, disable or delete. Data: `hooks/use-admin.ts`.

`/admin/audit` (ACC-14, `components/features/AdminAuditView.tsx`) is the read-only audit log
from `GET /admin/audit`. Its filters are From and To days (local midnights, `To` takes in its whole
day), Who, Action, Target and `user` (the actor or the target; the user page's "View all" sets it).
They live in the URL. The list is newest first, 50 a page, with times in the browser's time zone
(named in the header). Clicking a row opens a details panel that shows only the detail keys on the
action's allow-list (`lib/audit-labels.ts`, a copy of `accounts/audit.DETAIL_KEYS`). "Export CSV"
downloads `GET /admin/audit.csv` with the same filters (at most 10 000 rows, newest first).
Cells that start with `= + - @`, a tab or a carriage return get a `'` in front, and each export
writes `audit.exported` with its row count.

The role reaches client components through `SessionRoleProvider` (set by `AppShell` from the
session); `useCan(permission)` reads `lib/auth/roles.ts`, a copy of `ROLE_PERMISSIONS` in
`src/priorauth/api/permissions.py` (`roles.test.ts` fails when they differ). Only admins see the
Admin sidebar group; viewers see no New case and no decision buttons, with a short reason. This
only hides controls: `proxy.ts`, `/api/uploads` and FastAPI refuse the actions themselves. A
deleted approver shows as "username (account closed)" on the case and packet pages
(`CaseDetail.reviewer_account_closed`).

### Accept an invite (`/invite`, public)

An invite link is `APP_BASE_URL/invite#t=<token>`. The token is in the fragment, which the browser
never sends to a server. `components/features/InviteForm.tsx` reads it from `location.hash`,
removes it from the address bar, and sends it in the body of the server actions in
`app/invite/actions.ts`. Those actions call FastAPI's `/internal/auth/invite/check` and `/accept`
with the API key (`lib/server/accounts.ts`). The form shows the person's name and username,
live password hints (`lib/auth/password-rules.ts`, a copy of the backend's length and
name rules; the server decides and also refuses common and breached passwords) and one message
for every unusable link. On success it clears the form and goes to
`/login?username=<u>&reason=ready`; nobody is signed in automatically. `proxy.ts` lets `/invite`
through without a session, and `next.config.ts` sends `Referrer-Policy: no-referrer` for it. The
sign-in and invite pages share `components/features/AuthLayout.tsx`.

### Forgot and reset password (`/forgot-password`, `/reset-password`, public)

"Forgot password?" under the sign-in form opens `/forgot-password`
(`components/features/ForgotPasswordForm.tsx`, action in `app/forgot-password/actions.ts`). It
always answers "If an account matches, we sent a link. It works for 30 minutes.", whatever was
typed, and says "No email on your account? Ask your administrator." The emailed link is
`APP_BASE_URL/reset-password#t=<token>`: `ResetPasswordForm.tsx` handles it like the invite page
(token from the fragment, `/internal/auth/password/reset/check` first, then `/reset`), using the
password fields shared with the invite form (`components/features/NewPasswordFields.tsx`). On
success it goes to `/login?username=<u>&reason=changed` ("Your password was changed."); every
other session of the account has ended. Both pages are public in `proxy.ts` and get
`Referrer-Policy: no-referrer` in `next.config.ts`. The sign-in page says "Sign in with your
PriorAuth Intelligence account." and shows the use notice "Authorized users only. Activity is
recorded."

### My account (`/account`, every role)

"My account" in the user menu opens `/account` (`components/features/AccountView.tsx`, data in
`hooks/use-account.ts`): Profile (display name; username, role and email shown, changed only by
an admin), Password (current password plus the shared `NewPasswordFields`) and Sessions (last
sign-in time and address, Sign out everywhere behind a confirm dialog). A password change or
Sign out everywhere ends this session too: `endSessionAction` opens `/login?reason=ended`.
Saving the name calls `refreshSessionAction` (Auth.js `update()`), which re-checks the session
with the backend at once, so the menu shows the new name without waiting for the 5-minute
re-check. With the demo sign-in there is no account: the page says so. `e2e/account.spec.ts`
(mocked `/api/me`) runs axe and takes screenshots in light and dark mode at 1280 and 768 px.

End-to-end tests and screenshots (`e2e/dashboard.spec.ts` and `e2e/processing.spec.ts`, which
cover the list, the empty and loading states, mid-run progress and both kinds of reconnect;
`e2e/new-case.spec.ts`, `e2e/approval.spec.ts` (decision dialogs, rollback, injection warning,
axe with a dialog open), `e2e/case-review.spec.ts`, which also
runs axe in light and dark mode at 1280 and 768 px, and `e2e/evidence-viewer.spec.ts`, which clicks
every case_001 citation and checks its line is highlighted and in view; its data,
`e2e/fixtures/case_001.json`, comes from the real intake via `scripts/make_e2e_case001_fixture.py`,
and `e2e/packet.spec.ts`, whose letter in `e2e/fixtures/packet_case_001.json` comes from the real
drafter via `scripts/make_e2e_packet_fixture.py`) mock the network in the browser and
sign in with a throwaway reviewer (never a real account). Sign-in always asks the backend, so
start a throwaway one with its own SQLite file and seed the reviewer into it
(`import-demo-users` reads `username:bcrypt-hash` pairs from `DEMO_USERS` in that shell only):

```bash
# 1. In an empty folder (no .env there), with the backend venv's python:
PW=$(python -c "import secrets; print(secrets.token_hex(12))")
export E2E_USER=e2e-reviewer E2E_PASSWORD="$PW" BACKEND_API_KEY=e2e-throwaway \
  PYTHONPATH=<repo>/src PRIORAUTH_OFFLINE=1 LANGSMITH_TRACING=false PRIORAUTH_STORAGE=local \
  PRIORAUTH_CHECKPOINTER=sqlite PRIORAUTH_CACHE_DIR=$PWD/cache DATABASE_URL=sqlite:///$PWD/e2e.db
DEMO_USERS="e2e-reviewer:$(python -c "import bcrypt, sys; print(bcrypt.hashpw(sys.argv[1].encode(), bcrypt.gensalt(10)).decode())" "$PW")" \
  python -m priorauth.accounts import-demo-users
python -m uvicorn priorauth.api.main:app --port 8080 &
# 2. In frontend/, same shell:
export AUTH_SECRET=$(node -e "console.log(require('crypto').randomBytes(32).toString('base64'))") \
  BACKEND_URL=http://127.0.0.1:8080
npm run build && npx playwright test e2e/dashboard.spec.ts e2e/processing.spec.ts e2e/new-case.spec.ts e2e/case-review.spec.ts e2e/evidence-viewer.spec.ts e2e/packet.spec.ts e2e/evaluation.spec.ts e2e/approval.spec.ts e2e/account.spec.ts   # SCREENSHOT_DIR=... keeps the PNGs
```

### Full-stack E2E (approval flow, nothing mocked)

`e2e/approval-flow.spec.ts` drives a real backend: sample case_001 → run → Approve → the packet
PDF downloads; sample case_026 → injection warning → Reject → `GET /api/cases/{id}/packet.pdf`
is 404. It is skipped unless `E2E_FULL_STACK=1`. Run the API offline from a throwaway folder
(storage paths are relative to the working directory, so give it its own
`data/cases/case_001/documents` and `data/cases/case_026/documents` copies) with throwaway
values only:

```bash
# in the throwaway folder (no .env there):
PYTHONPATH=<repo>/src PRIORAUTH_OFFLINE=1 LANGSMITH_TRACING=false PRIORAUTH_STORAGE=local \
  PRIORAUTH_CHECKPOINTER=sqlite PRIORAUTH_CACHE_DIR=$PWD/cache DATABASE_URL=sqlite:///$PWD/e2e.db \
  BACKEND_API_KEY=e2e-throwaway python -m uvicorn priorauth.api.main:app --port 8080
# seed the reviewer as in the mocked suite above, then in frontend/ with the same variables:
npm run build && npm run start   # then, in another shell with the same variables:
E2E_FULL_STACK=1 npx playwright test e2e/approval-flow.spec.ts
```

### Account E2E (real backend, CI job `e2e-accounts`)

`e2e/accounts/` (ACC-15, Reviewer Accounts guide ch. 13) tests sign-in, lockout, invite, disable,
delete, roles, password reset and the last-admin rule against real servers, nothing mocked. Its
own config, `playwright.accounts.config.ts`, starts uvicorn on port 8180 (fresh SQLite database,
`EMAIL_MODE=outbox`, offline) and `next start` on port 3100. Every secret is random per run, and nothing is read from `.env` files.
The `setup` project seeds an admin (`create-admin`, which prints a set-password link), a reviewer
(`import-demo-users`) and a viewer (invited by that admin), and saves each one's signed-in state.
Specs read the invite and reset links from the newest outbox email (`e2e/accounts/support.ts`).
Each run's database, outbox and signed-in states stay in a new `priorauth-e2e-accounts-*` folder
under the system temp folder; delete old ones when you like.

```bash
# needs the backend venv with the server extra (uv sync --extra server) and uv on PATH
npm run build && npm run test:e2e:accounts
```

Each test sends its own `x-forwarded-for` address, because sign-in, invite and forgot password
are rate-limited per address. The mocked suite (`npm run test:e2e`) skips `e2e/accounts/`.
