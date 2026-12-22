"""Local demo data for manual testing. Development only.

    python manage.py seed_demo --yes-local            # build the demo data and print a guide
    python manage.py seed_demo --yes-local --reset    # delete the demo data, then build it again
    python manage.py seed_demo --yes-local --reset --no-seed   # only delete it

Refuses unless DEBUG is on, the database host is local and ``--yes-local`` is passed. Runs twice
without error: when demo data already exists it says so and changes nothing. ``--reset`` deletes
only demo data (``DEMO-`` jobs and clients, ``demo-`` users and everything that belongs to them).
"""

from django.core.management.base import BaseCommand

from devtools import demo_seed


class Command(BaseCommand):
    help = "Seed local demo data (development only). See the module docstring."

    def add_arguments(self, parser):
        parser.add_argument(
            "--yes-local",
            action="store_true",
            help="Confirm that this is a local development database.",
        )
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete the demo data (and only that), then seed it again.",
        )
        parser.add_argument(
            "--no-seed", action="store_true", help="With --reset: delete only, do not seed again."
        )

    def handle(self, *args, **options):
        demo_seed.require_local_dev(yes_local=options["yes_local"])
        if options["reset"]:
            counts = demo_seed.reset_demo_data()
            self.stdout.write(
                f"Deleted demo data: {counts['users']} users, {counts['jobs']} jobs, "
                f"{counts['clients']} clients (and their attendance, payroll and invoices)."
            )
            if options["no_seed"]:
                return
        elif demo_seed.has_demo_data():
            self.stdout.write(
                "Demo data already exists, so nothing was changed. "
                "Run with --reset to delete it and seed it again."
            )
            return

        seeded = demo_seed.DemoSeeder(self.stdout.write).run()
        self.print_guide(seeded)

    def print_guide(self, seeded):
        w = self.stdout.write
        ended, current = seeded.periods["ended"], seeded.periods["current"]
        w("")
        w("Demo data is ready (all in America/Toronto time).")
        w(f"Ended pay period: {ended.start} to {ended.end}.")
        w(f"Current pay period: {current.start} to {current.end}.")
        w("")
        w("Logins")
        for role, email, password in seeded.logins:
            w(f"  {role:26s} {email:34s} {password}")
        w("")
        w("Scenarios (where to find them in the app)")
        for number, scenario in enumerate(seeded.scenarios, start=1):
            w(f"  {number:2d}. {scenario.title}")
            w(f"      {scenario.where}")
        if seeded.notes:
            w("")
            w("Notes")
            for note in seeded.notes:
                w(f"  - {note}")
        w("")
        w("Remove it all with: python manage.py seed_demo --yes-local --reset --no-seed")
