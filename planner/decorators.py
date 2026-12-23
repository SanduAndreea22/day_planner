from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.shortcuts import redirect


def _client_ip(request):
    """The caller's IP, without trusting what the client says about itself.

    X-Forwarded-For is a list where every proxy appends the address it saw,
    so only the entries added by OUR proxies can be trusted; the first entry
    is whatever the client chose to send. NUM_PROXIES says how many trusted
    proxies sit in front of the app, and we take the address they appended.
    With 0 (local dev) the header is ignored entirely.
    """
    remote = request.META.get('REMOTE_ADDR', 'unknown')
    num_proxies = getattr(settings, 'NUM_PROXIES', 0)
    if num_proxies <= 0:
        return remote
    forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR', '')
    hops = [ip.strip() for ip in forwarded_for.split(',') if ip.strip()]
    if len(hops) < num_proxies:
        return remote
    return hops[-num_proxies]


def ratelimit_post(key_prefix, limit=10, period_seconds=300):
    """Throttle POST requests per client IP. Best-effort protection against
    scripted brute force; relies on Django's cache backend (per-process by
    default), so a shared cache (e.g. Redis) is recommended for multi-worker
    deployments."""
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped_view(request, *args, **kwargs):
            if request.method == 'POST':
                cache_key = f"ratelimit:{key_prefix}:{_client_ip(request)}"
                attempts = cache.get(cache_key, 0)
                if attempts >= limit:
                    messages.error(request, "Prea multe încercări. Mai încearcă peste câteva minute.")
                    return redirect(request.path)
                cache.set(cache_key, attempts + 1, period_seconds)

            return view_func(request, *args, **kwargs)

        return _wrapped_view

    return decorator
