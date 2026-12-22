"""Dates and numbers behind the week page. Weeks run Monday to Sunday."""
from datetime import timedelta

from .models import Habit, HabitLog

PLAN_AHEAD_DAYS = 366      # how far into the future a week can be planned
LOOK_BACK_DAYS = 366 * 3


def monday_of(day):
    return day - timedelta(days=day.weekday())


def clamp_week(day, today):
    """The Monday of `day`'s week, or None if that week is out of reach."""
    if day > today + timedelta(days=PLAN_AHEAD_DAYS) or day < today - timedelta(days=LOOK_BACK_DAYS):
        return None
    return monday_of(day)


def habits_done_per_day(user, days):
    """{date: (done, total)} for the given days: how many of the active habits
    reached their daily target."""
    habits = list(Habit.objects.filter(user=user, archived=False))
    if not habits:
        return {}
    targets = {habit.id: habit.target for habit in habits}
    done = {day: 0 for day in days}
    rows = HabitLog.objects.filter(habit__in=habits, date__range=(days[0], days[-1])).values_list("habit_id", "date", "count")
    for habit_id, day, count in rows:
        if count >= targets[habit_id]:
            done[day] += 1
    return {day: (done[day], len(habits)) for day in days}
