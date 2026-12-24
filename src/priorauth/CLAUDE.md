# Backend rules

- Python 3.12, type hints on public functions, ruff (line length 100). Module docstrings explain WHY.
- Config only via priorauth.config.Settings (get_settings()). .env is read with dotenv_values
  (inside pydantic-settings) and never load_dotenv (tested) — keep it that way. Only
  export_langsmith_env() copies LANGSMITH_* keys into os.environ, called by entry points.
  gemini.py, intake/llm.py (intake model) and intake/text.py (TESSERACT_CMD) build a fresh
  Settings() per lookup, so a cached copy can never bypass PRIORAUTH_OFFLINE. Caches
  (OCR, policy embeddings, checkpoints) go under Settings.cache_dir. Policy clause vectors
  are read first from the committed package file policy/embeddings.json (built by
  `python -m priorauth.policy.build_index`, never written at runtime).
- LLM calls go through priorauth.gemini. They never raise: on failure they return None and
  the caller falls back to rules. Add Usage to run guards. Every Gemini call is traced by
  gemini.py itself (@traceable, masked per run with process_inputs/process_outputs): prompts
  and answers appear as their length, tokens stay visible. Only answers that can never hold
  case data opt in with generate_json(..., trace_answer=True) (today: the coordinator's step
  choice). Embed runs show model and counts only. Do not use
  langsmith's wrap_gemini or a separate masking client for Gemini: inside the graph, runs are
  sent with the graph tracer's client, so those masks are bypassed (tests/test_gemini.py).
- Tracing: trace our functions with priorauth.tracing.traceable (not langsmith's directly):
  it requires process_inputs and process_outputs, which must return ids, file names, counts,
  enums and statuses only (tracing.doc_summary / facts_summary / file_name help). Never
  images, document text, fact values, rationales, letter text or QA problem strings: the
  masking client does not touch DocText or plain str, and outside the graph runs go through
  the default client, which masks nothing. Run names are "<module>.<step>" (intake.run,
  intake.read_document, rules.assess, ...) so they never repeat a graph node's name.
  Graph runs are sent with priorauth.tracing's masking client (installed by tracing.run_config,
  used by service/runs.thread_config): in every priorauth.schemas object
  free text is hidden unless its field is in tracing.KEEP_TEXT, Fact.value is always hidden,
  run errors keep only the exception type (tests/test_tracing.py). A new text field is hidden
  by default; add it to KEEP_TEXT only if it can never hold case data. The root run
  "prepare_case" carries metadata case_id, env, model, app_version and tags [env, ...]; its
  run_id is the trace id: tracing.trace_url(run_id) gives the link, tracing.send_feedback
  (run_id, key, score, comment) adds feedback (session_id = the project id). Both are no-ops
  with tracing off and never raise. Call tracing.flush_traces() at the end of requests.
  Tests never trace (conftest sets LANGSMITH_TRACING and LANGSMITH_TRACING_V2 to false).
