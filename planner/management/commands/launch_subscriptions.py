import argparse
import sys
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from planner.models import Subscription

MAX_TRIAL_DAYS = 365


def trial_days(value):
    """argparse type: a whole number of days between 1 and 365."""
    try:
        days = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a whole number of days.") from None
    if not 1 <= days <= MAX_TRIAL_DAYS:
        raise argparse.ArgumentTypeError(f"must be between 1 and {MAX_TRIAL_DAYS} days (got {days}).")
    return days


class Command(BaseCommand):
    help = (
        "Start the free trial for every account that has none yet. Run it once, on the day "
        "subscriptions officially launch: the trial counts from the moment you run it. "
        "Asks for confirmation first; use --dry-run to only look."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Show what would happen without changing anything.")
        parser.add_argument("--days", type=trial_days, default=None,
                            help=f"Trial length in days, 1-{MAX_TRIAL_DAYS} (default: the TRIAL_DAYS setting).")
        parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation (for scripts).")

    def handle(self, *args, dry_run=False, days=None, yes=False, **options):
        days = settings.TRIAL_DAYS if days is None else days
        users = list(get_user_model().objects.filter(subscription__isnull=True).order_by("id"))
        if not users:
            self.stdout.write("Nothing to do: every account already has a subscription record.")
            return

        ends = timezone.now() + timedelta(days=days)
        ids = ", ".join(str(u.pk) for u in users)
        self.stdout.write(
            f"{len(users)} account(s) without a trial (ids: {ids}).\n"
            f"Each would get {days} day(s), ending about {ends:%Y-%m-%d %H:%M} UTC "
            f"({timezone.localtime(ends):%Y-%m-%d %H:%M} {settings.TIME_ZONE})."
        )

        if dry_run:
            self.stdout.write(self.style.SUCCESS("Dry run: nothing was changed."))
            return

        if not yes:
            if not sys.stdin.isatty():
                raise CommandError("Not running in a terminal. Re-run with --yes to confirm, or use --dry-run.")
            try:
                answer = input("Type 'yes' to start these trials now: ")
            except EOFError:
                answer = ""
            if answer.strip().lower() != "yes":
                self.stdout.write("Cancelled. Nothing was changed.")
                return

        with transaction.atomic():
            for user in users:
                Subscription.start_trial(user, days=days)

        self.stdout.write(self.style.SUCCESS(f"Started {len(users)} trial(s) (ids: {ids})."))
        self.stdout.write(
            "Reminder: the paywall stays off until you set BILLING_ENFORCED=true, "
            "and that should wait until payments work."
        )
