"""Romanian wording for dates and greetings. The app does not use Django's
translation machinery (there is only one language), so the few names it needs
live here."""

WEEKDAYS = ["luni", "marți", "miercuri", "joi", "vineri", "sâmbătă", "duminică"]
MONTHS = [
    "ianuarie", "februarie", "martie", "aprilie", "mai", "iunie",
    "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie",
]


def date_ro(d):
    """marți, 5 ianuarie"""
    return f"{WEEKDAYS[d.weekday()]}, {d.day} {MONTHS[d.month - 1]}"


def greeting(hour):
    if 5 <= hour < 12:
        return "Bună dimineața"
    if 12 <= hour < 18:
        return "Bună ziua"
    return "Bună seara"
