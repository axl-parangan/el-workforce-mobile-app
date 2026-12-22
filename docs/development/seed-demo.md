# Demo data for local testing: `seed_demo`

`python manage.py seed_demo --yes-local` (the code is in `backend/devtools/demo_seed.py`) fills a **local development database** with a set of
scenarios for manual testing, and prints where to find each one in the app (period, employee, job).

```
python manage.py seed_demo --yes-local                 # build it, print the guide
python manage.py seed_demo --yes-local --reset         # delete the demo data, then build it again
python manage.py seed_demo --yes-local --reset --no-seed   # only delete it
```

## Safety

- It refuses unless `DEBUG` is on, the database host is local (`localhost`, `127.0.0.1`, `::1`, or
  the docker-compose service `db`) **and** `--yes-local` is passed.
- It refuses when real attendance or a payroll run already exists from the start of the ended demo
  period on, because the demo payroll would take it over.
- Run a second time it says the data exists and changes nothing. `--reset` deletes **only** demo
  data: `DEMO-` jobs and clients, `demo-` users, and everything that belongs to them.
- Everything is created through the application's services, in America/Toronto time. The one
  exception is `--reset`: payroll history, sign-offs, client changes and invoices are append-only in
  the application, so removing them uses raw SQL deletes in foreign-key order. Invoice numbers used
  by deleted demo invoices are not reused (the numbering sequence is not rewound).

## Dates

The **ended** period is the pay period before the current one (anchored on 2026-11-22), and must
start on or after `PAYROLL_START_DATE`; otherwise the command stops and says when to run it again
(or to lower `PAYROLL_START_DATE`). The **current** period is the one containing today. When only
one period has ended since the start date, the ended period holds the payroll scenarios and the
invoices together: its run is **approved** (use *Reopen* to approve it yourself), and the
"prior-period" and "capped lunch" sessions land in the current period's preview. If today is the
first day of a pay period, the in-progress scenarios are skipped and the command says so.

## Logins

| Role | Email | Password |
| --- | --- | --- |
| Django admin (superuser) | `demo-root@example.com` | `Demo-root-2026` |
| Admin | `demo-admin@example.com` | `Demo-admin-2026` |
| Manager | `demo-manager@example.com` | `Demo-manager-2026` |
| Crew Leader | `demo-lead@example.com` | `Demo-lead-2026` |
| Employee | `demo-worker@example.com` | `Demo-worker-2026` |
| Everyone else | `demo-<name>@example.com` | `Demo-crew-2026` |

## Scenarios

Clients and jobs: a client that uses Client Managers (Jane Smith, Will Moodie), one that does not,
a client-pending job and an internal job.

Payroll: a normal day, unpaid lunch (30 minutes off), paid lunch, a day with travel; two sessions
on one day (the lunch comes off the one that finished the day); a capped lunch
(`lunch_not_fully_deducted`); an open session; a refused clock-out; a pending correction of each
kind (time, lunch, travel, Client Manager); an approved correction (the **Corrected** badge); a
session held back from the ended period and picked up as prior-period; warnings (travel over 3 h,
over 14 payable hours, a session over 16 h); an employee with no hourly rate
(`payroll_readiness` says NOT READY, for both periods).

Sign-off and invoices: job groups that are signed off, stale and not signed off; a "No Client
Manager" group on a client that uses them; an approved run with a draft invoice, an issued invoice
and a credited invoice with its credit note.

Users: one user who has not set a password, and one deactivated user. (They show as *Invited* and
*Deactivated* in Admin settings once user invitations are merged.)
