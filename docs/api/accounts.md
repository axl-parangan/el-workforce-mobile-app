# Accounts API (Admins only)

Base path: `/api/v1/accounts/`. Every endpoint needs
`Authorization: Bearer <access token>` **and the capability `accounts.manage_staff`** (Admins
only, [ADR 016](../decisions/016-user-invitations.md)). Managers, Crew Leaders and Employees get
**403** `permission_denied`.

Errors use the standard envelope ([README](README.md)). Sign-in itself is `POST auth/token/`.

## Endpoints

| Method | Path | Success | Errors |
| --- | --- | --- | --- |
| GET | `users/?search=` | 200 (paginated) | 401, 403 |
| POST | `users/` | 201 | 400 `validation_error`, `email_taken`, `employee_has_account`; 403 `role_not_assignable`; 502 `invite_email_failed` |
| POST | `users/{id}/resend-invite/` | 200 | 403, 404, 409 `invite_not_resendable`; 502 `invite_email_failed` |
| POST | `users/{id}/password-reset/` | 200 | 403, 404, 409 `password_reset_not_allowed`; 502 `invite_email_failed` |
| POST | `users/{id}/deactivate/` | 200 | 403 (`cannot_manage_own_account`, `role_not_manageable`), 404 |
| POST | `users/{id}/reactivate/` | 200 | 403, 404 |
| GET | `employees-without-login/?search=` | 200 (paginated) | 401, 403 |

## A user

```json
{"id": 12, "name": "Nova Crew", "email": "nova@example.com", "role": "worker",
 "employee_id": 31, "employee_number": null, "status": "invited",
 "last_invite_sent": "2026-12-22T10:15:00-05:00", "last_login": null}
```

- `status`: `invited` (no password yet, a usable invitation), `invite_expired` (no password and no
  usable invitation: resend), `active`, `deactivated`.
- `last_invite_sent` is when an invitation email last went out (null if it never did).
- The list is ordered by name, 25 per page; `search` matches name and email.

## `POST users/` (invite)

A new person: `{"email", "first_name", "last_name", "role", "hourly_rate", "employee_number"?}`.
An existing employee without a login: `{"email", "role", "employee_id"}`. Don't mix them.

- `role` is `manager`, `leadhand` or `worker`. `admin` is **403** `role_not_assignable`.
- The email is lowercased; a duplicate is **400** `email_taken`.
- The account, employee and invitation token are created together; the email is sent after the
  transaction commits.

**Response (201)** is the user plus the link, **for this caller only**:

```json
{"id": 12, "name": "Nova Crew", "email": "nova@example.com", "role": "worker", "...": "...",
 "invite_url": "https://workforce.example.com/account/set-password/<token>/",
 "expires_at": "2026-12-29T10:15:00-05:00", "email_sent": true}
```

`invite_url` appears in this response, in `resend-invite` and in `password-reset`, and **nowhere
else**: not in `GET users/`, not in the Django admin, not in logs. It can't be fetched again. The
raw token is never stored, only its SHA-256 hash. A resend revokes the earlier link.

**Email failure.** The account stays. The response is **502** `invite_email_failed` and the link is
in the details, so the Admin can share it or resend:

```json
{"error": {"code": "invite_email_failed", "message": "The account was created, but the email could not be sent. Share the invite link yourself, or resend.",
 "details": {"invite_url": "https://…/account/set-password/<token>/", "expires_at": "…"}}}
```

## Resend, reset, deactivate

- `resend-invite/`: only while the user has never set a password; otherwise **409**
  `invite_not_resendable`. Revokes the old link and issues a 7-day one.
- `password-reset/`: only for an active user who has a password; otherwise **409**
  `password_reset_not_allowed`. A 1-hour link. Using it also refuses the user's refresh tokens.
- `deactivate/`: the user can't sign in; access and refresh tokens stop working; unused links are
  revoked. You can't deactivate yourself, an Admin, or a superuser. `reactivate/` reverses it
  (links stay revoked: send a new one).

## The web page: `GET|POST /account/set-password/<token>/`

Not part of the JSON API. Server-rendered, no JavaScript, CSRF on, `Cache-Control: no-store`.

- A valid link shows a form (password twice). Django's password validators apply.
- An unknown, expired, used or revoked link, or one for a deactivated user, shows the same
  message: "This link is no longer valid. Ask your Admin for a new one." (HTTP 200).
- Success: "Your password is set. Open the EL WorkForce app and sign in with <email>." The user is
  not signed in.
- POSTs are throttled per IP (default 10 per 10 minutes, then 429). The token is never logged.
