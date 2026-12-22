"""Numbers for the "Corpul tău" section: the last two weeks of sleep."""
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from .models import SleepLog

SLEEP_WINDOW_DAYS = 14
SLEEP_BAR_MAX_HOURS = 12      # a bar this tall means 12 hours or more


def parse_hours(raw):
    """"7", "7,5", "7.5" -> Decimal in half-hour steps between 0 and 16, else None."""
    try:
        value = Decimal((raw or "").strip().replace(",", "."))
    except InvalidOperation:
        return None
    if not value.is_finite() or value < 0 or value > 16:
        return None
    return (value * 2).quantize(Decimal("1")) / 2


def sleep_overview(user, today):
    days = [today - timedelta(days=n) for n in range(SLEEP_WINDOW_DAYS - 1, -1, -1)]
    logs = {log.date: log for log in SleepLog.objects.filter(user=user, date__range=(days[0], today))}
    bars = []
    for day in days:
        log = logs.get(day)
        hours = log.hours if log else None
        bars.append({
            "date": day,
            "log": log,
            "hours": hours,
            "height": min(int(hours / SLEEP_BAR_MAX_HOURS * 100), 100) if hours else 0,
            "is_today": day == today,
        })
    week = [log.hours for d, log in logs.items() if d > today - timedelta(days=7) and log.hours is not None]
    energies = [log.energy for d, log in logs.items() if d > today - timedelta(days=7) and log.energy]
    return {
        "bars": bars,
        "today_log": logs.get(today),
        "avg_hours": (sum(week) / len(week)) if week else None,
        "avg_days": len(week),
        "avg_energy": (sum(energies) / len(energies)) if energies else None,
        "form_days": list(reversed(days)),
    }
