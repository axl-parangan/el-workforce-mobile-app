# ADR 010: Clients are separate, view-only records (for now)

- Status: Accepted; future direction superseded by
  [ADR 012](012-client-billing.md) (2026-12-02)
- Date: 2026-11-06

## Context

The company does construction work for clients. Clients are not employees,
LeadHands or Admins. In the future, clients should be able to view pay
reports and other payroll-related information about their work.

## Decision

- `clients.Client` (name, active flag) is a **standalone table with no
  relationships** to jobs, users or payroll.
- It lives in its own `clients` app, because client access will grow into a
  separate domain.
- Clients have **no app access** in the initial version.

## Future direction (superseded)

> **Superseded by [ADR 012](012-client-billing.md) on 2026-12-02.**
>
> - Jobs gain a nullable `Job.client`. A client job without one is
>   "client-pending", and internal jobs have none.
> - Clients gain Client Managers.
> - Billing allocations and in-app, hours-only invoices are added.
> - Clients still have **no app access**. Client user accounts and
>   client-scoped reports are not planned for this milestone.
>
> The text below is kept for history.

Client access to payroll reports will need:

1. **A link between jobs and clients.** Most likely a nullable
   `Job.client` FK, so reports can be scoped to a client's jobs.
2. **Client user accounts.** This means a new `client` role on `User`, plus
   a link from those users to their `Client`. Client users must never gain
   employee capabilities.
3. **Read-only, client-scoped selectors and endpoints** for reports.
   Authorisation is enforced in the selectors, so a client sees only their
   own jobs.

Deciding now that clients are separate keeps this extension additive: new
nullable columns and a new role, with no change to existing tables.

## Consequences

- Clients can be maintained in the Django admin today, but they don't affect
  any other data.
- Questions to settle before building client access:
  - Can a job have one client or several? *(Answered in ADR 012: at most
    one; time can still be split between that client's Client Managers.)*
  - What exactly may a client see? Hours, costs, and individual worker names
    may be sensitive.
