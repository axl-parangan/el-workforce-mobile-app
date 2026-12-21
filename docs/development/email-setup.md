# Email setup: Amazon SES for invitations (ADR 016)

The backend sends invitation and password-reset emails through Amazon SES using Django's SMTP
backend. Nothing here needs a new dependency. Until SES is ready the Admin can share the invite
link shown after "Add user" (ADR 016, amendment A1).

## Before you start

- **Production will not start without `PUBLIC_BASE_URL`.** It is required (no default) because
  every invitation and reset link is built from it. Set it to the public HTTPS address of the
  backend.
- **Set `TRUST_X_FORWARDED_FOR=true` only when the backend runs behind a load balancer or proxy
  you control** that appends the client address to `X-Forwarded-For`. Without it the set-password
  throttle uses the connection address; behind a proxy that is the proxy's, so every visitor
  would share one throttle. Never set it when the backend is reachable directly: a client could
  then fake the header.

## Steps

1. **Pick the region** (for example `ca-central-1`) and open SES there. SES settings are per
   region.
2. **Verify the sending domain** (SES → Verified identities → Create identity → Domain). Add the
   DNS records SES gives you:
   - the three **DKIM** CNAME records (Easy DKIM);
   - an **SPF** TXT record on the domain, `v=spf1 include:amazonses.com ~all` (or add
     `include:amazonses.com` to your existing record);
   - optionally a custom **MAIL FROM** domain with its MX and SPF records, and a DMARC record.
   Wait until the identity shows **Verified** and DKIM **Successful**.
3. **Leave the sandbox.** A new SES account can only send to verified addresses. Request
   **production access** (SES → Account dashboard → Request production access) and say what the
   mail is: transactional invitations and password resets to employees of the company.
4. **Create SMTP credentials** (SES → SMTP settings → Create SMTP credentials). This creates an IAM
   user; copy the SMTP username and password once. They are not the AWS access keys. Store them in
   the secret store of the deployment, never in the repository.
5. **Set the environment variables** on the backend:

   ```
   EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
   EMAIL_HOST=email-smtp.<region>.amazonaws.com
   EMAIL_PORT=587
   EMAIL_USE_TLS=true
   EMAIL_HOST_USER=<SES SMTP username>
   EMAIL_HOST_PASSWORD=<SES SMTP password>
   DEFAULT_FROM_EMAIL=EL WorkForce <no-reply@your-verified-domain>
   PUBLIC_BASE_URL=https://<the public address of the backend>
   TRUST_X_FORWARDED_FOR=true   # only behind a load balancer you control
   ```

   `PUBLIC_BASE_URL` is required in production: it is the address the links point to, and the
   backend must be reachable there over HTTPS.
6. **Send a test invite.** While still in the sandbox, verify your own address in SES first. Sign
   in as an Admin, add a user with that address, and check that the email arrives (check spam),
   that the link opens the "Set your password" page on a phone, and that signing in on the app
   works afterwards. Then resend and confirm the first link no longer works.

## If the email does not arrive

- The app says the email could not be sent and offers the link (`email_sent: false`): share the
  link yourself and check the server log (`invitation email not sent`, with the error class, never the link).
- Sandbox: the recipient must be verified. Production: check the SES sending statistics and the
  suppression list.
- `SMTPAuthenticationError`: wrong SMTP credentials (they are not the AWS access keys).
- A timeout: the host or port is wrong, or outbound port 587 is blocked.
