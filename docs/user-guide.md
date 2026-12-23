# User guide: your account

How to sign in, get back in when you forget your password, and look after your own account. The
last part is for administrators: inviting people, changing roles, closing accounts and reading the
audit log.

PriorAuth Intelligence prepares paperwork only. It does not diagnose, it does not decide medical
necessity, and it never sends anything to a payer. All data in it is synthetic.

The screenshots show made-up test accounts.

## Your role

Every account has one role. It decides what you can do.

| Role | You can |
|---|---|
| **Reviewer** | Create cases, run preparation, ask the chat, approve, reject or request changes, download packets. |
| **Viewer** | Read cases, packets and the evaluation. You cannot create, run, chat, give feedback or decide. |
| **Admin** | Everything a reviewer can, plus manage users and read the audit log. |

Only an administrator can change your role.

---

## Join: accept your invitation

You cannot sign up by yourself. An administrator invites you, and you get an email (or a link
from the administrator) titled "You are invited to PriorAuth Intelligence".

1. Open the link. It works **once**, for **72 hours**.
2. Check that the page greets you by name and shows your username.
3. Choose a password and type it twice:
   - **15 to 128 characters.** A few unrelated words work well, for example four words you can
     picture. Spaces are fine.
   - It must not contain your username or name, and must not be a common or leaked password. The
     page tells you which rule a password breaks.
   - A password manager is welcome; pasting works.
4. Click **Create account**. You land on the sign-in page with your username filled in.

"This invite link is not valid any more" means the link was used, expired or replaced. Ask your
administrator for a new one.

## Sign in

![The sign-in page](images/accounts/sign-in.png)

Type your username and password and click **Sign in**.

- If you see "Username or password is incorrect", check both and try again. The message is the
  same for every problem on purpose, so that strangers cannot learn which accounts exist.
- After **10 wrong passwords in a row** the account is locked for **15 minutes**. Wait, or ask an
  administrator to unlock it.
- "Your session has ended. Please sign in again." means you were signed out: after a password
  change, by "Sign out everywhere", or because an administrator changed your role or account. Sign
  in again.
- A session lasts at most 12 hours, then you sign in again.

## Forgot your password

![The forgot-password page](images/accounts/forgot-password.png)

1. On the sign-in page click **Forgot password?**
2. Type your username or email and send the form. The page always answers "If an account
   matches, we sent a link. It works for 30 minutes."
3. Open the link in the email within **30 minutes** and choose a new password (same rules as
   above).
4. You land on the sign-in page with "Your password was changed. Sign in with your new
   password." Every other device where you were signed in is signed out.

**No email on your account, or no email arrives?** Ask your administrator to send you a reset link.
They never see or choose your new password.

## My account

Open the menu with your name at the top right and choose **My account**.

![The My account page](images/accounts/my-account.png)

- **Profile:** change your **display name**, the name shown in the menu, on approvals and in the
  audit log. Your username, role and email are shown but can only be changed by an administrator.
- **Password:** type your current password and the new one twice, then **Change password**. You
  are signed out everywhere, this device included, and sign in again with the new password.
- **Sessions:** see when and from which address you last signed in. **Sign out everywhere** ends
  your session on every device. Use it after signing in on a shared or lost computer, then
  change your password.

If the last sign-in was not you, sign out everywhere, change your password and tell your
administrator.

---

## For administrators

The **Admin** group in the sidebar is visible to admins only. Every change you make is written to
the audit log. Dangerous actions ask you to confirm first and say what will happen.

### The users list

**Admin → Users** lists every account, 25 a page.

![Admin users list](images/accounts/admin-users.png)

- **Search** by name, username or email. Filter by **Role** and **Status** (deleted accounts
  appear only when the status filter includes them). Click a column heading to sort.
- Status shows as colour, icon and word: **Active**, **Invited** (with when the link expires),
  **Disabled**, **Deleted**.
- The **⋯** menu on each row offers the actions that fit that account. Click a name to open the
  user page.

### Invite someone

Click **Invite user**.

![The invite dialog](images/accounts/admin-invite-dialog.png)

1. Fill in **Display name**, **Username**, **Email** and **Role**. The username cannot be
   changed later and is shown on every approval the person makes.
2. Click **Send invite**. The next dialog shows the one-time link once, with a **Copy** button,
   and tells you whether the email was sent.
3. If the email was not sent, copy the link and send it to that person only, privately. It works
   once, for 72 hours.

Lost or expired link: open the user and click **New invite link**. Older links stop working.

### One user

Click a name in the list.

![A user's page](images/accounts/admin-user-detail.png)

- **Profile:** username, email, when the account was created, last sign-in, when the password
  last changed, failed sign-ins and whether the account is locked.
- **Access → Role:** choose a role and click **Save role**. The person is signed out and signs in
  again with the new role.
- **Actions:**

| Action | What it does |
|---|---|
| **Send password reset link** | Creates a 30-minute reset link, emails it and shows it to you once. You never see or set the password. |
| **Unlock** | Clears failed sign-ins and the 15-minute lock. Shown only when there is something to clear. |
| **Sign out everywhere** | Ends every session of this person at once. |
| **Disable** / **Enable** | Blocks the account and signs the person out; Enable lets them in again. Use this when they might come back. |
| **Delete account…** | Closes the account for good. You must type the username to confirm. |

- **Recent activity** shows this person's latest audit entries; **View all** opens the audit log
  filtered to them.

What the app does not let you do, with the message it shows:

- Demote, disable or delete the last active admin: "There must always be one active admin."
- Sign out, disable or delete your own account, or change your own role, here: these actions are
  not offered for you. Use **My account** to sign yourself out, and ask another admin for the
  rest.

### Deleting an account

Delete cannot be undone. The person is signed out everywhere and can never sign in again; their
password and email are removed. Their username stays reserved, and their past approvals are kept
and shown as "username (account closed)", so you can always see who approved a packet. If the
person returns, invite them with a new username. To block someone for a while, use **Disable**
instead.

### The audit log

**Admin → Audit log** is the app's permanent record: sign-ins, account changes and case actions
(created, run, decided, chat asked, packet downloaded). Entries cannot be edited or deleted, and
they never contain passwords, links, document text or chat text.

![The audit log](images/accounts/admin-audit.png)

- Filter by **From** and **To** dates, **Who**, **Action** and **Target**, then **Apply**. Newest
  first, 50 a page, times in your own time zone (named in the header).
- Click a row to see its details.
- **Export CSV** downloads the entries that match your filters (up to 10 000). The export itself is
  recorded.

Example: "Who disabled Carla, and when?" Set **Action** to "Disabled" and **Target** to her
username.

### When no admin can sign in

Someone with access to the database can unlock an admin, print a reset link or create a new admin
from the command line. See [the accounts runbook, section 8](runbooks/accounts.md#8--break-glass-no-admin-can-sign-in).
