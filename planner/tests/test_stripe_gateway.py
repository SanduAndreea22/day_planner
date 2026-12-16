"""The gateway talks to Stripe's real SDK. Here the SDK runs for real, but its HTTP layer is a
recording stand-in, so we see the exact request Stripe would receive (no network, no key)."""
import json
from urllib.parse import parse_qsl

import pytest
import stripe

from planner import stripe_gateway


class RecordingHttp(stripe.HTTPClient):
    name = "recording"

    def __init__(self, replies):
        super().__init__()
        self.replies, self.requests = list(replies), []

    def request(self, method, url, headers, post_data=None, *args, **kwargs):
        self.requests.append(dict(method=method, url=url, headers=dict(headers), form=dict(parse_qsl(post_data or ""))))
        body, status = self.replies.pop(0)
        return json.dumps(body), status, {}

    def request_stream(self, *a, **k):
        raise NotImplementedError

    def close(self):
        pass


@pytest.fixture
def http(monkeypatch, settings):
    settings.STRIPE_SECRET_KEY, settings.STRIPE_PRICE_ID = "sk_test_unit", "price_unit"
    box = {}

    def install(*replies):
        box["client"] = RecordingHttp(replies)
        monkeypatch.setattr(stripe_gateway.stripe, "RequestsClient", lambda **kw: box["client"])
        return box["client"]
    return install


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="g1", email="g1@example.com", password="pass12345")


@pytest.mark.django_db
def test_checkout_request_is_a_subscription_for_our_price_tagged_with_the_user(http, user):
    client = http(({"id": "cs_1", "object": "checkout.session", "url": "https://checkout.stripe.com/c/pay/cs_1"}, 200))
    url = stripe_gateway.create_checkout_session(user, "https://app/ok", "https://app/no", idempotency_key="k-1")
    assert url == "https://checkout.stripe.com/c/pay/cs_1"
    req = client.requests[0]
    assert req["method"] == "post" and req["url"].endswith("/v1/checkout/sessions")
    form = req["form"]
    assert form["mode"] == "subscription"
    assert form["line_items[0][price]"] == "price_unit" and form["line_items[0][quantity]"] == "1"
    assert form["client_reference_id"] == str(user.pk)
    assert form["subscription_data[metadata][user_id]"] == str(user.pk)
    assert form["success_url"] == "https://app/ok" and form["cancel_url"] == "https://app/no"
    assert form["customer_email"] == "g1@example.com" and "customer" not in form
    assert req["headers"]["Idempotency-Key"] == "k-1"
    assert req["headers"]["Authorization"] == "Bearer sk_test_unit"
    assert "card" not in json.dumps(form).lower()


@pytest.mark.django_db
def test_a_known_customer_is_reused_instead_of_the_email(http, user):
    from planner.models import Subscription
    Subscription.start_trial(user)
    Subscription.objects.filter(user=user).update(provider_customer_id="cus_known")
    user = type(user).objects.get(pk=user.pk)
    client = http(({"id": "cs_2", "url": "https://checkout.stripe.com/c/pay/cs_2"}, 200))
    stripe_gateway.create_checkout_session(user, "https://app/ok", "https://app/no", "k-2")
    form = client.requests[0]["form"]
    assert form["customer"] == "cus_known" and "customer_email" not in form


@pytest.mark.django_db
def test_checkout_without_a_price_or_key_is_refused_before_any_request(settings, user):
    settings.STRIPE_PRICE_ID = ""
    with pytest.raises(stripe_gateway.NotConfigured):
        stripe_gateway.create_checkout_session(user, "a", "b", "k")
    settings.STRIPE_PRICE_ID, settings.STRIPE_SECRET_KEY = "price_x", ""
    with pytest.raises(stripe_gateway.NotConfigured):
        stripe_gateway.create_checkout_session(user, "a", "b", "k")


@pytest.mark.django_db
def test_a_stripe_error_becomes_a_gateway_error_that_does_not_leak_details(http, user):
    http(({"error": {"type": "card_error", "message": "secret detail sk_live_123"}}, 402))
    with pytest.raises(stripe_gateway.GatewayError) as exc:
        stripe_gateway.create_checkout_session(user, "a", "b", "k")
    assert "sk_live" not in str(exc.value)


@pytest.mark.django_db
def test_portal_request_names_the_customer_and_where_to_come_back(http):
    client = http(({"id": "bps_1", "url": "https://billing.stripe.com/p/session/x"}, 200))
    assert stripe_gateway.create_portal_session("cus_1", "https://app/subscription/") == "https://billing.stripe.com/p/session/x"
    req = client.requests[0]
    assert req["url"].endswith("/v1/billing_portal/sessions")
    assert req["form"] == {"customer": "cus_1", "return_url": "https://app/subscription/"}


def test_cancel_deletes_the_subscription_at_stripe(http):
    client = http(({"id": "sub_1", "status": "canceled"}, 200))
    stripe_gateway.cancel_subscription("sub_1")
    assert client.requests[0]["method"] == "delete" and client.requests[0]["url"].endswith("/v1/subscriptions/sub_1")


def test_cancelling_a_plan_stripe_no_longer_knows_counts_as_done(http):
    http(({"error": {"type": "invalid_request_error", "code": "resource_missing", "message": "No such subscription"}}, 404))
    stripe_gateway.cancel_subscription("sub_gone")


def test_other_cancel_failures_are_errors(http):
    http(({"error": {"type": "api_error", "message": "oops"}}, 500), ({"error": {"type": "api_error", "message": "oops"}}, 500),
         ({"error": {"type": "api_error", "message": "oops"}}, 500), ({"error": {"type": "api_error", "message": "oops"}}, 500))
    with pytest.raises(stripe_gateway.GatewayError):
        stripe_gateway.cancel_subscription("sub_1")


def test_is_configured_needs_all_three(settings):
    settings.STRIPE_SECRET_KEY, settings.STRIPE_PRICE_ID, settings.STRIPE_WEBHOOK_SECRET = "a", "b", "c"
    assert stripe_gateway.is_configured()
    for name in ("STRIPE_SECRET_KEY", "STRIPE_PRICE_ID", "STRIPE_WEBHOOK_SECRET"):
        setattr(settings, name, "")
        assert not stripe_gateway.is_configured()
        setattr(settings, name, "x")
