import csv
import io
import logging
import time
import zipfile
from collections import Counter
from datetime import date, timedelta
from calendar import monthrange
from secrets import choice
from types import SimpleNamespace
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import redirect, render, get_object_or_404
from django.http import Http404, HttpResponse, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from . import billing, stripe_gateway, webhooks
from .models import (
    Day, TimeBlock, Quote, EveningReflection, UserProfile, Subscription,
    Habit, HabitLog, BrainDumpItem,
)
from .braindump import split_dump, classify, MAX_ITEMS_PER_USER
from .forms import RegisterForm, EmailAuthenticationForm, TimeBlockForm, ProfileForm, FeedbackForm
from .decorators import ratelimit_post

logger = logging.getLogger(__name__)

HOME_PREVIEW_CARDS = [
    {"title": "Today", "description": "Pick a mood, write a journal entry, and plan the day in time blocks: slots like 09:00 – 10:00 · Study."},
    {"title": "Evening reflection", "description": "Close the day with two optional questions: what drained you, and one small thing you appreciate. Closing locks the day, so it can't be edited afterward."},
    {"title": "Calendar", "description": "A month at a glance. Each day shows the mood you picked as an emoji, tinted with the day's color. Tap a day to open it."},
    {"title": "Your week", "description": "See which days you checked in and how many time blocks you finished. No ranking."},
]

# The home check-in offers five emotions, but the existing Day.mood field is a
# five-step scale (very_bad..very_good). Until a dedicated emotion field exists
# (see README / hand-off notes), each emotion is saved to the nearest existing
# step so the current charts, calendar and weekly view keep working unchanged.
MOOD_CHECKINS = [
    {"key": "happy", "label": "Happy", "value": "very_good"},
    {"key": "calm", "label": "Calm", "value": "good"},
    {"key": "tired", "label": "Tired", "value": "neutral"},
    {"key": "anxious", "label": "Anxious", "value": "bad"},
    {"key": "sad", "label": "Sad", "value": "very_bad"},
]

DAILY_MESSAGES = [
    "Small, honest moments are enough to begin with.",
    "Notice one thing that feels softer than yesterday.",
    "Rest is not the opposite of progress. It is part of it.",
    "Whatever you feel today is allowed to be here.",
    "Be as kind to yourself as you would be to a friend.",
    "A few quiet lines can change how a day is remembered.",
    "You don't need a perfect plan to take a gentle step.",
]

# Limits that keep one user from creating unbounded rows or text.
MIN_DAY = date(2025, 11, 1)      # same floor the calendar already uses
MAX_DAYS_AHEAD = 366
NOTES_MAX = 10000
REFLECTION_MAX = 5000
LOGIN_FAIL_LIMIT = 10
LOGIN_FAIL_WINDOW = 900          # seconds

DAY_COLORS = [
    {"value": "red", "label": "Heavy", "desc": "a draining day"},
    {"value": "yellow", "label": "Uneven", "desc": "ups and downs"},
    {"value": "green", "label": "Light", "desc": "easy and open"},
    {"value": "blue", "label": "Steady", "desc": "quiet and even"},
    {"value": "purple", "label": "Vivid", "desc": "full of energy"},
]

MONTH_NAMES = {
    1: "January",
    2: "February",
    3: "March",
    4: "April",
    5: "May",
    6: "June",
    7: "July",
    8: "August",
    9: "September",
    10: "October",
    11: "November",
    12: "December",
}

def redirect_to_day(day):
    return redirect("day_detail", year=day.date.year, month=day.date.month, day=day.date.day)

def _random_quote(queryset):
    # Picks a random id in Python instead of ORDER BY RANDOM(), which sorts
    # the whole matching set at the database for every call.
    quote_ids = list(queryset.values_list("id", flat=True))
    if not quote_ids:
        return None
    return Quote.objects.get(id=choice(quote_ids))


def assign_closing_quote(day_obj):
    if day_obj.closing_quote:
        return
    quotes = Quote.objects.filter(active=True)
    if day_obj.mood:
        mood_quotes = quotes.filter(mood=day_obj.mood)
        if mood_quotes.exists():
            quotes = mood_quotes
    day_obj.closing_quote = _random_quote(quotes)

def get_month_year(request):
    today = date.today()
    try:
        year = int(request.GET.get("year", today.year))
    except (TypeError, ValueError):
        year = today.year
    try:
        month = int(request.GET.get("month", today.month))
    except (TypeError, ValueError):
        month = today.month
    if not (1 <= month <= 12):
        month = today.month
    return year, month

def get_week_range(request):
    today = date.today()
    try:
        offset = int(request.GET.get("offset", 0))
    except (TypeError, ValueError):
        offset = 0
    start = today - timedelta(days=today.weekday()) + timedelta(weeks=offset)
    end = start + timedelta(days=6)

    return start, end, offset


@ratelimit_post('register', limit=5, period_seconds=3600)
def register_view(request):
    if request.user.is_authenticated:
        return redirect("home")

    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        # Account and trial are created together: never an account without its trial dates.
        with transaction.atomic():
            user = form.save()
            Subscription.start_trial(user)
        login(request, user)
        return redirect("home")

    return render(request, "planner/auth/register.html", {"form": form})

