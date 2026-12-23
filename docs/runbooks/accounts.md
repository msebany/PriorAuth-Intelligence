# Runbook: reviewer accounts

How to look after reviewer accounts: invite people, help someone who is locked out, close an
account, get back in when no admin can sign in, and rotate the keys sign-in depends on. Each task
is laid out as **when → steps → check**.

- Screens, step by step with pictures: [docs/user-guide.md](../user-guide.md).
- Switching a deployment from the old `DEMO_USERS` sign-in: [accounts-switch.md](accounts-switch.md).
- Deploy, roll back, logs, other keys: [docs/runbook.md](../runbook.md).

This page names variables, never their values. Invite and reset links are secrets too: send each
one only to its person, never in a shared channel or ticket.

## Roles in one line each

| Role | May do |
|---|---|
| `admin` | Everything a reviewer can do, plus manage users and read the audit log. At least one active admin must always exist. |
| `reviewer` | Create cases, run preparation, ask the chat, approve, reject or request changes, download packets. |
| `viewer` | Read cases, packets and the evaluation. Cannot create, run, chat, give feedback or decide. |

The server checks the role on every request (`src/priorauth/api/permissions.py`). Hidden buttons
are a convenience, not the protection.

## Rules the app enforces

| Rule | What you see |
|---|---|
| There is always one active admin | Demote, disable or delete of the last admin: "There must always be one active admin." |
| An admin cannot sign out, disable or delete their own account, or change their own role, from the admin pages | Those actions are not offered on your own row. Use **My account** to sign yourself out; ask another admin for the rest. |
| Only some status changes are allowed | invited → active (by accepting the invite), active ⇄ disabled, anything → deleted (final). Otherwise: "This account's status does not allow that." |
| Role change, disable, delete and "Sign out everywhere" end every session of that person | Their next click gets "Your session has ended. Please sign in again." |

Every action below writes one row to the audit log (**Admin → Audit log**) with who, what, whom,
when and from which address.

---

## 1 · Invite a person

**When:** someone new joins the team.

1. **Admin → Users → Invite user.**
2. Fill in display name, username, email and role. The username can never change and is never
   reused, because approvals point to it. Pick it with care (for example `jsmith`).
3. **Send invite.** The dialog shows the one-time link once, with a **Copy** button, and says
   whether the email was sent.
4. If the email was not sent (`EMAIL_MODE=off`, or sending failed), copy the link and send it to
   the person yourself, privately.

The link works **once, for 72 hours** (`INVITE_TTL_HOURS`). The person opens it, chooses their own
password (15 to 128 characters) and then signs in. Nobody else, the admin included, ever sees the
password.

**Check:** the user shows as **Invited · expires in 3 days** in the list; after they accept,
**Active**, and the audit log shows "Accepted the invite".

### The link expired or got lost

Open the user (**Admin → Users →** the name) → **New invite link**. Every older link stops
working.

## 2 · Someone is locked out

**When:** after 10 wrong passwords in a row (`LOCKOUT_THRESHOLD`) an account is locked for 15
minutes (`LOCKOUT_MINUTES`). The person only sees the general message "Username or password is
incorrect"; the app never tells a stranger that an account exists or is locked.

1. Open the user. The profile's **Failed sign-ins** line shows the count and the lock.
2. Click **Unlock** (shown when there are failed sign-ins or a lock), or let the 15 minutes pass.

**Check:** the profile shows "0, not locked". If the person still cannot sign in, they may have
forgotten the password: go to section 3.

## 3 · Someone forgot their password

**When:** the person cannot remember the password.

- **They have an email on the account:** they click **Forgot password?** on the sign-in page and
  type their username or email. The emailed link works once, for 30 minutes
  (`RESET_TTL_MINUTES`).
- **No email on the account** (accounts imported from the old `DEMO_USERS` list have none), or the
  email does not arrive: open the user → **Send password reset link**. The dialog shows the link
  once; send it to the person privately.

The admin never sees or chooses the new password. After a reset, every session of the person ends
and they sign in again with the new password.

**Check:** the audit log shows "Password reset" for that user.

## 4 · Change what someone may do

Open the user → **Role** → choose → **Save role** → confirm. Their sessions end, and they sign in
again with the new role. You cannot change your own role.

## 5 · Block an account for a while (disable / enable)

