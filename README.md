# PriorAuth Intelligence (Capstone Project, Group 1)

A multi-agent system that prepares prior-authorization packets for a lumbar spine MRI
(CPT 72148) under a fictional payer policy, CRHP-RAD-014. It is administrative only: it
does not diagnose, decide medical necessity or submit anything to a payer. See
[docs/proposal.docx](docs/proposal.docx).

## Deliverables

| What | Where |
|---|---|
| Proposal | [docs/proposal.docx](docs/proposal.docx) |
| Evaluation report (targets, baselines, ablations) | [docs/evaluation.md](docs/evaluation.md) |
| Architecture and status review | [docs/architecture.html](docs/architecture.html), interactive diagram [docs/architecture-interactive.html](docs/architecture-interactive.html) |
| Slides (10, with speaker notes) | [docs/presentation.pptx](docs/presentation.pptx) |
| Presentation outline | [docs/presentation-outline.md](docs/presentation-outline.md) |
| Live demo script (deployed app, 3 min) | [docs/demo-script.md](docs/demo-script.md) |
| Demo video recording script | [docs/demo-video-script.md](docs/demo-video-script.md) |
| Backend (Python, LangGraph, FastAPI) | `src/priorauth/`, tests in `tests/` |
| Reviewer web app (Next.js) | [frontend/](frontend/README.md) |
| Synthetic cases and payer policy | `data/cases/`, `data/policy/` |

## Try it

