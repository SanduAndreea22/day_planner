from django.conf import settings


def billing(request):
    """Template variables for the trial banner and the reduced menu.

    Empty while billing is not enforced, so templates render exactly as before.
    """
    if not settings.BILLING_ENFORCED:
        return {}
    state = getattr(request, "billing", None)
    if state is None:
        return {}
    return {"billing": state, "billing_locked": state.locked}


def contact(request):
    """The public contact address, set once in settings (CONTACT_EMAIL)."""
    return {"contact_email": settings.CONTACT_EMAIL, "trial_days": settings.TRIAL_DAYS}