**When:** someone is on leave, a laptop was lost, or you are not sure yet.

Open the user → **Disable** → confirm. They are signed out everywhere at once and cannot sign in.
**Enable** reverses it. Use Disable rather than Delete whenever the person might come back.

## 6 · Sign someone out on every device

**When:** a shared or lost computer, or suspicious activity.

Open the user → **Sign out everywhere** → confirm. Anyone can do the same for themselves on
**My account**. Then think about a password reset (section 3) too.

## 7 · Close an account for good (delete)

**When:** the person has left the team for good.

1. Open the user → **Delete account…**.
2. Read the dialog, type the username exactly, then click the red **Delete account**.

Delete cannot be undone. What it does:

- The person is signed out everywhere and can never sign in or reset a password again.
- Their password and email are removed; the email can be used for a new account.
- The username stays reserved for ever. Their approvals, packets and audit rows are kept and show
  as "username (account closed)", so "who approved this?" still has an answer.

If the person comes back, invite them again with a **new** username.

## 8 · Break-glass: no admin can sign in

**When:** every admin is locked out, forgot their password, or was disabled by mistake.

Needs someone with access to the database (`DATABASE_URL`). For a hosted database, put the value
in a temporary shell variable for these commands only, never in a file in the repo, then close
the shell.

```bash
# Clear the lock on an admin account (after 10 wrong passwords)
uv run python -m priorauth.accounts unlock --username <admin>

# Print a 30-minute password-reset link for an active admin
uv run python -m priorauth.accounts reset-link --username <admin>

# No usable admin at all: make a new one (prints a 72-hour set-password link)
uv run python -m priorauth.accounts create-admin --username <name> --display-name "<name>" [--email <address>]
#   or type the password instead (hidden, twice; never as an argument): add --password-prompt
```

With the local Docker stack, run them inside the api container:
`docker compose -f infra/docker-compose.yml exec api python -m priorauth.accounts <command> …`

Each command writes an audit row with the actor `system:cli`. It never prints a password or a
hash; the link it prints is a secret.

**Check:** the admin signs in; the audit log shows the `system:cli` row. Tell the team that
break-glass was used and why.

## 9 · Rotate the keys sign-in depends on

The exact steps (where to make the value, which projects, the order of redeploys, how to check)
are in [docs/runbook.md, section 3 · Rotate a key](../runbook.md#3--rotate-a-key). What people
notice:

| Secret | What reviewers notice |
|---|---|
| `AUTH_SECRET` (web) | Everyone is signed out once and signs in again with the same password. |
| `BACKEND_API_KEY` (web **and** api, same value) | Between the two redeploys sign-in and every action fail ("Sign-in is not available"). Redeploy both straight after each other. After the rotation nobody is signed out. |
| `RESEND_API_KEY` (api, with `EMAIL_MODE=resend`) | Invite and reset emails fail until redeployed. Admins can still copy links from the screen. |

Anyone who has `BACKEND_API_KEY` can act as any user, so rotate it at once if it may have leaked.

## Settings that shape accounts

Backend (`priorauth.config.Settings`; empty entries in `.env.example`):

| Variable | Default | Meaning |
|---|---|---|
| `APP_BASE_URL` | `http://localhost:3000` | Start of invite and reset links. Set it to the production URL; it is never taken from a request. |
| `INVITE_TTL_HOURS` / `RESET_TTL_MINUTES` | 72 / 30 | How long invite and reset links work. |
| `LOCKOUT_THRESHOLD` / `LOCKOUT_MINUTES` | 10 / 15 | Wrong passwords before a lock, and how long it lasts. |
| `PASSWORD_MIN_LENGTH` | 15 | Shortest allowed password (decision D1). |
| `PWNED_PASSWORDS` | `on` | Refuse passwords found in known breaches (always off with `PRIORAUTH_OFFLINE`). |
| `EMAIL_MODE` | `console` locally, else `off` | `off`, `console`, `outbox` or `resend`; see the README "Accounts" section. |
| `EMAIL_FROM`, `RESEND_API_KEY` | | Needed only for `EMAIL_MODE=resend`. |

Frontend (server-only; see `frontend/README.md`): `AUTH_SECRET`, `AUTH_SESSION_RECHECK_SECONDS`
(300), `AUTH_MAX_SESSION_HOURS` (12).
