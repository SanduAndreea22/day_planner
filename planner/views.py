import csv
import io
import logging
import time
import zipfile
from collections import Counter
from datetime import date, timedelta, time as time_of_day
from calendar import monthrange
from secrets import choice
from types import SimpleNamespace
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.shortcuts import redirect, render, get_object_or_404
from django.http import Http404, HttpResponse, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from . import billing, stripe_gateway, webhooks
from .models import (
    Day, TimeBlock, Quote, EveningReflection, UserProfile, Subscription,
    Habit, HabitLog, BrainDumpItem, JournalEntry, WeekPriority, SleepLog, Routine, RoutineStep, RoutineStepLog, Project, ProjectStep, Note, YearPlan, MonthTheme, YearGoal, Goal, GoalStep, BucketItem, Challenge, ChallengeLog, Workout, Recipe, MealEntry, Book, Course, Lesson, Trip, PackingItem, Chore, RepairItem, ShoppingItem, Person, MonthIncome, BudgetLine, Expense, Feedback,
)
from .braindump import split_dump, classify, MAX_ITEMS_PER_USER, _plain
from .journal_questions import question_for
from .routines import routines_for_day, MAX_ROUTINES, MAX_STEPS, MAX_MINUTES
from .body import parse_hours, sleep_overview
from .week import monday_of, clamp_week, habits_done_per_day
from .challenges import DURATIONS, PRESETS, preset as challenge_preset
from . import money
from .ro import date_ro, WEEKDAYS, greeting, MONTHS
from .habit_stats import streak_numbers, today_overview, month_grid, parse_month, previous_month, next_month
from .forms import RegisterForm, EmailAuthenticationForm, TimeBlockForm, ProfileForm, FeedbackForm
from .decorators import _client_ip, ratelimit_post

logger = logging.getLogger(__name__)


# The home check-in offers five emotions, but the existing Day.mood field is a
# five-step scale (very_bad..very_good). Until a dedicated emotion field exists
# (see README / hand-off notes), each emotion is saved to the nearest existing
# step so the current charts, calendar and weekly view keep working unchanged.
MOOD_CHECKINS = [
    {"key": "happy", "label": "Fericire", "value": "very_good"},
    {"key": "calm", "label": "Calm", "value": "good"},
    {"key": "tired", "label": "Oboseală", "value": "neutral"},
    {"key": "anxious", "label": "Neliniște", "value": "bad"},
    {"key": "sad", "label": "Tristețe", "value": "very_bad"},
]

# Limits that keep one user from creating unbounded rows or text.
MIN_DAY = date(2025, 11, 1)      # same floor the calendar already uses
MAX_DAYS_AHEAD = 366
NOTES_MAX = 10000
REFLECTION_MAX = 5000
MAX_FEEDBACK_PER_USER = 50     # messages kept per person, so the table can't be filled
LOGIN_FAIL_LIMIT = 10            # wrong passwords per account from one address
LOGIN_FAIL_LIMIT_ANY_IP = 50     # wrong passwords per account from all addresses together
LOGIN_FAIL_WINDOW = 900          # seconds

DAY_COLORS = [
    {"value": "red", "label": "Grea", "desc": "o zi care te-a secătuit"},
    {"value": "yellow", "label": "Neuniformă", "desc": "cu urcușuri și coborâșuri"},
    {"value": "green", "label": "Ușoară", "desc": "ușoară și deschisă"},
    {"value": "blue", "label": "Echilibrată", "desc": "liniștită și egală"},
    {"value": "purple", "label": "Plină de viață", "desc": "plină de energie"},
]

