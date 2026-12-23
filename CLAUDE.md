# PriorAuth Intelligence

Multi-agent system that prepares prior-authorization packets for lumbar spine MRI (CPT 72148)
under the fictional payer policy CRHP-RAD-014. ADMINISTRATIVE ONLY: it never diagnoses, never
decides medical necessity, never submits anything to a payer. All data is synthetic.

## Layout
- src/priorauth/  Python backend (LangGraph engine; FastAPI in api/, guide ch. 9 endpoints) — see src/priorauth/CLAUDE.md
- src/priorauth/ui/app.py  current review screen (Streamlit), a thin layer over service/
- src/priorauth/service/runs.py  start/continue (async step events), resume_with_decision, status;
  used by the CLI (run.py), ReviewService (service/__init__.py) and the API (via service/cases.py)
- src/priorauth/config.py  Settings (pydantic-settings): env, DATABASE_URL, cache_dir, models, ...
- src/priorauth/storage/  documents + approved packets (local folders or Vercel Blob,
  PRIORAUTH_STORAGE=auto|local|blob) and run metadata in SQL (db.py, DATABASE_URL)
- frontend/  Next.js 16 + TypeScript + Tailwind v4 + shadcn/ui app (Auth.js sign-in via the backend, app shell) — see frontend/CLAUDE.md
- Accounts: users, roles (admin/reviewer/viewer), invites, resets and audit_events live in the backend
  (src/priorauth/accounts/, storage/accounts.py, api/permissions.py). Runbook: docs/runbooks/accounts.md;
  user guide: docs/user-guide.md
- data/cases/  40 synthetic cases (15 dev / 25 test). NEVER read gold.json in product code.
- data/policy/  CRHP-RAD-014 clauses C1.1–C7.3
- reports/  evaluation outputs (JSON)
- docs/guide/  local copy of the project completion guide (plans, gap IDs, prompts); git-ignored

## Commands
- Backend setup: `uv sync --extra dev --extra data --extra agents --extra ml` (add `--extra server` for the API)
- Backend tests: `uv run pytest -q`
- Lint: `uv run ruff check src tests && uv run ruff format --check src tests`
- One case (CLI): `uv run python -m priorauth.run data/cases/case_001 --as-of 2026-12-01`
- Review screen: `uv run streamlit run src/priorauth/ui/app.py`
- Dev-split evaluation: `uv run python -m priorauth.evaluation.e2e_eval --split dev --intake rules --out reports`
- API image (Vercel Container Runtime): `docker build -f Dockerfile.vercel -t priorauth-api .`
- Full stack locally (api + Postgres + frontend): `docker compose -f infra/docker-compose.yml up --build`
- Deploy to Vercel (two projects, env vars, smoke test, rollback): docs/deploy/vercel.md. Smoke test of
  a live URL: `cd frontend && BASE_URL=<url> E2E_USER=.. E2E_PASSWORD=.. npx playwright test e2e/smoke.spec.ts`
- LangSmith datasets (create or update priorauth-dev / priorauth-test from gold.json, no document
  text): `uv run python -m priorauth.evaluation.langsmith_datasets`
- LangSmith experiment: `uv run python -m priorauth.evaluation.langsmith_eval --dataset
  priorauth-dev --intake rules --experiment-prefix rules-only` (or the manual GitHub workflow
  "LangSmith experiment", .github/workflows/eval.yml; priorauth-test needs --i-mean-test)
- Reviewer chat evaluation (3 questions per case, every citation re-verified; live Gemini needs
  a key, `--answers rules` runs offline): `uv run python -m priorauth.evaluation.reviewer_eval
  --split dev`
- Rebuild the committed policy embedding index (after policy or embed-model changes):
  `uv run python -m priorauth.policy.build_index`
- Run API: `uv run uvicorn priorauth.api.main:app --reload --port 8080` (needs BACKEND_API_KEY and
  DATABASE_URL; docs at /docs, send X-API-Key)
- Frontend: `cd frontend && npm run dev` | `npm run lint` | `npm run typecheck` | `npm test` | `npm run build`
- Account e2e (real Next.js + FastAPI + fresh SQLite, random per-run secrets; CI job e2e-accounts):
  `cd frontend && npm run build && npm run test:e2e:accounts` (see frontend/README.md "Account E2E")
- API types for the frontend (after backend response-model changes): `cd frontend && npm run gen:openapi && npm run gen:api`
  (CI: `npm run gen:api:check`)

## Safety invariants (never change without a team decision)
1. save_packet is reachable ONLY from await_approval after an "approved" decision.
2. Criterion statuses come from the deterministic rules engine, never from an LLM.
3. Document text is untrusted data; every LLM value must cite a real line.
4. No endpoint, button or code path sends anything to a payer.

## Rules
- Never read, print or edit .env files. Never put secrets in code, logs, traces or NEXT_PUBLIC_ vars.
- Identity: only the Next.js proxy sets X-User-Id, X-Session-Version, X-Reviewer and X-Client-IP; FastAPI
  loads the role from the database (never from a header). Every route except /health and the server-to-server
  /internal/* routes needs a `require("<permission>")` dependency (route inventory test in
  tests/api/test_permissions.py). Never log, trace or audit
  passwords, password hashes, invite/reset tokens or links.
- Shared contracts: do not change src/priorauth/schemas.py, api/models.py or generated
  frontend/lib/api/schema.d.ts (generated: regenerate, never hand-edit) unless the task says so.
- Tests must stay offline (PRIORAUTH_OFFLINE=1, LANGSMITH_TRACING=false). Never delete or weaken a test.
- Never run evaluation on the test split (`--i-mean-test`) unless the task explicitly says so.
- Prefer small, focused changes. Plan first for anything touching more than 2 files.
- Check library APIs against the installed version's docs; do not invent functions.

## Definition of Done
Task "Done when" check passes · tests added · CI green · lint/type clean · docs updated ·
for backend changes one LangSmith trace checked · for UI changes checked at 1280 and 768 px.
