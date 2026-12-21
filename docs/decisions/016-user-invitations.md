# ADR 016: User invitations

- Status: **Accepted (2026-12-22)**; backend in CP-14a, mobile screens in CP-14b.
- Builds on ADR 007 (identity), ADR 011 (roles and capabilities).

## Context

Accounts could only be created in code or in the Django admin, and an account had an unusable
password "until the password-set link is sent" (email was deferred). Admins need to bring people
into the app themselves, and Managers should not manage accounts at all.

## Decisions (confirmed by the product owner)

| # | Decision |
| --- | --- |
| U1 | **Only Admins invite users.** `accounts.manage_staff` is removed from Managers (Admins have it, and `accounts.manage_managers`). Admins can invite Managers, Crew Leaders and Employees. Admin accounts stay superuser-only. `manageable_roles` returns nothing for Managers. |
| U2 | Email goes through **Amazon SES** using Django's SMTP backend (no new dependency). Every setting comes from the environment (`EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`, `PUBLIC_BASE_URL`). The default backend is the console. No credential is committed. |
| U3 | The invitation link opens a **small web page served by the backend** to set the password. After that the user opens the app and signs in with email and password. No deep links, no auto sign-in. |
| U4 | A token is 32 random bytes (`secrets.token_urlsafe`). **Only its SHA-256 hash is stored** (`AccountToken`). It is single use, and expires after **7 days** (invitation) or **1 hour** (password reset). Issuing a new token of a purpose revokes the old; at most one usable token per (user, purpose) is enforced by a partial unique index. |
| U5 | The account, employee and token are created in **one transaction**; the email is sent **on commit**. A failed send is logged (never with the link) and is **not an HTTP error**: the response has `email_sent: false` (amendment A2). The account stays, and the invitation can be resent. |
| U6 | A resend is allowed only while the user has never set a password. A password reset is Admin-triggered, for active users who have a password; using it also refuses the user's refresh tokens. |
| U7 | Deactivating a user refuses their access and refresh tokens at once, and revokes their unused links (so reactivating cannot revive one). |
| U8 | The set-password page is throttled per IP (default 10 POSTs per 10 minutes), has CSRF on, applies Django's password validators, shows one generic message for every invalid link ("This link is no longer valid. Ask your Admin for a new one."), and never logs the token. |

## Amendment A1: the Admin can share the invitation link (SES is not set up yet)

The responses of `POST users/` and `POST users/{id}/resend-invite/` (and of a password reset)
include **`invite_url`** and **`expires_at`**, for the Admin who made the call only.

- The raw token is never stored (only its hash). It is not in `GET users/`, the Django admin or
  the logs, and **can't be fetched again**: to get a new link, resend (which revokes the old one).
- An email failure still returns the link (`email_sent: false`), so the Admin can share it instead.
- **Trade-off:** the Admin can see (and therefore use) the link before the user does. That is
  acceptable because an Admin who can create the account, and can send a password reset for it,
  already has that power. Links are single use and expire, so the user's own use of the link is
  what is exposed to risk, not the account's security afterwards.

## Amendment A2: a failed email is a normal answer

The first version answered a failed send with **502** `invite_email_failed`. That made a created
account look like a failure. Now `POST users/` always returns **201**, and `resend-invite/` and
`password-reset/` **200**, with `email_sent: true|false` plus `invite_url` and `expires_at`. The
failure is still logged. The error code was removed.

## Consequences

- `accounts.0003` adds `AccountToken` (a table only; no data changes).
- Emails and links work without SES in development: the console backend prints the email, and the
  API response carries the link.
- Reset links also end the user's refresh tokens, so a reset signs out other devices.
- The Admin cannot reset their own password through this flow (the service refuses to manage your
  own account); use the Django admin or another Admin.
- Behind a load balancer set `TRUST_X_FORWARDED_FOR=true` only when the last `X-Forwarded-For`
  entry comes from a proxy you control, otherwise every request shares one throttle bucket.
- The server's access logs (gunicorn, load balancer) record request paths, which contain the
  token. Treat those logs as sensitive and let them expire; a used or expired token is harmless.

## Not decided here

- Changing a user's role, self-service "forgot password", and deep links into the app.
