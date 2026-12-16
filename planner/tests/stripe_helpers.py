"""Builders for Stripe-shaped webhook requests. No network: events are signed locally
exactly the way Stripe signs them (HMAC-SHA256 over "<timestamp>.<body>")."""
import hashlib
import hmac
import itertools
import json
import time

from django.urls import reverse

SECRET = "whsec_test_secret"
_ids = itertools.count(1)


def sign(payload: bytes, secret=SECRET, timestamp=None):
    timestamp = int(timestamp if timestamp is not None else time.time())
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def sub_object(sub_id="sub_1", customer="cus_1", status="active", cancel_at_period_end=False,
               period_end=None, user_id=None, new_api_shape=False):
    period_end = int(period_end if period_end is not None else time.time() + 30 * 86400)
    obj = {
        "id": sub_id, "object": "subscription", "customer": customer, "status": status,
        "cancel_at_period_end": cancel_at_period_end,
        "metadata": {"user_id": str(user_id)} if user_id is not None else {},
    }
    if new_api_shape:   # newer API versions: the period lives on the items
        obj["items"] = {"data": [{"id": "si_1", "current_period_end": period_end}]}
    else:
        obj["current_period_end"] = period_end
    return obj


def event(type_, obj, created=None, event_id=None):
    return {
        "id": event_id or f"evt_{next(_ids)}", "object": "event", "type": type_,
        "created": int(created if created is not None else time.time()),
        "data": {"object": obj},
    }


def post(client, evt, secret=SECRET, signature=None, raw=None, timestamp=None):
    payload = raw if raw is not None else json.dumps(evt).encode()
    header = signature if signature is not None else sign(payload, secret, timestamp)
    return client.post(reverse("stripe_webhook"), data=payload, content_type="application/json",
                       HTTP_STRIPE_SIGNATURE=header)


def sub_event(client, type_="customer.subscription.updated", created=None, event_id=None, **kwargs):
    return post(client, event(type_, sub_object(**kwargs), created=created, event_id=event_id))
