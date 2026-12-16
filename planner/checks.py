from django.conf import settings
from django.core.checks import Error, register
from django.urls import NoReverseMatch, reverse


@register()
def checkout_switch_needs_a_checkout(app_configs, **kwargs):
    """BILLING_CHECKOUT_ENABLED shows a Subscribe button, so the page it posts to must exist."""
    if not settings.BILLING_CHECKOUT_ENABLED:
        return []
    try:
        reverse("checkout")
    except NoReverseMatch:
        return [Error(
            "BILLING_CHECKOUT_ENABLED is on, but there is no URL named 'checkout' for the Subscribe button.",
            hint="Leave BILLING_CHECKOUT_ENABLED off until checkout is built.",
            id="planner.E001",
        )]
    return []
