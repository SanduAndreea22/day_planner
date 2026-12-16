from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from planner.models import Subscription


class Command(BaseCommand):
    help = (
        "Start the free trial for every account that has none yet. Run it once, on the day "
        "subscriptions officially launch: the trial counts from the moment you run it."
    )

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Show what would happen without changing anything.")
        parser.add_argument("--days", type=int, default=None, help="Trial length in days (default: the TRIAL_DAYS setting).")

    def handle(self, *args, dry_run=False, days=None, **options):
        users = list(get_user_model().objects.filter(subscription__isnull=True).order_by("id"))
        if not users:
            self.stdout.write("Nothing to do: every account already has a subscription record.")
            return

        verb = "Would start" if dry_run else "Started"
        with transaction.atomic():
            for user in users:
                if dry_run:
                    self.stdout.write(f"{verb} a trial for {user.email or user.username}")
                    continue
                sub = Subscription.start_trial(user, days=days)
                self.stdout.write(
                    f"{verb} a trial for {user.email or user.username}: ends {sub.trial_ends_at:%Y-%m-%d %H:%M} UTC"
                )

        self.stdout.write(self.style.SUCCESS(f"{verb} {len(users)} trial(s)."))
        if not dry_run:
            self.stdout.write(
                "Reminder: the paywall stays off until you set BILLING_ENFORCED=True, "
                "and that should wait until payments work."
            )
