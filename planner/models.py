from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower

class UserProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile"
    )

    nickname = models.CharField(max_length=50, blank=True)
    bio = models.TextField(blank=True)

    evening_reminder_time = models.TimeField(
        null=True,
        blank=True,
        help_text="Optional daily reminder time for evening reflection."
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
        ("very_bad", "Very hard"),
        ("bad", "Hard"),
        ("neutral", "Neutral"),
        ("good", "Good"),
        ("very_good", "Very good"),
    ]

    COLOR_CHOICES = [
        ("red", "Heavy"),
        ("yellow", "Uneven"),
        ("green", "Light"),
        ("blue", "Steady"),
        ("purple", "Vivid"),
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
        return f"{self.title} ({self.start_time}–{self.end_time})"

    def clean(self):
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError(
                "End time must be after start time."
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


class Habit(models.Model):
    """A small recurring thing the user wants to notice, e.g. "Drink water".

    There are deliberately no streak or score fields: the app only records
    which days a habit was done, never how many in a row.
    """
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="habits"
    )
    name = models.CharField(max_length=60)
    archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]
        constraints = [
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

    class Meta:
        unique_together = ("habit", "date")
        ordering = ["date"]

    def __str__(self):
        return f"{self.habit.name} – {self.date}"


class BrainDumpItem(models.Model):
    KIND_TASK = "task"
    KIND_WISH = "wish"
    KIND_NOTE = "note"
    KIND_CHOICES = [
        (KIND_TASK, "Things to do"),
        (KIND_WISH, "Wishes and goals"),
        (KIND_NOTE, "Notes and ideas"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="brain_dump_items"
    )
    text = models.CharField(max_length=300)
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=KIND_NOTE)
    done = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["done", "-created_at", "-id"]

    def __str__(self):
        return self.text[:60]
