from datetime import date, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower
from django.db.models import F, Q
from django.utils import timezone

class UserProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile"
    )

    nickname = models.CharField(max_length=50, blank=True)
    bio = models.TextField(blank=True)

    # Existing accounts never see the welcome page; new sign-ups start with False.
    welcome_done = models.BooleanField(default=True)

    evening_reminder_time = models.TimeField(
        null=True,
        blank=True,
        help_text="Ora opțională pentru reamintirea zilnică a reflecției de seară."
    )

    last_evening_reminder_sent_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.nickname or self.user.email

class Quote(models.Model):
    text = models.TextField()

    mood = models.CharField(
        max_length=20,
        blank=True,
        null=True
    )

    active = models.BooleanField(default=True)

    def __str__(self):
        return self.text[:60]

class Day(models.Model):
    MOOD_CHOICES = [
        ("very_bad", "Foarte greu"),
        ("bad", "Greu"),
        ("neutral", "Neutru"),
        ("good", "Bine"),
        ("very_good", "Foarte bine"),
    ]

    COLOR_CHOICES = [
        ("red", "Grea"),
        ("yellow", "Neuniformă"),
        ("green", "Ușoară"),
        ("blue", "Echilibrată"),
        ("purple", "Plină de viață"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="days"
    )

    date = models.DateField()

    mood = models.CharField(
        max_length=20,
        choices=MOOD_CHOICES,
        blank=True,
        null=True
    )

    color = models.CharField(
        max_length=20,
        choices=COLOR_CHOICES,
        blank=True,
        null=True
    )

    notes = models.TextField(blank=True)

    is_closed = models.BooleanField(default=False)
    closed_at = models.DateTimeField(blank=True, null=True)

    closing_quote = models.ForeignKey(
        Quote,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="days"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["date"]
        unique_together = ("user", "date")  # ✅ VERY IMPORTANT

    def __str__(self):
        return f"{self.user.email} – {self.date}"

class TimeBlock(models.Model):
    day = models.ForeignKey(
        Day,
        on_delete=models.CASCADE,
        related_name="time_blocks"
    )

    title = models.CharField(max_length=100)
    start_time = models.TimeField()
    end_time = models.TimeField()

    completed = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["start_time"]

    def __str__(self):
        # Shown in admin lists and logs, so the free-text title is left out.
        return f"Interval {self.start_time}–{self.end_time}"

    def clean(self):
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError(
                "Ora de sfârșit trebuie să vină după ora de început."
            )

class Feedback(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="feedback_entries"
    )

    message = models.TextField(max_length=1000)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.user.email} – {self.created_at:%Y-%m-%d}"

class EveningReflection(models.Model):
    day = models.OneToOneField(
        Day,
        on_delete=models.CASCADE,
        related_name="evening_reflection"
    )

    drain = models.TextField(blank=True)
    small_win = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Reflection – {self.day.user.email} – {self.day.date}"


class Subscription(models.Model):
    """Where a user stands with the free trial and, later, the paid plan.

    The trial ends on its own date, so nothing has to run on a schedule: every
    check compares "now" with the stored dates (see `effective_status`).
    Money-related facts (who paid what, when) will live in their own table so a
    single flag like `is_paid` is never the only evidence of a payment.
    """

    class Status(models.TextChoices):
        TRIALING = "trialing", "Free trial"
        ACTIVE = "active", "Active"
        PAST_DUE = "past_due", "Payment failed"
        CANCELED = "canceled", "Canceled"
        EXPIRED = "expired", "Expired"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="subscription",
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TRIALING)

    trial_started_at = models.DateTimeField(null=True, blank=True)
    trial_ends_at = models.DateTimeField(null=True, blank=True)

    # End of the period the user has paid for (set by the payment provider).
    current_period_end = models.DateTimeField(null=True, blank=True)
    cancel_at_period_end = models.BooleanField(default=False)

    provider = models.CharField(max_length=20, blank=True)
    provider_customer_id = models.CharField(max_length=100, blank=True)
    provider_subscription_id = models.CharField(max_length=100, blank=True)
    # When the provider event that last changed this row was created. A late, older
    # event (webhooks can arrive out of order) must never undo a newer one.
    last_provider_event_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(trial_started_at__isnull=True)
                    | Q(trial_ends_at__isnull=True)
                    | Q(trial_ends_at__gt=F("trial_started_at"))
                ),
                name="subscription_trial_ends_after_start",
            ),
            # One provider subscription belongs to exactly one user (blank = not linked yet).
            models.UniqueConstraint(
                fields=["provider_subscription_id"],
                condition=~Q(provider_subscription_id=""),
                name="subscription_unique_provider_subscription",
            ),
        ]

    def __str__(self):
        return f"Subscription {self.user_id}: {self.status}"

    @classmethod
    def start_trial(cls, user, now=None, days=None):
        """Give `user` a trial, once. Calling it again changes nothing."""
        now = now or timezone.now()
        days = settings.TRIAL_DAYS if days is None else days
        subscription, _ = cls.objects.get_or_create(
            user=user,
            defaults={
                "status": cls.Status.TRIALING,
                "trial_started_at": now,
                "trial_ends_at": now + timedelta(days=days),
            },
        )
        return subscription

    def effective_status(self, now=None):
        """The stored status, with a finished trial or paid period counted as expired."""
        now = now or timezone.now()
        if self.status == self.Status.TRIALING and not self._before(self.trial_ends_at, now):
            return self.Status.EXPIRED
        if self.status in (self.Status.ACTIVE, self.Status.CANCELED) and not self._before(self.current_period_end, now):
            return self.Status.EXPIRED
        return self.status

    def has_access(self, now=None):
        """True while the trial runs, or while a paid (or canceled-but-paid-up) period lasts."""
        return self.effective_status(now) in (
            self.Status.TRIALING,
            self.Status.ACTIVE,
            self.Status.CANCELED,
        )

    @property
    def has_subscribed(self):
        """True once a paid plan was ever linked to this account (as opposed to trial only)."""
        return bool(self.provider_subscription_id) or self.current_period_end is not None

    def ended_kind(self, now=None):
        """Why access ended: "trial" (the free trial ran out), "subscription" (a paid plan ended), or ""."""
        if self.effective_status(now) != self.Status.EXPIRED:
            return ""
        return "subscription" if self.has_subscribed else "trial"

    def trial_days_left(self, now=None):
        """Whole days left in the trial, counting a started day as a day; 0 once it is over."""
        now = now or timezone.now()
        if self.status != self.Status.TRIALING or not self._before(self.trial_ends_at, now):
            return 0
        remaining = self.trial_ends_at - now
        return remaining.days + (1 if remaining.seconds or remaining.microseconds else 0)

    @staticmethod
    def _before(moment, now):
        return moment is not None and now < moment


