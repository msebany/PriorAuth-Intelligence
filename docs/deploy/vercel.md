# Deploying to Vercel (P-41)

Two Vercel projects in one Hobby team, both built from this repository:

| Project | Root Directory | Runtime | Production domain |
|---|---|---|---|
| `priorauth-web` | `frontend/` | Next.js | `https://priorauth-web.vercel.app` |
| `priorauth-api` | `.` (repo root) | Container (`Dockerfile.vercel`) | `https://prior-auth-intelligence.vercel.app` (the project was renamed; the domain kept its first name) |

Neon Postgres and Vercel Blob (Marketplace / Storage) are connected to both.

**Which repo Vercel deploys from.** Vercel Hobby cannot connect to repositories owned by a GitHub
organization, so both projects are connected to the team's public mirror
`msebany/PriorAuth-Intelligence`, not to the class repo. Development, PRs and CI stay on the class
repo (`origin`). Production follows the mirror's `main`: after a merge on origin, run
`git push personal origin/main:main`. For PR preview URLs, push the branch to the mirror too
(`git push personal <branch>`); opening a PR on the mirror shows the Vercel bot's comment there.
The smoke workflow, its variables and its secrets live on the mirror. Background and
reasons: guide chapter 12. Vercel docs were re-checked on 2026-12-16; the differences from the
guide are listed at the end.

## 1 · Create the projects

1. vercel.com → sign in with GitHub → create a **Hobby** team, invite the team.
2. **Add New → Project** → import this repo → name `priorauth-api` → Root Directory `.`.
   Vercel picks the **Container** preset because of `Dockerfile.vercel`. If it shows Python
   instead: `vercel project update --framework container --yes` (CLI only).
   Before the first deploy add `PORT=8080` (table below), or the API never answers.
3. **Storage** → create **Neon Postgres** → connect it to `priorauth-api` (all environments).
   In **Connect to Project** tick **Create database branch for deployment → Preview** (leave
   Production unticked), so previews never write to the production database.
4. **Storage** → create **Blob** with access **Private** (cannot be changed later; the code
   uploads and reads private blobs) → connect it to `priorauth-api` and `priorauth-web` and tick
   **Add a read-write token env var to this connection** on each: by default the connection uses
   OIDC and adds no `BLOB_READ_WRITE_TOKEN`, which both projects need.
