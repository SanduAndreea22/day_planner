import re

from django import template
from django.urls import reverse
from django.utils.html import escape, format_html
from django.utils.safestring import mark_safe

register = template.Library()


@register.filter
def snippet(text, query):
    """A short excerpt of `text` around the first match of `query`, with matches in <mark>.

    Everything is HTML-escaped first, so the only markup in the result is our own <mark>.
    """
    text = (text or "").strip()
    query = (query or "").strip()
    limit = 140
    if not text:
        return ""
    start = 0
    if query:
        m = re.search(re.escape(query), text, re.IGNORECASE)
        if m:
            start = max(0, m.start() - 40)
    excerpt = text[start:start + limit]
    prefix = "…" if start > 0 else ""
    suffix = "…" if start + limit < len(text) else ""
    safe = escape(excerpt)
    if query:
        safe = re.sub("(" + re.escape(escape(query)) + ")", r"<mark>\1</mark>", safe, flags=re.IGNORECASE)
    return mark_safe(prefix + safe + suffix)


@register.filter
def zile(n):
    """1 zi, 5 zile, 12 zile, 20 de zile, 101 zile, 120 de zile."""
    try:
        n = int(n)
    except (TypeError, ValueError):
        return ""
    if n == 1:
        return "1 zi"
    if n == 0 or 1 <= n % 100 <= 19:
        return f"{n} zile"
    return f"{n} de zile"


@register.filter
def data_ro(value, style=""):
    """15 martie 2027 | ("scurt") 15 martie | ("zi") luni, 15 martie | ("luna") martie 2027.
    Django's own Romanian month names start with a capital letter, which looks
    odd in the middle of a sentence."""
    from planner.ro import MONTHS, WEEKDAYS
    try:
        text = f"{value.day} {MONTHS[value.month - 1]}"
        if style == "luna":
            return f"{MONTHS[value.month - 1]} {value.year}"
        if style == "zi":
            return f"{WEEKDAYS[value.weekday()]}, {text}"
        return text if style == "scurt" else f"{text} {value.year}"
    except AttributeError:
        return ""


@register.filter
def lei(value):
    """1234.5 -> '1.234,50 lei' (Romanian grouping)."""
    if value is None or value == "":
        return ""
    text = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{text} lei"


@register.simple_tag(takes_context=True)
def pagelink(context, url_name, text):
    """A link to one of the app's own pages, but only for people who can open it.

    Visitors without an account would just hit the sign-in page, so for them the name is plain text.
    """
    request = context.get("request")
    if request is not None and request.user.is_authenticated:
        return format_html('<a href="{}">{}</a>', reverse(url_name), text)
    return format_html('<span class="pagename">{}</span>', text)