- Layers: api/ (HTTP only) -> service/ (runs.py: runs, events; __init__: ReviewService)
  -> agents/, intake/, policy/, rules/, risk/. run.py (CLI) is a thin layer over service/runs.py.
  No business logic in api/ or ui/. Storage only through priorauth.storage:
  Storage protocol (base.py), LocalStorage (runs/<case>/, data/cases/<case>/documents/),
  BlobStorage (Vercel Blob over httpx; endpoints copied from the official SDK source, see
  blob.py), get_storage() picks one from Settings.storage (auto = blob when
  BLOB_READ_WRITE_TOKEN is set). Entry points call get_storage()/open_database(); library
  code and tests pass a Storage explicitly (build_graph's default is LocalStorage(output_dir)).
  Run metadata (cases, documents, steps, packets, approvals, chat) is in storage/db.py,
  SQLAlchemy Core: Postgres in production, sqlite:// in tests. Only save_packet writes
  packet files and packet/approval rows, after an approved decision.
  Account tables (users, auth_tokens, audit_events; Reviewer Accounts ACC-01) are in
  storage/accounts.py on the same metadata, registered by db.py, so create_all() makes them
  (no Alembic until an existing table changes, decision D5). Its functions take the caller's
  Connection, so a change and its audit row share one transaction. Times: UTCDateTime only
  (aware UTC; naive refused). username never changes or is reused; username/email unique in
  any case. Tokens stored as SHA-256 only. audit_events is append-only: add and list, never
  update or delete. Never log password or token hashes.
  accounts/ (ACC-02): passwords.py (Argon2id via argon2-cffi, NFKC first; legacy DEMO_USERS
  bcrypt verified as typed, first 72 bytes, then needs_rehash; no hash -> dummy verify, same
  timing; check_password returns a reason: too_short (PASSWORD_MIN_LENGTH, 15), too_long
  (128), contains_username, contains_name, common (bundled common_passwords.txt, also with
  digits/symbols added or repeated, or "priorauth"), breached), pwned.py (HIBP range API:
  5-char SHA-1 prefix, Add-Padding, 2 s; error -> "unknown" = accept; off with
  PRIORAUTH_OFFLINE or PWNED_PASSWORDS=off), tokens.py (token_urlsafe(32), SHA-256 stored).
  Settings read fresh per call unless passed. Hash in asyncio.to_thread from async code.
  accounts/cli.py (ACC-03, `python -m priorauth.accounts`): import-demo-users (DEMO_USERS via
  Settings, parseDemoUsers rules, malformed entries never printed, idempotent), create-admin
  (invite link, or --password-prompt via getpass; never a password argument), reset-link,
  unlock. Each change + audit row (actor_username "system:cli"; actions user.imported,
  user.invited, user.created, auth.password_reset_requested, user.unlocked) in one
  transaction. Links: APP_BASE_URL + /invite#t= or /reset-password#t= (token in the fragment).
  Exit 0 done, 1 refused, 2 not configured.
  email/ (ACC-08; guide ch. 8): senders.py EmailSender.send(to, subject, text, html) -> bool,
  never raises; get_email_sender(settings) by EMAIL_MODE (unset: console if env "local", else
  off): off (False), console (stdout print, EmailConfigError unless env "local"), outbox
  (<cache_dir>/outbox/<utc>-<hex>.json), resend (httpx POST api.resend.com/emails, Bearer
  RESEND_API_KEY, explicit User-Agent (Resend 403s without one), Idempotency-Key, from
  EMAIL_FROM; missing key/sender = EmailConfigError; PRIORAUTH_OFFLINE -> OffSender). Never
  log an address, link or body: failures log exception type or HTTP status only (tested).
  templates.py: invite_email / reset_email / password_changed_email -> Email(subject, text,
  html); every value html.escape'd, times in UTC, disclaimer line, no case data or password.
  tests/email/ has no __init__.py on purpose (it would shadow the stdlib email package).
- Identity and permissions (ACC-04): every protected route has
  `dependencies=[Depends(require("<permission>"))]` (api/deps.py); a test walks every route
  (tests/api/test_permissions.py, via fastapi.routing.iter_route_contexts) and the guide's
  matrix. ROLE_PERMISSIONS in api/permissions.py (admin = reviewer + users/audit; viewer
  read-only). Routes ask for permissions, never roles. current_user (the only way in;
  the X-Reviewer-only demo mode and Settings.auth_source were removed in ACC-17): X-User-Id +
  X-Session-Version must match an active user (else 401 session_revoked), X-Reviewer must be
  its username (else 422); the role always from the database, never a header. 403 forbidden
  writes access.denied via accounts/audit.record (allow-listed detail keys per action; never
  passwords, tokens, notes, chat or document text); an audit failure is logged by type and
  never changes the response. Identity headers are read from the request, not declared, so
  the OpenAPI document does not change.
- Sign-in endpoints (ACC-05, api/routes/internal_auth.py): POST /internal/auth/login and
  /internal/auth/session, X-API-Key only (no current_user, no require(); the inventory test
  exempts /internal/*), called by the Next.js server, never forwarded by the browser proxy
  ("internal" is a refused first segment in frontend/lib/server/backend.ts). Login: ONE
  byte-identical 401 invalid_credentials for unknown, wrong password, invited, disabled,
  deleted and locked; exactly one password verify per attempt (dummy hash when none), in
  asyncio.to_thread; LOCKOUT_THRESHOLD (10) wrong in a row lock for LOCKOUT_MINUTES (15),
  a fresh count after a lock runs out; rate limit 10/minute keyed by X-Client-IP
  (limits.client_ip_key); bcrypt rehashed to Argon2id on success. Audit
  auth.login_failed {reason} names the target only when the account exists, never a typed
  unknown username; nothing logs passwords or usernames. Tests patch internal_auth._now.
- Accept invite (ACC-11; guide ch. 6), also in internal_auth.py: POST /internal/auth/invite/check
  {token} -> {username, display_name}; POST /internal/auth/invite/accept {token, password} ->
  204. ONE 400 invalid_token (same body) for unknown, used, expired, reset-purpose, replaced by a
  resend, or user no longer invited. Weak password: 422 weak_password with error.reason (the
  check_password rule; ApiError(reason=...)), nothing changed, the link still works. Accept hashes
  outside the transaction, then in ONE transaction marks the token used (WHERE used_at IS NULL
  and not expired) and activates the user (WHERE status = 'invited'), each must change one row
  or everything rolls back (a second parallel accept gets invalid_token); audit
  user.invite_accepted with the new user as actor. Never signs anyone in. limits.INVITE
  (10/minute per X-Client-IP, each route). The token is never logged; tests/api/test_invite.py.
- Forgot and reset password (ACC-12; guide ch. 7), also in internal_auth.py:
  POST /internal/auth/password/forgot {username_or_email} -> ALWAYS 202 with the same body. The
  lookup (email if it holds "@", else username), the new reset token (RESET_TTL_MINUTES, older
  reset tokens deleted), audit auth.password_reset_requested {ttl_minutes} (actor none, only on
  a match) and the email run in a BackgroundTask after the response, so the time is the same
  too; only an ACTIVE account WITH an email gets one. Limits: limits.FORGOT (5/hour per
  X-Client-IP) and FORGOT_PER_ACCOUNT_PER_HOUR (3), counted from the account's
  auth.password_reset_requested rows in the last hour (admin "Send reset link" counts too);
  over it nothing is sent and the answer is unchanged. A failure in the task is logged by
  exception type only. POST /password/reset/check {token} -> {username, display_name} and
  POST /password/reset {token, password} -> 204 work like invite check/accept (one 400
  invalid_token, 422 weak_password keeps the link) for a "reset" token of an ACTIVE user (a
  disabled or deleted account cannot reset); reset also raises session_version (every device
  signed out), clears failed_attempts and locked_until, sets password_changed_at, audits
  auth.password_reset_completed (actor = the user) and sends the "password changed" email in a
  BackgroundTask. limits.RESET (10/minute per X-Client-IP, each). Email helpers shared with
  the admin service: service/admin_users.send_quietly and account_link.
  tests/api/test_password_reset.py.
- Audit log (ACC-07; guide ch. 9). What is recorded, always through accounts/audit.record
  (allow-listed detail keys per action):
  - access.denied {permission, method, path}: every 403 (api/deps.require).
  - auth.login_succeeded, auth.login_failed {reason}, auth.locked {minutes}: sign-in (ACC-05).
  - user.imported / user.invited / user.created {role}, auth.password_reset_requested,
    user.unlocked: the accounts CLI (actor "system:cli", ACC-03).
  - auth.password_reset_requested {ttl_minutes} (forgot password, no actor; only when an
    account matched) and auth.password_reset_completed (actor = the user): ACC-12.
  - Case events (api/routes/_audit.record_case_event; actor = the caller, target = the case):
    case.created {source: sample|upload, documents: count for uploads} (POST /cases),
    case.run_started (POST runs, after the run lock is taken), case.decided {decision}
    (approval), case.chat_asked (POST chat), case.packet_downloaded (GET packet.pdf). Written
    only after the call succeeded; a write failure is logged by exception type and never
    changes the response.
  Never recorded: passwords, tokens or hashes, the API key, cookies, approval notes, chat
  questions or answers, document text, patient names (tests/api/test_audit.py scans every
  column for markers). GET /admin/audit (audit:read, admins only): from (inclusive) / to
  (exclusive; a time without a zone is UTC), actor (id or username), action, target (id or
  label), offset, limit (default 50, max 200); newest first; AuditEventList. No route
  changes or deletes a row.
- Admin users API (ACC-09; guide ch. 4-5): api/routes/admin_users.py is HTTP only, the rules
  are in service/admin_users.py (AdminError(status, code, message) -> ApiError). GET
  /admin/users (q, role, status repeatable, sort, order, offset, limit default 25 max 100;
  deleted only when status asks) and GET /admin/users/{id} need users:read; POST /admin/users
  (invite), /{id}/invite (resend: older invite tokens deleted), /role, /disable, /enable,
  /unlock, /password-reset (active only, older reset tokens deleted), /sign-out, /delete
  {confirm_username, exact, else 422 confirm_mismatch} need users:manage, limits.ADMIN
  (30/minute per admin). GET and POST only. Each change + its audit row in ONE transaction;
  email (get_email_sender) only after the commit, never raises: email_sent false and the
  admin copies the one-time invite_url / reset_url (Cache-Control: private, no-store).
  Checks in order: 404 user_not_found, 409 cannot_change_self (role, disable, delete,
  sign-out), 409 invalid_state (invited->active only by invite; active<->disabled; any->
  deleted, final), 409 last_admin (demote/disable/delete of the last active admin). Locking:
  role/disable/delete first lock all active admin rows (FOR UPDATE, id order), then the target;
  tests/api/test_admin_users.py races two demotions on Postgres. Role change, disable, delete
  and sign-out add 1 to session_version. Soft delete: status deleted, deleted_at/by, password
  hash and email emptied, every token deleted, username reserved for ever, approvals untouched;
  audit user.deleted {approvals: count by username}. AdminUser never carries a hash, token or
  session_version (a test scans every response). Audit actions: user.invited {role,
  ttl_hours}, user.invite_resent {ttl_hours}, user.role_changed {from, to}, user.disabled,
  user.enabled, user.unlocked, auth.password_reset_requested {ttl_minutes},
  auth.session_revoked {reason: "admin"}, user.deleted {approvals}.
- My account (ACC-13; guide ch. 10): api/routes/me.py, every route require("account:self")
  (viewer included) and acting ONLY on current_user (no id in any path; bodies forbid unknown
  fields, so user_id/role/username/email -> 422). 409 account_unavailable is only a guard now.
  GET /me -> Me (no hash, no session_version; last_login_ip from the newest
  auth.login_succeeded row). POST /me/profile {display_name, trimmed 1-100} -> Me, audit
  user.profile_updated {fields}. POST /me/password {current_password, new_password} -> 204: a
  locked account is refused (401 invalid_credentials) even with the right password; a wrong one
  goes through internal_auth.wrong_password (counts to the lockout, auth.login_failed {reason:
  wrong_current_password}); 422 weak_password {reason}; success sets the hash and
  password_changed_at, session_version + 1, clears failed_attempts, audits
  auth.password_changed and sends the "password changed" email in a BackgroundTask. POST
  /me/sign-out-everywhere -> 204, session_version + 1, auth.session_revoked {reason: "self"}.
  limits.ME (10/minute per person) on each POST. tests/api/test_me.py.
- Signed-in sessions (ACC-19; guide ch. 10): user_sessions (storage/accounts.py: id "ses_" + 32
  hex = the token's sid, user_id, session_version copied at sign-in, created_at, last_seen_at,
  ip, user_agent cut to 200, revoked_at; never the JWT or cookie). A successful
  /internal/auth/login opens a row in the same transaction (ip from X-Client-IP, user agent from
  X-Client-User-Agent, the browser's, sent by the Next.js server), deletes rows last seen over 30
  days ago and returns session_id. session_is_open = the user's, not revoked, and the user's
  current session_version (a bump ends every older row untouched). current_user refuses an
  X-Session-Id that is not open (401 session_revoked, at once); /internal/auth/session does the
  same for its optional session_id and sets last_seen_at. Tokens from before ACC-19 send no sid:
  version-only checks until they expire (12 h). GET /me/sessions -> UserSessionList (newest
  first; status active | expired (idle 8 h or 12 h old) | ended; current = this sid); POST
  /me/sessions/{session_id}/revoke -> 204 for one of MINE (idempotent; audit
  auth.session_revoked {reason: "one"} only when it changed), 404 session_not_found for another
  user's or an unknown id (same answer). Sign out everywhere also marks every row revoked.
  tests/api/test_me_sessions.py.
- The filesystem is read-only in production except /tmp. Caches go to Settings.cache_dir.
- Checkpoints: agents.graph.make_checkpointer() picks the saver from Settings.checkpointer
  (PRIORAUTH_CHECKPOINTER): auto = sync PostgresSaver (psycopg pool) when DATABASE_URL is
  set, else SqliteSaver under cache_dir; memory for unit tests (conftest) and one-off runs
  (CLI, e2e eval). All use the allow-list serializer (_serde); persistent ones run .setup()
  when built, so build one per process at startup. Not AsyncPostgresSaver: the graph runs
  synchronously in a worker thread.
- Tests: pytest, tests/fakes.py FakeGemini for LLM behaviour, tmp_path for files,
  pytest.importorskip for optional extras. New API tests go in tests/api/.
- Errors in the API: {"error": {"code": "...", "message": "..."}}; no stack traces in responses
  (api/errors.py; validation messages never echo the value sent).
- API (api/main.py create_app(settings, runtime)): every route but /health needs X-API-Key =
  BACKEND_API_KEY (unset = 503, never open); CORS only ALLOWED_ORIGINS; slowapi limits on
  POST routes (api/limits.py; never let slowapi read .env, see limits.env). The reviewer
  is the X-Reviewer header (set by the Next.js proxy from the login), never a body field.
  deps.Runtime = one graph + checkpointer + storage + db per process, built on first use.
  Runs stream SSE inside the request (routes/runs.py -> service/cases.run_events); one run
  per case via Database.claim_run (cases.status "running", 10 min lease) -> 409; approval
  takes the same lock. Routes call tracing.flush_traces() in finally. LangSmith feedback on
  the case's latest run (db.latest_run_id): approval sends "reviewer_decision" (1 approved,
  0 otherwise, note = comment) after the decision is saved; POST /feedback sends
  "user_feedback" (thumbs) and, if given, "correction". Always via
  routes/_feedback.send_feedback_safely: a failure is logged, never breaks the request. POST /chat works
  only at the approval gate (else 409), takes the same lock, answers with
  agents/reviewer.answer_reviewer (every sentence cites [F#] or [C#.#]; rules answer without
  a key) and logs both messages in reviewer_chat and the chat table. GET /cases/{id}/packet.pdf
  (P-35): save_packet renders packet.pdf (agents/packet_pdf.py, reportlab: letter with claims as
  footnotes, readiness checklist, source index, approval record, disclaimer drawn on every page,
  all case text escaped) and stores it with the other packet files; a render failure is logged
  and never blocks approval. The route (service/packet.py) serves the stored copy, or renders
  one in memory for a packet without it, never writing; 404 until approved. GET /evaluation/summary
  (P-36): service/evaluation.py grades the proposal metrics (METRICS: target, met / near = within
  5 points / not_met / not_measured) from reports/*.json summary blocks and risk.json model scores,
  plus rules vs rules + Gemini intake and e2e route misses; never gold.json or per-case rows.
  Optional LANGSMITH_COMPARE_URL (http(s) only) is passed through for the page's link.
  Dashboard (P-37): GET /cases takes route, risk, sort (updated|case|status|route|risk) and
  order. Route and risk live in checkpoints, so filtering or sorting on them reads every matching
  case and pages in Python. CaseSummary.member is masked by service/cases.mask_member_name
  ("J. D•••"); never send the full name in a list. GET /cases/kpis counts awaiting_review,
  missing_documents (route request_documents), high_risk and approved over every case.
  GET .../documents/{doc_id}/text?page=N (evidence viewer): the numbered lines intake
  cites (intake.tool.read_numbered), read once per document and cached in the document_text
  table (service/documents.py); DOCX has no pages (omit page). GET /cases/{id}/injection-flags
  (P-38): lines of every stored document that read like instructions to an automated system
  (safety/injection.py: deterministic patterns, never an LLM; service/injection.py reads the same
  cached lines via documents.document_pages; an unreadable file counts as `unread`, never fails
  the request). Detection only, for the review screen's warning: the defenses stay as they are. Tests: tests/api/support.py make_api (rules only, memory saver, case_001 oracle
  facts), httpx.AsyncClient driven by asyncio.run.
- Uploads (service/uploads.py, POST /cases): type by magic bytes only (PDF, DOCX, PNG, JPEG),
  <= 10 MB, 1-10 files, fetched only from *.blob.vercel-storage.com, all checked before any is
  stored, stored as random names (original name only in documents.original_name). Sample
  cases copy data/cases/<id>/documents/* only, to a new case id; never gold.json, sources.json,
  clean/ (tested).
