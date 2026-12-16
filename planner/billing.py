"""Who may use the app right now.

The rules live here, in one place, so the middleware, the pages and the
management command all agree. Nothing in this module blocks anyone unless
`settings.BILLING_ENFORCED` is on.
"""
from dataclasses import dataclass
from datetime import datetime

from django.conf import settings

from .models import Subscription

# Pages that stay reachable when the trial or subscription has ended: signing in
# and out, account administration, the user's own data (export, delete) and the
# public pages. The subscription page itself must always be reachable too.
ALWAYS_ALLOWED_URL_NAMES = frozenset({
    "login", "register", "logout",
    "profile", "delete_account", "export_data", "feedback",
    "subscription",
    "guide", "privacy_policy", "terms", "demo",
})
# Not served by the app's own URL names: the Django admin.
ALWAYS_ALLOWED_PATH_PREFIXES = ("/admin/",)


@dataclass(frozen=True)
class BillingState:
    enforced: bool
    has_access: bool
    status: str                      # trialing / active / past_due / canceled / expired / none
    trial_ends_at: datetime | None
    trial_days_left: int
    current_period_end: datetime | None
    cancel_at_period_end: bool
    checkout_enabled: bool = False   # the Subscribe button may start a real checkout

    @property
    def can_subscribe(self):
        """True when starting (or restarting) a paid plan makes sense for this account.

        Also true during the free trial: nobody has to wait for it to end. It does not
        say whether checkout exists yet; `checkout_enabled` does.
        """
        return self.status != Subscription.Status.ACTIVE

    @property
    def locked(self):
        """True when billing is on and this user may only use the always-open pages."""
        return self.enforced and not self.has_access

    @property
    def show_trial_warning(self):
        return self.enforced and self.status == Subscription.Status.TRIALING and 0 < self.trial_days_left <= 7


def get_state(user, now=None):
    """The billing state for `user`.

    `has_access` always tells the truth about the trial or subscription; only
    `locked` depends on the master switch. With enforcement off nobody is ever
    locked and nothing is written. With enforcement on, an account that has no subscription row yet (for
    example one created before billing existed) starts its trial now, once,
    so nobody can end up with free access by default.
    """
    enforced = settings.BILLING_ENFORCED
    subscription = getattr(user, "subscription", None)

    if subscription is None:
        if not enforced:
            return BillingState(False, True, "none", None, 0, None, False, settings.BILLING_CHECKOUT_ENABLED)
        subscription = Subscription.start_trial(user, now=now)

    return BillingState(
        enforced=enforced,
        has_access=subscription.has_access(now),
        status=subscription.effective_status(now),
        trial_ends_at=subscription.trial_ends_at,
        trial_days_left=subscription.trial_days_left(now),
        current_period_end=subscription.current_period_end,
        cancel_at_period_end=subscription.cancel_at_period_end,
        checkout_enabled=settings.BILLING_CHECKOUT_ENABLED,
    )
