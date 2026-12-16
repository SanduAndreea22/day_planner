"""Strict reading of settings from environment variables.

A mistyped switch must never silently leave a feature in the wrong state, so
anything that is not clearly understood stops the app from starting.
"""
from django.core.exceptions import ImproperlyConfigured

_TRUE = frozenset({"true", "1", "yes", "on"})
_FALSE = frozenset({"false", "0", "no", "off"})


def parse_bool(name, raw, default=False):
    """True/False from text such as "true", "False", " 1 ", "off". Unset or empty -> default."""
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ImproperlyConfigured(
        f"{name}={raw!r} is not a valid yes/no value. "
        "Use one of: true, false, 1, 0, yes, no, on, off (any letter case)."
    )


def parse_int(name, raw, default, minimum, maximum):
    """A whole number between `minimum` and `maximum`. Unset or empty -> default."""
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        raise ImproperlyConfigured(f"{name}={raw!r} is not a whole number.") from None
    if not minimum <= value <= maximum:
        raise ImproperlyConfigured(f"{name}={value} must be between {minimum} and {maximum}.")
    return value