After [Setup](#setup), each of these works on its own:

```bash
# 1. One case end to end in the terminal (rules-only intake, no API key needed)
uv run python -m priorauth.run data/cases/case_001 --as-of 2026-12-01

# 2. Review screen (Streamlit): approve, reject or ask for changes
uv run streamlit run src/priorauth/ui/app.py      # -> http://localhost:8501

# 3. Dev-split evaluation, written to reports/
uv run python -m priorauth.evaluation.e2e_eval --split dev --intake rules --out reports

# 4. API (needs BACKEND_API_KEY and DATABASE_URL; send X-API-Key), docs at http://localhost:8080/docs
uv sync --extra dev --extra data --extra agents --extra ml --extra server
uv run uvicorn priorauth.api.main:app --reload --port 8080
```

The full reviewer web app (upload, live run progress, evidence viewer, reviewer chat, approval
and packet PDF) runs on top of the API: see [frontend/README.md](frontend/README.md), or start the
whole stack (API, Postgres and web app) with Docker as described in [Docker](#docker).

Without a Gemini key everything still runs: intake uses rules only, policy search uses BM25, the
letter uses its template, and the reviewer chat answers from the rules engine.

### Safety rules the code enforces

1. A packet is saved only after a reviewer's "approved" decision at the approval step.
2. Criterion statuses come from the deterministic rules engine, never from an LLM.
3. Document text is untrusted data; every LLM value must cite a real line or it is dropped.
4. No endpoint, button or code path sends anything to a payer.

## Setup

The project uses Python 3.12 (`.python-version`) and exact dependency versions from
`uv.lock`, the same versions CI and the Docker image install. Install
[uv](https://docs.astral.sh/uv/) once:
Windows `winget install astral-sh.uv`; macOS/Linux `curl -LsSf https://astral.sh/uv/install.sh | sh`.
uv fetches Python 3.12 itself if it isn't installed.

```bash
uv sync --extra dev                # core + tests in .venv (tests needing other extras are skipped)
uv sync --extra dev --extra data   # add the extras for your area: data, ml, agents, server, eval, dl
uv sync --extra dev --extra data --extra ml --extra agents   # the full test suite (what CI runs)
cp .env.example .env               # then fill in API keys (Windows cmd: copy .env.example .env)
uv run pytest
```

`uv run <cmd>` runs inside `.venv`. You can also activate it (Windows
`.venv\Scripts\activate`, macOS/Linux `source .venv/bin/activate`) and run `pytest`
directly. `uv sync` makes `.venv` match exactly the extras you name, removing any others,
so list all the ones you want each time (`uv run` leaves installed extras alone).

To change dependencies, edit `pyproject.toml`, run `uv lock`, and commit `uv.lock` with
it. CI installs with `uv sync --locked` and fails if the two disagree.

On Windows, keep the clone outside a OneDrive-synced folder. OneDrive can lock files
inside `.venv`, and `uv sync` then fails to remove packages ("Access is denied").

pip alternative (Python 3.12; installs the newest versions allowed by `pyproject.toml`,
not the locked ones):

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"            # or ".[dev,data,ml,agents]" for the full suite
pytest
```

`server` is the runtime for the API (intake, policy search, risk scoring, agent graph,
FastAPI, Postgres checkpointer), without training or data-generation packages. `dl` adds
torch and transformers for the DistilBERT page classifier: a large install, only for
whoever trains it.

Runs paused for approval are kept as LangGraph checkpoints (`agents/graph.make_checkpointer`),
so they survive a restart. `PRIORAUTH_CHECKPOINTER` picks the store: `auto` (default) uses
Postgres when `DATABASE_URL` is set, else `<cache_dir>/review_checkpoints.sqlite`; `postgres`,
`sqlite` and `memory` force one. Unit tests use `memory`; the CLI and the evaluation always
run in memory. `tests/test_checkpointer.py` also resumes a run through Postgres when
`PRIORAUTH_TEST_DATABASE_URL` is set (CI sets it to a Postgres service container).

The intake tool also needs the Tesseract OCR program (not a pip package). Windows:
`winget install UB-Mannheim.TesseractOCR` (found automatically in `C:\Program Files\Tesseract-OCR`);
macOS: `brew install tesseract`; Debian/Ubuntu and Docker: `apt-get install tesseract-ocr`.
If it lives elsewhere, set `TESSERACT_CMD` in `.env`. Without it, OCR tests are skipped and
scanned files and insurance cards yield no facts.

## Docker

`Dockerfile.vercel` (repo root) is the production API image: FastAPI + Tesseract, only the
`server` extra from `uv.lock`, a non-root user, port from `PORT` (default 8080). Vercel's
Container Runtime builds it; Cloud Run can run the same image. It holds the sample cases'
documents and the committed `reports/*.json`, never `.env`, tests or the cases' `clean/` text.

```bash
docker build -f Dockerfile.vercel -t priorauth-api .
docker run -p 8080:8080 -e BACKEND_API_KEY=local-dev-only-key priorauth-api   # /docs, /health

# Full stack: api + Postgres 16 + Next.js dev server (frontend/.env.local for the login)
docker compose -f infra/docker-compose.yml up --build    # http://localhost:3000
```

OCR tests inside the image (tests and the full cases are mounted, pytest goes to `/tmp`):

```bash
docker run --rm -v "$PWD/tests:/app/tests:ro" -v "$PWD/data/cases:/app/data/cases:ro" \
  priorauth-api sh -c "pip install -q --target /tmp/pt pytest && \
  PYTHONPATH=/tmp/pt python -m pytest -q -p no:cacheprovider tests/test_intake_ocr.py"
```

## Accounts

Reviewer accounts live in the database (`users`, `auth_tokens`, `audit_events`; created on
the backend's next start). The command line needs `DATABASE_URL` and writes an audit row for
every change (actor `system:cli`). It never prints a password or hash; the one-time link it
prints is a secret, so send it only to that person.

```bash
# Once: copy the demo logins into the users table (active reviewers, same passwords).
# Set DEMO_USERS in this shell (the command does not read frontend/.env.local); safe to rerun.
uv run python -m priorauth.accounts import-demo-users

# The first admin: prints a set-password link (valid INVITE_TTL_HOURS, 72 h; base APP_BASE_URL)
uv run python -m priorauth.accounts create-admin --username <name> --display-name "<name>" [--email <address>]
#   or type the password instead (hidden, twice; never as an argument):  ... --password-prompt

# Break-glass, when no admin can sign in
uv run python -m priorauth.accounts reset-link --username <name>   # reset link, 30 min
uv run python -m priorauth.accounts unlock --username <name>       # clear the sign-in lock
```

Sign-in goes through `POST /internal/auth/login` (server to server: the Next.js server calls
it with `X-API-Key`; the browser proxy never forwards `/internal/*`). After `LOCKOUT_THRESHOLD`
(default 10) wrong passwords in a row an account is locked for `LOCKOUT_MINUTES` (default 15);
`unlock` above clears it sooner.

Switching a deployment from the old `DEMO_USERS` sign-in to accounts (Vercel settings per
environment, checks, rollback): [docs/runbooks/accounts-switch.md](docs/runbooks/accounts-switch.md).

Invite, reset and "password changed" emails are sent by the backend (`priorauth.email`) in
one of four modes, set with `EMAIL_MODE`:

| `EMAIL_MODE` | What happens | Default |
|---|---|---|
| `off` | Nothing is sent; the admin copies the link from the screen | when `PRIORAUTH_ENV` is not `local` |
| `console` | The whole email, link included, is printed in the backend terminal; refused unless `PRIORAUTH_ENV=local` | when `PRIORAUTH_ENV=local` |
| `outbox` | Each email is written as a JSON file under `<cache dir>/outbox/` (e2e tests, manual QA) | |
| `resend` | Sent through the Resend REST API; needs `RESEND_API_KEY` and `EMAIL_FROM` (an address on a domain verified in Resend) | |

Against a hosted database, put its `DATABASE_URL` in a temporary shell variable for the one
command, never in a file in the repo.

## Layout

| Path | Contents | Owner |
|---|---|---|
| `data/policy/CRHP-RAD-014.md` | The payer policy, clauses C1.1–C7.3 | #3 |
| `data/cases/` | Generated cases, one folder each, with `gold.json` | #2 |
| `src/priorauth/schemas.py` | Shared data contracts (facts, criteria, packet, `CaseState`, `GoldCase`) | #1 |
| `src/priorauth/generator/` | Synthetic case generator | #2 |
| `src/priorauth/intake/` | `intake_documents` tool: OCR, page classifier, extraction | #2 |
| `src/priorauth/policy/` | Policy loader and `search_policy` tool | #3 |
| `src/priorauth/rules/` | Deterministic rules for C1–C7 | #3 |
| `src/priorauth/risk/` | Return-risk model | #3 |
| `src/priorauth/agents/` | Coordinator, Readiness & Risk, Packet & QA (LangGraph) | #4 |
| `src/priorauth/api/`, `ui/` | FastAPI service, Streamlit review screen | #4 |
| `src/priorauth/evaluation/` | Metrics, baselines, ablations | #1 |
| `src/priorauth/service/`, `storage/` | Run control shared by CLI, UI and API; documents, packets and run records | — |
| `frontend/` | Next.js reviewer web app (see [frontend/README.md](frontend/README.md)) | — |
| `reports/` | Evaluation outputs (JSON), summarised in [docs/evaluation.md](docs/evaluation.md) | — |

Changes to `schemas.py` or the policy's clause IDs affect every area, so agree on them
as a team first.

## Evaluation cases

Results against the proposal targets, baselines and ablations: [docs/evaluation.md](docs/evaluation.md).

`data/cases/` holds 40 cases: `case_001` is hand-written; `case_002`..`case_040` are
generated label first by `priorauth.generator` (15 complete, 10 red-flag, 10 missing
documents, 5 conflicting therapy dates; 5 contain prompt injections; 15 dev, 25 test).
Each case folder has:

- `gold.json`: the true facts, criterion statuses and route (never shown to the agents)
- `documents/`: what the clinic sends; the only folder the intake tool reads
- `sources.json`: where each fact was written (file, page, line)
- `clean/`: clean copies of the ~40% of files that are scanned or faxed (image-only
  PDFs in `documents/`), for checking OCR; never read by intake

Rebuild with `python -m priorauth.generator.build --force` (seed 2026 by default).
The same seed always gives the same labels and dates; names, addresses and scan noise
are identical only with the library versions recorded in `data/cases/BUILD_INFO.json`,
so don't rebuild casually: it rewrites every case. `tests/test_cases.py` runs the rules
engine over every case and fails on any disagreement with gold.

**Scoring intake against gold:** don't compare extracted facts with `gold.json`'s
`facts` directly. Gold keeps each fact's true value even when the document stating it
is missing, and in conflicting-dates cases the clinical note gives its own therapy
dates (`details.note_overrides`). Use `priorauth.evaluation.gold.expected_facts(case_dir)`:
one entry per place a fact is written in `documents/`, with the value as written there. Patient details come from Faker rather
than Synthea: the scenarios need prior-authorization situations Synthea does not model.

## Intake tool

`priorauth.intake.intake_documents(documents_dir)` replaces the stand-in `intake.oracle` (which
reads the answer key and is now used only by tests). It opens only the files in a case's
`documents/` folder and, for each one:

1. reads it into numbered lines (`intake/text.py`): pdfplumber, python-docx, or OpenCV
   clean-up + Tesseract for image-only PDF pages and card images (cached in
   `<cache_dir>/ocr/`: `.cache/` locally, `/tmp/priorauth-cache/` in containers,
   `PRIORAUTH_CACHE_DIR` overrides);
2. classifies its type from the text, never the file name (`intake/classify.py`, TF-IDF +
   logistic regression trained by `python -m priorauth.intake.train_classifier` on generator
   seeds 1–2, checked on seed 3; never the evaluation seed 2026);
3. extracts facts with labelled-line rules and keyword lists (`intake/rules.py`, the
   baseline). Values that fail validation (bad date, NPI check digit, malformed code) are
   left out, so the rules engine reports `unknown` rather than act on a wrong value;
4. if Gemini credentials exist (`GEMINI_API_KEY` or `GOOGLE_API_KEY` in `.env` or the
   environment), asks Gemini for the facts the rules missed (`intake/llm.py`; needs the
   `agents` extra, which installs `google-genai`). Document text is treated as untrusted
   data; every value Gemini returns must be written on the line it cites, or it is dropped.
   Model: `gemini-3.8-flash` (JSON output, temperature 0), override with
   `PRIORAUTH_INTAKE_MODEL` (environment or `.env`).

Score it with `python -m priorauth.evaluation.intake_eval --split dev [--llm]`, which writes
`reports/intake_dev_<rules|llm>.json`. The test split needs `--i-mean-test`: keep it for the
final evaluation.

Notes for the evaluation report: the documents come from fixed templates, so clean-text
accuracy is near its ceiling by construction; the informative comparisons are scanned vs clean
files and rules vs rules + Gemini. Page-type classification uses TF-IDF + logistic regression
(DistilBERT is a stretch goal), and the extraction baseline is regular expressions and
keyword lists rather than spaCy.

## Policy search

`priorauth.policy.search` ranks the CRHP-RAD-014 clauses with BM25, plus Gemini embeddings
when a key is set (hybrid). The clause vectors ship with the package in
`src/priorauth/policy/embeddings.json`, keyed by embedding model and a hash of the clause
texts, so a read-only filesystem (Vercel) never needs to embed them. Lookup order: that file,
then the runtime cache `<cache_dir>/policy_embeddings.json`, then a fresh embed request; if
none works, BM25 alone. After changing the policy text or `PRIORAUTH_GEMINI_EMBED_MODEL`,
rebuild and commit the file (needs a key; only the public policy text is sent):
`python -m priorauth.policy.build_index`. A test fails until you do. Recall@3 into
`reports/policy_recall.json`: `python -m priorauth.evaluation.policy_eval` (0.762 BM25, 0.810
hybrid). Final results of every metric, dev and test: [docs/evaluation.md](docs/evaluation.md).

## Data and licenses

All data is synthetic or public. Cedar Ridge Health Plan and CRHP-RAD-014 are fictional.