MONTH_NAMES = {
    1: "Ianuarie",
    2: "Februarie",
    3: "Martie",
    4: "Aprilie",
    5: "Mai",
    6: "Iunie",
    7: "Iulie",
    8: "August",
    9: "Septembrie",
    10: "Octombrie",
    11: "Noiembrie",
    12: "Decembrie",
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

@ratelimit_post('register', limit=5, period_seconds=3600)
def register_view(request):
    if request.user.is_authenticated:
        return redirect("home")

    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        # Account and trial are created together: never an account without its trial dates.
        try:
            with transaction.atomic():
                user = form.save()
                Subscription.start_trial(user)
        except IntegrityError:
            # Two sign-ups with the same address arrived at once; the database let only one through.
            form.add_error("email", "Există deja un cont cu acest email. Încearcă să intri în cont.")
        else:
            login(request, user)
            UserProfile.objects.update_or_create(user=user, defaults={"welcome_done": False})
            return redirect("welcome")

    return render(request, "planner/auth/register.html", {"form": form})


# ---- Welcome (first minutes after signing up)

# Starter ideas are our own words. Nothing is created unless the person picks it,
# and everything can be changed or deleted later on Obiceiuri and Rutine.
WELCOME_HABITS = {
    "grija": ("Să am grijă de mine", [("8 pahare cu apă", 8), ("O plimbare de 20 de minute", 1), ("10 minute doar pentru mine", 1)]),
    "citit": ("Să citesc mai mult", [("10 pagini citite", 1)]),
    "ordine": ("Să-mi țin gândurile în ordine", [("2 minute pentru gândurile tale", 1)]),
    "planuri": ("Să-mi planific zilele", [("Planul zilei, 3 minute", 1)]),
}
WELCOME_MORNINGS = {
    "calma": ("Fără grabă, am timp pentru mine", [("Un pahar cu apă", 1), ("Întinderi ușoare", 5), ("Planul zilei în Zori", 3)]),
    "fuga": ("În fugă, trebuie să fie scurt", [("Un pahar cu apă", 1), ("Planul zilei în Zori", 3)]),
}


@login_required
def welcome_view(request):
    profile, _ = UserProfile.objects.get_or_create(user=request.user)
    if profile.welcome_done:
        return redirect("home")

    if request.method == "POST":
        if request.POST.get("action") == "skip":
            UserProfile.objects.filter(pk=profile.pk).update(welcome_done=True)
            return redirect("home")

        picked = [k for k in request.POST.getlist("vreau") if k in WELCOME_HABITS]
        morning = request.POST.get("dimineata", "")
        nickname = " ".join(request.POST.get("nume", "").split())[:50]
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            profile = UserProfile.objects.select_for_update().get(pk=profile.pk)
            if nickname and not profile.nickname:
                profile.nickname = nickname
            active = Habit.objects.filter(user=request.user, archived=False).count()
            total = Habit.objects.filter(user=request.user).count()
            have = set(Habit.objects.filter(user=request.user).values_list("name", flat=True))
            for key in dict.fromkeys(picked):
                for name, target in WELCOME_HABITS[key][1]:
                    if name in have or active >= MAX_HABITS or total >= MAX_HABITS_TOTAL:
                        continue
                    Habit.objects.create(user=request.user, name=name, target=target)
                    active += 1
                    total += 1
            if morning in WELCOME_MORNINGS:
                count = Routine.objects.filter(user=request.user).count()
                if count < MAX_ROUTINES and not Routine.objects.filter(user=request.user, name="Dimineața").exists():
                    routine = Routine.objects.create(user=request.user, name="Dimineața", position=count)
                    for pos, (text, minutes) in enumerate(WELCOME_MORNINGS[morning][1][:MAX_STEPS]):
                        RoutineStep.objects.create(routine=routine, text=text, minutes=minutes, position=pos)
            profile.welcome_done = True
            profile.save()
        messages.success(request, "Gata, ți-am pregătit Azi. Poți schimba orice din Obiceiuri și Rutine.")
        return redirect("home")

    return render(request, "planner/welcome.html", {
        "habit_choices": [(k, v[0], ", ".join(n for n, _ in v[1])) for k, v in WELCOME_HABITS.items()],
        "morning_choices": [(k, v[0]) for k, v in WELCOME_MORNINGS.items()],
    })

@ratelimit_post('login', limit=10, period_seconds=300)
def login_view(request):
    if request.user.is_authenticated:
        return redirect("home")

    # Two counters besides the IP limiter above. One is per (account, address): someone
    # hammering an account locks only their own address out, not the real owner. The other
    # is per account across all addresses, with a much higher ceiling, so guessing from many
    # addresses at once is still stopped.
    email_key = ip_key = None
    if request.method == "POST":
        attempted = (request.POST.get("email") or "").strip().lower()[:254]
        email_key = f"loginfail:{attempted}"
        ip_key = f"loginfail:{attempted}:{_client_ip(request)}"
        if cache.get(ip_key, 0) >= LOGIN_FAIL_LIMIT or cache.get(email_key, 0) >= LOGIN_FAIL_LIMIT_ANY_IP:
            messages.error(request, "Prea multe încercări greșite pentru acest cont. Mai încearcă peste câteva minute.")
            return redirect("login")

    form = EmailAuthenticationForm(request.POST or None)
    if request.method == "POST":
        if form.is_valid():
            if email_key:
                cache.delete(email_key)
                cache.delete(ip_key)
            login(request, form.get_user())
            return redirect("home")
        cache.set(email_key, cache.get(email_key, 0) + 1, LOGIN_FAIL_WINDOW)
        cache.set(ip_key, cache.get(ip_key, 0) + 1, LOGIN_FAIL_WINDOW)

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
@ratelimit_post('feedback', limit=10, period_seconds=3600)
def feedback_view(request):
    if request.method == "POST":
        form = FeedbackForm(request.POST)
        if Feedback.objects.filter(user=request.user).count() >= MAX_FEEDBACK_PER_USER:
            messages.error(request, "Ai trimis deja multe mesaje. Mulțumim! Dacă mai ai ceva de spus, scrie-ne pe email.")
            return redirect("feedback")
        if form.is_valid():
            feedback = form.save(commit=False)
            feedback.user = request.user
            feedback.save()
            messages.success(request, "Mulțumim! Mesajul tău a fost trimis.")
            return redirect("feedback")
    else:
        form = FeedbackForm()
    return render(request, "planner/feedback.html", {"form": form})

def _cancel_paid_plan_for_deletion(request, user):
    """Stop the paid plan at Stripe before the account goes, so nobody keeps being charged.

    The plan is cancelled whenever a Stripe subscription id exists, even if our own clock already
    says it expired: Stripe may still be charging (e.g. a renewal we have not heard about).
    Returns False (and tells the user) if Stripe could not be reached: better to ask them
    to try again in a minute than to delete the account and leave a live subscription behind.
    """
    sub = getattr(user, "subscription", None)
    if sub is None or not sub.provider_subscription_id:
        return True
    try:
        stripe_gateway.cancel_subscription(sub.provider_subscription_id)
    except (stripe_gateway.NotConfigured, stripe_gateway.GatewayError):
        logger.exception("Could not cancel the Stripe plan while deleting user %s", user.pk)
        messages.error(request, "Nu am putut anula acum abonamentul la procesatorul de plăți, așa că contul tău nu a fost șters. Încearcă din nou peste câteva minute.")
        return False
    return True


@login_required
@ratelimit_post('delete_account', limit=5, period_seconds=3600)
def delete_account_view(request):
    if request.method == "POST":
        password = request.POST.get("password", "")
        confirm_text = _plain(request.POST.get("confirm_text", "").strip())
        if confirm_text not in ("delete", "sterge"):
            messages.error(request, "Scrie ȘTERGE ca să confirmi. Contul tău nu a fost șters.")
            return redirect("delete_account")
        if request.user.check_password(password):
            user = request.user
            if not _cancel_paid_plan_for_deletion(request, user):
                return redirect("delete_account")
            logout(request)
            user.delete()
            messages.success(request, "Contul tău și toate datele au fost șterse definitiv.")
            return redirect("home")
        messages.error(request, "Parolă greșită. Contul tău nu a fost șters.")
        return redirect("delete_account")
    return render(request, "planner/auth/delete_account.html")

def _azi_context(user, today):
    """What the signed-in home page ("Azi") shows: today's habits, today's
    schedule and a way into the brain dump."""
    habits = list(Habit.objects.filter(user=user, archived=False))
    rows = today_overview(habits, today)
    blocks = list(
        TimeBlock.objects.filter(day__user=user, day__date=today).order_by("start_time")
    )
    profile = getattr(user, "profile", None)
    name = (getattr(profile, "nickname", "") or user.first_name or "").strip()
    done_count = sum(1 for row in rows if row["done"])
    return {
        "today": today,
        "today_label": date_ro(today),
        "greeting": greeting(timezone.localtime().hour),
        "name": name,
        "habit_rows": rows,
        "habits_done": done_count,
        "habits_total": len(rows),
        "sun_percent": round(100 * done_count / len(rows)) if rows else 0,
        "day_complete": bool(rows) and done_count == len(rows),
        "blocks": blocks,
        "routine_cards": routines_for_day(user, today),
        "planned_today": list(BrainDumpItem.objects.filter(user=user, planned_date=today)),
    }


def home_view(request):
    if request.user.is_authenticated:
        if UserProfile.objects.filter(user=request.user, welcome_done=False).exists():
            return redirect("welcome")
        return render(request, "planner/azi.html", _azi_context(request.user, date.today()))

    return render(request, "planner/home.html", {
        "price_year": settings.ZORI_PRICE_YEAR,
        "price_month": settings.ZORI_PRICE_MONTH,
        "refund_days": settings.ZORI_REFUND_DAYS,
        "trial_days": settings.TRIAL_DAYS,
        "today": date.today(),
        "founder_note": settings.ZORI_FOUNDER_NOTE,
        "quote": settings.ZORI_QUOTE,
        "quote_by": settings.ZORI_QUOTE_BY,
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
        message = "Ziua asta a trecut. Mai poți adăuga sau reciti însemnări."
    elif selected_date > date.today():
        message = "Ziua asta încă nu a venit. Planific-o cât de lejer vrei."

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
        messages.error(request, "Alege una dintre culorile din listă.")
        return redirect_to_day(day)
    if color:
        updated = Day.objects.filter(id=day.id, is_closed=False).update(color=color)
        if updated:
            messages.success(request, "Culoarea zilei a fost salvată.")
    return redirect_to_day(day)


@login_required
def set_day_mood(request):
    if request.method != "POST":
        return redirect("today")
    day = get_object_or_404(Day, id=request.POST.get("day_id"), user=request.user)
    mood = request.POST.get("mood")
    if mood and mood not in dict(Day.MOOD_CHOICES):
        if not _is_ajax(request):
            messages.error(request, "Alege una dintre dispozițiile din listă.")
        return _done(request, day, ok=False, error="invalid")
    if mood:
        updated = Day.objects.filter(id=day.id, is_closed=False).update(mood=mood)
        if updated:
            if not _is_ajax(request):
                messages.success(request, "Dispoziția a fost salvată.")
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
        messages.success(request, "Jurnalul a fost salvat.")
    return _done(request, day)


@login_required
def add_timeblock(request):
    day = get_object_or_404(Day, id=request.POST.get("day_id"), user=request.user)
    if day.is_closed:
        messages.error(request, "Ziua asta e închisă și nu se mai poate modifica.")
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
            messages.error(request, "Se suprapune cu un interval pe care îl ai deja în ziua aceea.")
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
        messages.error(request, "Ziua asta e închisă și nu se mai poate modifica.")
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
        messages.error(request, "Ziua asta e închisă și nu se mai poate modifica.")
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
        messages.info(request, "Calendarul începe în noiembrie 2025.")

    first_weekday, total_days = monthrange(year, month)
    start_day = first_weekday          # the week starts on Monday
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
def monthly_overview_view(request):
    year, month = get_month_year(request)

    # Build the full month grid (leading blanks + every day, whether or not
    # it has a Day row), the same way calendar_view does — this used to only
    # loop over logged days, so any day without a row was simply missing
    # from the grid instead of showing as an empty cell in the right place.
    first_weekday, days_in_month = monthrange(year, month)
    start_offset = first_weekday       # the week starts on Monday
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
        interpretation = "Încă nu ai notat nicio dispoziție luna asta."
    elif mood_count < 3:
        interpretation = f"Până acum, {mood_count} {'zi' if mood_count == 1 else 'zile'} cu dispoziție notată."
    else:
        interpretation = f"Cea mai frecventă dispoziție a fost „{mood_labels[dominant_mood]}”."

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


SEARCH_PER_GROUP = 15


@login_required
def search_view(request):
    """One search over everything the user has written: notes, journal,
    projects, the brain dump and the older day pages."""
    query = request.GET.get("q", "").strip()[:100]
    groups = []
    if query:
        user = request.user
        def group(label, queryset, build):
            # Cut in the database, so a user with thousands of notes does not load them all.
            items = [build(row) for row in queryset[:SEARCH_PER_GROUP]]
            if items:
                groups.append({"label": label, "items": items})

        group("Note",
              Note.objects.filter(user=user).filter(Q(title__icontains=query) | Q(text__icontains=query)),
              lambda n: {"title": n.title or "Notă fără titlu", "text": n.text, "url": reverse("note_edit", args=[n.id])})
        group("Jurnal",
              JournalEntry.objects.filter(user=user, text__icontains=query),
              lambda e: {"title": date_ro(e.date), "text": e.text, "url": reverse("journal_day", args=[e.date.year, e.date.month, e.date.day])})
        group("Proiecte",
              Project.objects.filter(user=user).filter(Q(name__icontains=query) | Q(description__icontains=query) | Q(notes__icontains=query)),
              lambda p: {"title": p.name, "text": p.notes or p.description, "url": reverse("project", args=[p.id])})
        group("Oamenii mei",
              Person.objects.filter(user=user).filter(Q(name__icontains=query) | Q(gift_ideas__icontains=query) | Q(note__icontains=query)),
              lambda p: {"title": p.name, "text": p.note or p.gift_ideas, "url": reverse("person", args=[p.id])})
        group("Cumpărături",
              ShoppingItem.objects.filter(user=user, text__icontains=query),
              lambda i: {"title": i.text, "text": i.get_section_display(), "url": reverse("shopping")})
        group("Casă",
              Chore.objects.filter(user=user, name__icontains=query),
              lambda c: {"title": c.name, "text": c.get_room_display(), "url": reverse("chore_edit", args=[c.id])})
        group("Călătorii",
              Trip.objects.filter(user=user).filter(Q(destination__icontains=query) | Q(note__icontains=query)),
              lambda t: {"title": t.destination, "text": t.note, "url": reverse("trip", args=[t.id])})
        group("Învățare",
              Course.objects.filter(user=user).filter(Q(name__icontains=query) | Q(source__icontains=query) | Q(takeaway__icontains=query)),
              lambda c: {"title": c.name, "text": c.takeaway or c.source, "url": reverse("course", args=[c.id])})
        group("Bibliotecă",
              Book.objects.filter(user=user).filter(Q(title__icontains=query) | Q(author__icontains=query) | Q(takeaway__icontains=query)),
              lambda b: {"title": b.title, "text": b.takeaway or b.author, "url": reverse("book_edit", args=[b.id])})
        group("Rețete",
              Recipe.objects.filter(user=user).filter(Q(name__icontains=query) | Q(ingredients__icontains=query)),
              lambda r: {"title": r.name, "text": r.ingredients.replace("\n", ", "), "url": reverse("recipe", args=[r.id])})
        group("Antrenamente",
              Workout.objects.filter(user=user, note__icontains=query),
              lambda w: {"title": f"{w.get_kind_display()}, {date_ro(w.date)}", "text": w.note, "url": reverse("workout_edit", args=[w.id])})
        group("Provocări",
              Challenge.objects.filter(user=user).filter(Q(name__icontains=query) | Q(description__icontains=query)),
              lambda c: {"title": c.name, "text": c.description, "url": reverse("challenge", args=[c.id])})
        group("Lista de vise",
              BucketItem.objects.filter(user=user).filter(Q(text__icontains=query) | Q(memory__icontains=query)),
              lambda b: {"title": b.text, "text": b.memory, "url": reverse("bucket_item", args=[b.id])})
        group("Obiective",
              Goal.objects.filter(user=user).filter(Q(name__icontains=query) | Q(why__icontains=query)),
              lambda g: {"title": g.name, "text": g.why, "url": reverse("goal", args=[g.id])})
        group("Gânduri",
              BrainDumpItem.objects.filter(user=user, text__icontains=query),
              lambda i: {"title": i.get_kind_display(), "text": i.text, "url": reverse("brain_dump")})
        group("Zile mai vechi",
              Day.objects.filter(user=user, notes__icontains=query).order_by("-date"),
              lambda d: {"title": date_ro(d.date), "text": d.notes, "url": reverse("day_detail", args=[d.date.year, d.date.month, d.date.day])})
    return render(request, "planner/search.html", {
        "query": query,
        "groups": groups,
        "total": sum(len(g["items"]) for g in groups),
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
        ["habit", "date", "times_done", "daily_target"],
        (
            [log.habit.name, log.date, log.count, log.habit.target]
            for log in HabitLog.objects.filter(habit__user=user).select_related("habit").order_by("habit__name", "date")
        ),
    )

    journal_csv = _rows_to_csv(
        ["date", "question", "mood", "text"],
        (
            [e.date, e.question, e.get_mood_display(), e.text]
            for e in JournalEntry.objects.filter(user=user).order_by("date")
        ),
    )

    sleep_csv = _rows_to_csv(
        ["date", "hours_slept", "felt", "energy_1_to_5"],
        (
            [n.date, n.hours if n.hours is not None else "", n.get_rested_display(), n.energy or ""]
            for n in SleepLog.objects.filter(user=user).order_by("date")
        ),
    )

    routines_csv = _rows_to_csv(
        ["routine", "step", "minutes", "date_done"],
        (
            [log.step.routine.name, log.step.text, log.step.minutes or "", log.date]
            for log in RoutineStepLog.objects.filter(step__routine__user=user).select_related("step__routine").order_by("date", "step__routine__position", "step__position")
        ),
    )

    projects_csv = _rows_to_csv(
        ["name", "description", "status", "category", "progress_percent", "deadline", "notes"],
        (
            [p.name, p.description, p.get_status_display(), p.get_category_display(), p.progress, p.deadline or "", p.notes]
            for p in Project.objects.filter(user=user).order_by("created_at", "id")
        ),
    )

    notes_csv = _rows_to_csv(
        ["title", "text", "pinned", "created_at", "updated_at"],
        (
            [n.title, n.text, n.pinned, n.created_at, n.updated_at]
            for n in Note.objects.filter(user=user).order_by("created_at", "id")
        ),
    )

    year_plans_csv = _rows_to_csv(
        ["year", "word", "feeling", "went_well", "leaving_behind"],
        (
            [y.year, y.word, y.feeling, y.review_well, y.review_leave]
            for y in YearPlan.objects.filter(user=user).order_by("year")
        ),
    )

    year_themes_csv = _rows_to_csv(
        ["year", "month", "theme"],
        ([t.year, t.month, t.theme] for t in MonthTheme.objects.filter(user=user).order_by("year", "month")),
    )

    year_goals_csv = _rows_to_csv(
        ["year", "goal", "done"],
        ([g.year, g.text, g.done] for g in YearGoal.objects.filter(user=user).order_by("year", "position", "id")),
    )

    goals_csv = _rows_to_csv(
        ["goal", "why", "category", "deadline", "done", "steps"],
        (
            [g.name, g.why, g.category, g.deadline, g.done, " | ".join(f"{'[x]' if st.done else '[ ]'} {st.text}" for st in g.steps.all())]
            for g in Goal.objects.filter(user=user).prefetch_related("steps").order_by("id")
        ),
    )

    bucket_csv = _rows_to_csv(
        ["wish", "category", "done", "done_date", "memory"],
        ([b.text, b.category, b.done, b.done_date, b.memory] for b in BucketItem.objects.filter(user=user).order_by("id")),
    )

    challenges_csv = _rows_to_csv(
        ["challenge", "description", "days", "start_date", "ticked_dates"],
        (
            [c.name, c.description, c.days, c.start_date, " ".join(str(l.date) for l in sorted(c.logs.all(), key=lambda l: l.date))]
            for c in Challenge.objects.filter(user=user).prefetch_related("logs").order_by("id")
        ),
    )

    workouts_csv = _rows_to_csv(
        ["date", "kind", "minutes", "feeling", "note"],
        ([w.date, w.kind, w.minutes, w.feeling, w.note] for w in Workout.objects.filter(user=user).order_by("date", "id")),
    )

    recipes_csv = _rows_to_csv(
        ["name", "tag", "minutes", "servings", "ingredients", "steps"],
        ([r.name, r.tag, r.minutes, r.servings, r.ingredients.replace("\n", " | "), r.steps] for r in Recipe.objects.filter(user=user).order_by("id")),
    )

    meals_csv = _rows_to_csv(
        ["date", "meal", "what"],
        ([m.date, m.slot, m.label] for m in MealEntry.objects.filter(user=user).select_related("recipe").order_by("date", "slot")),
    )

    library_csv = _rows_to_csv(
        ["title", "author", "status", "rating", "finished_date", "takeaway"],
        ([b.title, b.author, b.status, b.rating, b.finished_date, b.takeaway] for b in Book.objects.filter(user=user).order_by("id")),
    )

    courses_csv = _rows_to_csv(
        ["subject", "source", "url", "status", "lessons", "takeaway"],
        (
            [c.name, c.source, c.url, c.status, " | ".join(f"{'[x]' if l.done else '[ ]'} {l.text}" for l in c.lessons.all()), c.takeaway]
            for c in Course.objects.filter(user=user).prefetch_related("lessons").order_by("id")
        ),
    )

    trips_csv = _rows_to_csv(
        ["destination", "status", "start_date", "end_date", "note", "packing_list"],
        (
            [t.destination, t.status, t.start_date, t.end_date, t.note, " | ".join(f"{'[x]' if i.packed else '[ ]'} {i.text}" for i in t.packing.all())]
            for t in Trip.objects.filter(user=user).prefetch_related("packing").order_by("id")
        ),
    )

    expenses_csv = _rows_to_csv(
        ["date", "amount", "category", "note"],
        ([e.date, e.amount, e.category, e.note] for e in Expense.objects.filter(user=user).order_by("date", "id")),
    )

    budget_csv = _rows_to_csv(
        ["kind", "month_or_category", "amount"],
        [["income", i.month, i.amount] for i in MonthIncome.objects.filter(user=user).order_by("month")]
        + [["limit", b.category, b.limit] for b in BudgetLine.objects.filter(user=user).order_by("category")],
    )

    people_csv = _rows_to_csv(
        ["name", "relation", "birth_day", "birth_month", "birth_year", "contact_every_days", "last_contact", "gift_ideas", "note"],
        ([p.name, p.relation, p.birth_day, p.birth_month, p.birth_year, p.contact_every, p.last_contact, p.gift_ideas, p.note]
         for p in Person.objects.filter(user=user).order_by("id")),
    )

    shopping_csv = _rows_to_csv(
        ["item", "section", "bought"],
        ([i.text, i.section, i.bought] for i in ShoppingItem.objects.filter(user=user).order_by("id")),
    )

    chores_csv = _rows_to_csv(
        ["chore", "room", "every_days", "last_done"],
        ([c.name, c.room, c.every_days, c.last_done] for c in Chore.objects.filter(user=user).order_by("id")),
    )

    repairs_csv = _rows_to_csv(
        ["item", "done"],
        ([r.text, r.done] for r in RepairItem.objects.filter(user=user).order_by("id")),
    )

    priorities_csv = _rows_to_csv(
        ["week_starting", "priority", "done"],
        (
            [p.week_start, p.text, p.done]
            for p in WeekPriority.objects.filter(user=user).order_by("week_start", "id")
        ),
    )

    brain_dump_csv = _rows_to_csv(
        ["text", "list", "done", "planned_for", "created_at"],
        (
            [i.text, i.get_kind_display(), i.done, i.planned_date or "", i.created_at]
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
        zf.writestr("journal.csv", journal_csv)
        zf.writestr("week_priorities.csv", priorities_csv)
        zf.writestr("sleep.csv", sleep_csv)
        zf.writestr("routines.csv", routines_csv)
        zf.writestr("projects.csv", projects_csv)
        zf.writestr("notes.csv", notes_csv)
        zf.writestr("goals.csv", goals_csv)
        zf.writestr("bucket_list.csv", bucket_csv)
        zf.writestr("challenges.csv", challenges_csv)
        zf.writestr("workouts.csv", workouts_csv)
        zf.writestr("money_expenses.csv", expenses_csv)
        zf.writestr("money_budget.csv", budget_csv)
        zf.writestr("people.csv", people_csv)
        zf.writestr("shopping.csv", shopping_csv)
        zf.writestr("chores.csv", chores_csv)
        zf.writestr("home_repairs.csv", repairs_csv)
        zf.writestr("trips.csv", trips_csv)
        zf.writestr("learning.csv", courses_csv)
        zf.writestr("library.csv", library_csv)
        zf.writestr("recipes.csv", recipes_csv)
        zf.writestr("meals.csv", meals_csv)
        zf.writestr("year_plans.csv", year_plans_csv)
        zf.writestr("year_month_themes.csv", year_themes_csv)
        zf.writestr("year_goals.csv", year_goals_csv)

    response = HttpResponse(buffer.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = 'attachment; filename="emotional_planner_export.zip"'
    return response


# ---------------------------------------------------------------- Habits

HABIT_NAME_MAX = 60
HABIT_TARGET_MAX = 50
MAX_HABITS = 20
MAX_HABITS_TOTAL = 100   # active + put away, so archiving can't be used to pile up rows
HABIT_BACKFILL_DAYS = 14   # how far back a day can still be ticked
SLEEP_BACKFILL_DAYS = 14


def _month_param(request, source):
    """A "YYYY-MM" the user came from, kept only if it is a month we show."""
    raw = source.get("luna", "")
    today = date.today()
    parsed = parse_month(raw, today)
    return raw if raw and parsed.strftime("%Y-%m") == raw else ""


@login_required
def habits_view(request):
    today = date.today()
    if request.method == "POST":
        name = " ".join(request.POST.get("name", "").split())[:HABIT_NAME_MAX]
        try:
            target = int(request.POST.get("target", "") or 1)
        except ValueError:
            target = 0
        if not name:
            messages.error(request, "Dă obiceiului un nume scurt mai întâi.")
            return redirect("habits")
        if not 1 <= target <= HABIT_TARGET_MAX:
            messages.error(request, f"Câte ori pe zi: un număr între 1 și {HABIT_TARGET_MAX}.")
            return redirect("habits")
        try:
            with transaction.atomic():
                # Lock the user's row so two simultaneous adds can't both pass the limit.
                get_user_model().objects.select_for_update().get(pk=request.user.pk)
                if Habit.objects.filter(user=request.user).count() >= MAX_HABITS_TOTAL:
                    messages.error(request, "Ai atins limita de obiceiuri, cele puse deoparte incluse. Șterge unul vechi mai întâi.")
                elif Habit.objects.filter(user=request.user, archived=False).count() >= MAX_HABITS:
                    messages.error(request, f"Ai atins limita de {MAX_HABITS} de obiceiuri active. Pune unul deoparte sau șterge-l mai întâi.")
                else:
                    Habit.objects.create(user=request.user, name=name, target=target)
                    messages.success(request, "Obiceiul a fost adăugat.")
        except IntegrityError:
            messages.error(request, "Ai deja un obicei cu numele ăsta.")
        return redirect("habits")

    first = parse_month(request.GET.get("luna", ""), today)
    habits = list(Habit.objects.filter(user=request.user, archived=False))
    days, grid = month_grid(habits, first, today, HABIT_BACKFILL_DAYS)
    overview = {row["habit"].id: row for row in today_overview(habits, today)}
    rows = []
    for row in grid:
        info = overview[row["habit"].id]
        rows.append({**row, "streak": info["streak"], "best": info["best"],
                     "restart": info["restart"], "today_count": info["count"]})

    this_month = today.replace(day=1)
    older = previous_month(first)
    return render(request, "planner/habits.html", {
        "rows": rows,
        "days": days,
        "today": today,
        "month_label": f"{MONTHS[first.month - 1]} {first.year}",
        "month_key": first.strftime("%Y-%m"),
        "is_current_month": first == this_month,
        "prev_month": older.strftime("%Y-%m") if parse_month(older.strftime("%Y-%m"), today) == older else "",
        "next_month": next_month(first).strftime("%Y-%m") if first < this_month else "",
        "target_max": HABIT_TARGET_MAX,
        "sleep": sleep_overview(request.user, today),
        "rested_choices": SleepLog.RESTED_CHOICES,
        "archived": list(Habit.objects.filter(user=request.user, archived=True)),
    })


@login_required
@require_POST
def sleep_save(request):
    """Note (or change, or clear) one night. Saving with nothing filled in
    removes that day's entry."""
    today = date.today()
    day = _date_or_none(request.POST.get("date", "")) or today
    if day > today or day < today - timedelta(days=SLEEP_BACKFILL_DAYS):
        raise Http404
    raw_hours = request.POST.get("hours", "").strip()
    hours = parse_hours(raw_hours) if raw_hours else None
    rested = request.POST.get("rested", "")
    if rested not in dict(SleepLog.RESTED_CHOICES):
        rested = ""
    try:
        energy = int(request.POST.get("energy", "") or 0)
    except ValueError:
        energy = -1
    if raw_hours and hours is None:
        messages.error(request, "Orele de somn: un număr între 0 și 16, de exemplu 7 sau 7,5.")
        return redirect("habits")
    if energy not in range(0, 6):
        messages.error(request, "Energia: o notă de la 1 la 5.")
        return redirect("habits")
    if hours is None and not rested and not energy:
        SleepLog.objects.filter(user=request.user, date=day).delete()
        return redirect("habits")
    SleepLog.objects.update_or_create(
        user=request.user, date=day,
        defaults={"hours": hours, "rested": rested, "energy": energy or None},
    )
    messages.success(request, "Salvat.")
    return redirect("habits")


@login_required
@require_POST
def toggle_habit(request, habit_id):
    """Tick a day. One-a-day habits switch on and off; habits with a target
    count up one at a time ("action=dec" takes one back, ticking past the
    target starts the day over)."""
    habit = get_object_or_404(Habit, id=habit_id, user=request.user, archived=False)
    today = date.today()
    try:
        target_day = date.fromisoformat(request.POST.get("date", ""))
    except ValueError:
        target_day = today
    month = _month_param(request, request.POST)
    back = redirect("home" if request.POST.get("next") == "home" else "habits")
    if month and request.POST.get("next") != "home":
        back = redirect(f"{reverse('habits')}?luna={month}")
    if target_day > today or target_day < today - timedelta(days=HABIT_BACKFILL_DAYS):
        return back

    action = request.POST.get("action", "")
    with transaction.atomic():
        log, created = HabitLog.objects.select_for_update().get_or_create(
            habit=habit, date=target_day, defaults={"count": 1}
        )
        if habit.target == 1:
            if not created:
                log.delete()
        elif action == "dec":
            if log.count <= 1:
                log.delete()
            else:
                log.count -= 1
                log.save(update_fields=["count"])
        elif not created:
            if log.count >= habit.target:
                log.delete()          # one tap past the target starts the day over
            else:
                log.count += 1
                log.save(update_fields=["count"])
    return back


@login_required
@require_POST
def archive_habit(request, habit_id):
    habit = get_object_or_404(Habit, id=habit_id, user=request.user)
    habit.archived = True
    habit.save(update_fields=["archived"])
    messages.success(request, "Obiceiul a fost pus deoparte. Zilele de până acum se păstrează.")
    return redirect("habits")


@login_required
@require_POST
def restore_habit(request, habit_id):
    habit = get_object_or_404(Habit, id=habit_id, user=request.user, archived=True)
    try:
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Habit.objects.filter(user=request.user, archived=False).count() >= MAX_HABITS:
                messages.error(request, f"Ai atins limita de {MAX_HABITS} de obiceiuri active. Pune unul deoparte sau șterge-l mai întâi.")
            else:
                habit.archived = False
                habit.save(update_fields=["archived"])
                messages.success(request, "Obiceiul s-a întors.")
    except IntegrityError:
        messages.error(request, "Ai deja un obicei activ cu numele ăsta.")
    return redirect("habits")


@login_required
@require_POST
def delete_habit(request, habit_id):
    habit = get_object_or_404(Habit, id=habit_id, user=request.user, archived=True)
    habit.delete()
    messages.success(request, "Obiceiul și zilele lui au fost șterse.")
    return redirect("habits")


# ------------------------------------------------------------ Brain dump

DUMP_ITEMS_SHOWN = 25   # per list; the rest sit behind "show all" so the page stays light

@login_required
def brain_dump_view(request):
    if request.method == "POST":
        lines = split_dump(request.POST.get("dump", ""))
        if not lines:
            messages.error(request, "Scrie ceva mai întâi, orice îți trece prin cap.")
            return redirect("brain_dump")
        with transaction.atomic():
            # Lock the user's row so two simultaneous dumps can't both pass the limit.
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            room = MAX_ITEMS_PER_USER - BrainDumpItem.objects.filter(user=request.user).count()
            if room <= 0:
                messages.error(request, "Lista ta de gânduri e plină. Șterge mai întâi câteva lucruri terminate.")
                return redirect("brain_dump")
            BrainDumpItem.objects.bulk_create([
                BrainDumpItem(user=request.user, text=text, kind=classify(text))
                for text in lines[:room]
            ])
        messages.success(request, "Gata, le-am sortat. Mută ce a ajuns în locul greșit.")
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


# ---------------------------------------------------------------- Week

MAX_WEEK_PRIORITIES = 3
MAX_BLOCKS_PER_DAY = 30
PLANNABLE_SHOWN = 40


def _date_or_none(raw):
    try:
        return date.fromisoformat(raw)
    except (TypeError, ValueError):
        return None


def _time_or_none(raw):
    try:
        hours, minutes = (int(part) for part in raw.split(":"))
        return time_of_day(hours, minutes)
    except (TypeError, ValueError, AttributeError):
        return None


def _week_url(day):
    monday = monday_of(day)
    return reverse("week_of", args=[monday.year, monday.month, monday.day])


@login_required
def week_view(request, year=None, month=None, day=None):
    today = date.today()
    try:
        anchor = date(year, month, day) if year else today
    except ValueError:
        raise Http404
    start = clamp_week(anchor, today)
    if start is None:
        raise Http404
    days = [start + timedelta(days=n) for n in range(7)]

    blocks = {}
    for block in TimeBlock.objects.filter(day__user=request.user, day__date__range=(days[0], days[-1])).select_related("day").order_by("start_time"):
        blocks.setdefault(block.day.date, []).append(block)
    planned = {}
    for item in BrainDumpItem.objects.filter(user=request.user, planned_date__range=(days[0], days[-1])):
        planned.setdefault(item.planned_date, []).append(item)
    habit_numbers = habits_done_per_day(request.user, days)

    columns = []
    for d in days:
        done, total = habit_numbers.get(d, (0, 0))
        columns.append({
            "date": d,
            "weekday": WEEKDAYS[d.weekday()],
            "is_today": d == today,
            "is_past": d < today,
            "blocks": blocks.get(d, []),
            "planned": planned.get(d, []),
            "habits_done": done,
            "habits_total": total,
            "show_habits": total > 0 and d <= today,
        })

    plannable = list(
        BrainDumpItem.objects.filter(user=request.user, kind=BrainDumpItem.KIND_TASK, done=False, planned_date__isnull=True)[:PLANNABLE_SHOWN]
    )
    priorities = list(WeekPriority.objects.filter(user=request.user, week_start=start))
    last = days[-1]
    return render(request, "planner/week.html", {
        "columns": columns,
        "priorities": priorities,
        "can_add_priority": len(priorities) < MAX_WEEK_PRIORITIES,
        "plannable": plannable,
        "range_label": f"{start.day} {MONTHS[start.month - 1]} – {last.day} {MONTHS[last.month - 1]} {last.year}",
        "week_key": start.isoformat(),
        "is_this_week": start == monday_of(today),
        "prev_url": _week_url(start - timedelta(days=7)) if clamp_week(start - timedelta(days=7), today) else "",
        "next_url": _week_url(start + timedelta(days=7)) if clamp_week(start + timedelta(days=7), today) else "",
    })


def _back_to_week(request, fallback_day):
    """Back to the week the user was looking at (a date inside it), else the
    week of `fallback_day`."""
    shown = _date_or_none(request.POST.get("week", ""))
    return redirect(_week_url(shown or fallback_day))


@login_required
@require_POST
def week_priority_add(request):
    today = date.today()
    start = _date_or_none(request.POST.get("week", ""))
    start = clamp_week(start, today) if start else None
    text = " ".join(request.POST.get("text", "").split())[:100]
    if start is None or not text:
        messages.error(request, "Scrie ce e important în săptămâna asta.")
        return redirect("week")
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        if WeekPriority.objects.filter(user=request.user, week_start=start).count() >= MAX_WEEK_PRIORITIES:
            messages.error(request, f"Trei priorități sunt de ajuns pentru o săptămână.")
        else:
            WeekPriority.objects.create(user=request.user, week_start=start, text=text)
    return redirect(_week_url(start))


@login_required
@require_POST
def week_priority_action(request, priority_id):
    item = get_object_or_404(WeekPriority, id=priority_id, user=request.user)
    action = request.POST.get("action")
    if action == "toggle":
        item.done = not item.done
        item.save(update_fields=["done"])
    elif action == "delete":
        item.delete()
    return redirect(_week_url(item.week_start))


@login_required
@require_POST
def week_block_add(request):
    today = date.today()
    day_date = _date_or_none(request.POST.get("date", ""))
    if day_date is None or clamp_week(day_date, today) is None:
        raise Http404
    title = " ".join(request.POST.get("title", "").split())[:100]
    start_time = _time_or_none(request.POST.get("start_time", ""))
    end_time = _time_or_none(request.POST.get("end_time", ""))
    back = _back_to_week(request, day_date)
    if not title or start_time is None or end_time is None:
        messages.error(request, "Completează titlul, ora de început și ora de sfârșit.")
        return back
    if end_time <= start_time:
        messages.error(request, "Ora de sfârșit trebuie să vină după ora de început.")
        return back
    with transaction.atomic():
        day_obj, _ = Day.objects.get_or_create(user=request.user, date=day_date)
        Day.objects.select_for_update().get(pk=day_obj.pk)
        if day_obj.is_closed:
            messages.error(request, "Ziua asta e închisă și nu se mai poate modifica.")
        elif day_obj.time_blocks.count() >= MAX_BLOCKS_PER_DAY:
            messages.error(request, "Sunt destule lucruri programate într-o singură zi.")
        elif day_obj.time_blocks.filter(start_time__lt=end_time, end_time__gt=start_time).exists():
            messages.error(request, "Se suprapune cu altceva din ziua aceea.")
        else:
            TimeBlock.objects.create(day=day_obj, title=title, start_time=start_time, end_time=end_time)
    return back


@login_required
@require_POST
def week_block_action(request, block_id):
    block = get_object_or_404(TimeBlock, id=block_id, day__user=request.user)
    back = _back_to_week(request, block.day.date)
    if block.day.is_closed:
        messages.error(request, "Ziua asta e închisă și nu se mai poate modifica.")
        return back
    action = request.POST.get("action")
    if action == "toggle":
        block.completed = not block.completed
        block.save(update_fields=["completed"])
    elif action == "delete":
        block.delete()
    return back


@login_required
@require_POST
def plan_dump_item(request, item_id):
    """Put a to-do from the brain dump on a day (or take it off again)."""
    item = get_object_or_404(BrainDumpItem, id=item_id, user=request.user)
    raw = request.POST.get("date", "")
    if raw == "":
        item.planned_date = None
        back_day = date.today()
    else:
        chosen = _date_or_none(raw)
        if chosen is None or clamp_week(chosen, date.today()) is None:
            raise Http404
        item.planned_date = chosen
        back_day = chosen
    item.save(update_fields=["planned_date"])
    return _back_to_week(request, back_day)


# ---------------------------------------------------------------- Money

def _money_back(first):
    return redirect(f"{reverse('money')}?luna={first:%Y-%m}")


@login_required
def money_view(request):
    today = date.today()
    first = money.parse_month(request.GET.get("luna", ""), today)
    nxt = money.shift_month(first, 1)
    expenses = list(Expense.objects.filter(user=request.user, date__gte=first, date__lt=nxt)[:300])
    labels = dict(money.CATEGORIES)
    for e in expenses:
        e.category_label = labels.get(e.category, "Altele")
    summary = money.month_summary(request.user, first)
    return render(request, "planner/money.html", {
        "first": first, "month": f"{first:%Y-%m}", "summary": summary, "expenses": expenses,
        "categories": money.CATEGORIES, "today": today,
        "prev": f"{money.shift_month(first, -1):%Y-%m}" if first > date(2000, 1, 1) else "",
        "next": f"{nxt:%Y-%m}" if nxt <= today.replace(day=1) else "",
    })


@login_required
@require_POST
def expense_add(request):
    today = date.today()
    amount = money.parse_amount(request.POST.get("amount", ""))
    category = request.POST.get("category", "other")
    when = _date_or_none(request.POST.get("date", "")) or today
    first = when.replace(day=1) if date(2000, 1, 1) <= when <= today else today.replace(day=1)
    if amount is None:
        messages.error(request, "Scrie o sumă validă, de exemplu 45,50.")
    elif category not in dict(money.CATEGORIES):
        messages.error(request, "Alege categoria din listă.")
    elif not date(2000, 1, 1) <= when <= today:
        messages.error(request, "Data nu e validă: o cheltuială nu poate fi în viitor.")
    else:
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Expense.objects.filter(user=request.user).count() >= money.MAX_EXPENSES:
                messages.error(request, f"Ai {money.MAX_EXPENSES} de cheltuieli notate, limita. Șterge cele vechi.")
            else:
                Expense.objects.create(user=request.user, date=when, amount=amount, category=category,
                                       note=" ".join(request.POST.get("note", "").split())[:money.NOTE_MAX])
                messages.success(request, "Notat.")
    return _money_back(first)


@login_required
@require_POST
def expense_delete(request, expense_id):
    expense = get_object_or_404(Expense, id=expense_id, user=request.user)
    first = expense.date.replace(day=1)
    expense.delete()
    return _money_back(first)


@login_required
@require_POST
def income_save(request):
    today = date.today()
    first = money.parse_month(request.POST.get("month", ""), today)
    raw = request.POST.get("amount", "").strip()
    if not raw:
        MonthIncome.objects.filter(user=request.user, month=first).delete()
        return _money_back(first)
    amount = money.parse_amount(raw)
    if amount is None:
        messages.error(request, "Scrie o sumă validă, de exemplu 4500.")
    else:
        MonthIncome.objects.update_or_create(user=request.user, month=first, defaults={"amount": amount})
        messages.success(request, "Salvat.")
    return _money_back(first)


@login_required
def money_limits_view(request):
    if request.method == "POST":
        lines, bad = {}, False
        for key, _ in money.CATEGORIES:
            raw = request.POST.get(f"limit_{key}", "").strip()
            if not raw:
                continue
            amount = money.parse_amount(raw)
            if amount is None:
                bad = True
            else:
                lines[key] = amount
        if bad:
            messages.error(request, "Una dintre sume nu e validă. Lasă gol dacă nu vrei un plafon la categoria respectivă.")
            return redirect("money_limits")
        with transaction.atomic():
            BudgetLine.objects.filter(user=request.user).delete()
            BudgetLine.objects.bulk_create([BudgetLine(user=request.user, category=k, limit=v) for k, v in lines.items()])
        messages.success(request, "Plafoanele au fost salvate.")
        return redirect("money")
    limits = dict(BudgetLine.objects.filter(user=request.user).values_list("category", "limit"))
    return render(request, "planner/money_limits.html", {"rows": [(k, label, limits.get(k)) for k, label in money.CATEGORIES]})


# ---------------------------------------------------------------- People

MAX_PEOPLE = 200
PEOPLE_TEXT_MAX = 500
BIRTHDAY_WINDOW_DAYS = 30


def _person_fields(post):
    name = " ".join(post.get("name", "").split())[:60]
    if not name:
        return None, "Scrie un prenume."
    relation = post.get("relation", "friends")
    if relation not in dict(Person.RELATION_CHOICES):
        return None, "Alege relația din listă."
    raw_day, raw_month, raw_year = (post.get(k, "").strip() for k in ("birth_day", "birth_month", "birth_year"))
    day = month = year = None
    if raw_day or raw_month or raw_year:
        try:
            day, month = int(raw_day), int(raw_month)
            year = int(raw_year) if raw_year else None
            date(2000, month, day)                  # 2000 is a leap year, so 29 February is allowed
            if year is not None and not 1900 <= year <= 2100:
                raise ValueError
        except ValueError:
            return None, "Ziua de naștere nu e validă: scrie ziua și luna (anul e opțional)."
    every = None
    if post.get("contact_every", "").strip():
        try:
            every = int(post["contact_every"])
        except ValueError:
            every = 0
        if every not in dict(Person.EVERY_CHOICES):
            return None, "Alege din listă cât de des vrei să ții legătura."
    last = None
    if post.get("last_contact", "").strip():
        last = _date_or_none(post["last_contact"])
        if last is None or not date(2000, 1, 1) <= last <= date.today():
            return None, "Data ultimei discuții nu e validă."
    return {
        "name": name, "relation": relation, "birth_day": day, "birth_month": month, "birth_year": year,
        "contact_every": every, "last_contact": last,
        "gift_ideas": post.get("gift_ideas", "").strip()[:PEOPLE_TEXT_MAX],
        "note": post.get("note", "").strip()[:PEOPLE_TEXT_MAX],
    }, None


def _person_form_context(person):
    return {"person": person, "relations": Person.RELATION_CHOICES, "everys": Person.EVERY_CHOICES,
            "months": list(enumerate(MONTHS, start=1))}


@login_required
def people_view(request):
    today = date.today()
    relation = request.GET.get("relatie", "")
    everyone = list(Person.objects.filter(user=request.user))
    counts = {key: sum(1 for p in everyone if p.relation == key) for key, _ in Person.RELATION_CHOICES}
    if relation not in counts:
        relation = ""
    people = [p for p in everyone if not relation or p.relation == relation]
    birthdays, reach = [], []
    for p in everyone:
        nxt = p.next_birthday(today)
        if nxt and (nxt - today).days <= BIRTHDAY_WINDOW_DAYS:
            p.birthday_in = (nxt - today).days
            p.birthday_on = nxt
            p.turning_age = p.turning(today)
            birthdays.append(p)
        due = p.reach_out_date()
        if due and due <= today:
            p.quiet_days = (today - p.last_contact).days if p.last_contact else None
            reach.append(p)
    birthdays.sort(key=lambda p: (p.birthday_in, p.id))
    reach.sort(key=lambda p: (p.reach_out_date(), p.id))
    return render(request, "planner/people.html", {
        "people": people, "birthdays": birthdays, "reach": reach, "counts": counts, "total": len(everyone),
        "relation": relation, "relations": Person.RELATION_CHOICES,
    })


@login_required
def person_new_view(request):
    if request.method == "POST":
        fields, error = _person_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("person_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Person.objects.filter(user=request.user).count() >= MAX_PEOPLE:
                messages.error(request, f"Ai {MAX_PEOPLE} de persoane, limita. Șterge câteva.")
                return redirect("people")
            person = Person.objects.create(user=request.user, **fields)
        messages.success(request, "Persoana a fost adăugată.")
        return redirect("person", person_id=person.id)
    return render(request, "planner/person_form.html", _person_form_context(None))


@login_required
def person_detail_view(request, person_id):
    person = get_object_or_404(Person, id=person_id, user=request.user)
    today = date.today()
    nxt = person.next_birthday(today)
    due = person.reach_out_date()
    return render(request, "planner/person_detail.html", {
        "person": person, "next_birthday": nxt, "birthday_in": (nxt - today).days if nxt else None,
        "turning": person.turning(today), "reach_due": bool(due and due <= today), "talked_today": person.last_contact == today,
    })


@login_required
def person_edit_view(request, person_id):
    person = get_object_or_404(Person, id=person_id, user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            person.delete()
            messages.success(request, "Persoana a fost ștearsă.")
            return redirect("people")
        fields, error = _person_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("person_edit", person_id=person.id)
        for key, value in fields.items():
            setattr(person, key, value)
        person.save()
        messages.success(request, "Salvat.")
        return redirect("person", person_id=person.id)
    return render(request, "planner/person_form.html", _person_form_context(person))


@login_required
@require_POST
def person_contacted(request, person_id):
    """'We talked today': from the list or from the person's page."""
    person = get_object_or_404(Person, id=person_id, user=request.user)
    person.last_contact = date.today()
    person.save(update_fields=["last_contact"])
    messages.success(request, "Bine că ați vorbit.")
    if request.POST.get("next") == "people":
        return redirect("people")
    return redirect("person", person_id=person.id)


# ---------------------------------------------------------------- Shopping

MAX_SHOPPING = 200


def _add_shopping(user, entries):
    """Add (text, section) pairs, skipping blanks and what is already waiting on the list. Returns (added, hit_limit)."""
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=user.pk)
        existing = ShoppingItem.objects.filter(user=user)
        waiting = {i.text.lower() for i in existing if not i.bought}
        count = existing.count()
        new = []
        for text, section in entries:
            text = " ".join(text.split())[:80]
            if not text or text.lower() in waiting:
                continue
            waiting.add(text.lower())
            new.append(ShoppingItem(user=user, text=text, section=section))
        room = MAX_SHOPPING - count
        ShoppingItem.objects.bulk_create(new[:max(room, 0)])
        return len(new[:max(room, 0)]), len(new) > max(room, 0)


@login_required
def shopping_view(request):
    items = list(ShoppingItem.objects.filter(user=request.user))
    order = [key for key, _ in ShoppingItem.SECTION_CHOICES]
    labels = dict(ShoppingItem.SECTION_CHOICES)
    groups = [{"key": key, "label": labels[key], "items": [i for i in items if i.section == key and not i.bought]} for key in order]
    return render(request, "planner/shopping.html", {
        "groups": [g for g in groups if g["items"]], "bought": [i for i in items if i.bought],
        "waiting": sum(1 for i in items if not i.bought), "sections": ShoppingItem.SECTION_CHOICES,
    })


@login_required
@require_POST
def shopping_add(request):
    section = request.POST.get("section", "other")
    if section not in dict(ShoppingItem.SECTION_CHOICES):
        section = "other"
    if not " ".join(request.POST.get("text", "").split()):
        messages.error(request, "Scrie ce îți trebuie.")
        return redirect("shopping")
    added, limit = _add_shopping(request.user, [(request.POST.get("text", ""), section)])
    if limit:
        messages.error(request, f"Lista are {MAX_SHOPPING} de rânduri, limita. Șterge ce ai cumpărat.")
    elif not added:
        messages.success(request, "Era deja pe listă.")
    return redirect("shopping")


@login_required
@require_POST
def shopping_item_action(request, item_id):
    item = get_object_or_404(ShoppingItem, id=item_id, user=request.user)
    action = request.POST.get("action")
    if action == "toggle":
        item.bought = not item.bought
        item.save(update_fields=["bought"])
    elif action == "delete":
        item.delete()
    return redirect("shopping")


@login_required
@require_POST
def shopping_clear(request):
    deleted, _ = ShoppingItem.objects.filter(user=request.user, bought=True).delete()
    if deleted:
        messages.success(request, "Am scos de pe listă ce ai cumpărat.")
    return redirect("shopping")


@login_required
@require_POST
def recipe_to_shopping(request, recipe_id):
    recipe = get_object_or_404(Recipe, id=recipe_id, user=request.user)
    lines = recipe.ingredient_lines
    if not lines:
        messages.error(request, "Rețeta nu are ingrediente notate.")
        return redirect("recipe", recipe_id=recipe.id)
    added, limit = _add_shopping(request.user, [(line, "other") for line in lines])
    if limit:
        messages.error(request, f"Lista are {MAX_SHOPPING} de rânduri, limita. Am adăugat {added}.")
    elif added:
        messages.success(request, f"Am adăugat {added} ingrediente pe lista de cumpărături.")
    else:
        messages.success(request, "Toate ingredientele erau deja pe listă.")
    return redirect("recipe", recipe_id=recipe.id)


# ---------------------------------------------------------------- Home

MAX_CHORES = 100
MAX_REPAIRS = 100


def _chore_fields(post):
    name = " ".join(post.get("name", "").split())[:80]
    if not name:
        return None, "Dă treburii un nume."
    room = post.get("room", "other")
    if room not in dict(Chore.ROOM_CHOICES):
        return None, "Alege camera din listă."
    try:
        every = int(post.get("every_days", ""))
    except ValueError:
        every = 0
    if every not in dict(Chore.EVERY_CHOICES):
        return None, "Alege cât de des din listă."
    return {"name": name, "room": room, "every_days": every}, None


@login_required
def home_care_view(request):
    today = date.today()
    chores = list(Chore.objects.filter(user=request.user))
    due, coming = [], []
    for c in chores:
        c.due = c.due_date
        c.wait_days = (today - c.due).days
        c.in_days = (c.due - today).days
        c.done_today = c.last_done == today
        (due if c.due <= today else coming).append(c)
    due.sort(key=lambda c: (c.due, c.id))
    coming.sort(key=lambda c: (c.due, c.id))
    repairs = list(RepairItem.objects.filter(user=request.user))
    return render(request, "planner/home_care.html", {
        "due": due, "coming": coming, "total": len(chores),
        "repairs_open": [r for r in repairs if not r.done], "repairs_done": [r for r in repairs if r.done],
    })


@login_required
def chore_new_view(request):
    if request.method == "POST":
        fields, error = _chore_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("chore_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Chore.objects.filter(user=request.user).count() >= MAX_CHORES:
                messages.error(request, f"Ai {MAX_CHORES} de treburi, limita. Șterge câteva.")
                return redirect("home_care")
            Chore.objects.create(user=request.user, **fields)
        messages.success(request, "Treaba a fost adăugată.")
        return redirect("home_care")
    return render(request, "planner/chore_form.html", {"chore": None, "rooms": Chore.ROOM_CHOICES, "everys": Chore.EVERY_CHOICES})


@login_required
def chore_edit_view(request, chore_id):
    chore = get_object_or_404(Chore, id=chore_id, user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            chore.delete()
            messages.success(request, "Treaba a fost ștearsă.")
            return redirect("home_care")
        fields, error = _chore_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("chore_edit", chore_id=chore.id)
        for key, value in fields.items():
            setattr(chore, key, value)
        chore.save()
        messages.success(request, "Salvat.")
        return redirect("home_care")
    return render(request, "planner/chore_form.html", {"chore": chore, "rooms": Chore.ROOM_CHOICES, "everys": Chore.EVERY_CHOICES})


@login_required
@require_POST
def chore_done(request, chore_id):
    """Tick a chore as done today; ticking again the same day undoes it."""
    chore = get_object_or_404(Chore, id=chore_id, user=request.user)
    today = date.today()
    if chore.last_done == today:
        chore.last_done, chore.previous_done = chore.previous_done, None
    else:
        chore.previous_done, chore.last_done = chore.last_done, today
    chore.save(update_fields=["last_done", "previous_done"])
    return redirect("home_care")


@login_required
@require_POST
def repair_add(request):
    text = " ".join(request.POST.get("text", "").split())[:100]
    if not text:
        messages.error(request, "Scrie ce e de reparat sau de cumpărat.")
        return redirect("home_care")
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        if RepairItem.objects.filter(user=request.user).count() >= MAX_REPAIRS:
            messages.error(request, f"Cel mult {MAX_REPAIRS} de lucruri pe listă. Șterge ce s-a rezolvat.")
        else:
            RepairItem.objects.create(user=request.user, text=text)
    return redirect("home_care")


@login_required
@require_POST
def repair_action(request, repair_id):
    item = get_object_or_404(RepairItem, id=repair_id, user=request.user)
    action = request.POST.get("action")
    if action == "toggle":
        item.done = not item.done
        item.save(update_fields=["done"])
    elif action == "delete":
        item.delete()
    return redirect("home_care")


# ---------------------------------------------------------------- Trips

MAX_TRIPS = 100
MAX_PACKING = 60
TRIP_NOTE_MAX = 1000
STARTER_PACKING = [
    "Încărcătoare și adaptor", "Medicamente personale", "Periuță și produse de igienă",
    "Haine potrivite pentru vreme", "Pantofi comozi", "Ceva de citit", "Sticlă de apă", "Ochelari de soare",
]


def _trip_fields(post):
    destination = " ".join(post.get("destination", "").split())[:80]
    if not destination:
        return None, "Scrie unde vrei să ajungi."
    status = post.get("status", "dreaming")
    if status not in dict(Trip.STATUS_CHOICES):
        return None, "Alege dintre variantele din listă."
    dates = []
    for key in ("start_date", "end_date"):
        raw = post.get(key, "").strip()
        value = None
        if raw:
            value = _date_or_none(raw)
            if value is None or not date(2000, 1, 1) <= value <= date(2100, 1, 1):
                return None, "Una dintre date nu e validă."
        dates.append(value)
    if dates[0] and dates[1] and dates[1] < dates[0]:
        return None, "Întoarcerea nu poate fi înainte de plecare."
    return {"destination": destination, "status": status, "start_date": dates[0], "end_date": dates[1],
            "note": post.get("note", "").strip()[:TRIP_NOTE_MAX]}, None


@login_required
def trips_view(request):
    today = date.today()
    state = request.GET.get("stare", "")
    mine = Trip.objects.filter(user=request.user).annotate(
        packing_total=Count("packing"), packing_done=Count("packing", filter=Q(packing__packed=True)))
    counts = {key: mine.filter(status=key).count() for key, _ in Trip.STATUS_CHOICES}
    trips = list(mine.filter(status=state) if state in counts else mine)
    if state not in counts:
        state = ""
    rank = {"booked": 0, "planning": 1, "dreaming": 2, "been": 3}

    def order(t):
        # Coming trips first, soonest on top (no date last); trips already taken last, most recent first.
        if t.status == "been":
            return (3, -(t.start_date.toordinal() if t.start_date else 0))
        return (rank[t.status], t.start_date.toordinal() if t.start_date else date.max.toordinal())

    trips.sort(key=order)
    for t in trips:
        t.days_left = (t.start_date - today).days if t.start_date and t.start_date >= today and t.status != "been" else None
    return render(request, "planner/trips.html", {
        "trips": trips, "state": state, "counts": counts, "total": sum(counts.values()), "statuses": Trip.STATUS_CHOICES,
    })


@login_required
def trip_new_view(request):
    if request.method == "POST":
        fields, error = _trip_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("trip_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Trip.objects.filter(user=request.user).count() >= MAX_TRIPS:
                messages.error(request, f"Ai {MAX_TRIPS} de călătorii, limita. Șterge câteva vechi.")
                return redirect("trips")
            trip = Trip.objects.create(user=request.user, **fields)
        messages.success(request, "Călătoria a fost adăugată.")
        return redirect("trip", trip_id=trip.id)
    return render(request, "planner/trip_form.html", {"trip": None, "statuses": Trip.STATUS_CHOICES})


@login_required
def trip_detail_view(request, trip_id):
    trip = get_object_or_404(Trip, id=trip_id, user=request.user)
    items = list(trip.packing.all())
    packed = sum(1 for i in items if i.packed)
    today = date.today()
    return render(request, "planner/trip_detail.html", {
        "trip": trip, "items": items, "packed": packed,
        "progress": round(100 * packed / len(items)) if items else 0,
        "can_add": len(items) < MAX_PACKING,
        "days_left": (trip.start_date - today).days if trip.start_date and trip.start_date >= today and trip.status != "been" else None,
    })


@login_required
def trip_edit_view(request, trip_id):
    trip = get_object_or_404(Trip, id=trip_id, user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            trip.delete()
            messages.success(request, "Călătoria a fost ștearsă.")
            return redirect("trips")
        fields, error = _trip_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("trip_edit", trip_id=trip.id)
        for key, value in fields.items():
            setattr(trip, key, value)
        trip.save()
        messages.success(request, "Salvat.")
        return redirect("trip", trip_id=trip.id)
    return render(request, "planner/trip_form.html", {"trip": trip, "statuses": Trip.STATUS_CHOICES})


@login_required
@require_POST
def packing_add(request, trip_id):
    trip = get_object_or_404(Trip, id=trip_id, user=request.user)
    starter = request.POST.get("action") == "starter"
    texts = STARTER_PACKING if starter else [" ".join(request.POST.get("text", "").split())[:60]]
    texts = [t for t in texts if t]
    if not texts:
        messages.error(request, "Scrie ce iei cu tine.")
        return redirect("trip", trip_id=trip.id)
    with transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=request.user.pk)
        count = trip.packing.count()
        if starter and count:
            messages.error(request, "Lista de bază se poate adăuga doar la o listă goală.")
        elif count + len(texts) > MAX_PACKING:
            messages.error(request, f"Cel mult {MAX_PACKING} de lucruri pe listă.")
        else:
            PackingItem.objects.bulk_create([PackingItem(trip=trip, text=t, position=count + n) for n, t in enumerate(texts)])
    return redirect("trip", trip_id=trip.id)


@login_required
@require_POST
def packing_item_action(request, item_id):
    item = get_object_or_404(PackingItem, id=item_id, trip__user=request.user)
    trip_id = item.trip_id
    action = request.POST.get("action")
    if action == "toggle":
        item.packed = not item.packed
        item.save(update_fields=["packed"])
    elif action == "delete":
        item.delete()
    return redirect("trip", trip_id=trip_id)


# ---------------------------------------------------------------- Learning

MAX_COURSES = 100
MAX_LESSONS = 40
COURSE_TAKEAWAY_MAX = 600


def _course_fields(post):
    name = " ".join(post.get("name", "").split())[:80]
    if not name:
        return None, "Dă subiectului un nume."
    status = post.get("status", "to_start")
    if status not in dict(Course.STATUS_CHOICES):
        return None, "Alege dintre variantele din listă."
    url = post.get("url", "").strip()
    if url:
        # Only plain web links: a stored "javascript:" address would run when clicked.
        if len(url) > 200 or not url.lower().startswith(("http://", "https://")) or " " in url:
            return None, "Linkul trebuie să înceapă cu http:// sau https://."
    return {"name": name, "source": " ".join(post.get("source", "").split())[:100], "url": url, "status": status}, None


def _sync_course(course):
    """With lessons, the status follows them: none done = to start, some = learning, all = done."""
    total = course.lessons.count()
    if total:
        done = course.lessons.filter(done=True).count()
        course.status = "done" if done == total else ("learning" if done else "to_start")
        course.save(update_fields=["status"])


def _course_progress(course, total, done):
    if total:
        return round(100 * done / total)
    return 100 if course.status == "done" else 0


@login_required
def courses_view(request):
    state = request.GET.get("stare", "")
    qs = Course.objects.filter(user=request.user).annotate(
        lessons_total=Count("lessons"), lessons_done=Count("lessons", filter=Q(lessons__done=True)))
    counts = {key: qs.filter(status=key).count() for key, _ in Course.STATUS_CHOICES}
    if state in counts:
        qs = qs.filter(status=state)
    else:
        state = ""
    courses = list(qs)
    for c in courses:
        c.progress = _course_progress(c, c.lessons_total, c.lessons_done)
    return render(request, "planner/courses.html", {
        "courses": courses, "state": state, "counts": counts, "total": sum(counts.values()), "statuses": Course.STATUS_CHOICES,
    })


@login_required
def course_new_view(request):
    if request.method == "POST":
        fields, error = _course_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("course_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Course.objects.filter(user=request.user).count() >= MAX_COURSES:
                messages.error(request, f"Ai {MAX_COURSES} de subiecte, limita. Șterge unul terminat.")
                return redirect("courses")
            course = Course.objects.create(user=request.user, **fields)
        messages.success(request, "Subiectul a fost adăugat. Poți să-l împarți în lecții.")
        return redirect("course", course_id=course.id)
    return render(request, "planner/course_form.html", {"course": None, "statuses": Course.STATUS_CHOICES})


@login_required
def course_detail_view(request, course_id):
    course = get_object_or_404(Course, id=course_id, user=request.user)
    if request.method == "POST":
        course.takeaway = request.POST.get("takeaway", "").strip()[:COURSE_TAKEAWAY_MAX]
        course.save(update_fields=["takeaway"])
        messages.success(request, "Notița a fost salvată.")
        return redirect("course", course_id=course.id)
    lessons = list(course.lessons.all())
    done = sum(1 for l in lessons if l.done)
    return render(request, "planner/course_detail.html", {
        "course": course, "lessons": lessons, "lessons_done": done,
        "progress": _course_progress(course, len(lessons), done), "can_add": len(lessons) < MAX_LESSONS,
    })


@login_required
def course_edit_view(request, course_id):
    course = get_object_or_404(Course, id=course_id, user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            course.delete()
            messages.success(request, "Subiectul a fost șters.")
            return redirect("courses")
        fields, error = _course_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("course_edit", course_id=course.id)
        if course.lessons.exists():
            fields.pop("status")                    # with lessons, ticking them decides the status
        for key, value in fields.items():
            setattr(course, key, value)
        course.save()
        messages.success(request, "Salvat.")
        return redirect("course", course_id=course.id)
    return render(request, "planner/course_form.html", {"course": course, "statuses": Course.STATUS_CHOICES, "has_lessons": course.lessons.exists()})


@login_required
@require_POST
def lesson_add(request, course_id):
    course = get_object_or_404(Course, id=course_id, user=request.user)
    text = " ".join(request.POST.get("text", "").split())[:100]
    if not text:
        messages.error(request, "Scrie lecția.")
    else:
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            count = course.lessons.count()
            if count >= MAX_LESSONS:
                messages.error(request, f"Cel mult {MAX_LESSONS} de lecții. Poți grupa mai multe într-una.")
            else:
                Lesson.objects.create(course=course, text=text, position=count)
                _sync_course(course)
    return redirect("course", course_id=course.id)


@login_required
@require_POST
def lesson_action(request, lesson_id):
    lesson = get_object_or_404(Lesson, id=lesson_id, course__user=request.user)
    course = lesson.course
    action = request.POST.get("action")
    if action == "toggle":
        lesson.done = not lesson.done
        lesson.save(update_fields=["done"])
    elif action == "delete":
        lesson.delete()
    _sync_course(course)
    return redirect("course", course_id=course.id)


# ---------------------------------------------------------------- Library

MAX_BOOKS = 500
BOOK_TAKEAWAY_MAX = 600


def _book_fields(post):
    title = " ".join(post.get("title", "").split())[:100]
    if not title:
        return None, "Scrie titlul cărții."
    status = post.get("status", "to_read")
    if status not in dict(Book.STATUS_CHOICES):
        return None, "Alege dintre variantele din listă."
    rating = None
    if post.get("rating", "").strip():
        try:
            rating = int(post.get("rating"))
        except ValueError:
            rating = 0
        if not 1 <= rating <= 5:
            return None, "Evaluarea e între 1 și 5 stele."
    finished = None
    if status == "read":
        raw = post.get("finished_date", "").strip()
        if raw:
            finished = _date_or_none(raw)
            if finished is None or not date(1950, 1, 1) <= finished <= date.today():
                return None, "Data trebuie să fie de azi sau din trecut."
        else:
            finished = date.today()
    return {
        "title": title, "author": " ".join(post.get("author", "").split())[:80], "status": status,
        "rating": rating, "finished_date": finished, "takeaway": post.get("takeaway", "").strip()[:BOOK_TAKEAWAY_MAX],
    }, None


@login_required
def library_view(request):
    state = request.GET.get("stare", "")
    mine = Book.objects.filter(user=request.user)
    counts = {key: mine.filter(status=key).count() for key, _ in Book.STATUS_CHOICES}
    books = mine.filter(status=state) if state in counts else mine
    if state not in counts:
        state = ""
    year = date.today().year
    return render(request, "planner/library.html", {
        "books": list(books), "state": state, "counts": counts, "total": sum(counts.values()),
        "statuses": Book.STATUS_CHOICES, "year": year,
        "read_this_year": mine.filter(status="read", finished_date__year=year).count(),
    })


@login_required
def book_new_view(request):
    if request.method == "POST":
        fields, error = _book_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("book_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Book.objects.filter(user=request.user).count() >= MAX_BOOKS:
                messages.error(request, f"Biblioteca a ajuns la {MAX_BOOKS} de cărți, limita.")
                return redirect("library")
            Book.objects.create(user=request.user, **fields)
        messages.success(request, "Cartea a intrat în bibliotecă.")
        return redirect("library")
    return render(request, "planner/book_form.html", {"book": None, "statuses": Book.STATUS_CHOICES, "today": date.today()})


@login_required
def book_edit_view(request, book_id):
    book = get_object_or_404(Book, id=book_id, user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            book.delete()
            messages.success(request, "Cartea a fost ștearsă din bibliotecă.")
            return redirect("library")
        fields, error = _book_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("book_edit", book_id=book.id)
        for key, value in fields.items():
            setattr(book, key, value)
        book.save()
        messages.success(request, "Salvat.")
        return redirect("library")
    return render(request, "planner/book_form.html", {"book": book, "statuses": Book.STATUS_CHOICES, "today": date.today()})


# ---------------------------------------------------------------- Meals and recipes

MAX_RECIPES = 200


def _recipe_fields(post):
    name = " ".join(post.get("name", "").split())[:80]
    if not name:
        return None, "Dă rețetei un nume."
    tag = post.get("tag", "other")
    if tag not in dict(Recipe.TAG_CHOICES):
        return None, "Alege dintre variantele din listă."

    def number(key, high):
        raw = post.get(key, "").strip()
        if not raw:
            return None, None
        try:
            value = int(raw)
        except ValueError:
            return None, "Timpul și numărul de porții trebuie să fie numere."
        return (value, None) if 1 <= value <= high else (None, "Timpul sau numărul de porții e în afara limitelor.")

    minutes, bad = number("minutes", 1440)
    if bad:
        return None, bad
    servings, bad = number("servings", 50)
    if bad:
        return None, bad
    return {
        "name": name, "tag": tag, "minutes": minutes, "servings": servings,
        "ingredients": "\n".join(line.strip()[:120] for line in post.get("ingredients", "").splitlines() if line.strip())[:2000],
        "steps": post.get("steps", "").strip()[:4000],
    }, None


@login_required
def recipes_view(request):
    tag = request.GET.get("tip", "")
    mine = Recipe.objects.filter(user=request.user)
    total = mine.count()
    recipes = mine.filter(tag=tag) if tag in dict(Recipe.TAG_CHOICES) else mine
    return render(request, "planner/recipes.html", {
        "recipes": list(recipes), "tag": tag if tag in dict(Recipe.TAG_CHOICES) else "", "tags": Recipe.TAG_CHOICES, "total": total,
    })


@login_required
def recipe_new_view(request):
    if request.method == "POST":
        fields, error = _recipe_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("recipe_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Recipe.objects.filter(user=request.user).count() >= MAX_RECIPES:
                messages.error(request, f"Ai {MAX_RECIPES} de rețete, limita. Șterge câteva pe care nu le mai faci.")
                return redirect("recipes")
            recipe = Recipe.objects.create(user=request.user, **fields)
        messages.success(request, "Rețeta a fost salvată.")
        return redirect("recipe", recipe_id=recipe.id)
    return render(request, "planner/recipe_form.html", {"recipe": None, "tags": Recipe.TAG_CHOICES})


@login_required
def recipe_detail_view(request, recipe_id):
    recipe = get_object_or_404(Recipe, id=recipe_id, user=request.user)
    return render(request, "planner/recipe_detail.html", {"recipe": recipe})


@login_required
def recipe_edit_view(request, recipe_id):
    recipe = get_object_or_404(Recipe, id=recipe_id, user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            with transaction.atomic():
                # Meals planned with this recipe keep its name as free text.
                MealEntry.objects.filter(user=request.user, recipe=recipe).update(text=recipe.name[:80])
                recipe.delete()
            messages.success(request, "Rețeta a fost ștearsă. Zilele în care o planificasem păstrează numele ei.")
            return redirect("recipes")
        fields, error = _recipe_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("recipe_edit", recipe_id=recipe.id)
        for key, value in fields.items():
            setattr(recipe, key, value)
        recipe.save()
        messages.success(request, "Salvat.")
        return redirect("recipe", recipe_id=recipe.id)
    return render(request, "planner/recipe_form.html", {"recipe": recipe, "tags": Recipe.TAG_CHOICES})


@login_required
def meals_view(request, year=None, month=None, day=None):
    today = date.today()
    try:
        anchor = date(year, month, day) if year else today
    except ValueError:
        raise Http404
    start = clamp_week(anchor, today)
    if start is None:
        raise Http404
    days = [start + timedelta(days=n) for n in range(7)]
    entries = {(e.date, e.slot): e for e in MealEntry.objects.filter(user=request.user, date__range=(days[0], days[-1])).select_related("recipe")}
    columns = [{
        "date": d, "weekday": WEEKDAYS[d.weekday()], "is_today": d == today,
        "slots": [{"slot": slot, "label": label, "entry": entries.get((d, slot))} for slot, label in MealEntry.SLOT_CHOICES],
    } for d in days]
    prev_start, next_start = start - timedelta(days=7), start + timedelta(days=7)
    return render(request, "planner/meals.html", {
        "columns": columns, "start": start, "end": days[-1], "is_this_week": start == monday_of(today),
        "prev_week": prev_start if clamp_week(prev_start, today) else None,
        "next_week": next_start if clamp_week(next_start, today) else None,
        "recipes": list(Recipe.objects.filter(user=request.user)),
    })


@login_required
@require_POST
def meal_day(request):
    today = date.today()
    day = _date_or_none(request.POST.get("date", ""))
    if day is None or clamp_week(day, today) is None:
        raise Http404
    mine = {str(r.id): r for r in Recipe.objects.filter(user=request.user)}
    with transaction.atomic():
        for slot, _label in MealEntry.SLOT_CHOICES:
            recipe = mine.get(request.POST.get(f"recipe_{slot}", ""))
            text = " ".join(request.POST.get(f"text_{slot}", "").split())[:80]
            if recipe:
                MealEntry.objects.update_or_create(user=request.user, date=day, slot=slot, defaults={"recipe": recipe, "text": ""})
            elif text:
                MealEntry.objects.update_or_create(user=request.user, date=day, slot=slot, defaults={"recipe": None, "text": text})
            else:
                MealEntry.objects.filter(user=request.user, date=day, slot=slot).delete()
    messages.success(request, "Ziua a fost salvată.")
    return redirect("meals_week", year=day.year, month=day.month, day=day.day)


# ---------------------------------------------------------------- Workouts

MAX_WORKOUTS_PER_DAY = 10
MAX_WORKOUTS = 5000


def _workout_fields(post):
    kind = post.get("kind", "")
    if kind not in dict(Workout.KIND_CHOICES):
        return None, "Alege tipul antrenamentului."
    try:
        minutes = int(post.get("minutes", ""))
    except ValueError:
        minutes = 0
    if not 1 <= minutes <= 600:
        return None, "Durata trebuie să fie între 1 și 600 de minute."
    when = _date_or_none(post.get("date", "").strip() or date.today().isoformat())
    if when is None or not date(2000, 1, 1) <= when <= date.today():
        return None, "Data trebuie să fie de azi sau din trecut."
    feeling = None
    if post.get("feeling", "").strip():
        try:
            feeling = int(post.get("feeling"))
        except ValueError:
            feeling = 0
        if feeling not in dict(Workout.FEELING_CHOICES):
            return None, "Alege dintre variantele din listă."
    return {"kind": kind, "minutes": minutes, "date": when, "feeling": feeling,
            "note": " ".join(post.get("note", "").split())[:200]}, None


def _workout_summary(qs):
    rows = list(qs.values_list("date", "kind", "minutes"))
    kinds = Counter(k for _, k, _ in rows)
    labels = dict(Workout.KIND_CHOICES)
    return {
        "count": len(rows),
        "minutes": sum(m for _, _, m in rows),
        "days": len({d for d, _, _ in rows}),
        "kinds": [{"label": labels[k], "count": c} for k, c in kinds.most_common()],
    }


@login_required
def workouts_view(request):
    today = date.today()
    raw = request.GET.get("luna", "")
    try:
        year, month = (int(x) for x in raw.split("-"))
        first = date(year, month, 1)
    except (ValueError, TypeError):
        first = today.replace(day=1)
    if not date(today.year - 5, 1, 1) <= first <= today.replace(day=1):
        first = today.replace(day=1)
    next_first = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    prev_first = (first - timedelta(days=1)).replace(day=1)
    mine = Workout.objects.filter(user=request.user)
    month_qs = mine.filter(date__gte=first, date__lt=next_first)
    week_start = monday_of(today)
    return render(request, "planner/workouts.html", {
        "workouts": list(month_qs),
        "month_summary": _workout_summary(month_qs),
        "week_summary": _workout_summary(mine.filter(date__gte=week_start, date__lte=week_start + timedelta(days=6))),
        "first": first, "is_current": first == today.replace(day=1),
        "prev": prev_first.strftime("%Y-%m") if prev_first >= date(today.year - 5, 1, 1) else None,
        "next": next_first.strftime("%Y-%m") if next_first <= today.replace(day=1) else None,
    })


@login_required
def workout_new_view(request):
    if request.method == "POST":
        fields, error = _workout_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("workout_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            mine = Workout.objects.filter(user=request.user)
            if mine.count() >= MAX_WORKOUTS or mine.filter(date=fields["date"]).count() >= MAX_WORKOUTS_PER_DAY:
                messages.error(request, "Ai atins limita de antrenamente pentru ziua aceea sau pentru jurnal.")
                return redirect("workouts")
            Workout.objects.create(user=request.user, **fields)
        messages.success(request, "Antrenament notat. Bravo că ai apărut.")
        return redirect("workouts")
    return render(request, "planner/workout_form.html", {"workout": None, "kinds": Workout.KIND_CHOICES, "feelings": Workout.FEELING_CHOICES, "today": date.today()})


@login_required
def workout_edit_view(request, workout_id):
    workout = get_object_or_404(Workout, id=workout_id, user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            workout.delete()
            messages.success(request, "Antrenamentul a fost șters.")
            return redirect("workouts")
        fields, error = _workout_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("workout_edit", workout_id=workout.id)
        for key, value in fields.items():
            setattr(workout, key, value)
        workout.save()
        messages.success(request, "Salvat.")
        return redirect("workouts")
    return render(request, "planner/workout_form.html", {"workout": workout, "kinds": Workout.KIND_CHOICES, "feelings": Workout.FEELING_CHOICES, "today": date.today()})


# ---------------------------------------------------------------- Challenges

MAX_CHALLENGES = 30


def _challenge_fields(post, creating):
    name = " ".join(post.get("name", "").split())[:60]
    if not name:
        return None, "Dă provocării un nume."
    fields = {"name": name, "description": " ".join(post.get("description", "").split())[:160]}
    if creating:
        try:
            days = int(post.get("days", ""))
        except ValueError:
            days = 0
        if days not in DURATIONS:
            return None, "Alege durata din listă."
        raw = post.get("start_date", "").strip()
        start = _date_or_none(raw) if raw else date.today()
        today = date.today()
        if start is None or not today - timedelta(days=7) <= start <= today + timedelta(days=90):
            return None, "Începutul poate fi cel mult cu o săptămână în urmă sau peste trei luni."
        fields.update(days=days, start_date=start)
    return fields, None


def _challenge_state(ch, today):
    if today < ch.start_date:
        return "upcoming"
    return "finished" if today > ch.end_date else "active"


@login_required
def challenges_view(request):
    today = date.today()
    items = list(Challenge.objects.filter(user=request.user).annotate(done_count=Count("logs")))
    groups = {"active": [], "upcoming": [], "finished": []}
    for ch in items:
        ch.state = _challenge_state(ch, today)
        ch.day_no = (today - ch.start_date).days + 1 if ch.state == "active" else None
        ch.percent = round(100 * ch.done_count / ch.days)
        groups[ch.state].append(ch)
    return render(request, "planner/challenges.html", {
        "active": groups["active"], "upcoming": groups["upcoming"], "finished": groups["finished"],
        "total": len(items),
    })


@login_required
def challenge_new_view(request):
    if request.method == "POST":
        fields, error = _challenge_fields(request.POST, creating=True)
        if error:
            messages.error(request, error)
            return redirect("challenge_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Challenge.objects.filter(user=request.user).count() >= MAX_CHALLENGES:
                messages.error(request, f"Sunt destule provocări: cel mult {MAX_CHALLENGES}. Șterge una încheiată.")
                return redirect("challenges")
            ch = Challenge.objects.create(user=request.user, **fields)
        messages.success(request, "Provocarea a pornit. O zi ratată nu o strică, o continui când vrei.")
        return redirect("challenge", challenge_id=ch.id)
    chosen = challenge_preset(request.GET.get("model", ""))
    return render(request, "planner/challenge_form.html", {
        "challenge": None, "presets": PRESETS, "chosen": chosen, "durations": DURATIONS, "today": date.today(),
        "initial": {"name": chosen["name"], "description": chosen["description"], "days": chosen["days"]} if chosen else {"name": "", "description": "", "days": 30},
    })


@login_required
def challenge_detail_view(request, challenge_id):
    ch = get_object_or_404(Challenge, id=challenge_id, user=request.user)
    today = date.today()
    ticked = set(ch.logs.values_list("date", flat=True))
    grid = []
    for n in range(ch.days):
        d = ch.start_date + timedelta(days=n)
        grid.append({"n": n + 1, "date": d, "done": d in ticked, "is_today": d == today, "future": d > today})
    state = _challenge_state(ch, today)
    return render(request, "planner/challenge_detail.html", {
        "ch": ch, "grid": grid, "state": state, "done_count": len(ticked),
        "percent": round(100 * len(ticked) / ch.days),
        "day_no": (today - ch.start_date).days + 1 if state == "active" else None,
    })


@login_required
@require_POST
def challenge_day(request, challenge_id):
    ch = get_object_or_404(Challenge, id=challenge_id, user=request.user)
    day = _date_or_none(request.POST.get("date", ""))
    if day is None or not ch.start_date <= day <= ch.end_date or day > date.today():
        messages.error(request, "Poți bifa doar zilele provocării care au început.")
        return redirect("challenge", challenge_id=ch.id)
    log = ChallengeLog.objects.filter(challenge=ch, date=day)
    if log.exists():
        log.delete()
    else:
        ChallengeLog.objects.get_or_create(challenge=ch, date=day)
    return redirect("challenge", challenge_id=ch.id)


@login_required
def challenge_edit_view(request, challenge_id):
    ch = get_object_or_404(Challenge, id=challenge_id, user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            ch.delete()
            messages.success(request, "Provocarea a fost ștearsă.")
            return redirect("challenges")
        fields, error = _challenge_fields(request.POST, creating=False)
        if error:
            messages.error(request, error)
            return redirect("challenge_edit", challenge_id=ch.id)
        ch.name, ch.description = fields["name"], fields["description"]
        ch.save(update_fields=["name", "description"])
        messages.success(request, "Salvat.")
        return redirect("challenge", challenge_id=ch.id)
    return render(request, "planner/challenge_form.html", {"challenge": ch, "initial": {"name": ch.name, "description": ch.description}})


# ---------------------------------------------------------------- Bucket list

MAX_BUCKET = 200
BUCKET_MEMORY_MAX = 600


def _bucket_basic(post):
    text = " ".join(post.get("text", "").split())[:100]
    if not text:
        return None, "Scrie dorința."
    category = post.get("category", "other")
    if category not in dict(BucketItem.CATEGORY_CHOICES):
        return None, "Alege dintre variantele din listă."
    return {"text": text, "category": category}, None


@login_required
def bucket_view(request):
    state = request.GET.get("stare", "")
    category = request.GET.get("categorie", "")
    base = BucketItem.objects.filter(user=request.user)
    counts = {"open": base.filter(done=False).count(), "done": base.filter(done=True).count()}
    items = base
    if state == "open":
        items = items.filter(done=False)
    elif state == "done":
        items = items.filter(done=True)
    else:
        state = ""
    if category in dict(BucketItem.CATEGORY_CHOICES):
        items = items.filter(category=category)
    else:
        category = ""
    return render(request, "planner/bucket.html", {
        "items": list(items), "state": state, "category": category, "counts": counts,
        "all_count": counts["open"] + counts["done"],
        "categories": BucketItem.CATEGORY_CHOICES,
    })


@login_required
def bucket_new_view(request):
    if request.method == "POST":
        fields, error = _bucket_basic(request.POST)
        if error:
            messages.error(request, error)
            return redirect("bucket_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if BucketItem.objects.filter(user=request.user).count() >= MAX_BUCKET:
                messages.error(request, f"Lista a ajuns la {MAX_BUCKET} de dorințe. Fă loc, bifând sau ștergând câteva.")
                return redirect("bucket")
            BucketItem.objects.create(user=request.user, **fields)
        messages.success(request, "Dorința a intrat pe listă.")
        return redirect("bucket")
    return render(request, "planner/bucket_item.html", {"item": None, "categories": BucketItem.CATEGORY_CHOICES, "today": date.today()})


@login_required
def bucket_item_view(request, item_id):
    item = get_object_or_404(BucketItem, id=item_id, user=request.user)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "delete":
            item.delete()
            messages.success(request, "Dorința a fost ștearsă.")
            return redirect("bucket")
        fields, error = _bucket_basic(request.POST)
        if error:
            messages.error(request, error)
            return redirect("bucket_item", item_id=item.id)
        item.text, item.category = fields["text"], fields["category"]
        if action == "reopen":
            item.done, item.done_date = False, None
        elif action in ("done", "save_memory"):
            when = None
            raw = request.POST.get("done_date", "").strip()
            if raw:
                when = _date_or_none(raw)
                if when is None or not date(2000, 1, 1) <= when <= date.today():
                    messages.error(request, "Data trebuie să fie una trecută sau de azi.")
                    return redirect("bucket_item", item_id=item.id)
            item.done = True
            item.done_date = when or item.done_date or date.today()
            item.memory = request.POST.get("memory", "").strip()[:BUCKET_MEMORY_MAX]
        item.save()
        if action == "done":
            messages.success(request, "Bifată! Ai trăit-o. Mi-ar plăcea să aud cum a fost.")
        else:
            messages.success(request, "Salvat.")
        return redirect("bucket_item", item_id=item.id)
    return render(request, "planner/bucket_item.html", {"item": item, "categories": BucketItem.CATEGORY_CHOICES, "today": date.today(), "memory_max": BUCKET_MEMORY_MAX})


@login_required
@require_POST
def bucket_toggle(request, item_id):
    """Quick tick from the list: done today, with no memory (add one later from the item page)."""
    item = get_object_or_404(BucketItem, id=item_id, user=request.user)
    if item.done:
        item.done, item.done_date = False, None
    else:
        item.done, item.done_date = True, date.today()
    item.save(update_fields=["done", "done_date"])
    return redirect(request.POST.get("next") if request.POST.get("next", "").startswith("/bucket-list/") else "bucket")


# ---------------------------------------------------------------- Goals

MAX_GOALS = 50
MAX_GOAL_STEPS = 20


def _goal_fields(post):
    name = " ".join(post.get("name", "").split())[:80]
    if not name:
        return None, "Dă obiectivului un nume."
    category = post.get("category", "life")
    if category not in dict(Goal.CATEGORY_CHOICES):
        return None, "Alege dintre variantele din listă."
    deadline = None
    raw = post.get("deadline", "").strip()
    if raw:
        deadline = _date_or_none(raw)
        if deadline is None or not date(2000, 1, 1) <= deadline <= date(2100, 1, 1):
            return None, "Termenul nu e o dată validă."
    return {"name": name, "why": " ".join(post.get("why", "").split())[:160], "category": category, "deadline": deadline}, None


def _sync_goal(goal):
    """A goal with steps is done exactly when all its steps are; unticking one reopens it."""
    total = goal.steps.count()
    if total:
        goal.done = goal.steps.filter(done=True).count() == total
        goal.save(update_fields=["done"])


def _goal_progress(goal, total, done_steps):
    if total:
        return round(100 * done_steps / total)
    return 100 if goal.done else 0


@login_required
def goals_view(request):
    state = request.GET.get("stare", "")
    qs = Goal.objects.filter(user=request.user).annotate(
        steps_total=Count("steps"), steps_done=Count("steps", filter=Q(steps__done=True)))
    counts = {"active": qs.filter(done=False).count(), "done": qs.filter(done=True).count()}
    if state == "active":
        qs = qs.filter(done=False)
    elif state == "done":
        qs = qs.filter(done=True)
    else:
        state = ""
    goals = list(qs)
    for g in goals:
        g.progress = _goal_progress(g, g.steps_total, g.steps_done)
        g.overdue = bool(g.deadline and not g.done and g.deadline < date.today())
    return render(request, "planner/goals.html", {
        "goals": goals, "state": state, "counts": counts, "all_count": counts["active"] + counts["done"],
    })


@login_required
def goal_new_view(request):
    if request.method == "POST":
        fields, error = _goal_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("goal_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Goal.objects.filter(user=request.user).count() >= MAX_GOALS:
                messages.error(request, f"Sunt destule obiective: cel mult {MAX_GOALS}. Șterge unul atins.")
                return redirect("goals")
            goal = Goal.objects.create(user=request.user, **fields)
        messages.success(request, "Obiectivul a fost adăugat. Împarte-l în pași, ca să fie mai ușor de început.")
        return redirect("goal", goal_id=goal.id)
    return render(request, "planner/goal_form.html", {"goal": None, "categories": Goal.CATEGORY_CHOICES})


@login_required
def goal_detail_view(request, goal_id):
    goal = get_object_or_404(Goal, id=goal_id, user=request.user)
    steps = list(goal.steps.all())
    done_steps = sum(1 for s in steps if s.done)
    return render(request, "planner/goal_detail.html", {
        "goal": goal, "steps": steps, "steps_done": done_steps,
        "progress": _goal_progress(goal, len(steps), done_steps),
        "can_add_step": len(steps) < MAX_GOAL_STEPS,
        "overdue": bool(goal.deadline and not goal.done and goal.deadline < date.today()),
    })


@login_required
def goal_edit_view(request, goal_id):
    goal = get_object_or_404(Goal, id=goal_id, user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            goal.delete()
            messages.success(request, "Obiectivul a fost șters.")
            return redirect("goals")
        fields, error = _goal_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("goal_edit", goal_id=goal.id)
        for key, value in fields.items():
            setattr(goal, key, value)
        goal.save()
        messages.success(request, "Salvat.")
        return redirect("goal", goal_id=goal.id)
    return render(request, "planner/goal_form.html", {"goal": goal, "categories": Goal.CATEGORY_CHOICES})


@login_required
@require_POST
def goal_toggle(request, goal_id):
    """Mark a goal reached or open again. With steps, ticking them is the way,
    so this only works for a goal without steps."""
    goal = get_object_or_404(Goal, id=goal_id, user=request.user)
    if goal.steps.exists():
        messages.info(request, "Obiectivul se încheie singur când bifezi toți pașii.")
    else:
        goal.done = not goal.done
        goal.save(update_fields=["done"])
        if goal.done:
            messages.success(request, "Atins! Bucură-te de el.")
    return redirect("goal", goal_id=goal.id)


@login_required
@require_POST
def goal_step_add(request, goal_id):
    goal = get_object_or_404(Goal, id=goal_id, user=request.user)
    text = " ".join(request.POST.get("text", "").split())[:100]
    if not text:
        messages.error(request, "Scrie pasul.")
    else:
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            count = goal.steps.count()
            if count >= MAX_GOAL_STEPS:
                messages.error(request, f"Cel mult {MAX_GOAL_STEPS} de pași. Poți face din ultimul un obiectiv separat.")
            else:
                GoalStep.objects.create(goal=goal, text=text, position=count)
                _sync_goal(goal)
    return redirect("goal", goal_id=goal.id)


@login_required
@require_POST
def goal_step_action(request, step_id):
    step = get_object_or_404(GoalStep, id=step_id, goal__user=request.user)
    goal = step.goal
    action = request.POST.get("action")
    if action == "toggle":
        step.done = not step.done
        step.save(update_fields=["done"])
    elif action == "delete":
        step.delete()
    if goal.steps.exists():
        _sync_goal(goal)
    return redirect("goal", goal_id=goal.id)


# ---------------------------------------------------------------- Your year

YEARS_BACK = 5
YEARS_AHEAD = 3
MAX_YEAR_GOALS = 12


def _year_allowed(year, today):
    return today.year - YEARS_BACK <= year <= today.year + YEARS_AHEAD


@login_required
def year_view(request, year=None):
    today = date.today()
    year = year or today.year
    if not _year_allowed(year, today):
        raise Http404
    user = request.user
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "year":
            plan, _ = YearPlan.objects.get_or_create(user=user, year=year)
            plan.word = " ".join(request.POST.get("word", "").split())[:30]
            plan.feeling = " ".join(request.POST.get("feeling", "").split())[:160]
            plan.save(update_fields=["word", "feeling"])
        elif action == "months":
            with transaction.atomic():
                for month in range(1, 13):
                    theme = " ".join(request.POST.get(f"m{month}", "").split())[:60]
                    if theme:
                        MonthTheme.objects.update_or_create(user=user, year=year, month=month, defaults={"theme": theme})
                    else:
                        MonthTheme.objects.filter(user=user, year=year, month=month).delete()
        elif action == "review" and year <= today.year:
            plan, _ = YearPlan.objects.get_or_create(user=user, year=year)
            plan.review_well = request.POST.get("review_well", "").strip()[:2000]
            plan.review_leave = request.POST.get("review_leave", "").strip()[:2000]
            plan.save(update_fields=["review_well", "review_leave"])
        elif action == "goal_add":
            text = " ".join(request.POST.get("text", "").split())[:100]
            if not text:
                messages.error(request, "Scrie obiectivul.")
            else:
                with transaction.atomic():
                    get_user_model().objects.select_for_update().get(pk=user.pk)
                    count = YearGoal.objects.filter(user=user, year=year).count()
                    if count >= MAX_YEAR_GOALS:
                        messages.error(request, f"Cel mult {MAX_YEAR_GOALS} obiective pe an. Mai puține înseamnă mai ușor de dus la capăt.")
                    else:
                        YearGoal.objects.create(user=user, year=year, text=text, position=count)
        return redirect("year_of", year=year)

    plan = YearPlan.objects.filter(user=user, year=year).first()
    themes = dict(MonthTheme.objects.filter(user=user, year=year).values_list("month", "theme"))
    goals = list(YearGoal.objects.filter(user=user, year=year))
    return render(request, "planner/year.html", {
        "year": year,
        "plan": plan,
        "months": [{"number": n, "name": MONTHS[n - 1], "theme": themes.get(n, ""), "is_now": year == today.year and n == today.month} for n in range(1, 13)],
        "goals": goals,
        "goals_done": sum(1 for g in goals if g.done),
        "can_add_goal": len(goals) < MAX_YEAR_GOALS,
        "show_review": year <= today.year,
        "is_current": year == today.year,
        "prev_year": year - 1 if _year_allowed(year - 1, today) else None,
        "next_year": year + 1 if _year_allowed(year + 1, today) else None,
    })


@login_required
@require_POST
def year_goal_action(request, goal_id):
    goal = get_object_or_404(YearGoal, id=goal_id, user=request.user)
    action = request.POST.get("action")
    if action == "toggle":
        goal.done = not goal.done
        goal.save(update_fields=["done"])
    elif action == "delete":
        goal.delete()
    return redirect("year_of", year=goal.year)


# ---------------------------------------------------------------- Notes

MAX_NOTES = 300
NOTE_TEXT_MAX = 10000


def _note_fields(post):
    title = " ".join(post.get("title", "").split())[:80]
    text = post.get("text", "").strip()[:NOTE_TEXT_MAX]
    return title, text


@login_required
def notes_view(request):
    notes = list(Note.objects.filter(user=request.user))
    return render(request, "planner/notes.html", {
        "pinned": [n for n in notes if n.pinned],
        "others": [n for n in notes if not n.pinned],
        "total": len(notes),
    })


@login_required
def note_new_view(request):
    if request.method == "POST":
        title, text = _note_fields(request.POST)
        if not title and not text:
            messages.error(request, "Scrie măcar un titlu sau câteva rânduri.")
            return redirect("note_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Note.objects.filter(user=request.user).count() >= MAX_NOTES:
                messages.error(request, f"Ai atins limita de {MAX_NOTES} de note. Șterge una veche mai întâi.")
                return redirect("notes")
            Note.objects.create(user=request.user, title=title, text=text, pinned=request.POST.get("pinned") == "on")
        messages.success(request, "Nota a fost salvată.")
        return redirect("notes")
    return render(request, "planner/note_form.html", {"note": None, "text_max": NOTE_TEXT_MAX})


@login_required
def note_edit_view(request, note_id):
    note = get_object_or_404(Note, id=note_id, user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            note.delete()
            messages.success(request, "Nota a fost ștearsă.")
            return redirect("notes")
        title, text = _note_fields(request.POST)
        if not title and not text:
            messages.error(request, "O notă goală nu se poate salva. Dacă n-o mai vrei, șterge-o.")
            return redirect("note_edit", note_id=note.id)
        note.title, note.text = title, text
        note.pinned = request.POST.get("pinned") == "on"
        note.save()
        messages.success(request, "Salvat.")
        return redirect("notes")
    return render(request, "planner/note_form.html", {"note": note, "text_max": NOTE_TEXT_MAX})


@login_required
@require_POST
def note_pin(request, note_id):
    note = get_object_or_404(Note, id=note_id, user=request.user)
    note.pinned = not note.pinned
    note.save(update_fields=["pinned"])
    return redirect("notes")


# ---------------------------------------------------------------- Projects

MAX_PROJECTS = 50
MAX_PROJECT_STEPS = 30
PROJECT_STEP = 10


def _sync_project_progress(project):
    """With steps, progress is the share that is done (the status follows)."""
    steps = list(project.steps.values_list("done", flat=True))
    if steps:
        project.apply_progress(round(100 * sum(steps) / len(steps)))
        project.save(update_fields=["progress", "status"])


def _project_fields(post):
    """Cleaned values from the create/edit form, or (None, error message)."""
    name = " ".join(post.get("name", "").split())[:60]
    if not name:
        return None, "Dă proiectului un nume."
    status = post.get("status", "planning")
    category = post.get("category", "life")
    color = post.get("color", "rose")
    if status not in dict(Project.STATUS_CHOICES) or category not in dict(Project.CATEGORY_CHOICES) or color not in dict(Project.COLOR_CHOICES):
        return None, "Alege dintre variantele din listă."
    raw_deadline = post.get("deadline", "").strip()
    deadline = None
    if raw_deadline:
        deadline = _date_or_none(raw_deadline)
        if deadline is None or not date(2000, 1, 1) <= deadline <= date(2100, 1, 1):
            return None, "Termenul nu e o dată validă."
    return {
        "name": name,
        "description": " ".join(post.get("description", "").split())[:160],
        "status": status, "category": category, "color": color, "deadline": deadline,
    }, None


@login_required
def project_new_view(request):
    if request.method == "POST":
        fields, error = _project_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("project_new")
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=request.user.pk)
            if Project.objects.filter(user=request.user).count() >= MAX_PROJECTS:
                messages.error(request, f"Sunt destule proiecte: cel mult {MAX_PROJECTS}. Șterge unul terminat.")
                return redirect("projects")
            project = Project(user=request.user, **fields)
            if project.status == "done":
                project.progress = 100
            project.save()
        messages.success(request, "Proiectul a fost creat.")
        return redirect("projects")
    return render(request, "planner/project_new.html", {
        "statuses": Project.STATUS_CHOICES,
        "categories": Project.CATEGORY_CHOICES,
        "colors": Project.COLOR_CHOICES,
    })


@login_required
def projects_view(request):
    shown = request.GET.get("stare", "")
    rank = {"in_progress": 0, "planning": 1, "paused": 2, "done": 3}
    annotated = Project.objects.filter(user=request.user).annotate(
        steps_total=Count("steps"), steps_done=Count("steps", filter=Q(steps__done=True)))
    projects = sorted(annotated, key=lambda p: (rank[p.status], -p.created_at.timestamp()))
    counts = {value: sum(1 for p in projects if p.status == value) for value, _ in Project.STATUS_CHOICES}
    if shown in dict(Project.STATUS_CHOICES):
        projects = [p for p in projects if p.status == shown]
    else:
        shown = ""
    return render(request, "planner/projects.html", {
        "projects": projects,
        "shown": shown,
        "statuses": Project.STATUS_CHOICES,
        "counts": counts,
        "total": sum(counts.values()),
        "categories": Project.CATEGORY_CHOICES,
        "colors": Project.COLOR_CHOICES,
        "today": date.today(),
        "step": PROJECT_STEP,
    })


@login_required
def project_edit_view(request, project_id):
    project = get_object_or_404(Project, id=project_id, user=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            project.delete()
            messages.success(request, "Proiectul a fost șters.")
            return redirect("projects")
        fields, error = _project_fields(request.POST)
        if error:
            messages.error(request, error)
            return redirect("project_edit", project_id=project.id)
        for key, value in fields.items():
            setattr(project, key, value)
        if project.status == "done":
            project.progress = 100
        elif project.status == "planning" and project.progress == 100:
            project.progress = 0
        elif project.progress == 100:
            project.progress = 90
        project.save()
        if project.status != "done":
            _sync_project_progress(project)
        return redirect("projects")
    return render(request, "planner/project_edit.html", {
        "project": project,
        "statuses": Project.STATUS_CHOICES,
        "categories": Project.CATEGORY_CHOICES,
        "colors": Project.COLOR_CHOICES,
    })


@login_required
def project_detail_view(request, project_id):
    project = get_object_or_404(Project, id=project_id, user=request.user)
    if request.method == "POST":
        project.notes = request.POST.get("notes", "").strip()[:5000]
        project.save(update_fields=["notes"])
        messages.success(request, "Notițele au fost salvate.")
        return redirect("project", project_id=project.id)
    steps = list(project.steps.all())
    return render(request, "planner/project_detail.html", {
        "project": project,
        "steps": steps,
        "steps_done": sum(1 for step in steps if step.done),
        "today": date.today(),
        "max_steps": MAX_PROJECT_STEPS,
    })


@login_required
@require_POST
def project_step_add(request, project_id):
    project = get_object_or_404(Project, id=project_id, user=request.user)
    text = " ".join(request.POST.get("text", "").split())[:100]
    if not text:
        messages.error(request, "Scrie pasul.")
    else:
        with transaction.atomic():
            Project.objects.select_for_update().get(pk=project.pk)
            count = project.steps.count()
            if count >= MAX_PROJECT_STEPS:
                messages.error(request, f"Cel mult {MAX_PROJECT_STEPS} de pași într-un proiect. Poate merită împărțit în două proiecte.")
            else:
                ProjectStep.objects.create(project=project, text=text, position=count)
        _sync_project_progress(project)
    return redirect("project", project_id=project.id)


@login_required
@require_POST
def project_step_action(request, step_id):
    step = get_object_or_404(ProjectStep, id=step_id, project__user=request.user)
    project = step.project
    action = request.POST.get("action")
    if action == "toggle":
        step.done = not step.done
        step.save(update_fields=["done"])
    elif action == "delete":
        step.delete()
    _sync_project_progress(project)
    return redirect("project", project_id=project.id)


@login_required
@require_POST
def project_progress(request, project_id):
    project = get_object_or_404(Project, id=project_id, user=request.user)
    direction = -1 if request.POST.get("direction") == "down" else 1
    project.apply_progress(project.progress + direction * PROJECT_STEP)
    project.save(update_fields=["progress", "status"])
    back = request.POST.get("stare", "")
    return redirect(f"{reverse('projects')}?stare={back}" if back in dict(Project.STATUS_CHOICES) else "projects")


# ---------------------------------------------------------------- Routines

def _back_for_routines(request):
    return redirect("home" if request.POST.get("next") == "home" else "routines")


@login_required
def routines_view(request):
    today = date.today()
    if request.method == "POST":
        name = " ".join(request.POST.get("name", "").split())[:40]
        if not name:
            messages.error(request, "Dă rutinei un nume, de exemplu „Dimineața”.")
            return redirect("routines")
        try:
            with transaction.atomic():
                get_user_model().objects.select_for_update().get(pk=request.user.pk)
                count = Routine.objects.filter(user=request.user).count()
                if count >= MAX_ROUTINES:
                    messages.error(request, f"Sunt destule rutine pentru moment: cel mult {MAX_ROUTINES}.")
                else:
                    Routine.objects.create(user=request.user, name=name, position=count)
        except IntegrityError:
            messages.error(request, "Ai deja o rutină cu numele ăsta.")
        return redirect("routines")
    return render(request, "planner/routines.html", {
        "cards": routines_for_day(request.user, today),
        "today_label": date_ro(today),
        "max_minutes": MAX_MINUTES,
        "existing": {r.name.lower() for r in Routine.objects.filter(user=request.user)},
    })


@login_required
@require_POST
def routine_action(request, routine_id):
    routine = get_object_or_404(Routine, id=routine_id, user=request.user)
    action = request.POST.get("action")
    if action == "delete":
        routine.delete()
        messages.success(request, "Rutina a fost ștearsă.")
    elif action == "add_step":
        text = " ".join(request.POST.get("text", "").split())[:80]
        raw_minutes = request.POST.get("minutes", "").strip()
        try:
            minutes = int(raw_minutes) if raw_minutes else None
        except ValueError:
            minutes = 0
        if not text:
            messages.error(request, "Scrie pasul.")
        elif minutes is not None and not 1 <= minutes <= MAX_MINUTES:
            messages.error(request, f"Minutele: un număr între 1 și {MAX_MINUTES}, sau lasă gol.")
        else:
            with transaction.atomic():
                Routine.objects.select_for_update().get(pk=routine.pk)
                count = routine.steps.count()
                if count >= MAX_STEPS:
                    messages.error(request, f"Cel mult {MAX_STEPS} pași într-o rutină. Mai bine două rutine scurte decât una lungă.")
                else:
                    RoutineStep.objects.create(routine=routine, text=text, minutes=minutes, position=count)
    return redirect("routines")


@login_required
@require_POST
def routine_step_action(request, step_id):
    step = get_object_or_404(RoutineStep, id=step_id, routine__user=request.user)
    action = request.POST.get("action")
    back = _back_for_routines(request)
    if action == "toggle":
        log, created = RoutineStepLog.objects.get_or_create(step=step, date=date.today())
        if not created:
            log.delete()
    elif action == "delete":
        step.delete()
    elif action in ("up", "down"):
        with transaction.atomic():
            Routine.objects.select_for_update().get(pk=step.routine_id)
            steps = list(step.routine.steps.all())
            i = next(n for n, other in enumerate(steps) if other.id == step.id)
            j = i - 1 if action == "up" else i + 1
            if 0 <= j < len(steps):
                steps[i], steps[j] = steps[j], steps[i]
                for position, other in enumerate(steps):
                    if other.position != position:
                        other.position = position
                        other.save(update_fields=["position"])
    return back


# ---------------------------------------------------------------- Journal

JOURNAL_TEXT_MAX = 10000
JOURNAL_PAST_SHOWN = 8


@login_required
def journal_view(request, year=None, month=None, day=None):
    """Today's page (or an earlier day) with the question of the day, a mood
    and room to write. Future days do not exist yet."""
    today = date.today()
    try:
        current = date(year, month, day) if year else today
    except ValueError:
        raise Http404
    if current > today or current < today - timedelta(days=366 * 3):
        raise Http404

    entry = JournalEntry.objects.filter(user=request.user, date=current).first()
    if request.method == "POST":
        text = request.POST.get("text", "").strip()[:JOURNAL_TEXT_MAX]
        mood = request.POST.get("mood", "")
        if mood not in dict(JournalEntry.MOOD_CHOICES):
            mood = ""
        if not text and not mood:
            if entry:
                entry.delete()
            return redirect(request.path)
        JournalEntry.objects.update_or_create(
            user=request.user, date=current,
            defaults={"text": text, "mood": mood, "question": entry.question if entry and entry.question else question_for(current)},
        )
        messages.success(request, "Salvat.")
        return redirect(request.path)

    written = set(JournalEntry.objects.filter(user=request.user, date__gte=today - timedelta(days=400)).values_list("date", flat=True))
    streak, best = streak_numbers({d: 1 for d in written}, 1, today)
    past = list(JournalEntry.objects.filter(user=request.user, date__lt=current).exclude(text="")[:JOURNAL_PAST_SHOWN])
    return render(request, "planner/journal.html", {
        "entry": entry,
        "day": current,
        "is_today": current == today,
        "day_label": date_ro(current),
        "question": entry.question if entry and entry.question else question_for(current),
        "moods": JournalEntry.MOOD_CHOICES,
        "past": past,
        "streak": streak,
        "text_max": JOURNAL_TEXT_MAX,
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
        messages.info(request, "Abonarea nu e disponibilă încă.")
        return redirect("subscription")
    if not state.can_subscribe:
        messages.info(request, "Ai deja un abonament. Îl poți gestiona mai jos.")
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
        messages.error(request, "Nu am putut deschide acum pagina de plată. Nu s-a retras nimic. Încearcă din nou peste puțin timp.")
        return redirect("subscription")
    return redirect(url)


@login_required
@require_POST
def billing_portal_view(request):
    """Stripe's hosted page to update the card, cancel or renew."""
    state = billing.get_state(request.user)
    if not state.can_manage:
        messages.info(request, "Nu ai niciun abonament plătit de gestionat.")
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
        messages.error(request, "Nu am putut deschide acum pagina de facturare. Încearcă din nou peste puțin timp.")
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
