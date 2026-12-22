"""Stripe webhooks: the only way a payment can change what a user may do.

Why webhooks and not the page the customer is sent back to: that page can be opened
by anyone, with any query string. A webhook is signed by Stripe with a secret only
Stripe and we know, so it is the one trustworthy statement that money moved.

Rules this module keeps:
 * Signature first. An unsigned or wrongly signed request changes nothing.
 * Idempotent. Every event id is stored once (unique); a repeat is recognised and skipped.
 * Order does not matter. Each subscription event carries the full state of the
   subscription, so it is applied as "the state is now this", never as "add one month".
   An event older than the last one applied for the same subscription is ignored.
 * Access follows the subscription events only. `checkout.session.completed` just links
   the Stripe customer to the account, and invoice events are recorded, not acted on.
"""
import json
import logging
from datetime import datetime, timezone as dt_timezone

import stripe
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .models import BillingEvent, Subscription

logger = logging.getLogger(__name__)

Outcome = BillingEvent.Outcome
Status = Subscription.Status

# Stripe subscription status -> ours. "incomplete" (first payment not done or failed),
# "incomplete_expired" and "paused" are deliberately absent: they never change access.
STATUS_MAP = {
    "active": Status.ACTIVE,
    "trialing": Status.ACTIVE,          # we do not use Stripe trials; if one exists it is paid access
    "past_due": Status.PAST_DUE,
    "unpaid": Status.PAST_DUE,
    "canceled": Status.EXPIRED,
}
LIVE_STATUSES = (Status.ACTIVE, Status.CANCELED, Status.PAST_DUE)


class InvalidWebhook(Exception):
    """Not a correctly signed Stripe event."""


def verify(payload, signature_header):
    """Return the parsed event if (and only if) Stripe's signature checks out."""
    secret = settings.STRIPE_WEBHOOK_SECRET
    if not secret:
        raise InvalidWebhook("webhook secret is not configured")
    try:
        # Signature before anything else is read from the body.
        stripe.WebhookSignature.verify_header(payload.decode("utf-8"), signature_header or "", secret, tolerance=300)
        event = json.loads(payload)
    except (ValueError, stripe.SignatureVerificationError) as exc:
        raise InvalidWebhook(type(exc).__name__) from exc
    if not isinstance(event, dict) or not event.get("id") or not event.get("type") or not isinstance(event.get("data", {}).get("object"), dict):
        raise InvalidWebhook("unexpected event shape")
    return event


def _ts(value):
    return datetime.fromtimestamp(int(value), tz=dt_timezone.utc)


def handle_event(event):
    """Apply a verified event once. Returns the outcome, or "duplicate" if already handled."""
    with transaction.atomic():
        row, created = BillingEvent.objects.get_or_create(
            event_id=event["id"],
            defaults={
                "event_type": event["type"][:100],
                "provider_created_at": _ts(event["created"]),
                "object_id": str(event["data"]["object"].get("id", ""))[:255],
            },
        )
        if not created and row.processed_at:
            return "duplicate"
        outcome, user = _dispatch(event)
        row.outcome = outcome
        row.user = user
        row.processed_at = timezone.now()
        row.save(update_fields=["outcome", "user", "processed_at"])
    return outcome


def _dispatch(event):
    kind, obj = event["type"], event["data"]["object"]
    if kind.startswith("customer.subscription."):
        return _subscription_event(event, obj)
    if kind == "checkout.session.completed":
        return _checkout_completed(obj)
    if kind.startswith("invoice."):
        return _invoice_event(obj)
    return Outcome.IGNORED, None


# ---------------------------------------------------------------- finding the account
def _lock_row_for(user_id=None, subscription_id="", customer_id=""):
    """The Subscription row this event is about, locked for the rest of the transaction."""
    rows = Subscription.objects.select_for_update()
    row = None
    if subscription_id:
        row = rows.filter(provider_subscription_id=subscription_id).first()
    if row is None and user_id:
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            uid = None
        if uid is not None and 0 < uid < 2**31:          # a database integer; anything else is not one of our ids
            row = rows.filter(user_id=uid).first()
            if row is None and get_user_model().objects.filter(pk=uid).exists():
                # An account from before billing existed, paying: give it a row to hold the plan.
                Subscription.objects.get_or_create(user_id=uid, defaults={"status": Status.EXPIRED})
                row = rows.filter(user_id=uid).first()
    if row is None and customer_id:
        row = rows.filter(provider_customer_id=customer_id).first()
    return row