class BillingEvent(models.Model):
    """One row per provider (Stripe) webhook event we received.

    The unique `event_id` is what makes webhook handling idempotent: the same event
    delivered twice is recognised and not applied again. It doubles as a plain
    history of what the provider told us (no card data, no personal data).
    """

    class Outcome(models.TextChoices):
        APPLIED = "applied", "Aplicat"
        IGNORED = "ignored", "Ignorat (nu e relevant)"
        STALE = "stale", "Ignorat (mai vechi decât ce știm deja)"
        UNKNOWN_USER = "unknown_user", "Niciun cont potrivit"
        DUPLICATE_SUBSCRIPTION = "duplicate_subscription", "Al doilea abonament activ pe același cont (trebuie verificat)"

    event_id = models.CharField(max_length=255, unique=True)
    event_type = models.CharField(max_length=100)
    provider_created_at = models.DateTimeField()
    object_id = models.CharField(max_length=255, blank=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="billing_events"
    )
    outcome = models.CharField(max_length=30, choices=Outcome.choices, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-provider_created_at", "-id"]

    def __str__(self):
        return f"{self.event_type} {self.event_id} ({self.outcome or 'pending'})"


class Habit(models.Model):
    """A small recurring thing the user wants to notice, e.g. "Drink water".

    `target` is how many times a day counts as done (1 for "Skincare", 8 for
    "8 pahare cu apă"). Streaks are never stored: they are worked out from the
    logs (see habit_stats.py), so they can never disagree with the data.
    """
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="habits"
    )
    name = models.CharField(max_length=60)
    target = models.PositiveSmallIntegerField(default=1)
    archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(target__gte=1) & models.Q(target__lte=50),
                name="habit_target_between_1_and_50",
            ),
            # Enforced in the database so a double click can't create two
            # active habits that differ only by letter case.
            models.UniqueConstraint(
                Lower("name"), "user",
                condition=models.Q(archived=False),
                name="unique_active_habit_name_per_user",
            ),
        ]

    def __str__(self):
        return self.name


