from django.conf import settings
from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import Resolver404, resolve, reverse
from django.utils.functional import SimpleLazyObject

from . import billing


class SubscriptionAccessMiddleware:
    """Keeps users whose trial or subscription ended out of the app's features.

    Does nothing unless BILLING_ENFORCED is on. Their data is never touched:
    they are only sent to the subscription page, while export, account
    administration and deletion stay open (see billing.ALWAYS_ALLOWED_URL_NAMES).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            # Lazy: the subscription is only looked up if something asks for it.
            request.billing = SimpleLazyObject(lambda: billing.get_state(user))
            if settings.BILLING_ENFORCED and request.billing.locked and not self._allowed(request):
                return self._blocked(request, request.billing)
        return self.get_response(request)

    @staticmethod
    def _allowed(request):
        if request.path.startswith(billing.ALWAYS_ALLOWED_PATH_PREFIXES):
            return True
        try:
            match = resolve(request.path_info)
        except Resolver404:
            return True                      # unknown URL: let Django answer 404
        return match.url_name in billing.ALWAYS_ALLOWED_URL_NAMES

    @staticmethod
    def _reason(state):
        if state.status == "past_due":
            return "Ultima plată nu a trecut, așa că jurnalul e pus pe pauză."
        if state.ended == "subscription":
            return "Abonamentul s-a încheiat, așa că jurnalul e pus pe pauză."
        return "Perioada de probă s-a încheiat, așa că jurnalul e pus pe pauză."

    @classmethod
    def _blocked(cls, request, state):
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JsonResponse({"ok": False, "error": "subscription_required"}, status=402)
        messages.info(request, f"{cls._reason(state)} Nu s-a șters nimic.")
        return redirect(reverse("subscription"))
