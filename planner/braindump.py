"""Splits a free-form brain dump into items and guesses where each belongs.

The guess is deliberately simple and transparent (keywords, no AI). The user
can always move an item to another list, so a wrong guess costs one click.
"""
import re

from .models import BrainDumpItem

MAX_ITEMS_PER_DUMP = 30
MAX_ITEM_LENGTH = 300
MAX_ITEMS_PER_USER = 200

_SPLIT = re.compile(r"[\n;]+")
_BULLET = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s*")

_TIME = re.compile(r"\b\d{1,2}[:.]\d{2}\b|\b(?:at|by|before)\s+\d{1,2}\b", re.I)
_WISH = re.compile(
    r"\b(?:i want to|want to|i'd like|would like to|someday|one day|this year|"
    r"next year|goal|dream|wish|read \d+|learn to|learn how)\b",
    re.I,
)
_TASK = re.compile(
    r"^(?:to\s+)?(?:call|text|email|write|send|buy|get|pick up|book|schedule|"
    r"clean|wash|pay|cancel|renew|fix|finish|prepare|plan|order|return|"
    r"ask|remind|check|go to|visit|bring|make an appointment)\b|"
    r"\b(?:tomorrow|today|tonight|this week|by (?:monday|tuesday|wednesday|"
    r"thursday|friday|saturday|sunday)|need to|have to|must|should|don't forget)\b",
    re.I,
)


def split_dump(raw):
    """Return cleaned, non-empty lines (bullets stripped), capped in number and length."""
    items = []
    for chunk in _SPLIT.split(raw or ""):
        text = _BULLET.sub("", chunk).strip()
        if text:
            items.append(text[:MAX_ITEM_LENGTH])
        if len(items) >= MAX_ITEMS_PER_DUMP:
            break
    return items


def classify(text):
    # A wish like "I want to read 20 books this year" must not become a task
    # just because it contains a date word, so wishes are checked first.
    if _WISH.search(text):
        return BrainDumpItem.KIND_WISH
    if _TIME.search(text) or _TASK.search(text):
        return BrainDumpItem.KIND_TASK
    return BrainDumpItem.KIND_NOTE