# ---------------------------------------------------------------- subscription events
def _period_end(obj):
    """End of the paid period. Newer Stripe API versions keep it on the items, older on the subscription."""
    value = obj.get("current_period_end")
    if value is None:
        ends = [item.get("current_period_end") for item in (obj.get("items") or {}).get("data", []) if isinstance(item, dict)]
        ends = [e for e in ends if e is not None]
        value = max(ends) if ends else None
    return _ts(value) if value is not None else None


def _mapped_status(obj):
    stripe_status = obj.get("status")
    if stripe_status in ("active", "trialing") and obj.get("cancel_at_period_end"):
        return Status.CANCELED            # still paid up until the period ends, will not renew
    return STATUS_MAP.get(stripe_status)


def _subscription_event(event, obj):
    sid = obj.get("id", "")
    customer = obj.get("customer") or ""
    row = _lock_row_for((obj.get("metadata") or {}).get("user_id"), sid, customer)
    if row is None:
        logger.info("Stripe event %s: no account for subscription %s", event["id"], sid)
        return Outcome.UNKNOWN_USER, None

    new_status = _mapped_status(obj)
    created_at = _ts(event["created"])
    same_subscription = row.provider_subscription_id == sid

    if new_status is None:
        # incomplete / incomplete_expired / paused: never touches access, so a failed first
        # payment cannot take away a running trial. Only remember which customer this is.
        if not row.provider_customer_id and customer:
            row.provider, row.provider_customer_id = "stripe", customer
            row.save(update_fields=["provider", "provider_customer_id", "updated_at"])
        return Outcome.IGNORED, row.user

    if row.provider_subscription_id and not same_subscription:
        # Another subscription than the one on file.
        if row.effective_status() in LIVE_STATUSES:
            logger.error("Account %s already has live subscription %s; ignoring %s", row.user_id, row.provider_subscription_id, sid)
            return Outcome.DUPLICATE_SUBSCRIPTION, row.user
        # The one on file already ended: this is the customer's new plan, it replaces it.
        row.last_provider_event_at = None

    if same_subscription and row.last_provider_event_at and created_at < row.last_provider_event_at:
        return Outcome.STALE, row.user

    row.provider = "stripe"
    row.provider_subscription_id = sid
    if customer:
        row.provider_customer_id = customer
    row.status = new_status
    row.cancel_at_period_end = bool(obj.get("cancel_at_period_end"))
    period_end = _period_end(obj)
    if period_end is not None:
        row.current_period_end = period_end
    row.last_provider_event_at = created_at
    row.save()
    return Outcome.APPLIED, row.user


# ---------------------------------------------------------------- other events
def _checkout_completed(obj):
    """Link the Stripe customer to the account. Deliberately grants nothing."""
    if obj.get("mode") != "subscription":
        return Outcome.IGNORED, None
    row = _lock_row_for(obj.get("client_reference_id"), "", obj.get("customer") or "")
    if row is None:
        return Outcome.UNKNOWN_USER, None
    customer = obj.get("customer") or ""
    if customer and not row.provider_customer_id:
        row.provider, row.provider_customer_id = "stripe", customer
        row.save(update_fields=["provider", "provider_customer_id", "updated_at"])
        return Outcome.APPLIED, row.user
    return Outcome.IGNORED, row.user


def _invoice_event(obj):
    """Invoices (paid, payment failed) are recorded for the history only.

    The state change that follows a failed or successful charge arrives as its own
    `customer.subscription.updated`, which is the one source we act on.
    """
    row = _lock_row_for(None, obj.get("subscription") or "", obj.get("customer") or "")
    return Outcome.IGNORED, (row.user if row else None)
