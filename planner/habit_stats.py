"""Streaks and the month grid for habits.

Nothing here is stored: a streak is worked out from the logs every time, so it
can never disagree with what the user actually ticked.

A streak is the number of days in a row a habit reached its target. Today does
not break it before the day is over: if today is not done yet, the count
simply goes back from yesterday.
"""
import calendar
from datetime import date, timedelta

from .models import HabitLog

LOOKBACK_DAYS = 400


def _counts_by_habit(habits, since):
    counts = {habit.id: {} for habit in habits}
    rows = HabitLog.objects.filter(habit__in=habits, date__gte=since).values_list("habit_id", "date", "count")
    for habit_id, day, count in rows:
        counts[habit_id][day] = count
    return counts


def streak_numbers(counts, target, today):
    """Current and best streak from {date: count} for one habit."""
    def is_done(day):
        return counts.get(day, 0) >= target

    day = today if is_done(today) else today - timedelta(days=1)
    current = 0
    while is_done(day):
        current += 1
        day -= timedelta(days=1)

    best = run = 0
    previous = None
    for day in sorted(d for d, c in counts.items() if c >= target):
        run = run + 1 if previous and (day - previous).days == 1 else 1
        best = max(best, run)
        previous = day
    return current, max(best, current)


def today_overview(habits, today):
    """One row per habit for the "Azi" page and the habits page header."""
    counts = _counts_by_habit(habits, today - timedelta(days=LOOKBACK_DAYS))
    rows = []
    for habit in habits:
        habit_counts = counts[habit.id]
        current, best = streak_numbers(habit_counts, habit.target, today)
        today_count = habit_counts.get(today, 0)
        rows.append({
            "habit": habit,
            "count": today_count,
            "done": today_count >= habit.target,
            "streak": current,
            "best": best,
            # A streak that ended: say it kindly instead of showing a bare zero.
            "restart": current == 0 and best > 0,
        })
    return rows


def parse_month(raw, today):
    """"2027-01" -> first day of that month; anything invalid, or a month in
    the future or more than two years back, means the current month."""
    try:
        year, month = (int(part) for part in raw.split("-"))
        first = date(year, month, 1)
    except (ValueError, AttributeError):
        return today.replace(day=1)
    this_month = today.replace(day=1)
    if first > this_month or (this_month - first).days > 366 * 2:
        return this_month
    return first


def month_grid(habits, first, today, backfill_days):
    """Cells for every day of the month, per habit."""
    last_day = calendar.monthrange(first.year, first.month)[1]
    days = [first.replace(day=n) for n in range(1, last_day + 1)]
    counts = _counts_by_habit(habits, first)
    rows = []
    for habit in habits:
        habit_counts = counts[habit.id]
        cells = []
        done_days = 0
        for day in days:
            count = habit_counts.get(day, 0)
            if day > today:
                state = "future"
            elif count >= habit.target:
                state = "done"
                done_days += 1
            elif count > 0:
                state = "partial"
            else:
                state = "empty"
            cells.append({
                "date": day,
                "count": count,
                "state": state,
                "is_today": day == today,
                "editable": today - timedelta(days=backfill_days) <= day <= today,
            })
        rows.append({"habit": habit, "cells": cells, "done_days": done_days})
    return days, rows


def previous_month(first):
    return (first - timedelta(days=1)).replace(day=1)


def next_month(first):
    return (first.replace(day=28) + timedelta(days=4)).replace(day=1)
