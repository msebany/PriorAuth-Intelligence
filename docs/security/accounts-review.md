# Reviewer accounts: security review (ACC-16)

Scope: the reviewer-accounts work ACC-01 to ACC-15 (PRs #45 to #59), i.e. the diff
`817a2b6..f7279a2`, checked against the Reviewer Accounts Guide, chapter 14 (security checklist)
and chapter 3 (permission matrix). Reviewed on 2026-12-17 on branch `feat/acc-16-security-review`.

Each checklist line below names the tests that prove it. A line is **Done** only with evidence;
lines that can only be done during deployment are **Open (ACC-17)**.

Test paths: backend tests are under `tests/`, frontend unit tests (Vitest) sit next to their
source in `frontend/`, and the end-to-end specs against a real backend are in
`frontend/e2e/accounts/` (CI job `e2e-accounts`).

## Checklist

| # | Checklist line | Status | Evidence |
|---|---|---|---|
| 1 | Every FastAPI route has a permission dependency (route inventory test is green) | Done | `tests/api/test_permissions.py::test_every_route_but_health_needs_exactly_its_permission`, `::test_unknown_permission_is_a_programming_error`; `tests/api/test_auth.py::test_without_a_server_key_every_protected_route_is_refused` |
| 2 | Every row of the permission matrix is tested for allowed and refused roles | Done | `tests/api/test_permissions.py::test_role_permissions_match_the_guide`, `::test_matrix`, `::test_allowed_roles_really_get_data`; `tests/api/test_admin_users.py::test_reviewers_and_viewers_are_refused_and_nothing_changes`; `tests/api/test_audit.py::test_only_admins_read_the_audit_log`, `::test_only_admins_export`; `tests/api/test_me.py::test_every_role_reads_its_own_account`; e2e `roles.spec.ts` |
| 3 | `/api/uploads` refuses viewers; internal paths are refused by the proxy | Done (fixed here, finding F1) | `frontend/app/api/uploads/route.test.ts` "refuses role %s with 403 forbidden (no cases:create)" (viewer, unknown, none); `frontend/app/api/[...path]/route.test.ts` "refuses the path %j", including the encoded-separator cases added in this PR (`["internal/auth", "session"]`, `["internal%2Fauth", "session"]`, ...) |
| 4 | The role is never read from a request header; X-Role has no effect | Done | `tests/api/test_permissions.py::test_a_role_header_from_the_browser_changes_nothing`, `::test_the_role_comes_from_the_database_row`, `::test_a_role_change_applies_on_the_next_request`; `frontend/app/api/[...path]/route.test.ts` "adds the backend identity headers from the session and drops browser copies" |
| 5 | Passwords: Argon2id; bcrypt only for legacy, rehashed on sign-in; 15-128 characters; blocklist and breach check; no composition rules | Done | `tests/accounts/test_passwords.py::test_hash_is_argon2id_and_verifies`, `::test_legacy_bcrypt_verifies_and_asks_for_a_rehash`, `::test_exactly_the_minimum_length_passes_and_the_minimum_is_a_setting`, `::test_rules_and_reasons` (128 maximum, digits and symbols are not required), `::test_common_list_entry_long_enough_to_reach_the_check`, `::test_breached_password_is_refused`; `tests/api/test_internal_auth.py::test_a_bcrypt_user_is_rehashed_to_argon2_on_success`, `::test_a_wrong_password_never_rehashes`; `tests/accounts/test_pwned.py::test_breached_sends_only_the_prefix_with_padding` |
| 6 | Tokens: 32 random bytes, only SHA-256 stored, single use, 72 h / 30 min, in the URL fragment, `Referrer-Policy: no-referrer` on those pages | Done (header test added here) | `tests/accounts/test_tokens.py::test_new_token_is_long_url_safe_and_random`, `::test_hash_is_64_lower_case_hex_and_matches_the_token`; `tests/api/test_admin_users.py::test_invite_creates_an_invited_user_a_hashed_token_and_an_email` (hash stored, 72 h, `#t=`); `tests/api/test_password_reset.py::test_a_new_link_is_valid_for_30_minutes_and_replaces_the_older_one`, `::test_a_link_works_only_once`; `tests/api/test_invite.py::test_a_link_works_only_once`, `::test_two_accepts_at_once_cannot_both_win`; new `frontend/next.config.test.ts` "sends Referrer-Policy: no-referrer on %s" |
| 7 | Same message and similar timing for every sign-in failure; forgot password answers the same for every input | Done | `tests/api/test_internal_auth.py::test_every_failure_kind_returns_byte_identical_bodies`; `tests/accounts/test_passwords.py::test_no_usable_hash_checks_the_dummy_and_fails` (every attempt costs one Argon2 verify, so timing is similar by construction; there is no wall-clock test because it would be flaky); `tests/api/test_password_reset.py::test_forgot_answers_the_same_for_every_input_and_emails_only_a_valid_account`, `::test_a_failure_behind_forgot_never_changes_the_answer`; e2e `sign-in.spec.ts` "a wrong password and an unknown user get the same message" |
| 8 | Lockout after 10 failures for 15 minutes; per-address limits on sign-in, forgot, invite check and reset | Done | `tests/api/test_internal_auth.py::test_lockout_at_ten_and_release_after_fifteen_minutes`, `::test_rate_limit_is_ten_a_minute_per_client_address`; `tests/api/test_password_reset.py::test_forgot_is_limited_to_five_an_hour_per_address`, `::test_check_and_reset_are_limited_to_ten_a_minute_per_address`; `tests/api/test_invite.py::test_rate_limit_is_ten_a_minute_per_client_address`; e2e `sign-in.spec.ts` "10 wrong passwords lock the account until an admin unlocks it" |
| 9 | Session version bump on sign-out-everywhere, password change or reset, disable, delete, role change; old tokens refused on the next API call | Done | `tests/api/test_admin_users.py::test_session_version_bumps_and_old_sessions_end` (role, disable, delete, sign-out); `tests/api/test_me.py::test_sign_out_everywhere_raises_the_version`, `::test_change_password_sets_it_and_ends_every_session`, `::test_internal_session_check_refuses_the_old_version`; `tests/api/test_password_reset.py::test_reset_sets_the_password_ends_sessions_and_clears_the_lockout`; `tests/api/test_permissions.py::test_a_raised_session_version_ends_old_sessions`; e2e `disable.spec.ts`, `reset.spec.ts` |
| 10 | Old demo tokens rejected after the switch (no user id or version, so signed out) | Done (code); switch itself in ACC-17 | `frontend/lib/auth/session-token.test.ts` "ends a token with %s (e.g. from the demo sign-in)"; `tests/api/test_permissions.py::test_no_identity_headers_at_all_is_401`, `::test_bad_identity_headers_are_401` |
| 11 | AUTH_SECRET rotated | Open (ACC-17) | A deployment step (guide ch. 12). Rotating AUTH_SECRET also ends every demo-era cookie. |
| 12 | Last-admin and self rules hold, also under two parallel requests | Done | `tests/api/test_admin_users.py::test_the_last_active_admin_cannot_be_demoted_disabled_or_deleted`, `::test_a_disabled_admin_does_not_count_as_the_other_admin`, `::test_an_admin_cannot_act_on_themselves`, `::test_two_admins_demoting_each_other_at_once_cannot_both_win` (runs on Postgres when `PRIORAUTH_TEST_DATABASE_URL` is set); e2e `last-admin.spec.ts` |
| 13 | Audit log: append-only; no passwords, tokens, hashes, case text or notes (scan test) | Done (scan test added here) | New `tests/api/test_audit_scan.py::test_no_secret_from_any_account_flow_reaches_the_audit_log` (runs invite, resend, accept, wrong and right sign-in, forgot, reset, change password, admin reset link and sign-out, then scans all 11 rows for every password, raw token, token hash, password hash, link and email address); `tests/api/test_audit.py::test_no_note_or_chat_text_reaches_the_audit_log`, `::test_there_is_no_way_to_change_a_row`; `tests/accounts/test_audit.py::test_details_outside_the_allow_list_are_refused`. No `update(audit_events)` or `delete(audit_events)` exists in `src/`. |
| 14 | APP_BASE_URL from settings, never from the Host header | Done (test added here) | New `tests/api/test_base_url.py` (invite, resend, admin reset link and forgot password, each with forged `Host`, `X-Forwarded-Host`, `Forwarded`, `Origin` and `Referer`); `tests/accounts/test_cli.py::test_app_base_url_must_be_http` |
| 15 | `console` email mode refused outside `local` | Done | `tests/email/test_email_senders.py::test_console_refused_outside_local`, `::test_console_is_the_local_default_and_refused_when_forced_elsewhere`, `::test_off_is_the_default_outside_local` |
| 16 | DEMO_USERS removed from every Vercel environment | Open (ACC-17) | A deployment step. `frontend/lib/server/authorize.test.ts` "never checks DEMO_USERS" shows backend mode ignores it in the meantime. |
| 17 | The Streamlit screen is not deployed anywhere | Open (ACC-17 to confirm on Vercel) | In the repo: `Dockerfile.vercel` installs only the `server` extra (Streamlit lives in the `ui` extra) and starts only uvicorn; there is no `vercel.json` and no workflow that deploys Streamlit. The Vercel project list must be confirmed during ACC-17. |
| 18 | pip-audit and npm audit clean for the new packages (argon2-cffi, bcrypt) | Done (F2 fixed on 23 Dec 2026) | `pip-audit` on the locked requirements reports no known vulnerabilities (argon2-cffi 25.1.0, bcrypt 5.1.0). `npm audit` reports nothing for bcryptjs 3.0.3, and 0 vulnerabilities since F2 was fixed. |

## Other checks from the task

| Check | Result |
|---|---|
| No secret or token in logs | Every logging call in `accounts/`, `api/` and `email/` near password, token, email or link values logs only the exception type or HTTP status (`pwned.py:81`, `internal_auth.py:551`, `email/senders.py:80,99,142,148`). The one `print` (`senders.py:73`) is the console email sender, refused outside `local` (line 15). Backed by `tests/api/test_internal_auth.py::test_no_password_in_any_response_log_record_or_audit_row`, `tests/api/test_invite.py::test_no_token_or_password_in_any_response_log_record_or_audit_row`, `tests/api/test_password_reset.py::test_no_token_or_password_in_any_response_log_record_or_audit_row`, `tests/api/test_me.py::test_no_password_in_responses_logs_or_audit`, `tests/email/test_email_senders.py::test_no_sender_logs_address_link_or_body`, `tests/accounts/test_passwords.py::test_nothing_is_logged`. |
| No `NEXT_PUBLIC_` secrets | `npm run build` with sentinel `BACKEND_API_KEY` and `AUTH_SECRET`, then `npm run test:bundle`: "No server secrets in 125 browser-visible files". No `NEXT_PUBLIC_` variable is used in `app/`, `lib/`, `components/`, `auth.ts`, `proxy.ts` or `next.config.ts`. |
| `/security-review` on `817a2b6..HEAD` | One finding at confidence 8/10 or higher (F1, fixed here). The candidates examined and rejected are listed below. |

## Findings

### F1: the proxy could reach `/internal/*` through an encoded slash (Medium, fixed in this PR)

`backendPath()` (`frontend/lib/server/backend.ts`) refused a first segment equal to `internal`.
Next.js splits the URL on `/` before decoding, so `/api/internal%2Fauth/session` arrived as the
segment `internal/auth`. That passed the check and was sent on as `internal%2Fauth`, which uvicorn
decodes to `/internal/auth/session` before routing (`uvicorn/protocols/http/h11_impl.py:213`).

- **Impact:** any signed-in user, viewers included, could call the API-key-only `/internal/auth/*`
  endpoints through the proxy. For example, the session check returns a user's username, display
  name and role for a known user id.
- **Exposure today:** small. User ids are random, and the other internal flows are already public
  through server actions.
- **Why it matters anyway:** it broke the rule that the browser never reaches `/internal`.

**Fix:** a segment that holds `/`, `\` or `%` is refused with 404. Legitimate segments are only
generated case, user and document ids. The old test "encodes each segment, so a segment cannot add
path parts" expected `a/b` to be encoded and forwarded. It now checks `?` and `#` encoding, and
the `/` cases moved to the refusal list.

### F2: zod advisory through `@vercel/blob` (Low, fixed 23 Dec 2026)

`npm audit` reports 4 "high" entries, all from one advisory: GHSA-mrhx-c7xc-m3w5 (zod < 4.6.6 can
exhaust memory on oversized constrained collections). The path is `@vercel/blob 2.9.0 →
@vercel/oidc → @vercel/cli-config 0.3.1 → zod 4.1.11`. That zod copy is used by Vercel's OIDC
config loading, not to validate request bodies, and it is not part of the account packages.

- **Rating:** Low here, because untrusted input does not reach it.
- **Suggested fix** (`npm audit fix --force` would downgrade `@vercel/blob` to 2.4.0): an `overrides`
  entry `"@vercel/cli-config": { "zod": "^4.6.6" }`, or a newer `@vercel/blob` once one is released.
- **Fixed** (branch `chore/npm-audit`): `frontend/package.json` `overrides` gives
  `@vercel/cli-config` the app's own zod (`"zod": "$zod"`, 4.6.7, same major), so there is one
  copy. `npm audit`: 0 vulnerabilities; Vitest, lint, typecheck, build and test:bundle pass.
  Remove the override once `@vercel/cli-config` itself needs zod >= 4.6.6.

### Candidates examined and rejected by `/security-review`

- **Forged identity headers through the proxy** (X-User-Id, X-Session-Version, X-Reviewer, X-Role,
  X-Client-IP): only `accept` and `content-type` are forwarded from the browser.
- **Role trust:** FastAPI reads role, status and session version from the database, and
  `X-Reviewer` must match the row.
- **Reviewer or viewer calling admin, audit or `/me` routes on another user:** every route has
  `require()`, and `/me` uses only `current_user.id`.
- **Last-admin and self rules:** the active admin rows are locked `FOR UPDATE` in id order before
  the checks.
- **Token reuse or wrong purpose:** purpose, `used_at`, expiry and user status are checked. The
  consuming UPDATE is guarded and runs in one transaction with the user update.
- **Sign-in user enumeration:** the same 401 for every failure plus a dummy-hash verify; forgot
  password always answers 202.
- **Demo-era JWT under `AUTH_SOURCE=backend`:** refused (line 10).
- **Session update injection (`trigger: "update"`):** the client data is ignored.
- **Email HTML injection:** every value is escaped.
- **Reset-link host poisoning:** links use APP_BASE_URL (line 14).
- **CSV formula injection:** `safe_cell` prefixes `= + - @ \t \r`.
- **SQL injection in list filters:** bound parameters, and sort order comes from an allow-list.
- **Spoofable `x-forwarded-for` off Vercel:** affects only rate limiting and the IP stored in the
  audit log. Out of scope for this review.
- **callbackUrl handling:** unchanged by ACC-01 to ACC-15.

## Commands run

All commands were run in the worktree on top of `f7279a2`, with `PRIORAUTH_OFFLINE=1` and
`LANGSMITH_TRACING=false`.

| Command | Result |
|---|---|
| `python -m pytest -q` | 1659 passed, 51 skipped |
| `ruff check src tests` and `ruff format --check src tests` | clean |
| `npm run lint` | clean |
| `npm run typecheck` | clean |
| `npm test` | 57 files, 502 tests passed |
| `npm run build && npm run test:bundle` (sentinel secrets) | build OK; no server secrets in 125 browser-visible files |
| `uv export --frozen --all-extras --no-hashes --no-emit-project` then `uvx pip-audit -r req.txt --disable-pip --no-deps` | No known vulnerabilities found |
| `npm audit` | 4 high, all GHSA-mrhx-c7xc-m3w5 through `@vercel/blob` (F2; 0 after the fix) |
| `/security-review` on `git diff 817a2b6..HEAD` | F1 (fixed); no other finding at confidence 8/10 or higher |