class HabitLog(models.Model):
    habit = models.ForeignKey(
        Habit,
        on_delete=models.CASCADE,
        related_name="logs"
    )
    date = models.DateField()
    # How many times it was done that day. The day counts as done once this
    # reaches the habit's target.
    count = models.PositiveSmallIntegerField(default=1)

    class Meta:
        unique_together = ("habit", "date")
        ordering = ["date"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(count__gte=1) & models.Q(count__lte=50),
                name="habitlog_count_between_1_and_50",
            ),
        ]

    def __str__(self):
        return f"{self.habit.name} – {self.date}"


class BrainDumpItem(models.Model):
    KIND_TASK = "task"
    KIND_WISH = "wish"
    KIND_NOTE = "note"
    KIND_CHOICES = [
        (KIND_TASK, "De făcut"),
        (KIND_WISH, "Dorințe și obiective"),
        (KIND_NOTE, "Note și idei"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="brain_dump_items"
    )
    text = models.CharField(max_length=300)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=KIND_NOTE)
    done = models.BooleanField(default=False)
    # The day this was scheduled for on the week page (empty = not scheduled).
    planned_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["done", "-created_at", "-id"]

    def __str__(self):
        # Shown in admin lists and logs, so it must not contain what the person wrote.
        return f"Gând #{self.pk}"


class JournalEntry(models.Model):
    """One journal entry per user per day: a mood, free writing, and the
    "question of the day" that was shown (kept as written, so changing the
    question list later never rewrites old entries)."""
    MOOD_CHOICES = [
        ("calm", "Calm"),
        ("energetic", "Energie"),
        ("tired", "Oboseală"),
        ("grateful", "Recunoștință"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="journal_entries")
    date = models.DateField()
    question = models.CharField(max_length=200, blank=True)
    mood = models.CharField(max_length=12, choices=MOOD_CHOICES, blank=True)
    text = models.TextField(blank=True, max_length=10000)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["user", "date"], name="one_journal_entry_per_user_per_day"),
        ]

    def __str__(self):
        return f"Jurnal {self.date}"


class WeekPriority(models.Model):
    """One of the (at most three) things that matter most in a given week.
    `week_start` is always the Monday of that week."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="week_priorities")
    week_start = models.DateField()
    text = models.CharField(max_length=100)
    done = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["user", "week_start"])]

    def __str__(self):
        return self.text


class SleepLog(models.Model):
    """How the night went, noted on the morning it ended. Everything is
    optional except that an entry holds at least one of the three."""
    RESTED_CHOICES = [
        ("great", "Odihnă deplină"),
        ("ok", "Odihnă bună"),
        ("tired", "Odihnă puțină"),
        ("drained", "Epuizare"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="sleep_logs")
    date = models.DateField()
    hours = models.DecimalField(max_digits=3, decimal_places=1, null=True, blank=True)
    rested = models.CharField(max_length=8, choices=RESTED_CHOICES, blank=True)
    energy = models.PositiveSmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["user", "date"], name="one_sleep_log_per_user_per_day"),
            models.CheckConstraint(
                condition=models.Q(hours__isnull=True) | (models.Q(hours__gte=0) & models.Q(hours__lte=16)),
                name="sleep_hours_between_0_and_16",
            ),
            models.CheckConstraint(
                condition=models.Q(energy__isnull=True) | (models.Q(energy__gte=1) & models.Q(energy__lte=5)),
                name="sleep_energy_between_1_and_5",
            ),
        ]

    def __str__(self):
        return f"Somn {self.date}"


class Routine(models.Model):
    """An ordered list of small steps done one after another, e.g. "Dimineața"."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="routines")
    name = models.CharField(max_length=40)
    position = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(Lower("name"), "user", name="unique_routine_name_per_user"),
        ]

    def __str__(self):
        return self.name


class RoutineStep(models.Model):
    routine = models.ForeignKey(Routine, on_delete=models.CASCADE, related_name="steps")
    text = models.CharField(max_length=80)
    minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(minutes__isnull=True) | (models.Q(minutes__gte=1) & models.Q(minutes__lte=180)),
                name="routine_step_minutes_1_to_180",
            ),
        ]

    def __str__(self):
        return self.text


