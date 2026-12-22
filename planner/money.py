"""Money page helpers. Amounts are typed by hand: no bank accounts, no cards, no connection to any bank."""
import re
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.db.models import Sum

from .models import BudgetLine, Expense, MonthIncome

CATEGORIES = [
    ("home", "Locuință"), ("food", "Mâncare"), ("transport", "Transport"), ("health", "Sănătate"),
    ("beauty", "Haine și frumusețe"), ("fun", "Timp liber"), ("savings", "Economii"), ("other", "Altele"),
]
MAX_AMOUNT = Decimal("9999999.99")
MAX_EXPENSES = 5000
NOTE_MAX = 80


def parse_amount(raw):
    """'1.234,50', '12,5', '12.50' -> Decimal with two places; None when it is not a sensible positive amount."""
    text = (raw or "").strip().replace(" ", "")
    if "," in text:                                    # Romanian style: dots group thousands, comma is the decimal mark
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"[1-9]\d{0,2}(\.\d{3})+", text):  # "1.000" or "12.500.000" is a grouped whole number, not 1.00
        text = text.replace(".", "")
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    if not value.is_finite():
        return None
    value = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return value if Decimal("0.01") <= value <= MAX_AMOUNT else None


def parse_month(raw, today):
    try:
        year, month = (int(part) for part in (raw or "").split("-"))
        first = date(year, month, 1)
    except (ValueError, TypeError):
        return today.replace(day=1)
    return first if date(2000, 1, 1) <= first <= today.replace(day=1) else today.replace(day=1)


def shift_month(first, step):
    index = first.year * 12 + first.month - 1 + step
    return date(index // 12, index % 12 + 1, 1)


def month_summary(user, first):
    nxt = shift_month(first, 1)
    spent = dict(Expense.objects.filter(user=user, date__gte=first, date__lt=nxt).values_list("category").annotate(total=Sum("amount")))
    limits = dict(BudgetLine.objects.filter(user=user).values_list("category", "limit"))
    income = MonthIncome.objects.filter(user=user, month=first).values_list("amount", flat=True).first()
    rows = []
    for key, label in CATEGORIES:
        amount, limit = spent.get(key, Decimal("0")), limits.get(key)
        rows.append({
            "key": key, "label": label, "spent": amount, "limit": limit,
            "pct": min(100, int(amount * 100 / limit)) if limit else 0,
            "over": amount - limit if limit and amount > limit else None,
            "left": limit - amount if limit and amount <= limit else None,
        })
    total = sum(spent.values(), Decimal("0"))
    return {"rows": rows, "total": total, "income": income, "left": (income - total) if income is not None else None}
