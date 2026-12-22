"""The only module that talks to Stripe's API.

Everything else (views, tests) goes through these few functions, so there is one place
that knows how a checkout or a portal session is built, and tests can replace it
without any network. Webhooks come the other way and are handled in `webhooks.py`.
"""
import logging

import stripe
from django.conf import settings

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 15


class NotConfigured(Exception):
    """Stripe keys or the price are missing, so no checkout can be started."""


class GatewayError(Exception):
    """Stripe refused or could not be reached. The message is safe to log, not to show."""


def is_configured():
    return bool(settings.STRIPE_SECRET_KEY and settings.STRIPE_PRICE_ID and settings.STRIPE_WEBHOOK_SECRET)


def _client():
    if not settings.STRIPE_SECRET_KEY:
        raise NotConfigured("STRIPE_SECRET_KEY is not set")
    return stripe.StripeClient(
        settings.STRIPE_SECRET_KEY,
        max_network_retries=2,
        http_client=stripe.RequestsClient(timeout=TIMEOUT_SECONDS),
    )


def create_checkout_session(user, success_url, cancel_url, idempotency_key):
    """Start a Stripe Checkout page for a monthly subscription. Returns its URL.

    Nothing is granted here: access only changes when Stripe's signed webhook says so.
    `client_reference_id` and the subscription metadata carry our user id so the webhook
    can find the account whichever event arrives first.
    """
    if not settings.STRIPE_PRICE_ID:
        raise NotConfigured("STRIPE_PRICE_ID is not set")
    params = {
        "mode": "subscription",
        "line_items": [{"price": settings.STRIPE_PRICE_ID, "quantity": 1}],
        "client_reference_id": str(user.pk),
        "subscription_data": {"metadata": {"user_id": str(user.pk)}},
        "success_url": success_url,
        "cancel_url": cancel_url,
    }
    customer_id = getattr(getattr(user, "subscription", None), "provider_customer_id", "")
    if customer_id:
        params["customer"] = customer_id            # keep one Stripe customer per account
    elif user.email:
        params["customer_email"] = user.email
    try:
        session = _client().v1.checkout.sessions.create(params, {"idempotency_key": idempotency_key})
    except stripe.StripeError as exc:
        logger.warning("Stripe checkout session failed: %s", type(exc).__name__)
        raise GatewayError(type(exc).__name__) from exc
    if not session.url:
        raise GatewayError("no checkout url returned")
    return session.url


def create_portal_session(customer_id, return_url):
    """A Stripe-hosted page where the customer updates the card, cancels or renews."""
    try:
        session = _client().v1.billing_portal.sessions.create({"customer": customer_id, "return_url": return_url})
    except stripe.StripeError as exc:
        logger.warning("Stripe portal session failed: %s", type(exc).__name__)
        raise GatewayError(type(exc).__name__) from exc
    return session.url


def cancel_subscription(subscription_id):
    """End a subscription right now (used when the account is deleted).

    A subscription Stripe no longer knows (already ended) counts as success.
    """
    try:
        _client().v1.subscriptions.cancel(subscription_id)
    except stripe.InvalidRequestError as exc:
        if getattr(exc, "code", None) == "resource_missing":
            return
        logger.warning("Stripe cancel failed: %s", type(exc).__name__)
        raise GatewayError(type(exc).__name__) from exc
    except stripe.StripeError as exc:
        logger.warning("Stripe cancel failed: %s", type(exc).__name__)
        raise GatewayError(type(exc).__name__) from exc