5. `priorauth-api` → **Settings → Functions**: Fluid compute on; **Advanced → Default Max
   Duration = 300** (Hobby's maximum).
6. **Add New → Project** → same repo → name `priorauth-web` → Root Directory `frontend` →
   Framework Next.js.
7. `priorauth-api`'s **Project ID** (Settings → General, `prj_…`) is in
   `frontend/vercel.json` → `relatedProjects` (`prj_RA31ohEXLZep8J7W8EpcISAIwZLu`). The proxy finds
   the API by its project **name** `priorauth-api` (lib/server/backend.ts), so keep that name. Each web preview then calls the API
   preview built from the same branch.
8. Both projects → **Settings → Deployment Protection → Vercel Authentication → Standard
   Protection** (all previews protected, production domains public; production is protected by
   the app login and the API key).
9. `priorauth-api` → Deployment Protection → **Protection Bypass for Automation** → create a
   secret. Put the same value in `priorauth-web` as `BACKEND_PROTECTION_BYPASS` (Preview only).

## 2 · Environment variables

Set them in each project's Settings → Environment Variables. Changes apply to **new**
deployments only: redeploy after editing. Never use a `NEXT_PUBLIC_` name for any of them.

| Variable | Project | Environments | Value / note |
|---|---|---|---|
| `PORT` | api | all | `8080` (the container runtime defaults to port 80) |
| `PRIORAUTH_ENV` | api | Production / Preview | `production` / `preview` (the guide's `APP_ENV`; the backend reads `PRIORAUTH_ENV`) |
| `GEMINI_API_KEY` | api | Production, Preview | secret; a separate preview key if possible |
| `LANGSMITH_API_KEY` | api | Production, Preview | secret |
| `LANGSMITH_TRACING` | api | Production, Preview | `true` |
| `LANGSMITH_PROJECT` | api | Production / Preview | `priorauth-prod` / `priorauth-preview` |
| `LANGCHAIN_CALLBACKS_BACKGROUND` | api | all | `false` (traces flushed before the response ends) |
| `DATABASE_URL` | api | all | from the Neon integration |
| `BLOB_READ_WRITE_TOKEN` | both | all | from the Blob integration |
| `BACKEND_API_KEY` | both | all | one long random string, same in both projects |
| `ALLOWED_ORIGINS` | api | Production, Preview | `https://priorauth-web.vercel.app` |
| `BACKEND_URL` | web | Production, Preview | `https://prior-auth-intelligence.vercel.app` (on a preview only a fallback) |
| `BACKEND_PROTECTION_BYPASS` | web | Preview | step 1.9 |
| `AUTH_SECRET` | web | all | `npx auth secret` |
| `DEMO_USERS` | web | all | `user:bcrypt-hash,...`; include the smoke-test account. Paste the hash **as is**: the `\$` escaping in frontend/README.md is for `.env.local` files only |

## 3 · Daily workflow

- Every branch pushed to the mirror builds a preview of both projects; the Vercel bot comments the URLs on
  the PR. Previews ask for a Vercel login (team members only). API previews scale to zero after
  30 s idle, so the first call after a pause is slow.
- Pushing origin's `main` to the mirror's `main` deploys production. Then **Smoke test (production)**
  (`.github/workflows/smoke.yml`) runs on Vercel's `vercel.deployment.success` event: API
  `/health`, then Playwright `e2e/smoke.spec.ts` against `PROD_WEB_URL` (login, dashboard,
  `/api/cases`). Mirror repository settings → Actions: variables `PROD_WEB_URL`, `PROD_API_URL`;
  secrets `SMOKE_USER`, `SMOKE_PASSWORD`.
- Full flow by hand (writes a case, uses Gemini): Actions → Smoke test → Run workflow →
  *full* ticked; or locally in `frontend/`:
  `BASE_URL=https://priorauth-web.vercel.app E2E_USER=... E2E_PASSWORD=... SMOKE_FULL=1 npx playwright test e2e/smoke.spec.ts`

## 4 · Rollback

1. Project → **Deployments** → the previous production deployment → **Instant Rollback**
   (Hobby: only the immediately previous one). Check: the production domain serves it.
2. A rollback **turns off auto-assignment of production domains**: later merges build but do
   not go live. After the fix is merged: production tile → **Manage** → choose the new
   deployment → **Confirm** (or `vercel promote <deployment-url>`).
3. Database: Neon keeps history; restore by creating a branch from a point in time. Schema
   changes stay backwards compatible for one release so a rollback of code is safe.

Rollback drill log: _date, project, from → to deployment, undone by_ (fill in after the drill).

## 5 · Monitoring

Project → Logs / Observability (errors, durations, 504s) · Usage (Hobby: 4 Active-CPU hours per
month; check weekly) · LangSmith `priorauth-prod` (tokens, latency, errors).

## Differences from guide chapter 12 (Vercel docs, 2026-12-16)

1. `PORT=8080` must be set on `priorauth-api`: the container runtime routes to port 80 otherwise.
2. Preview containers scale to zero after 30 s idle (production: 5 min).
3. Max duration is set in the dashboard (Functions → Advanced → Default Max Duration); no
   `vercel.json` for the API.
4. The preview protection option is named **Standard Protection**; automation passes with
   **Protection Bypass for Automation** (available on Hobby).
5. Post-deploy workflows use `repository_dispatch` (`vercel.deployment.success`), which Vercel
   now recommends over `deployment_status`.
6. Instant Rollback disables production auto-assignment until you promote again (section 4).
7. `APP_ENV` in the guide's table is `PRIORAUTH_ENV` in this codebase.
8. `DEMO_USERS` hashes are pasted without `\$` escapes in the dashboard.
10. Hobby teams cannot connect to repositories owned by a GitHub organization (vercel.com/docs/limits),
   hence the mirror.
9. A Blob connection adds `BLOB_READ_WRITE_TOKEN` only when its read-write token box is ticked
   (the default is OIDC); the guide says it is added automatically.
