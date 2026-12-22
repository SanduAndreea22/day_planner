from django.conf import settings
from django.core.checks import Error, register
from django.urls import NoReverseMatch, reverse


@register()
def billing_switches_are_consistent(app_configs, **kwargs):
    """Refuse to start with a payment setup that cannot work (or would lock people out)."""
    errors = []
    if settings.BILLING_CHECKOUT_ENABLED:
        try:
            reverse("checkout")
        except NoReverseMatch:
            errors.append(Error(
                "BILLING_CHECKOUT_ENABLED is on, but there is no URL named 'checkout' for the Subscribe button.",
                hint="Leave BILLING_CHECKOUT_ENABLED off until checkout is built.",
                id="planner.E001",
            ))
        for setting, check_id in (("STRIPE_SECRET_KEY", "planner.E002"),
                                  ("STRIPE_WEBHOOK_SECRET", "planner.E003"),
                                  ("STRIPE_PRICE_ID", "planner.E004")):
            if not getattr(settings, setting):
                errors.append(Error(
                    f"BILLING_CHECKOUT_ENABLED is on, but {setting} is not set.",
                    hint="Set it in the environment (never in the repository), or turn BILLING_CHECKOUT_ENABLED off.",
                    id=check_id,
                ))
    if settings.BILLING_ENFORCED and not settings.BILLING_CHECKOUT_ENABLED:
        errors.append(Error(
            "BILLING_ENFORCED is on but BILLING_CHECKOUT_ENABLED is off: people whose trial ended would be "
            "locked out with no way to pay.",
            hint="Turn BILLING_CHECKOUT_ENABLED on first, or leave BILLING_ENFORCED off.",
            id="planner.E005",
        ))
    return errors
