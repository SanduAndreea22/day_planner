"""What a user's routines look like on a given day."""
from .models import Routine, RoutineStepLog

MAX_ROUTINES = 6
MAX_STEPS = 15
MAX_MINUTES = 180


def routines_for_day(user, day):
    routines = list(Routine.objects.filter(user=user).prefetch_related("steps"))
    step_ids = [step.id for routine in routines for step in routine.steps.all()]
    done = set(RoutineStepLog.objects.filter(step_id__in=step_ids, date=day).values_list("step_id", flat=True))
    cards = []
    for routine in routines:
        steps = [{"step": step, "done": step.id in done} for step in routine.steps.all()]
        minutes = sum(item["step"].minutes or 0 for item in steps)
        cards.append({
            "routine": routine,
            "steps": steps,
            "done": sum(1 for item in steps if item["done"]),
            "total": len(steps),
            "minutes": minutes,
            "complete": bool(steps) and all(item["done"] for item in steps),
        })
    return cards