class RoutineStepLog(models.Model):
    """This step was done on this day."""
    step = models.ForeignKey(RoutineStep, on_delete=models.CASCADE, related_name="logs")
    date = models.DateField()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["step", "date"], name="one_log_per_step_per_day"),
        ]


class Project(models.Model):
    """Something bigger than a to-do: a name, where it stands, and how far along it is."""
    STATUS_CHOICES = [
        ("planning", "Planificare"),
        ("in_progress", "În lucru"),
        ("paused", "În pauză"),
        ("done", "Terminat"),
    ]
    CATEGORY_CHOICES = [
        ("life", "Viață"),
        ("money", "Bani"),
        ("growth", "Creștere"),
        ("career", "Carieră"),
        ("home", "Casă"),
        ("relations", "Relații"),
        ("health", "Sănătate"),
    ]
    # Cover colours come from the Zori palette only.
    COLOR_CHOICES = [
        ("rose", "Roz"),
        ("sage", "Salvie"),
        ("terracotta", "Terracotta"),
        ("sand", "Nisip"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="projects")
    name = models.CharField(max_length=60)
    description = models.CharField(max_length=160, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default="planning")
    category = models.CharField(max_length=10, choices=CATEGORY_CHOICES, default="life")
    color = models.CharField(max_length=10, choices=COLOR_CHOICES, default="rose")
    progress = models.PositiveSmallIntegerField(default=0)
    deadline = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True, max_length=5000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["status", "-created_at", "-id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(progress__lte=100), name="project_progress_at_most_100"),
        ]

    def __str__(self):
        return self.name

    def apply_progress(self, value):
        """Set progress and keep the status honest: 100% means done, and a
        finished project that drops below 100% is back in progress."""
        self.progress = max(0, min(100, value))
        if self.progress == 100:
            self.status = "done"
        elif self.status == "done":
            self.status = "in_progress"
        elif self.status == "planning" and self.progress > 0:
            self.status = "in_progress"


class ProjectStep(models.Model):
    """A piece of a project. Once a project has steps, its progress is worked
    out from how many are done."""
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="steps")
    text = models.CharField(max_length=100)
    done = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]

    def __str__(self):
        return self.text


class Note(models.Model):
    """A free note: an optional title and some text. Pinned notes stay on top."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notes")
    title = models.CharField(max_length=80, blank=True)
    text = models.TextField(blank=True, max_length=10000)
    pinned = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-pinned", "-updated_at", "-id"]

    def __str__(self):
        return self.title or self.text[:40]


class YearPlan(models.Model):
    """One year in the "Anul tău" page: a word, what the user wants to feel,
    and (towards the end) what went well and what she leaves behind."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="year_plans")
    year = models.PositiveSmallIntegerField()
    word = models.CharField(max_length=30, blank=True)
    feeling = models.CharField(max_length=160, blank=True)
    review_well = models.TextField(blank=True, max_length=2000)
    review_leave = models.TextField(blank=True, max_length=2000)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "year"], name="one_year_plan_per_user_per_year")]

    def __str__(self):
        return f"{self.year}: {self.word}"


class MonthTheme(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="month_themes")
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    theme = models.CharField(max_length=60)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "year", "month"], name="one_theme_per_month"),
            models.CheckConstraint(condition=models.Q(month__gte=1) & models.Q(month__lte=12), name="month_theme_month_1_to_12"),
        ]


class YearGoal(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="year_goals")
    year = models.PositiveSmallIntegerField()
    text = models.CharField(max_length=100)
    done = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]
        indexes = [models.Index(fields=["user", "year"])]


class Goal(models.Model):
    """A goal with an optional "why", a category, a deadline and steps.
    Progress is derived (share of steps done), never stored."""
    CATEGORY_CHOICES = Project.CATEGORY_CHOICES
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="goals")
    name = models.CharField(max_length=80)
    why = models.CharField(max_length=160, blank=True)
    category = models.CharField(max_length=10, choices=CATEGORY_CHOICES, default="life")
    deadline = models.DateField(null=True, blank=True)
    done = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["done", "id"]
        indexes = [models.Index(fields=["user", "done"])]

    def __str__(self):
        return self.name


class GoalStep(models.Model):
    goal = models.ForeignKey(Goal, on_delete=models.CASCADE, related_name="steps")
    text = models.CharField(max_length=100)
    done = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]


