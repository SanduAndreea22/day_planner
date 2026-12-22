import re

from django import template
from django.utils.html import escape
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