@ratelimit_post('login', limit=10, period_seconds=300)
def login_view(request):
    if request.user.is_authenticated:
        return redirect("home")

    # The IP-based limiter above trusts X-Forwarded-For, which a client can
    # forge. This second counter is keyed on the account being attacked, so
    # guessing one account's password stays limited whatever IP is claimed.
    email_key = None
    if request.method == "POST":
        attempted = (request.POST.get("email") or "").strip().lower()[:254]
        email_key = f"loginfail:{attempted}"
        if cache.get(email_key, 0) >= LOGIN_FAIL_LIMIT:
            messages.error(request, "Too many failed attempts for this account. Please try again in a few minutes.")
            return redirect("login")

    form = EmailAuthenticationForm(request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            if email_key:
                cache.delete(email_key)
            login(request, form.get_user())
            return redirect("home")
        cache.set(email_key, cache.get(email_key, 0) + 1, LOGIN_FAIL_WINDOW)

    return render(request, "planner/auth/login.html", {"form": form})

def logout_view(request):
    # Only a POST (with CSRF token) logs out; a plain GET, e.g. from an <img> on
    # another site, just goes home and leaves the session alone.
    if request.method == "POST":
        logout(request)
    return redirect("home")

@login_required
def profile_view(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    saved = False
    if request.method == "POST":
        form = ProfileForm(request.POST, instance=profile)
        if form.is_valid():
            form.save()
            saved = True
    else:
        form = ProfileForm(instance=profile)
    return render(request, "planner/auth/profile.html", {"profile": profile, "form": form, "saved": saved})

@login_required
def feedback_view(request):
    if request.method == "POST":
        form = FeedbackForm(request.POST)
        if form.is_valid():
            feedback = form.save(commit=False)
            feedback.user = request.user
            feedback.save()
            messages.success(request, "Thank you. Your feedback was sent.")
            return redirect("feedback")
    else:
        form = FeedbackForm()
    return render(request, "planner/feedback.html", {"form": form})

def _cancel_paid_plan_for_deletion(request, user):
    """Stop the paid plan at Stripe before the account goes, so nobody keeps being charged.

    Returns False (and tells the user) if Stripe could not be reached: better to ask them
    to try again in a minute than to delete the account and leave a live subscription behind.
    """
    sub = getattr(user, "subscription", None)
    if sub is None or not sub.provider_subscription_id or sub.effective_status() == Subscription.Status.EXPIRED:
        return True
    try:
        stripe_gateway.cancel_subscription(sub.provider_subscription_id)
    except (stripe_gateway.NotConfigured, stripe_gateway.GatewayError):
        logger.exception("Could not cancel the Stripe plan while deleting user %s", user.pk)
        messages.error(request, "We couldn’t cancel your subscription with our payment provider just now, so your account was not deleted. Please try again in a few minutes.")
        return False
    return True


@login_required
@ratelimit_post('delete_account', limit=5, period_seconds=3600)
def delete_account_view(request):
    if request.method == "POST":
        password = request.POST.get("password", "")
        confirm_text = request.POST.get("confirm_text", "").strip().upper()
        if confirm_text != "DELETE":
            messages.error(request, "Type DELETE to confirm — your account was not deleted.")
            return redirect("delete_account")
        if request.user.check_password(password):
            user = request.user
            if not _cancel_paid_plan_for_deletion(request, user):
                return redirect("delete_account")
            logout(request)
            user.delete()
            messages.success(request, "Your account and all your data have been permanently deleted.")
            return redirect("home")
        messages.error(request, "Incorrect password — your account was not deleted.")
        return redirect("delete_account")
    return render(request, "planner/auth/delete_account.html")

def _daily_quote_text(day_obj, today):
    """A saved encouragement for today, stable across refreshes.

    Matches today's mood when one is set, otherwise uses the general quotes
    (no mood). Falls back to the built-in daily messages if none are saved.
    """
    quotes = Quote.objects.filter(active=True)
    if day_obj.mood:
        matched = quotes.filter(mood=day_obj.mood)
        if matched.exists():
            quotes = matched
    else:
        general = quotes.filter(mood__isnull=True) | quotes.filter(mood="")
        if general.exists():
            quotes = general
    ids = sorted(quotes.values_list("id", flat=True))
    if ids:
        return Quote.objects.get(id=ids[today.toordinal() % len(ids)]).text
    return DAILY_MESSAGES[today.toordinal() % len(DAILY_MESSAGES)]


def build_home_context(user, today):
    """Everything the signed-in home page shows, from existing Day data only.

    Deliberately no scores, streaks or targets: just a calm reflection of what
    the user has already recorded.
    """
    day_obj, _ = Day.objects.get_or_create(user=user, date=today)
    mood_labels = dict(Day.MOOD_CHOICES)
    recent = list(
        Day.objects.filter(user=user, date__gt=today - timedelta(days=30), date__lte=today)
    )
    by_date = {d.date: d for d in recent}

    week_start = today - timedelta(days=6)
    checkins_week = sum(1 for d in recent if d.mood and d.date >= week_start)
    notes_days = sum(1 for d in recent if d.notes.strip())

    # Last 14 days, oldest first, for the mood-pattern strip.
    strip = []
    for offset in range(13, -1, -1):
        d = today - timedelta(days=offset)
        entry = by_date.get(d)
        strip.append({
            "date": d,
            "mood": entry.mood if entry and entry.mood else "",
            "label": mood_labels.get(entry.mood, "") if entry and entry.mood else "",
            "is_today": d == today,
        })

    counts = Counter(d.mood for d in recent if d.mood)
    total = sum(counts.values())
    patterns = [
        {
            "value": value,
            "label": label,
            "count": counts.get(value, 0),
            "percent": round(counts.get(value, 0) * 100 / total) if total else 0,
        }
        for value, label in reversed(Day.MOOD_CHOICES)
    ]

    latest = sorted((d for d in recent if d.mood), key=lambda d: d.date, reverse=True)[:3]

    # "Welcome back" only makes sense once there is something to come back to.
    has_history = Day.objects.filter(user=user).exclude(
        (Q(mood__isnull=True) | Q(mood="")) & Q(notes="") & Q(is_closed=False)
    ).exists()

    return {
        "is_first_visit": not has_history,
        "day": day_obj,
        "today": today,
        "daily_message": _daily_quote_text(day_obj, today),
        "mood_checkins": MOOD_CHECKINS,
        "current_mood_label": mood_labels.get(day_obj.mood, ""),
        "current_checkin_label": {m["value"]: m["label"] for m in MOOD_CHECKINS}.get(day_obj.mood, ""),
        "checkins_week": checkins_week,
        "notes_days": notes_days,
        "mood_strip": strip,
        "mood_patterns": patterns,
        "mood_total": total,
        "latest_checkins": [
            {"date": d.date, "mood": d.mood, "label": mood_labels[d.mood]} for d in latest
        ],
        "nickname": getattr(getattr(user, "profile", None), "nickname", ""),
    }


def demo_view(request):
    """Try the daily check-in without an account.

    Read-only: it only reads the saved quotes. Nothing the visitor does on the
    page is sent to or stored on the server (all interaction is client-side).
    """
    active = Quote.objects.filter(active=True)
    general = list(active.filter(mood__isnull=True).values_list("text", flat=True)) or \
        list(active.filter(mood="").values_list("text", flat=True))
    quotes = {}
    for item in MOOD_CHECKINS:
        matched = list(active.filter(mood=item["value"]).values_list("text", flat=True))
        quotes[item["key"]] = matched or general or DAILY_MESSAGES
    return render(request, "planner/demo.html", {
        "mood_checkins": MOOD_CHECKINS,
        "demo_quotes": quotes,
    })


def home_view(request):
    if request.user.is_authenticated:
        return render(request, "planner/home_member.html", build_home_context(request.user, date.today()))

    # A visitor has no mood yet, so only show the general (mood-less) quotes.
    general = Quote.objects.filter(active=True, mood__isnull=True) | Quote.objects.filter(active=True, mood="")
    quote = _random_quote(general) or _random_quote(Quote.objects.filter(active=True))
    return render(request, "planner/home.html", {
        "quote": quote,
        "today": date.today(),
        "preview_cards": HOME_PREVIEW_CARDS,
        "mood_checkins": MOOD_CHECKINS,
    })

@login_required
def today_view(request):
    today = date.today()
    return redirect("day_detail", year=today.year, month=today.month, day=today.day)

@login_required
def day_detail_view(request, year, month, day):
    try:
        selected_date = date(year, month, day)
    except ValueError as exc:
        raise Http404("Invalid date") from exc
    if selected_date < MIN_DAY or selected_date > date.today() + timedelta(days=MAX_DAYS_AHEAD):
        raise Http404("Date out of range")
    day_obj, _ = Day.objects.get_or_create(user=request.user, date=selected_date)

    message = None
    if selected_date < date.today():
        message = "This day has passed. You can still add or review entries."
    elif selected_date > date.today():
        message = "This day hasn't happened yet. Plan it as loosely as you like."

    reflection = EveningReflection.objects.filter(day=day_obj).first()

    return render(request, "planner/day.html", {
        "day": day_obj,
        "time_blocks": day_obj.time_blocks.all(),
        "message": message,
        "quote": day_obj.closing_quote,
        "reflection": reflection,
        "is_today": selected_date == date.today(),
        "is_past": selected_date < date.today(),
        "mood_checkins": MOOD_CHECKINS,
        "color_choices": DAY_COLORS,
        "current_mood_label": dict(Day.MOOD_CHOICES).get(day_obj.mood, ""),
        "current_checkin_label": {m["value"]: m["label"] for m in MOOD_CHECKINS}.get(day_obj.mood, ""),
        "color_label": {c["value"]: c["label"] for c in DAY_COLORS}.get(day_obj.color, ""),
        "nickname": getattr(getattr(request.user, "profile", None), "nickname", ""),
        "prev_date": selected_date - timedelta(days=1),
        "next_date": selected_date + timedelta(days=1),
    })

@login_required
def evening_reflection_view(request, year, month, day):
    try:
        selected_date = date(year, month, day)
    except ValueError as exc:
        raise Http404("Invalid date") from exc
    day_obj = get_object_or_404(Day, user=request.user, date=selected_date)
    if day_obj.is_closed:
        return redirect_to_day(day_obj)
    reflection, _ = EveningReflection.objects.get_or_create(day=day_obj)

    if request.method == "POST":
        # One transaction with the day row locked, so two simultaneous
        # submits can't both "close" the same day.
        with transaction.atomic():
            day_obj = Day.objects.select_for_update().get(pk=day_obj.pk)
            if day_obj.is_closed:
                return redirect_to_day(day_obj)

            mood = request.POST.get("mood")
            color = request.POST.get("color")
            if mood in dict(Day.MOOD_CHOICES):
                day_obj.mood = mood
            if color in dict(Day.COLOR_CHOICES):
                day_obj.color = color
            day_obj.notes = request.POST.get("notes", day_obj.notes)[:NOTES_MAX]

            reflection.drain = request.POST.get("drain", "")[:REFLECTION_MAX]
            reflection.small_win = request.POST.get("small_win", "")[:REFLECTION_MAX]
            reflection.save()

            assign_closing_quote(day_obj)

            day_obj.is_closed = True
            day_obj.closed_at = timezone.now()
            day_obj.save()

        return redirect_to_day(day_obj)

    return render(request, "planner/evening.html", {"day": day_obj, "reflection": reflection})

def _is_ajax(request):
    return request.headers.get("X-Requested-With") == "XMLHttpRequest"


def _done(request, day, ok=True, error=""):
    """JSON for in-page saves (no redirect, no queued flash message), else the usual redirect."""
    if _is_ajax(request):
        return JsonResponse({"ok": ok, "error": error}, status=200 if ok else 409)
    return redirect_to_day(day)


@login_required
def set_day_color(request):
    if request.method != "POST":
        return redirect("today")
    day = get_object_or_404(Day, id=request.POST.get("day_id"), user=request.user)
    color = request.POST.get("color")
    if color and color not in dict(Day.COLOR_CHOICES):
        messages.error(request, "Please choose one of the listed day colors.")
        return redirect_to_day(day)
    if color:
        updated = Day.objects.filter(id=day.id, is_closed=False).update(color=color)
        if updated:
            messages.success(request, "Saved: day color")
    return redirect_to_day(day)


@login_required
def set_day_mood(request):
    if request.method != "POST":
        return redirect("today")
    day = get_object_or_404(Day, id=request.POST.get("day_id"), user=request.user)
    mood = request.POST.get("mood")
    if mood and mood not in dict(Day.MOOD_CHOICES):
        if not _is_ajax(request):
            messages.error(request, "Please choose one of the listed moods.")
        return _done(request, day, ok=False, error="invalid")
    if mood:
        updated = Day.objects.filter(id=day.id, is_closed=False).update(mood=mood)
        if updated:
            if not _is_ajax(request):
                messages.success(request, "Saved: mood")
        else:
            return _done(request, day, ok=False, error="closed")
    return _done(request, day)


@login_required
def update_day_text(request):
    day = get_object_or_404(Day, id=request.POST.get("day_id"), user=request.user)
    if day.is_closed:
        return _done(request, day, ok=False, error="closed")
    day.notes = request.POST.get("notes", "")[:NOTES_MAX]
    day.save(update_fields=["notes"])
    if not _is_ajax(request):
        messages.success(request, "Saved: journal entry")
    return _done(request, day)


@login_required
def add_timeblock(request):
    day = get_object_or_404(Day, id=request.POST.get("day_id"), user=request.user)
    if day.is_closed:
        messages.error(request, "This day is closed and can’t be edited.")
        return redirect_to_day(day)
    form = TimeBlockForm(request.POST)
    had_error = False
    if form.is_valid():
        start_time = form.cleaned_data["start_time"]
        end_time = form.cleaned_data["end_time"]
        with transaction.atomic():
            Day.objects.select_for_update().get(pk=day.pk)
            overlaps = day.time_blocks.filter(
                start_time__lt=end_time, end_time__gt=start_time
            ).exists()
            if not overlaps:
                block = form.save(commit=False)
                block.day = day
                block.save()
        if overlaps:
            messages.error(request, "That overlaps with a block you already have that day.")
            had_error = True
    else:
        had_error = True
        for error in form.non_field_errors():
            messages.error(request, error)
        for field, errors in form.errors.items():
            if field == "__all__":
                continue
            label = form[field].label
            for error in errors:
                text = str(error)
                text = text[0].lower() + text[1:] if text else text
                messages.error(request, f"{label}: {text}")
    response = redirect_to_day(day)
    if had_error:
        # Land on the form so the error shows right next to it, not off-screen at the top.
        response["Location"] += "#new-block"
    return response


@login_required
@require_POST
def toggle_timeblock(request, block_id):
    block = get_object_or_404(TimeBlock, id=block_id, day__user=request.user)
    if block.day.is_closed:
        messages.error(request, "This day is closed and can’t be edited.")
        return redirect_to_day(block.day)
    block.completed = not block.completed
    block.save(update_fields=["completed"])
    return redirect_to_day(block.day)


@login_required
@require_POST
def delete_timeblock(request, block_id):
    block = get_object_or_404(TimeBlock, id=block_id, day__user=request.user)
    day = block.day
    if day.is_closed:
        messages.error(request, "This day is closed and can’t be edited.")
        return redirect_to_day(day)
    block.delete()
    return redirect_to_day(day)

@login_required
def calendar_view(request, year=None, month=None):
    today = date.today()
    year = year if year is not None else today.year
    month = month if month is not None else today.month

    if not (1 <= month <= 12) or not (1 <= year <= 9999):
        raise Http404("Invalid calendar month")

    if year < 2025 or (year == 2025 and month < 11):
        year, month = 2025, 11
        messages.info(request, "The calendar starts in November 2025.")

    first_weekday, total_days = monthrange(year, month)
    start_day = (first_weekday + 1) % 7
    existing_days = {d.date: d for d in Day.objects.filter(user=request.user, date__year=year, date__month=month)}

    days = []
    for _ in range(start_day):
        days.append({
            "date": None,
            "day": None,
            "is_today": False,
            "is_future": False,
        })

    for day_num in range(1, total_days + 1):
        current = date(year, month, day_num)
        day_obj = existing_days.get(current)
        if not day_obj:
            day_obj = SimpleNamespace(mood=None, notes="", color=None)

        days.append({
            "date": current,
            "day": day_obj,
            "is_today": current == today,
            "is_future": current > today,
        })

    prev_month, prev_year = month - 1, year
    if prev_month == 0:
        prev_month = 12
        prev_year -= 1

    next_month, next_year = month + 1, year
    if next_month == 13:
        next_month = 1
        next_year += 1

    return render(request, "planner/calendar.html", {
        "months": [(n, MONTH_NAMES[n]) for n in range(1, 13)],
        "years": list(range(2025, today.year + 2)),
        "year": year,
        "month": month,
        "days": days,
        "prev_month": prev_month,
        "prev_year": prev_year,
        "next_month": next_month,
        "next_year": next_year,
        "today": today,
        "month_name": MONTH_NAMES[month],
        "prev_month_name": MONTH_NAMES[prev_month],
        "next_month_name": MONTH_NAMES[next_month],
    })

@login_required
def weekly_balance_score_view(request):
    start, end, offset = get_week_range(request)
    all_days = list(
        Day.objects.filter(user=request.user, date__range=[start, end]).prefetch_related("time_blocks")
    )
    # A Day row exists as soon as a page is opened, so count only days that
    # actually hold something.
    days = [d for d in all_days if d.mood or d.color or d.notes or d.is_closed or d.time_blocks.all()]
    days_logged = len(days)
    mood_days = sum(bool(d.mood) for d in days)
    completed_tasks = TimeBlock.objects.filter(day__in=days, completed=True).count()

    if days_logged == 0:
        message, suggestion = "Nothing recorded this week.", "You can start with a single day."
    elif days_logged < 3:
        message, suggestion = "A few days recorded this week.", "A mood or a journal entry on any day adds to this page."
    else:
        message, suggestion = "You checked in on several days this week.", ""

    return render(request, "planner/weekly_score.html", {
        "message": message,
        "suggestion": suggestion,
        "days_logged": days_logged,
        "completed_tasks": completed_tasks,
        "mood_days": mood_days,
        "start": start,
        "end": end,
        "offset": offset,
    })

@login_required
def monthly_overview_view(request):
    year, month = get_month_year(request)

    # Build the full month grid (leading blanks + every day, whether or not
    # it has a Day row), the same way calendar_view does — this used to only
    # loop over logged days, so any day without a row was simply missing
    # from the grid instead of showing as an empty cell in the right place.
    first_weekday, days_in_month = monthrange(year, month)
    start_offset = (first_weekday + 1) % 7
    logged_days = list(
        Day.objects.filter(user=request.user, date__year=year, date__month=month).order_by("date")
    )
    logged_by_date = {d.date: d for d in logged_days}

    days = [None] * start_offset
    for day_num in range(1, days_in_month + 1):
        current = date(year, month, day_num)
        days.append(logged_by_date.get(current) or SimpleNamespace(date=current, mood=None, color=None, notes=""))

    moods = [d.mood for d in logged_days if d.mood]
    dominant_mood = Counter(moods).most_common(1)[0][0] if moods else None

    mood_labels = dict(Day.MOOD_CHOICES)
    counts = Counter(moods)
    mood_patterns = [
        {"value": value, "label": label, "count": counts.get(value, 0),
         "percent": round(counts.get(value, 0) * 100 / len(moods)) if moods else 0}
        for value, label in reversed(Day.MOOD_CHOICES)
    ]
    notes_days = sum(1 for d in logged_days if d.notes.strip())
    blocks_done = TimeBlock.objects.filter(day__in=logged_days, completed=True).count()
    mood_count = len(moods)
    if mood_count == 0:
        interpretation = "No moods logged this month yet."
    elif mood_count < 3:
        interpretation = f"{mood_count} day{'s' if mood_count != 1 else ''} with a mood logged so far."
    else:
        interpretation = f"Most days with a mood were “{mood_labels[dominant_mood]}”."

    return render(request, "planner/monthly_overview.html", {
        "days": days,
        "year": year,
        "month": month,
        "month_name": MONTH_NAMES[month],
        "dominant_mood": dominant_mood,
        "interpretation": interpretation,
        "total_days": sum(1 for d in logged_days if d.mood or d.color or d.notes or d.is_closed),
        "mood_days": mood_count,
        "notes_days": notes_days,
        "blocks_done": blocks_done,
        "mood_patterns": mood_patterns,
    })



@login_required
def mood_chart_view(request):
    year, month = get_month_year(request)
    days = Day.objects.filter(user=request.user, date__year=year, date__month=month).order_by("date")
    moods = [d.mood for d in days if d.mood]
    most_common_mood = Counter(moods).most_common(1)[0][0] if moods else None

    return render(request, "planner/chart/mood.html", {
        "days": days,
        "year": year,
        "month": month,
        "month_name": MONTH_NAMES[month],
        "most_common_mood": most_common_mood,
        "mood_count": len(moods),
    })


@login_required
def productivity_chart_view(request):
    start, end, offset = get_week_range(request)

    days = Day.objects.filter(user=request.user, date__range=(start, end)).order_by("date")
    data = [{"date": d.date.strftime("%d %b"), "completed": d.time_blocks.filter(completed=True).count(), "mood": d.mood or "none"} for d in days]

    return render(request, "planner/chart/productivity.html", {"data": data, "start": start, "end": end, "offset": offset})


@login_required
def search_view(request):
    query = request.GET.get("q", "").strip()
    mood_filter = request.GET.get("mood", "")

    days = Day.objects.filter(user=request.user)
    if query:
        days = days.filter(notes__icontains=query)
    if mood_filter:
        days = days.filter(mood=mood_filter)
    if not query and not mood_filter:
        # Browsing: skip days that hold nothing (a Day row exists as soon as a page is opened).
        days = days.exclude((Q(mood__isnull=True) | Q(mood="")) & Q(notes=""))
    days = days.order_by("-date")

    page = Paginator(days, 20).get_page(request.GET.get("page"))
    keep = request.GET.copy()
    keep.pop("page", None)

    return render(request, "planner/search.html", {
        "days": list(page.object_list),
        "page": page,
        "total": page.paginator.count,
        "query": query,
        "mood_filter": mood_filter,
        "querystring": keep.urlencode(),
    })


def _rows_to_csv(header, rows):
    csv_file = io.StringIO()
    writer = csv.writer(csv_file)
    writer.writerow(header)
    writer.writerows(rows)
    return csv_file.getvalue()


@login_required
def export_data_view(request):
    user = request.user

    days_csv = _rows_to_csv(
        ["date", "mood", "color", "notes", "is_closed", "closed_at"],
        (
            [d.date, d.mood, d.color, d.notes, d.is_closed, d.closed_at]
            for d in Day.objects.filter(user=user).order_by("date")
        ),
    )

    blocks_csv = _rows_to_csv(
        ["date", "title", "start_time", "end_time", "completed"],
        (
            [block.day.date, block.title, block.start_time, block.end_time, block.completed]
            for block in TimeBlock.objects.filter(day__user=user).select_related("day").order_by("day__date", "start_time")
        ),
    )

    reflections_csv = _rows_to_csv(
        ["date", "drain", "small_win"],
        (
            [r.day.date, r.drain, r.small_win]
            for r in EveningReflection.objects.filter(day__user=user).select_related("day").order_by("day__date")
        ),
    )

    habits_csv = _rows_to_csv(
        ["habit", "date"],
        (
            [log.habit.name, log.date]
            for log in HabitLog.objects.filter(habit__user=user).select_related("habit").order_by("habit__name", "date")
        ),
    )

    brain_dump_csv = _rows_to_csv(
        ["text", "list", "done", "created_at"],
        (
            [i.text, i.get_kind_display(), i.done, i.created_at]
            for i in BrainDumpItem.objects.filter(user=user).order_by("created_at", "id")
        ),
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("days.csv", days_csv)
        zf.writestr("time_blocks.csv", blocks_csv)
        zf.writestr("reflections.csv", reflections_csv)
        zf.writestr("habits.csv", habits_csv)
        zf.writestr("brain_dump.csv", brain_dump_csv)

    response = HttpResponse(buffer.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = 'attachment; filename="emotional_planner_export.zip"'
    return response


# ---------------------------------------------------------------- Habits

HABIT_NAME_MAX = 60
MAX_HABITS = 20
MAX_HABITS_TOTAL = 100   # active + put away, so archiving can't be used to pile up rows
HABIT_BACKFILL_DAYS = 14   # how far back a day can still be ticked


def _recent_days(today, count=7):
    return [today - timedelta(days=n) for n in range(count - 1, -1, -1)]


@login_required
def habits_view(request):
    today = date.today()
    if request.method == "POST":
        name = " ".join(request.POST.get("name", "").split())[:HABIT_NAME_MAX]
        if not name:
            messages.error(request, "Give the habit a short name first.")
            return redirect("habits")
        try:
            with transaction.atomic():
                # Lock the user's row so two simultaneous adds can't both pass the limit.
                get_user_model().objects.select_for_update().get(pk=request.user.pk)
                if Habit.objects.filter(user=request.user).count() >= MAX_HABITS_TOTAL:
                    messages.error(request, "You have reached the limit for habits, including ones put away. Delete an old one first.")
                elif Habit.objects.filter(user=request.user, archived=False).count() >= MAX_HABITS:
                    messages.error(request, f"That is plenty for now: {MAX_HABITS} habits at a time.")
                else:
                    Habit.objects.create(user=request.user, name=name)
                    messages.success(request, "Habit added.")
        except IntegrityError:
            messages.error(request, "You already have a habit with that name.")
        return redirect("habits")

    days = _recent_days(today)
    habits = list(Habit.objects.filter(user=request.user, archived=False))
    month_start = today.replace(day=1)
    logs = HabitLog.objects.filter(habit__in=habits, date__gte=min(month_start, days[0]))
    done = {}
    for log in logs:
        done.setdefault(log.habit_id, set()).add(log.date)

    rows = []
    for habit in habits:
        dates = done.get(habit.id, set())
        rows.append({
            "habit": habit,
            "cells": [{"date": d, "done": d in dates, "is_today": d == today} for d in days],
            "done_today": today in dates,
            "month_count": sum(1 for d in dates if d >= month_start),
        })

    return render(request, "planner/habits.html", {
        "rows": rows,
        "today": today,
        "month_name": MONTH_NAMES[today.month],
        "days_so_far": today.day,
        "archived": list(Habit.objects.filter(user=request.user, archived=True)),
    })


@login_required
@require_POST
def toggle_habit(request, habit_id):
    habit = get_object_or_404(Habit, id=habit_id, user=request.user, archived=False)
    today = date.today()
    try:
        target = date.fromisoformat(request.POST.get("date", ""))
    except ValueError:
        target = today
    if target > today or target < today - timedelta(days=HABIT_BACKFILL_DAYS):
        return redirect("habits")
    log, created = HabitLog.objects.get_or_create(habit=habit, date=target)
    if not created:
        log.delete()
    return redirect("habits")


@login_required
@require_POST
def archive_habit(request, habit_id):
    habit = get_object_or_404(Habit, id=habit_id, user=request.user)
    habit.archived = True
    habit.save(update_fields=["archived"])
    messages.success(request, "Habit put away. Your past days are kept.")
    return redirect("habits")


@login_required
@require_POST
def restore_habit(request, habit_id):
    habit = get_object_or_404(Habit, id=habit_id, user=request.user, archived=True)
    try:
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Habit.objects.filter(user=request.user, archived=False).count() >= MAX_HABITS:
                messages.error(request, f"That is plenty for now: {MAX_HABITS} habits at a time.")
            else:
                habit.archived = False
                habit.save(update_fields=["archived"])
                messages.success(request, "Habit is back.")
    except IntegrityError:
        messages.error(request, "You already have an active habit with that name.")
    return redirect("habits")


@login_required
@require_POST
def delete_habit(request, habit_id):
    habit = get_object_or_404(Habit, id=habit_id, user=request.user, archived=True)
    habit.delete()
    messages.success(request, "Habit and its past days deleted.")
    return redirect("habits")


# ------------------------------------------------------------ Brain dump

DUMP_ITEMS_SHOWN = 25   # per list; the rest sit behind "show all" so the page stays light

@login_required
def brain_dump_view(request):
    if request.method == "POST":
        lines = split_dump(request.POST.get("dump", ""))
        if not lines:
            messages.error(request, "Write something first, anything at all.")
            return redirect("brain_dump")
        with transaction.atomic():
            # Lock the user's row so two simultaneous dumps can't both pass the limit.
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            room = MAX_ITEMS_PER_USER - BrainDumpItem.objects.filter(user=request.user).count()
            if room <= 0:
                messages.error(request, "Your brain dump is full. Clear a few finished items first.")
                return redirect("brain_dump")
            BrainDumpItem.objects.bulk_create([
                BrainDumpItem(user=request.user, text=text, kind=classify(text))
                for text in lines[:room]
            ])
        messages.success(request, "Sorted. Move anything that landed in the wrong place.")
        return redirect("brain_dump")

    items = list(BrainDumpItem.objects.filter(user=request.user))
    show_all = request.GET.get("all")
    groups = []
    for value, label in BrainDumpItem.KIND_CHOICES:
        in_kind = [i for i in items if i.kind == value]
        expanded = show_all == value
        groups.append({
            "kind": value,
            "label": label,
            "items": in_kind if expanded else in_kind[:DUMP_ITEMS_SHOWN],
            "hidden": 0 if expanded else max(len(in_kind) - DUMP_ITEMS_SHOWN, 0),
            "count": len(in_kind),
        })
    return render(request, "planner/brain_dump.html", {
        "groups": groups,
        "total": len(items),
        "kinds": BrainDumpItem.KIND_CHOICES,
        "today": date.today(),
    })


@login_required
@require_POST
def brain_dump_item_action(request, item_id):
    item = get_object_or_404(BrainDumpItem, id=item_id, user=request.user)
    action = request.POST.get("action")
    if action == "toggle":
        item.done = not item.done
        item.save(update_fields=["done"])
    elif action == "move" and request.POST.get("kind") in dict(BrainDumpItem.KIND_CHOICES):
        item.kind = request.POST["kind"]
        item.save(update_fields=["kind"])
    elif action == "delete":
        item.delete()
    return redirect("brain_dump")


@login_required
def subscription_view(request):
    """Where the user sees the state of their trial/subscription (always reachable).

    `?checkout=success|canceled` is only the page Stripe sends people back to. It can be
    typed by anyone, so it changes wording only, never access.
    """
    state = billing.get_state(request.user)
    returned = request.GET.get("checkout")
    try:
        attempt = max(0, min(int(request.GET.get("n", "0")), MAX_CONFIRM_REFRESHES))
    except ValueError:
        attempt = 0
    confirming = returned == "success" and state.can_subscribe          # paid, but Stripe's webhook has not arrived yet
    return render(request, "planner/subscription.html", {
        "state": state,
        "checkout_return": returned if returned in ("success", "canceled") else "",
        "confirming": confirming,
        "refresh_again": confirming and attempt < MAX_CONFIRM_REFRESHES,
        "next_attempt": attempt + 1,
    })


# ---------------------------------------------------------------- payments (Stripe)
MAX_CONFIRM_REFRESHES = 6        # about 30 seconds of waiting for the webhook, then stop refreshing
STRIPE_CHECKOUT_PREFIX = "https://checkout.stripe.com/"
STRIPE_PORTAL_PREFIX = "https://billing.stripe.com/"


@login_required
@require_POST
def brain_dump_clear_done(request):
    BrainDumpItem.objects.filter(user=request.user, done=True).delete()
    return redirect("brain_dump")


@login_required
@require_POST
def checkout_view(request):
    """Send the user to Stripe's payment page. Grants nothing: only the webhook does."""
    state = billing.get_state(request.user)
    if not settings.BILLING_CHECKOUT_ENABLED:
        messages.info(request, "Subscribing isn’t available yet.")
        return redirect("subscription")
    if not state.can_subscribe:
        messages.info(request, "You already have a subscription. You can manage it below.")
        return redirect("subscription")

    customer = getattr(getattr(request.user, "subscription", None), "provider_customer_id", "") or "new"
    # Same account + same moment (double click) -> Stripe hands back the same session, not a second one.
    key = f"checkout-{request.user.pk}-{customer}-{int(time.time() // 600)}"
    try:
        url = stripe_gateway.create_checkout_session(
            request.user,
            success_url=request.build_absolute_uri(reverse("subscription")) + "?checkout=success",
            cancel_url=request.build_absolute_uri(reverse("subscription")) + "?checkout=canceled",
            idempotency_key=key,
        )
        if not url.startswith(STRIPE_CHECKOUT_PREFIX):
            raise stripe_gateway.GatewayError("unexpected checkout url")
    except (stripe_gateway.NotConfigured, stripe_gateway.GatewayError):
        logger.exception("Could not start checkout for user %s", request.user.pk)
        messages.error(request, "We couldn’t open the payment page just now. Nothing was charged. Please try again in a moment.")
        return redirect("subscription")
    return redirect(url)


@login_required
@require_POST
def billing_portal_view(request):
    """Stripe's hosted page to update the card, cancel or renew."""
    state = billing.get_state(request.user)
    if not state.can_manage:
        messages.info(request, "There is no paid subscription to manage.")
        return redirect("subscription")
    try:
        url = stripe_gateway.create_portal_session(
            request.user.subscription.provider_customer_id,
            return_url=request.build_absolute_uri(reverse("subscription")),
        )
        if not url.startswith(STRIPE_PORTAL_PREFIX):
            raise stripe_gateway.GatewayError("unexpected portal url")
    except (stripe_gateway.NotConfigured, stripe_gateway.GatewayError):
        logger.exception("Could not open the billing portal for user %s", request.user.pk)
        messages.error(request, "We couldn’t open the billing page just now. Please try again in a moment.")
        return redirect("subscription")
    return redirect(url)


@csrf_exempt
@require_POST
def stripe_webhook_view(request):
    """Stripe tells us what happened. Only correctly signed events are believed."""
    try:
        event = webhooks.verify(request.body, request.META.get("HTTP_STRIPE_SIGNATURE"))
    except webhooks.InvalidWebhook as exc:
        logger.warning("Rejected a Stripe webhook: %s", exc)
        status = 503 if not settings.STRIPE_WEBHOOK_SECRET else 400
        return HttpResponse(status=status)
    outcome = webhooks.handle_event(event)       # an unexpected error -> 500 -> Stripe retries later
    return HttpResponse(outcome, content_type="text/plain")