class BucketItem(models.Model):
    """A wish: something to do or see one day. When ticked it can keep a date and a short memory."""
    CATEGORY_CHOICES = [
        ("travel", "Călătorii"),
        ("experience", "Experiențe"),
        ("learning", "De învățat"),
        ("creative", "Creative"),
        ("other", "Altele"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="bucket_items")
    text = models.CharField(max_length=100)
    category = models.CharField(max_length=12, choices=CATEGORY_CHOICES, default="other")
    done = models.BooleanField(default=False)
    done_date = models.DateField(null=True, blank=True)
    memory = models.TextField(blank=True, max_length=600)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["done", "-id"]
        indexes = [models.Index(fields=["user", "done"])]

    def __str__(self):
        return self.text


class Challenge(models.Model):
    """A fixed-length challenge ("30 days of movement"). Each ticked day is a ChallengeLog;
    a missed day never ends it."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="challenges")
    name = models.CharField(max_length=60)
    description = models.CharField(max_length=160, blank=True)
    days = models.PositiveSmallIntegerField()
    start_date = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-start_date", "-id"]
        constraints = [models.CheckConstraint(condition=models.Q(days__gte=1) & models.Q(days__lte=100), name="challenge_days_1_to_100")]

    @property
    def end_date(self):
        return self.start_date + timedelta(days=self.days - 1)

    def __str__(self):
        return self.name


class ChallengeLog(models.Model):
    challenge = models.ForeignKey(Challenge, on_delete=models.CASCADE, related_name="logs")
    date = models.DateField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["challenge", "date"], name="one_challenge_log_per_day")]


class Workout(models.Model):
    """One workout in a simple diary: when, what kind, how long, how it felt."""
    KIND_CHOICES = [
        ("walk", "Plimbare"),
        ("run", "Alergare"),
        ("strength", "Forță"),
        ("yoga", "Yoga sau stretching"),
        ("dance", "Dans"),
        ("swim", "Înot"),
        ("bike", "Bicicletă"),
        ("other", "Altceva"),
    ]
    FEELING_CHOICES = [(1, "A fost greu"), (2, "Ok"), (3, "Mi-a făcut bine")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="workouts")
    date = models.DateField()
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default="other")
    minutes = models.PositiveSmallIntegerField()
    feeling = models.PositiveSmallIntegerField(null=True, blank=True, choices=FEELING_CHOICES)
    note = models.CharField(max_length=200, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["user", "date"])]
        constraints = [
            models.CheckConstraint(condition=models.Q(minutes__gte=1) & models.Q(minutes__lte=600), name="workout_minutes_1_to_600"),
            models.CheckConstraint(condition=models.Q(feeling__isnull=True) | (models.Q(feeling__gte=1) & models.Q(feeling__lte=3)), name="workout_feeling_1_to_3"),
        ]


class Recipe(models.Model):
    """A recipe the user wrote herself: ingredients one per line, then the steps."""
    TAG_CHOICES = [
        ("breakfast", "Mic dejun"),
        ("lunch", "Prânz"),
        ("dinner", "Cină"),
        ("snack", "Gustare"),
        ("dessert", "Desert"),
        ("other", "Altele"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recipes")
    name = models.CharField(max_length=80)
    tag = models.CharField(max_length=10, choices=TAG_CHOICES, default="other")
    minutes = models.PositiveSmallIntegerField(null=True, blank=True)
    servings = models.PositiveSmallIntegerField(null=True, blank=True)
    ingredients = models.TextField(blank=True, max_length=2000)
    steps = models.TextField(blank=True, max_length=4000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = [Lower("name"), "id"]
        constraints = [
            models.CheckConstraint(condition=models.Q(minutes__isnull=True) | (models.Q(minutes__gte=1) & models.Q(minutes__lte=1440)), name="recipe_minutes_1_to_1440"),
            models.CheckConstraint(condition=models.Q(servings__isnull=True) | (models.Q(servings__gte=1) & models.Q(servings__lte=50)), name="recipe_servings_1_to_50"),
        ]

    def __str__(self):
        return self.name

    @property
    def ingredient_lines(self):
        return [line.strip() for line in self.ingredients.splitlines() if line.strip()]


class MealEntry(models.Model):
    """What is planned for one meal of one day: one of her recipes, or a free line of text."""
    SLOT_CHOICES = [("breakfast", "Mic dejun"), ("lunch", "Prânz"), ("dinner", "Cină")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="meal_entries")
    date = models.DateField()
    slot = models.CharField(max_length=10, choices=SLOT_CHOICES)
    recipe = models.ForeignKey(Recipe, null=True, blank=True, on_delete=models.SET_NULL, related_name="planned")
    text = models.CharField(max_length=80, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "date", "slot"], name="one_meal_per_slot")]
        indexes = [models.Index(fields=["user", "date"])]

    @property
    def label(self):
        return self.recipe.name if self.recipe_id else self.text


class Book(models.Model):
    """A book in the library: to read, reading now, or read (with a rating and what she took from it)."""
    STATUS_CHOICES = [("to_read", "De citit"), ("reading", "O citesc acum"), ("read", "Citită")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="books")
    title = models.CharField(max_length=100)
    author = models.CharField(max_length=80, blank=True)
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default="to_read")
    rating = models.PositiveSmallIntegerField(null=True, blank=True)
    finished_date = models.DateField(null=True, blank=True)
    takeaway = models.TextField(blank=True, max_length=600)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["user", "status"])]
        constraints = [
            models.CheckConstraint(condition=models.Q(rating__isnull=True) | (models.Q(rating__gte=1) & models.Q(rating__lte=5)), name="book_rating_1_to_5"),
        ]

    def __str__(self):
        return self.title


class Course(models.Model):
    """Something she is learning: a course, a skill, a language. Lessons are optional;
    with lessons the status follows them."""
    STATUS_CHOICES = [("to_start", "De început"), ("learning", "În lucru"), ("done", "Terminat")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="courses")
    name = models.CharField(max_length=80)
    source = models.CharField(max_length=100, blank=True)
    url = models.URLField(max_length=200, blank=True)
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default="to_start")
    takeaway = models.TextField(blank=True, max_length=600)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["user", "status"])]

    def __str__(self):
        return self.name


class Lesson(models.Model):
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="lessons")
    text = models.CharField(max_length=100)
    done = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]


class Trip(models.Model):
    """A trip she dreams about, plans, has booked or has taken. No bookings, no document numbers."""
    STATUS_CHOICES = [("dreaming", "Visez la ea"), ("planning", "O planific"), ("booked", "E rezervată"), ("been", "Am fost")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="trips")
    destination = models.CharField(max_length=80)
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default="dreaming")
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    note = models.TextField(blank=True, max_length=1000)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]
        indexes = [models.Index(fields=["user", "status"])]
        constraints = [
            models.CheckConstraint(condition=models.Q(start_date__isnull=True) | models.Q(end_date__isnull=True) | models.Q(end_date__gte=models.F("start_date")), name="trip_end_not_before_start"),
        ]

    def __str__(self):
        return self.destination


class PackingItem(models.Model):
    trip = models.ForeignKey(Trip, on_delete=models.CASCADE, related_name="packing")
    text = models.CharField(max_length=60)
    packed = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "id"]


class Chore(models.Model):
    """A household task that comes back: every N days. Due date is derived from the last time it was done."""
    ROOM_CHOICES = [
        ("kitchen", "Bucătărie"), ("bathroom", "Baie"), ("bedroom", "Dormitor"),
        ("living", "Living"), ("outside", "Afară, balcon"), ("other", "Altele"),
    ]
    EVERY_CHOICES = [(1, "În fiecare zi"), (3, "La 3 zile"), (7, "Săptămânal"), (14, "La 2 săptămâni"),
                     (30, "Lunar"), (90, "La 3 luni"), (180, "La 6 luni")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="chores")
    name = models.CharField(max_length=80)
    room = models.CharField(max_length=10, choices=ROOM_CHOICES, default="other")
    every_days = models.PositiveSmallIntegerField(choices=EVERY_CHOICES, default=7)
    last_done = models.DateField(null=True, blank=True)
    previous_done = models.DateField(null=True, blank=True)       # lets a mistaken tick be undone
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["user"])]
        constraints = [models.CheckConstraint(condition=models.Q(every_days__gte=1) & models.Q(every_days__lte=365), name="chore_every_1_to_365")]

    @property
    def due_date(self):
        if self.last_done:
            return self.last_done + timedelta(days=self.every_days)
        return timezone.localdate(self.created_at)

    def __str__(self):
        return self.name


class RepairItem(models.Model):
    """Something in the house to fix or buy. No money, no bills."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="repairs")
    text = models.CharField(max_length=100)
    done = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["done", "id"]
        indexes = [models.Index(fields=["user", "done"])]


class ShoppingItem(models.Model):
    """One line on the shopping list. No prices; an optional section orders it like a shop."""
    SECTION_CHOICES = [
        ("veg", "Legume și fructe"), ("dairy", "Lactate și ouă"), ("meat", "Carne și pește"),
        ("bakery", "Pâine și cereale"), ("pantry", "Cămară"), ("home", "Curățenie și casă"), ("other", "Altele"),
    ]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="shopping_items")
    text = models.CharField(max_length=80)
    section = models.CharField(max_length=8, choices=SECTION_CHOICES, default="other")
    bought = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["user", "bought"])]


