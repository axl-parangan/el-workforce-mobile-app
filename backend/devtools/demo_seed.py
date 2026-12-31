"""Local demo data for manual testing (``python manage.py seed_demo``).

Everything is created through the application's own services, never by raw inserts, in
America/Toronto time, with dates relative to the pay periods (anchored on 2026-11-22) and on or
after ``PAYROLL_START_DATE``. All demo rows are named ``DEMO-...`` (jobs, clients) or
``demo-...@example.com`` (users), so ``reset`` can remove exactly them.

The one exception is ``reset``: payroll history, job sign-offs, client changes and invoices are
append-only through the application, so removing demo rows uses raw SQL deletes, in foreign-key
order. It is a development tool and it refuses to run anywhere but a local database.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import CommandError
from django.db import connection, models, transaction
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.services.accounts import create_account, update_account
from apps.billing.models import Invoice, InvoiceLine, InvoiceSessionClaim, InvoiceSource
from apps.billing.services import credit as credit_services
from apps.billing.services import drafts as draft_services
from apps.billing.services import issue as issue_services
from apps.clients.models import Client, ClientManager
from apps.clients.services.client_managers import create_client_manager
from apps.clients.services.clients import create_client
from apps.jobs.models import Job, JobAssignment, JobClientChange, JobNoteRevision
from apps.jobs.models import JobNote as AppJobNote
from apps.jobs.services import notes as note_services
from apps.jobs.services.assignments import assign_employees, end_assignment
from apps.jobs.services.jobs import create_job, designate_lead_hand
from apps.payroll.models import (
    JobPeriodSignOff,
    PayrollLine,
    PayrollRun,
    PayrollRunEvent,
    PayrollRunStatus,
)
from apps.payroll.services import runs as payroll_runs
from apps.payroll.services import signoffs as signoff_services
from apps.payroll.start_date import payroll_start_date
from apps.team_notes.models import JobNote
from apps.timekeeping.models import (
    AttendanceBatch,
    AttendanceBatchItem,
    AttendanceCorrection,
    TimePunch,
    WorkdayClosure,
    WorkSession,
    WorkSessionReview,
)
from apps.timekeeping.services import corrections as correction_services
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.workforce.models import Employee
from common.exceptions import ApplicationError
from common.pay_periods import PayPeriod, period_for
from common.timezones import company_timezone, work_date_for

EMAIL_PREFIX = "demo-"
NAME_PREFIX = "DEMO-"
EMAIL_DOMAIN = "example.com"
LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1", "db"}  # "db" is the docker-compose service

PASSWORDS = {
    "admin": "Demo-admin-2026",
    "manager": "Demo-manager-2026",
    "leadhand": "Demo-lead-2026",
    "worker": "Demo-worker-2026",
}
CREW_PASSWORD = "Demo-crew-2026"
ROOT_EMAIL = f"{EMAIL_PREFIX}root@{EMAIL_DOMAIN}"
ROOT_PASSWORD = "Demo-root-2026"


# --- Safety --------------------------------------------------------------------------------


def require_local_dev(*, yes_local: bool) -> None:
    """Refuse unless DEBUG is on, the database host is local and ``--yes-local`` was passed."""
    problems = []
    if not settings.DEBUG:
        problems.append("DEBUG is off (settings must be a development configuration)")
    host = (connection.settings_dict.get("HOST") or "").strip().lower()
    if host not in LOCAL_HOSTS:
        problems.append(f"the database host is {host!r}, not a local one")
    if not yes_local:
        problems.append("--yes-local was not passed")
    if problems:
        raise CommandError("Refusing to run seed_demo: " + "; ".join(problems) + ".")


# --- Reset -----------------------------------------------------------------------------------


def _demo():
    users = User.objects.filter(email__startswith=EMAIL_PREFIX)
    employees = Employee.objects.filter(user__in=users)
    jobs = Job.objects.filter(job_number__startswith=NAME_PREFIX)
    clients = Client.objects.filter(name__startswith=NAME_PREFIX)
    sessions = WorkSession.objects.filter(
        models.Q(assignment__job__in=jobs) | models.Q(assignment__employee__in=employees)
    )
    return users, employees, jobs, clients, sessions


def has_demo_data() -> bool:
    users, _, jobs, clients, _ = _demo()
    return users.exists() or jobs.exists() or clients.exists()


def reset_demo_data() -> dict[str, int]:
    """Delete exactly the demo data and nothing else. Returns the number of users, jobs and
    clients removed. Append-only history (payroll events, sign-offs, client changes, invoices)
    is removed with raw deletes, in foreign-key order."""
    users, employees, jobs, clients, sessions = _demo()
    counts = {"users": users.count(), "jobs": jobs.count(), "clients": clients.count()}

    def raw(queryset) -> None:
        models.QuerySet._raw_delete(queryset, queryset.db)

    with transaction.atomic():
        invoices = Invoice.objects.filter(client__in=clients)
        raw(InvoiceSessionClaim.objects.filter(invoice__in=invoices))
        raw(InvoiceLine.objects.filter(invoice__in=invoices))
        raw(InvoiceSource.objects.filter(invoice__in=invoices))
        raw(invoices)
        raw(JobPeriodSignOff.objects.filter(job__in=jobs))
        raw(PayrollLine.objects.filter(session__in=sessions))
        orphan_runs = PayrollRun.objects.filter(created_by__in=users, lines__isnull=True)
        raw(PayrollRunEvent.objects.filter(run__in=orphan_runs))
        raw(orphan_runs)
        raw(AttendanceCorrection.objects.filter(session__in=sessions))
        raw(WorkSessionReview.objects.filter(session__in=sessions))
        raw(TimePunch.objects.filter(session__in=sessions))
        raw(WorkdayClosure.objects.filter(employee__in=employees))
        raw(sessions)
        items = AttendanceBatchItem.objects.filter(
            models.Q(batch__job__in=jobs) | models.Q(employee__in=employees)
        )
        raw(items)
        raw(AttendanceBatch.objects.filter(job__in=jobs, items__isnull=True))
        raw(JobClientChange.objects.filter(job__in=jobs))
        raw(JobNoteRevision.objects.filter(note__job__in=jobs))
        raw(AppJobNote.objects.filter(job__in=jobs))
        raw(JobNote.objects.filter(job__in=jobs))
        raw(JobAssignment.objects.filter(models.Q(job__in=jobs) | models.Q(employee__in=employees)))
        raw(jobs)
        raw(ClientManager.objects.filter(client__in=clients))
        raw(clients)
        raw(employees)
        users.delete()  # cascades tokens and JWT bookkeeping
    return counts


# --- Seeding ---------------------------------------------------------------------------------


@dataclass
class Scenario:
    title: str
    where: str


@dataclass
class Seeded:
    scenarios: list[Scenario] = field(default_factory=list)
    logins: list[tuple[str, str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    periods: dict[str, PayPeriod] = field(default_factory=dict)


class DemoSeeder:
    def __init__(self, write=lambda text: None, *, today: date | None = None) -> None:
        self.write = write
        self.tz = company_timezone()
        self.today = today or work_date_for(timezone.now())
        self.out = Seeded()
        self.root: User | None = None
        self.admin: User | None = None
        self.manager: User | None = None
        self.people: dict[str, Employee] = {}

    # -- small helpers -------------------------------------------------------------------

    def at(self, day: date, hhmm: str) -> datetime:
        hours, minutes = map(int, hhmm.split(":"))
        return datetime.combine(day, time(hours, minutes), tzinfo=self.tz)

    def note(self, text: str) -> None:
        self.out.notes.append(text)

    def scenario(self, title: str, where: str) -> None:
        self.out.scenarios.append(Scenario(title, where))

    def attempt(self, label: str, action) -> bool:
        """Run one scenario step; a refusal is reported and the rest of the seed carries on."""
        try:
            action()
        except (ApplicationError, ValueError) as error:
            self.note(f"SKIPPED {label}: {getattr(error, 'message', error)}")
            return False
        return True

    def punch(self, employee, job, action, when, **extra):
        return record_attendance(
            actor=employee.user,
            event=AttendanceEvent(
                event_id=uuid.uuid4(), action_type=action, job=job, captured_at=when, **extra
            ),
        )

    def work(
        self, employee, job, day, start, end=None, *, lunch=None, travel=None, manager=None
    ) -> WorkSession:
        """A session by clock-in and (optionally) clock-out punches. ``lunch`` finishes the
        workday with that lunch; ``manager`` is the Client Manager chosen at clock-in."""
        self.punch(
            employee,
            job,
            "clock_in",
            self.at(day, start),
            client_manager_id=manager.pk if manager else None,
        )
        if end is not None:
            self.punch(
                employee,
                job,
                "clock_out",
                self.at(day, end),
                finish_workday=lunch is not None,
                lunch=lunch,
                travel_minutes=travel,
            )
        return (
            WorkSession.objects.filter(assignment__employee=employee, assignment__job=job)
            .order_by("-id")
            .first()
        )

    # -- accounts --------------------------------------------------------------------------

    def person(self, slug, first, last, role, rate, *, password, number=None) -> Employee:
        user = create_account(
            actor=self.root,
            email=f"{EMAIL_PREFIX}{slug}@{EMAIL_DOMAIN}",
            role=role,
            first_name=first,
            last_name=last,
            employee_name=f"{first} {last}",
            hourly_rate=Decimal(rate),
            employee_number=number,
        )
        if password:  # a known password; None leaves the account without one (never signed in)
            user.set_password(password)
            user.save(update_fields=["password"])
        employee = Employee.objects.get(user=user)
        self.people[slug] = employee
        return employee

    def build_accounts(self) -> None:
        self.root = User.objects.create_superuser(email=ROOT_EMAIL, password=ROOT_PASSWORD)
        self.out.logins.append(("Django admin (superuser)", ROOT_EMAIL, ROOT_PASSWORD))
        admin = self.person("admin", "Alice", "Admin", "admin", "40", password=PASSWORDS["admin"])
        manager = self.person(
            "manager", "Max", "Manager", "manager", "35", password=PASSWORDS["manager"]
        )
        self.person("lead", "Lee", "Lead", "leadhand", "30", password=PASSWORDS["leadhand"])
        self.person(
            "worker",
            "Wendy",
            "Worker",
            "worker",
            "25",
            password=PASSWORDS["worker"],
            number="D-001",
        )
        self.admin, self.manager = admin.user, manager.user
        for label, role, slug in (
            ("Admin", "admin", "admin"),
            ("Manager", "manager", "manager"),
            ("Crew Leader", "leadhand", "lead"),
            ("Employee", "worker", "worker"),
        ):
            self.out.logins.append((label, f"{EMAIL_PREFIX}{slug}@{EMAIL_DOMAIN}", PASSWORDS[role]))
        self.out.logins.append(
            ("Crew (everyone below)", f"{EMAIL_PREFIX}<name>@{EMAIL_DOMAIN}", CREW_PASSWORD)
        )

    def crew(self, slug, first, last, rate="25") -> Employee:
        return self.person(slug, first, last, "worker", rate, password=CREW_PASSWORD)

    # -- clients and jobs ------------------------------------------------------------------

    def build_clients_and_jobs(self) -> None:
        m = self.manager
        self.acme = create_client(actor=m, name="DEMO-Acme Construction", uses_client_managers=True)
        self.jane = create_client_manager(
            actor=m, client=self.acme, name="Jane Smith"
        ).client_manager
        self.will = create_client_manager(
            actor=m, client=self.acme, name="Will Moodie"
        ).client_manager
        self.beta = create_client(actor=m, name="DEMO-Beta Builders")

        def job(number, name, client=None, kind="client", site=""):
            data = {
                "job_number": f"{NAME_PREFIX}{number}",
                "name": name,
                "kind": kind,
                "site": site,
            }
            data["client_id"] = client.pk if client else None
            if kind == "internal":
                data.pop("client_id")
            return create_job(actor=m, data=data)

        self.x1 = job("X1", "Acme warehouse fit-out", self.acme, site="Tower A")
        self.x2 = job("X2", "Acme parking garage", self.acme, site="Level P2")
        self.y1 = job("Y1", "Beta office block", self.beta, site="Block 1")
        self.y2 = job("Y2", "Beta lobby", self.beta, site="Lobby")
        self.y3 = job("Y3", "Beta roof", self.beta, site="Roof")
        self.pending = job("PENDING", "Unclassified renovation", None)
        self.internal = job("INTERNAL", "Office and yard", None, kind="internal")
        self.scenario(
            "Clients: one that uses Client Managers (Jane Smith, Will Moodie), one that does not",
            "Clients → DEMO-Acme Construction / DEMO-Beta Builders",
        )
        self.scenario(
            "A client-pending job and an internal job",
            "Jobs → DEMO-PENDING (Jobs to classify); DEMO-INTERNAL (Kind: Internal job)",
        )

    def assign(self, job, *slugs) -> None:
        assign_employees(actor=self.manager, job=job, employees=[self.people[s] for s in slugs])

    # -- periods ---------------------------------------------------------------------------

    def choose_periods(self) -> tuple[PayPeriod, PayPeriod]:
        current = period_for(self.today)
        ready = current.previous()
        if ready.start < payroll_start_date():
            raise CommandError(
                f"No pay period has ended on or after PAYROLL_START_DATE ({payroll_start_date()}) "
                f"yet (today is {self.today}). Run seed_demo again after {current.start} "
                "or lower PAYROLL_START_DATE in .env."
            )
        self.out.periods = {"ended": ready, "current": current}
        return ready, current

    def guard_real_data(self, ready: PayPeriod) -> None:
        """The demo draft run takes every eligible session of the period, so real attendance
        (or a real run) in these periods would be swept into it. Refuse instead."""
        real_sessions = WorkSession.objects.filter(work_date__gte=ready.start).exclude(
            assignment__employee__user__email__startswith=EMAIL_PREFIX
        )
        real_runs = PayrollRun.objects.filter(period_start__gte=ready.start).exclude(
            status=PayrollRunStatus.CANCELLED
        )
        if real_sessions.exists() or real_runs.exists():
            raise CommandError(
                f"Refusing to seed: there is real attendance or a payroll run from {ready.start} "
                "on. The demo payroll would take it over. Use a database without it."
            )

    # -- payroll scenarios: the ended period -----------------------------------------------

    def build_ended_period(self, p: PayPeriod) -> None:
        d = lambda k: p.start + timedelta(days=k)  # noqa: E731
        ana = self.people["worker"]
        ben, cleo, dev = (
            self.crew(s, n, "Crew") for s, n in (("ben", "Ben"), ("cleo", "Cleo"), ("dev", "Dev"))
        )
        eli = self.crew("eli", "Eli", "NoRate", rate="0")
        gus, hana, ivy, jay, _kai = (
            self.crew(s, n, "Crew")
            for s, n in (
                ("gus", "Gus"),
                ("hana", "Hana"),
                ("ivy", "Ivy"),
                ("jay", "Jay"),
                ("kai", "Kai"),
            )
        )
        lead = self.people["lead"]
        self.assign(self.x1, "worker", "ben", "lead")
        self.assign(self.x2, "kai")
        self.assign(self.y1, "cleo", "dev", "eli", "gus", "hana")
        self.assign(self.y2, "ivy")
        self.assign(self.y3, "jay")
        designate_lead_hand(actor=self.manager, job=self.x1, employee=lead)
        jane, will = self.jane, self.will
        where = f"Payroll → period {p.start} to {p.end}"

        # Normal day, unpaid lunch, paid lunch, travel (Ana = demo-worker, Jane's jobs).
        self.work(ana, self.x1, d(1), "08:00", "16:30", lunch="unpaid", manager=jane)
        self.work(ana, self.x1, d(2), "08:00", "16:00", lunch="paid", manager=jane)
        self.work(ana, self.x1, d(3), "07:00", "15:00", lunch="unpaid", travel=45, manager=jane)
        self.scenario(
            "Normal day with unpaid lunch (30 min off), a paid-lunch day, a day with 45 min travel",
            f"{where}; employee Wendy Worker (demo-worker); job DEMO-X1; "
            f"days {d(1)}, {d(2)}, {d(3)}",
        )
        # Two sessions on one day: the lunch comes off the session that finished the day.
        self.work(ben, self.x1, d(1), "07:00", "11:00", manager=will)
        self.work(ben, self.x1, d(1), "12:00", "16:00", lunch="unpaid", manager=will)
        self.scenario(
            "Two sessions on one day: the lunch comes off the one that finished the day",
            f"{where}; employee Ben Crew; job DEMO-X1; day {d(1)} (By day → sessions)",
        )
        # An approved correction ("Corrected" badge).
        short = self.work(cleo, self.y1, d(2), "08:00", "12:00", lunch="unpaid")
        correction = correction_services.request_correction(
            actor=cleo.user,
            session_id=short.pk,
            kind="clock_out",
            requested_time=self.at(d(2), "13:00"),
            reason="I forgot to clock out on time.",
        )
        correction_services.approve_correction(
            actor=self.manager,
            correction_id=correction.pk,
            decision_note="Confirmed with the lead.",
        )
        self.scenario(
            "An approved correction: the session shows the Corrected badge",
            f"{where} (By day → sessions); employee Cleo Crew; job DEMO-Y1; day {d(2)}",
        )
        # Warnings: travel > 3 h, payable > 14 h, one session over 16 h.
        self.work(dev, self.y1, d(3), "08:00", "16:00", lunch="unpaid", travel=240)
        self.work(dev, self.y1, d(4), "06:00", "21:00", lunch="unpaid")
        self.work(dev, self.y1, d(5), "05:00", "22:00", lunch="unpaid")
        self.scenario(
            "Warnings: travel over 3 h, over 14 payable hours, a session over 16 h",
            f"{where} (Warnings); employee Dev Crew; job DEMO-Y1; days {d(3)}, {d(4)}, {d(5)}",
        )
        # No hourly rate: held back, and readiness says NOT READY.
        self.work(eli, self.y1, d(1), "08:00", "16:00", lunch="unpaid")
        self.scenario(
            "An employee with no hourly rate: held back; payroll_readiness says NOT READY",
            f"{where} (Held back); employee Eli NoRate; run: manage.py payroll_readiness "
            f"--period-start {p.start}",
        )
        # Sign-off groups.
        self.work(self.crew_get("kai"), self.x2, d(1), "08:00", "16:00", lunch="unpaid")
        self.work(ivy, self.y2, d(1), "08:00", "12:00", lunch="unpaid")
        self.work(jay, self.y3, d(1), "08:00", "12:00", lunch="unpaid")
        # Sessions that stay open or are completed after the run is approved.
        self.work(gus, self.y1, d(2), "08:00", "13:00")  # no lunch yet: S1 of the capped day
        self.hana_open = self.work(hana, self.y1, d(3), "08:00")  # open: holds the day back
        self.gus, self.hana, self.eli = gus, hana, eli
        self.p_days = d

        self.sign_off_groups(p)

    def crew_get(self, slug) -> Employee:
        return self.people[slug]

    def sign_off_groups(self, p: PayPeriod) -> None:
        a = self.admin
        where = f"Payroll → period {p.start} → By job (sign-off badges)"
        self.attempt(
            "job sign-offs",
            lambda: [
                signoff_services.sign_off(self.x1, self.jane, p, a),
                signoff_services.sign_off(self.x1, self.will, p, a),
                signoff_services.sign_off(self.y1, None, p, a),
                signoff_services.sign_off(self.y2, None, p, a),
            ],
        )
        # Y2 changes after its sign-off: stale. Y3 is never signed off. X2 has no Client Manager.
        self.work(self.people["ivy"], self.y2, self.p_days(2), "08:00", "12:00", lunch="unpaid")
        self.scenario(
            "Job groups: signed off (X1 with Jane, X1 with Will, Y1), stale (Y2: a session was "
            "added after sign-off), not signed off (Y3)",
            f"{where}; jobs DEMO-X1, DEMO-Y1, DEMO-Y2, DEMO-Y3",
        )
        self.scenario(
            'A "No Client Manager" group on a client that uses Client Managers',
            f"{where}; job DEMO-X2 (Kai Crew clocked in without choosing a manager)",
        )

    # -- the run, late work, invoices ------------------------------------------------------

    def build_run_and_invoices(self, p: PayPeriod) -> None:
        d = self.p_days
        run = payroll_runs.create_draft(p, self.manager)
        approved = self.attempt(
            "approving the run", lambda: payroll_runs.approve(run, self.manager)
        )
        where = f"Payroll → period {p.start} to {p.end}"

        # After approval: the late sessions go to the next run as prior-period lines.
        self.work(self.gus, self.y1, d(2), "14:00", "14:20", lunch="unpaid")
        self.scenario(
            "A short day where the lunch is capped (lunch_not_fully_deducted)",
            f"Payroll → current period preview (Earlier period, Warnings); employee Gus Crew; "
            f"job DEMO-Y1; day {d(2)}: 5 h were paid in the {p.start} run without lunch",
        )

        def close_open_session():
            correction_services.direct_correction(
                actor=self.manager,
                session_id=self.hana_open.pk,
                kind="close_open_session",
                requested_time=self.at(d(3), "16:00"),
                reason="Forgot to clock out; confirmed with the crew leader.",
            )

        self.attempt("closing Hana's open session after approval", close_open_session)
        self.scenario(
            "A session held back from the earlier period and picked up as prior-period",
            f"Payroll → current period preview (Earlier period badge); employee Hana Crew; "
            f"job DEMO-Y1; day {d(3)} (open session closed after the {p.start} run)",
        )
        self.scenario(
            "A payroll run ready to approve" if not approved else "An approved payroll run",
            f"{where} (the run is Approved: Reopen it to approve it again)"
            if approved
            else f"{where} (a Draft run)",
        )
        if approved:
            self.build_invoices(p)

    def build_invoices(self, p: PayPeriod) -> None:
        a = self.admin
        where = f"Invoicing → period {p.start}"

        def build(client, manager):
            return draft_services.build_draft(client, manager, p, a).invoice

        def issue_and_credit():
            jane_invoice = build(self.acme, self.jane)
            issue_services.issue(jane_invoice, a)
            will_invoice = build(self.acme, self.will)
            issue_services.issue(will_invoice, a)
            credit_services.credit(will_invoice, "Billed in error: demo credit note.", a)

        self.attempt("issued and credited invoices", issue_and_credit)
        self.attempt("the draft invoice", lambda: build(self.beta, None))
        self.scenario(
            "An approved run with a draft, an issued and a credited invoice (with its credit note)",
            f"{where}: DEMO-Beta Builders draft; DEMO-Acme Construction with Jane Smith issued; "
            "with Will Moodie issued then credited (credit note CRN-…)",
        )

    # -- the current period ----------------------------------------------------------------

    def build_current_period(self, c: PayPeriod) -> None:
        yesterday = self.today - timedelta(days=1)
        if yesterday < c.start:
            self.note(
                f"SKIPPED the in-progress period: it starts today ({c.start}), so there is "
                "nothing to have happened yet. Run seed_demo again tomorrow."
            )
            return
        day = yesterday
        lia, mo, ned, oz, pam, quinn, rae = (
            self.crew(s, n, "Crew")
            for s, n in (
                ("lia", "Lia"),
                ("mo", "Mo"),
                ("ned", "Ned"),
                ("oz", "Oz"),
                ("pam", "Pam"),
                ("quinn", "Quinn"),
                ("rae", "Rae"),
            )
        )
        self.assign(self.y1, "lia", "ned", "oz", "pam", "quinn")
        self.assign(self.x1, "mo", "rae")
        where = f"Payroll → period {c.start} to {c.end} (in progress)"
        self.work(lia, self.y1, day, "08:00", "16:00", lunch="unpaid")
        self.work(self.eli, self.y1, day, "09:00", "15:00", lunch="unpaid")
        self.work(mo, self.x1, day, "08:00", manager=self.jane)
        self.scenario(
            "An open session: holds the day back",
            f"{where} (Held back); employee Mo Crew; job DEMO-X1; day {day}",
        )
        self.punch(ned, self.y1, "clock_in", self.at(day, "08:00"))
        self.punch(ned, self.y1, "clock_out", self.at(day, "07:00"))  # before the clock-in: refused
        self.punch(
            ned, self.y1, "clock_out", self.at(day, "16:00"), finish_workday=True, lunch="unpaid"
        )
        self.scenario(
            "A refused clock-out (then a valid one): the day is held back until it is reviewed",
            f"{where} (Held back); employee Ned Crew; job DEMO-Y1; day {day}",
        )
        # One pending correction of each kind.
        sess = self.work(oz, self.y1, day, "08:00", "12:00", lunch="unpaid")
        correction_services.request_correction(
            actor=oz.user,
            session_id=sess.pk,
            kind="clock_out",
            requested_time=self.at(day, "13:00"),
            reason="I worked until 13:00.",
        )
        self.work(pam, self.y1, day, "08:00", "16:00", lunch="paid")
        correction_services.request_day_lunch_correction(
            actor=pam.user,
            work_date=day,
            requested_lunch="unpaid",
            reason="I did take the lunch break.",
        )
        sess = self.work(quinn, self.y1, day, "08:00", "16:00", lunch="unpaid")
        correction_services.request_correction(
            actor=quinn.user,
            session_id=sess.pk,
            kind="clock_out",
            requested_time=self.at(day, "16:00"),
            travel_minutes=45,
            reason="I forgot to enter my travel time.",
        )
        sess = self.work(rae, self.x1, day, "08:00", "16:00", lunch="unpaid", manager=self.jane)
        correction_services.request_correction(
            actor=rae.user,
            session_id=sess.pk,
            kind="client_manager",
            requested_client_manager_id=self.will.pk,
            reason="I worked for Will today.",
        )
        for kind, who in (
            ("time", "Oz Crew (clock-out to 13:00)"),
            ("lunch", "Pam Crew (paid → unpaid)"),
            ("travel", "Quinn Crew (+45 min travel)"),
            ("Client Manager", "Rae Crew (Jane → Will, DEMO-X1)"),
        ):
            self.scenario(
                f"A pending {kind} correction",
                f"Attendance → Corrections (as demo-manager); {who}; day {day}",
            )
        self.scenario(
            "Readiness for the in-progress period says NOT READY (open session, pending "
            "corrections, refused clock-out, no hourly rate)",
            f"manage.py payroll_readiness --period-start {c.start}",
        )

    # -- notes -----------------------------------------------------------------------------

    def build_notes(self) -> None:
        """Job notes (ADR 017) on DEMO-X1: plain, edited, and one by someone no longer assigned."""
        wendy, lee = self.people["worker"], self.people["lead"]
        ex = self.crew("exassignee", "Ex", "Assignee")
        self.assign(self.x1, "exassignee")
        job = self.x1
        add = note_services.add_note
        add(actor=wendy.user, job=job, text="Gate code is 4411. Park on the north side.")
        edited = add(actor=lee.user, job=job, text="Concrete pour Friday 7am.\nBring boots.")
        note_services.edit_note(
            actor=wendy.user,
            note=edited,
            text="Concrete pour Friday 7:30am (moved from 7am).\nBring boots.",
            base_version=1,
        )
        add(actor=ex.user, job=job, text="Left the ladder in the storage room.")
        end_assignment(
            actor=self.manager, assignment=JobAssignment.objects.get(employee=ex, job=job)
        )
        self.scenario(
            "Job notes: a plain note, an edited note (Edited by Wendy Worker), and a note by "
            "someone whose assignment has ended (Ex Assignee, who can no longer open notes)",
            "Jobs → DEMO-X1 → Notes (as demo-worker, demo-lead, or demo-manager, who may "
            "read and delete but not add unless assigned)",
        )

    # -- users -----------------------------------------------------------------------------

    def build_users(self) -> None:
        self.person("invited", "Ines", "Invited", "worker", "22", password=None)
        gone = self.person("gone", "Gil", "Gone", "worker", "22", password=CREW_PASSWORD)
        update_account(actor=self.root, user=gone.user, is_active=False)
        self.scenario(
            "A user who has not set a password yet (Invited, once user invitations exist)",
            f"Users → Ines Invited ({EMAIL_PREFIX}invited@{EMAIL_DOMAIN}); no password yet",
        )
        self.scenario("A deactivated user", "Users → Gil Gone (deactivated: cannot sign in)")

    # -- run -------------------------------------------------------------------------------

    def run(self) -> Seeded:
        ready, current = self.choose_periods()
        self.guard_real_data(ready)
        with transaction.atomic():
            self.build_accounts()
            self.build_clients_and_jobs()
            self.build_ended_period(ready)
            self.build_run_and_invoices(ready)
            self.build_current_period(current)
            self.build_notes()
            self.build_users()
        return self.out
