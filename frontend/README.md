# PriorAuth Intelligence: web app

Next.js (App Router) front end for the reviewer. Administrative support only; synthetic data only.
Rules for this folder: [CLAUDE.md](CLAUDE.md). Design tokens: [app/globals.css](app/globals.css).

## Run locally

```bash
npm ci
npm run dev   # http://localhost:3000 (sign in with a DEMO_USERS account)
```

Set these in `frontend/.env.local` (git-ignored). All are server-only: never prefix them with
`NEXT_PUBLIC_`.

| Variable                    | Purpose                                                                                                                                                                                                                                                     |
| --------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `AUTH_SECRET`               | Auth.js cookie encryption key. Generate with `npx auth secret`.                                                                                                                                                                                             |
| `DEMO_USERS`                | Demo reviewers as `username:bcrypt-hash` pairs, comma separated. Hash a password with `node -e "console.log(require('bcryptjs').hashSync(process.argv[1], 12))" 'password'`.                                                                                |
| `BACKEND_URL`               | FastAPI backend, e.g. `http://localhost:8080` (used by the `/api` proxy).                                                                                                                                                                                   |
| `BACKEND_API_KEY`           | Sent to the backend as `X-API-Key` by the proxy.                                                                                                                                                                                                            |
| `BLOB_READ_WRITE_TOKEN`     | Vercel Blob store token; `/api/uploads` uses it to issue short-lived client-upload tokens.                                                                                                                                                                  |
| `BACKEND_PROTECTION_BYPASS` | Vercel Preview only: priorauth-api's Protection Bypass for Automation secret, sent as `x-vercel-protection-bypass`. On a preview the proxy calls the priorauth-api preview of the same branch (Related Projects, `vercel.json`); see docs/deploy/vercel.md. |

## Scripts

| Script                            | What it does                                                                     |
| --------------------------------- | -------------------------------------------------------------------------------- |
| `npm run dev` / `build` / `start` | Next.js dev server, production build, production server                          |
| `npm run lint`                    | ESLint (Next.js core-web-vitals + TypeScript rules)                              |
| `npm run typecheck`               | `next typegen` + `tsc --noEmit` (strict)                                         |
| `npm test`                        | Vitest + Testing Library (jsdom)                                                 |
| `npm run test:e2e`                | Playwright (`npx playwright install chromium` once)                              |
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
  otherwise), adds `X-API-Key` and `X-Reviewer` (the login name), drops any such headers sent by
  the browser, and streams the response back unbuffered (Server-Sent Events for runs).
- `app/api/uploads/route.ts`: Vercel Blob client-upload tokens for signed-in users (PDF, DOCX,
  PNG, JPEG; 10 MB; limits in `lib/uploads.ts`). The backend checks every file again.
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

End-to-end tests and screenshots (`e2e/dashboard.spec.ts` and `e2e/processing.spec.ts`, which
cover the list, the empty and loading states, mid-run progress and both kinds of reconnect;
`e2e/new-case.spec.ts`, `e2e/approval.spec.ts` (decision dialogs, rollback, injection warning,
axe with a dialog open), `e2e/case-review.spec.ts`, which also
runs axe in light and dark mode at 1280 and 768 px, and `e2e/evidence-viewer.spec.ts`, which clicks
every case_001 citation and checks its line is highlighted and in view; its data,
`e2e/fixtures/case_001.json`, comes from the real intake via `scripts/make_e2e_case001_fixture.py`,
and `e2e/packet.spec.ts`, whose letter in `e2e/fixtures/packet_case_001.json` comes from the real
drafter via `scripts/make_e2e_packet_fixture.py`) mock the network in the browser and
sign in with a throwaway reviewer (never a real account):

```bash
PW=$(node -e "console.log(require('crypto').randomBytes(12).toString('hex'))")
export E2E_USER=e2e-reviewer E2E_PASSWORD="$PW" AUTH_SECRET=$(node -e "console.log(require('crypto').randomBytes(32).toString('base64'))") \
  DEMO_USERS="e2e-reviewer:$(node -e "console.log(require('bcryptjs').hashSync(process.argv[1], 10))" "$PW")" \
  BACKEND_URL=http://backend.invalid BACKEND_API_KEY=e2e-throwaway
npm run build && npx playwright test e2e/dashboard.spec.ts e2e/processing.spec.ts e2e/new-case.spec.ts e2e/case-review.spec.ts e2e/evidence-viewer.spec.ts e2e/packet.spec.ts e2e/evaluation.spec.ts e2e/approval.spec.ts   # SCREENSHOT_DIR=... keeps the PNGs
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
# in frontend/, with the login variables above and BACKEND_URL=http://127.0.0.1:8080:
npm run build && npm run start   # then, in another shell with the same variables:
E2E_FULL_STACK=1 npx playwright test e2e/approval-flow.spec.ts
```