class Person(models.Model):
    """Someone close to her. Deliberately small: a first name, a birthday, a rhythm of keeping in touch,
    gift ideas and a short note. No phone, address or email."""
    RELATION_CHOICES = [("family", "Familie"), ("friends", "Prieteni"), ("work", "Colegi"), ("other", "Alții")]
    EVERY_CHOICES = [(7, "La o săptămână"), (14, "La 2 săptămâni"), (30, "O dată pe lună"), (90, "La 3 luni"), (180, "La 6 luni")]
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="people")
    name = models.CharField(max_length=60)
    relation = models.CharField(max_length=8, choices=RELATION_CHOICES, default="friends")
    birth_day = models.PositiveSmallIntegerField(null=True, blank=True)
    birth_month = models.PositiveSmallIntegerField(null=True, blank=True)
    birth_year = models.PositiveSmallIntegerField(null=True, blank=True)
    contact_every = models.PositiveSmallIntegerField(null=True, blank=True, choices=EVERY_CHOICES)
    last_contact = models.DateField(null=True, blank=True)
    gift_ideas = models.TextField(blank=True, max_length=500)
    note = models.TextField(blank=True, max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = [Lower("name"), "id"]
        indexes = [models.Index(fields=["user"])]
        constraints = [
            models.CheckConstraint(
                condition=(models.Q(birth_day__isnull=True, birth_month__isnull=True, birth_year__isnull=True)
                           | models.Q(birth_day__isnull=False, birth_month__isnull=False,
                                      birth_day__gte=1, birth_day__lte=31, birth_month__gte=1, birth_month__lte=12)),
                name="person_birthday_complete"),
            models.CheckConstraint(
                condition=models.Q(birth_year__isnull=True) | (models.Q(birth_year__gte=1900) & models.Q(birth_year__lte=2100)),
                name="person_birth_year_range"),
        ]

    def __str__(self):
        return self.name

    def next_birthday(self, today):
        if not (self.birth_day and self.birth_month):
            return None
        for year in (today.year, today.year + 1):
            try:
                day = date(year, self.birth_month, self.birth_day)
            except ValueError:                       # 29 February in a year without one
                day = date(year, 2, 28)
            if day >= today:
                return day

    def turning(self, today):
        nxt = self.next_birthday(today)
        return nxt.year - self.birth_year if nxt and self.birth_year else None

    def reach_out_date(self):
        if not self.contact_every:
            return None
        return (self.last_contact or timezone.localdate(self.created_at)) + timedelta(days=self.contact_every)


class MonthIncome(models.Model):
    """What she expects to have in a given month (typed by hand)."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="month_incomes")
    month = models.DateField()                                   # always the first day of the month
    amount = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "month"], name="one_income_per_month"),
            models.CheckConstraint(condition=models.Q(amount__gte=0), name="income_not_negative"),
            models.CheckConstraint(condition=models.Q(month__day=1), name="income_month_is_first_day"),
        ]


class BudgetLine(models.Model):
    """A monthly ceiling for one category; it carries over to every month until she changes it."""
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="budget_lines")
    category = models.CharField(max_length=10)
    limit = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "category"], name="one_budget_line_per_category"),
            models.CheckConstraint(condition=models.Q(limit__gt=0), name="budget_limit_positive"),
        ]


class Expense(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="expenses")
    date = models.DateField()
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    category = models.CharField(max_length=10, default="other")
    note = models.CharField(max_length=80, blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["user", "date"])]
        constraints = [models.CheckConstraint(condition=models.Q(amount__gt=0), name="expense_amount_positive")]
