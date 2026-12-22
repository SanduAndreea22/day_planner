"""Splits a free-form brain dump into items and guesses where each belongs.

The guess is deliberately simple and transparent (keywords, no AI). The user
can always move an item to another list, so a wrong guess costs one click.
"""
import re
import unicodedata

from .models import BrainDumpItem

MAX_ITEMS_PER_DUMP = 30
MAX_ITEM_LENGTH = 300
MAX_ITEMS_PER_USER = 200

_SPLIT = re.compile(r"[\n;]+")
_COMMA = re.compile(r"\s*,\s*")
_BULLET = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s*")

def _plain(text):
    """Lower-case and without diacritics, so "sună" and "suna" match the same
    rule: many people type Romanian on a phone without ș, ț, ă, â, î."""
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


_DAYS = "luni|marti|miercuri|joi|vineri|sambata|duminica"
_TIME = re.compile(r"\b\d{1,2}[:.]\d{2}\b|\bla\s+(?:ora\s+)?\d{1,2}\b|\bora\s+\d{1,2}\b")
_WISH = re.compile(
    r"\b(?:vreau\s+sa|as\s+vrea|mi-ar\s+placea|imi\s+doresc|intr-o\s+zi|intr-o\s+buna\s+zi|candva|"
    r"anul\s+(?:asta|acesta|viitor)|anul\s+urmator|obiectiv|scopul|visul|vis\b|"
    r"sa\s+invat|sa\s+ajung|sa\s+(?:citesc|calatoresc|vizitez)\s+\w+\s+\d+|citesc\s+\d+)",
)
_TASK = re.compile(
    r"^(?:sa\s+)?(?:programeaza|rezerva|cumpara|plateste|comanda|verifica|trimite|scrie|rezolva|termina|pregateste|sun|suna|scriu|trimit|cumpar|iau|programez|rezerv|fac|platesc|anulez|"
    r"reinnoiesc|rezolv|termin|pregatesc|planific|comand|returnez|intreb|verific|"
    r"duc|aduc|curat|spal|caut|completez|predau|ridic|mut|rup)\b|"
    rf"\b(?:maine|poimaine|azi|astazi|diseara|saptamana\s+(?:asta|aceasta)|luna\s+asta|"
    rf"(?:{_DAYS})|trebuie|nu\s+uita|sa\s+nu\s+uit|am\s+de|termen|pana\s+(?:maine|vineri|luni))\b",
)


def split_dump(raw):
    """Return cleaned, non-empty lines (bullets stripped), capped in number and length.

    One thought per line or per ";". Someone who types a single run-on line
    ("mâine pilates, un cadou pentru mama, sun dentistul") gets it split on the
    commas instead, since that is clearly what she means; each piece can still
    be moved or deleted if that guess was wrong.
    """
    raw = raw or ""
    pattern = _SPLIT
    if not _SPLIT.search(raw.strip()) and raw.count(",") >= 2:
        pattern = _COMMA
    items = []
    for chunk in pattern.split(raw):
        text = _BULLET.sub("", chunk).strip()
        if text:
            items.append(text[:MAX_ITEM_LENGTH])
        if len(items) >= MAX_ITEMS_PER_DUMP:
            break
    return items


def classify(text):
    # A wish like "vreau să citesc 20 de cărți anul ăsta" must not become a
    # task just because it contains a date word, so wishes are checked first.
    text = _plain(text)
    if _WISH.search(text):
        return BrainDumpItem.KIND_WISH
    if _TIME.search(text) or _TASK.search(text):
        return BrainDumpItem.KIND_TASK
    return BrainDumpItem.KIND_NOTE
