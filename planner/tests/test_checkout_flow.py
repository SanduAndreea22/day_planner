"""The customer's side of paying: Subscribe, coming back, the billing portal, deleting the account.
Stripe itself is replaced by a stand-in; what the app does with the answers is real."""
import time
from datetime import date, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from planner import stripe_gateway
from planner.models import Day, Subscription
from planner.tests.stripe_helpers import SECRET, event, post, sub_event

S = Subscription.Status
NOW = int(time.time())
CHECKOUT_URL = "https://checkout.stripe.com/c/pay/cs_test_123"
PORTAL_URL = "https://billing.stripe.com/p/session/test_123"


class FakeStripe:
    """Records what the app asked Stripe for and answers like Stripe would."""

    def __init__(self):
        self.checkouts, self.portals, self.cancels = [], [], []
        self.checkout_url, self.portal_url = CHECKOUT_URL, PORTAL_URL
        self.error = None

    def create_checkout_session(self, user, success_url, cancel_url, idempotency_key):
        if self.error:
            raise self.error
        self.checkouts.append(dict(user=user.pk, success_url=success_url, cancel_url=cancel_url, key=idempotency_key))
        return self.checkout_url

    def create_portal_session(self, customer_id, return_url):
        if self.error:
            raise self.error
        self.portals.append(dict(customer=customer_id, return_url=return_url))
        return self.portal_url

    def cancel_subscription(self, subscription_id):
        if self.error:
            raise self.error
        self.cancels.append(subscription_id)


@pytest.fixture
def stripe(monkeypatch, settings):
    settings.BILLING_CHECKOUT_ENABLED = True
    settings.STRIPE_SECRET_KEY, settings.STRIPE_PRICE_ID, settings.STRIPE_WEBHOOK_SECRET = "sk_test_x", "price_x", SECRET
    fake = FakeStripe()
    for name in ("create_checkout_session", "create_portal_session", "cancel_subscription"):
        monkeypatch.setattr(stripe_gateway, name, getattr(fake, name))
    return fake


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="c1", email="c1@example.com", password="pass12345")


def make(user, **fields):
    now = timezone.now()
    defaults = dict(status=S.TRIALING, trial_started_at=now - timedelta(days=3), trial_ends_at=now + timedelta(days=27))
    defaults.update(fields)
    return Subscription.objects.create(user=user, **defaults)


def expired(user, **extra):
    now = timezone.now()
    return make(user, trial_started_at=now - timedelta(days=40), trial_ends_at=now - timedelta(days=10), **extra)


def active(user, **extra):
    return make(user, status=S.ACTIVE, provider="stripe", provider_customer_id="cus_1", provider_subscription_id="sub_1",
                current_period_end=timezone.now() + timedelta(days=20), **extra)


def logged_in(client, user):
    client.force_login(user)
    return client


# ------------------------------------------------------------------ Subscribe
@pytest.mark.django_db
def test_subscribe_sends_a_trial_user_to_stripe_and_changes_nothing_itself(client, user, stripe):
    make(user)
    r = logged_in(client, user).post(reverse("checkout"))
    assert r.status_code == 302 and r["Location"] == CHECKOUT_URL
    call = stripe.checkouts[0]
    assert call["user"] == user.pk
    assert call["success_url"].endswith("/subscription/?checkout=success")
    assert call["cancel_url"].endswith("/subscription/?checkout=canceled")
    assert Subscription.objects.get(user=user).status == S.TRIALING            # only a webhook can change that


@pytest.mark.django_db
def test_a_locked_user_can_still_reach_checkout_and_the_portal(client, user, stripe, settings):
    settings.BILLING_ENFORCED = True
    expired(user)
    logged_in(client, user)
    assert client.get(reverse("home")).status_code == 302                       # the journal is locked
    assert client.post(reverse("checkout"))["Location"] == CHECKOUT_URL        # but paying is not


@pytest.mark.django_db
def test_checkout_needs_login_and_post(client, user, stripe):
    assert client.post(reverse("checkout")).status_code == 302 and "/login" in client.post(reverse("checkout"))["Location"]
    logged_in(client, user)
    assert client.get(reverse("checkout")).status_code == 405
    assert not stripe.checkouts


@pytest.mark.django_db
def test_checkout_is_closed_while_the_switch_is_off(client, user, stripe, settings):
    settings.BILLING_CHECKOUT_ENABLED = False
    make(user)
    r = logged_in(client, user).post(reverse("checkout"), follow=True)
    assert not stripe.checkouts and "nu e disponibilă încă" in r.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("status", [S.ACTIVE, S.PAST_DUE, S.CANCELED])
def test_no_second_checkout_while_a_paid_plan_exists(client, user, stripe, status):
    make(user, status=status, provider="stripe", provider_customer_id="cus_1", provider_subscription_id="sub_1",
         current_period_end=timezone.now() + timedelta(days=5))
    r = logged_in(client, user).post(reverse("checkout"), follow=True)
    assert not stripe.checkouts and "Ai deja un abonament" in r.content.decode()


@pytest.mark.django_db
def test_an_ended_subscription_can_subscribe_again(client, user, stripe):
    make(user, status=S.EXPIRED, provider_customer_id="cus_1", provider_subscription_id="sub_old",
         current_period_end=timezone.now() - timedelta(days=3))
    r = logged_in(client, user).post(reverse("checkout"))
    assert r["Location"] == CHECKOUT_URL


@pytest.mark.django_db
def test_the_same_click_twice_uses_the_same_idempotency_key(client, user, stripe):
    make(user)
    logged_in(client, user)
    client.post(reverse("checkout")); client.post(reverse("checkout"))
    assert stripe.checkouts[0]["key"] == stripe.checkouts[1]["key"]


@pytest.mark.django_db
@pytest.mark.parametrize("error", [stripe_gateway.GatewayError("APIConnectionError"), stripe_gateway.NotConfigured("no key")])
def test_when_stripe_fails_the_user_gets_a_calm_message_not_an_error_page(client, user, stripe, error):
    make(user)
    stripe.error = error
    r = logged_in(client, user).post(reverse("checkout"), follow=True)
    assert r.status_code == 200
    html = r.content.decode()
    assert "Nu s-a retras nimic" in html and "Traceback" not in html
    assert Subscription.objects.get(user=user).status == S.TRIALING


@pytest.mark.django_db
def test_a_checkout_url_that_is_not_stripes_is_never_followed(client, user, stripe):
    make(user)
    stripe.checkout_url = "https://evil.example.com/pay"
    r = logged_in(client, user).post(reverse("checkout"))
    assert r["Location"] == reverse("subscription")


# ------------------------------------------------------------------ coming back
@pytest.mark.django_db
def test_canceling_checkout_changes_nothing(client, user, stripe, settings):
    settings.BILLING_ENFORCED = True
    expired(user)
    html = logged_in(client, user).get(reverse("subscription") + "?checkout=canceled").content.decode()
    assert "Plata a fost anulată. Nu s-a retras nimic." in html
    assert client.get(reverse("home")).status_code == 302                       # still locked


@pytest.mark.django_db
def test_the_success_page_alone_never_grants_access(client, user, stripe, settings):
    settings.BILLING_ENFORCED = True
    expired(user)
    logged_in(client, user)
    html = client.get(reverse("subscription") + "?checkout=success").content.decode()
    assert "Confirmăm plata" in html and 'http-equiv="refresh"' in html
    assert client.get(reverse("home")).status_code == 302                       # typing ?checkout=success unlocks nothing
    assert Subscription.objects.get(user=user).status == S.TRIALING


@pytest.mark.django_db
def test_refreshing_for_the_webhook_is_bounded(client, user, stripe):
    expired(user)
    logged_in(client, user)
    assert 'n=6' in client.get(reverse("subscription") + "?checkout=success&n=5").content.decode()
    html = client.get(reverse("subscription") + "?checkout=success&n=6").content.decode()
    assert 'http-equiv="refresh"' not in html and "puțin mai mult decât de obicei" in html
    assert 'n=1"' in client.get(reverse("subscription") + "?checkout=success&n=abc").content.decode()   # junk counts as 0


@pytest.mark.django_db
def test_after_the_webhook_the_user_is_unlocked_and_thanked(client, user, stripe, settings):
    settings.BILLING_ENFORCED = True
    expired(user)
    logged_in(client, user)
    assert client.get(reverse("home")).status_code == 302
    assert sub_event(client, "customer.subscription.created", user_id=user.pk, customer="cus_1").status_code == 200
    assert client.get(reverse("home")).status_code == 200                       # the journal is back
    html = client.get(reverse("subscription") + "?checkout=success").content.decode()
    assert "Plata a trecut" in html and "se reînnoiește pe" in html and "Confirmăm" not in html


# ------------------------------------------------------------------ trial vs subscription, said clearly
@pytest.mark.django_db
def test_the_page_says_which_kind_of_access_ended(client, user, stripe):
    expired(user)
    html = logged_in(client, user).get(reverse("subscription")).content.decode()
    assert "Perioada ta de probă s-a încheiat" in html and "Abonamentul tău s-a încheiat" not in html
    Subscription.objects.filter(user=user).update(status=S.EXPIRED, provider_subscription_id="sub_1", provider_customer_id="cus_1",
                                                  current_period_end=timezone.now() - timedelta(days=2))
    html = client.get(reverse("subscription")).content.decode()
    assert "Abonamentul tău s-a încheiat" in html and "Perioada ta de probă s-a încheiat" not in html
    assert "subscribe again" in html


@pytest.mark.django_db
def test_the_lock_message_names_the_right_reason(client, user, stripe, settings):
    settings.BILLING_ENFORCED = True
    expired(user)
    logged_in(client, user)
    assert "Perioada de probă s-a încheiat" in client.get(reverse("home"), follow=True).content.decode()
    Subscription.objects.filter(user=user).update(status=S.EXPIRED, provider_subscription_id="sub_1", provider_customer_id="cus_1",
                                                  current_period_end=timezone.now() - timedelta(days=2))
    assert "Abonamentul s-a încheiat" in client.get(reverse("home"), follow=True).content.decode()
    Subscription.objects.filter(user=user).update(status=S.PAST_DUE)
    assert "Ultima plată nu a trecut" in client.get(reverse("home"), follow=True).content.decode()


# ------------------------------------------------------------------ billing portal
@pytest.mark.django_db
def test_portal_opens_for_a_paying_customer_and_returns_to_the_subscription_page(client, user, stripe):
    active(user)
    r = logged_in(client, user).post(reverse("billing_portal"))
    assert r["Location"] == PORTAL_URL
    assert stripe.portals == [dict(customer="cus_1", return_url="http://testserver/subscription/")]


@pytest.mark.django_db
def test_portal_is_there_for_a_failed_payment_even_when_locked(client, user, stripe, settings):
    settings.BILLING_ENFORCED = True
    make(user, status=S.PAST_DUE, provider_customer_id="cus_1", provider_subscription_id="sub_1",
         current_period_end=timezone.now() + timedelta(days=2))
    logged_in(client, user)
    assert client.get(reverse("home")).status_code == 302
    assert "Actualizează metoda de plată" in client.get(reverse("subscription")).content.decode()
    assert client.post(reverse("billing_portal"))["Location"] == PORTAL_URL


@pytest.mark.django_db
def test_portal_is_closed_without_a_paid_plan(client, user, stripe):
    make(user)
    r = logged_in(client, user).post(reverse("billing_portal"), follow=True)
    assert not stripe.portals and "niciun abonament plătit" in r.content.decode()
    assert client.get(reverse("billing_portal")).status_code == 405


@pytest.mark.django_db
def test_portal_failure_is_calm(client, user, stripe):
    active(user)
    stripe.error = stripe_gateway.GatewayError("boom")
    r = logged_in(client, user).post(reverse("billing_portal"), follow=True)
    assert r.status_code == 200 and "Nu am putut deschide" in r.content.decode()


# ------------------------------------------------------------------ deleting the account
def _delete(client, user):
    logged_in(client, user)
    return client.post(reverse("delete_account"), {"password": "pass12345", "confirm_text": "DELETE"}, follow=True)


@pytest.mark.django_db
def test_deleting_the_account_first_cancels_the_paid_plan(client, user, stripe, django_user_model):
    active(user)
    Day.objects.create(user=user, date=date.today(), notes="mine")
    r = _delete(client, user)
    assert stripe.cancels == ["sub_1"]
    assert not django_user_model.objects.filter(pk=user.pk).exists() and not Day.objects.exists()
    assert "șterse definitiv" in r.content.decode()


@pytest.mark.django_db
def test_if_stripe_cannot_be_reached_the_account_is_kept_and_the_user_told(client, user, stripe, django_user_model):
    active(user)
    stripe.error = stripe_gateway.GatewayError("down")
    r = _delete(client, user)
    assert django_user_model.objects.filter(pk=user.pk).exists()
    assert "nu a fost șters" in r.content.decode() and "Încearcă din nou" in r.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("setup", ["trial", "expired_trial"])
def test_accounts_without_a_live_plan_delete_without_calling_stripe(client, user, stripe, django_user_model, setup):
    if setup == "trial":
        make(user)
    else:
        expired(user)
    stripe.error = stripe_gateway.GatewayError("must not be called")
    _delete(client, user)
    assert not django_user_model.objects.filter(pk=user.pk).exists()


@pytest.mark.django_db
def test_deleting_works_with_stripe_switched_off_and_no_plan(client, user, django_user_model):
    make(user)
    _delete(client, user)
    assert not django_user_model.objects.filter(pk=user.pk).exists()


# ------------------------------------------------------------------ headers
@pytest.mark.django_db
def test_csp_lets_the_forms_go_to_stripe_and_nothing_else_changed(client, user, stripe):
    make(user)
    csp = logged_in(client, user).get(reverse("subscription"))["Content-Security-Policy"]
    assert "form-action 'self' https://checkout.stripe.com https://billing.stripe.com" in csp
    assert "script-src 'self' 'unsafe-inline'" in csp and "connect-src 'self'" in csp and "stripe.com" not in csp.split("script-src")[1].split(";")[0]


@pytest.mark.django_db
def test_deleting_account_cancels_stripe_even_if_local_clock_says_expired(client, django_user_model, monkeypatch):
    from datetime import timedelta
    from django.utils import timezone
    from planner.models import Subscription
    user = django_user_model.objects.create_user("exp", email="exp@example.com", password="ParolaTare123!")
    sub = Subscription.start_trial(user)
    sub.provider_subscription_id = "sub_still_billing"
    sub.status = Subscription.Status.EXPIRED
    sub.save()
    cancelled = []
    monkeypatch.setattr("planner.views.stripe_gateway.cancel_subscription", lambda sid: cancelled.append(sid))
    client.force_login(user)
    client.post(reverse("delete_account"), {"password": "ParolaTare123!", "confirm_text": "sterge"})
    assert cancelled == ["sub_still_billing"]
    assert not django_user_model.objects.filter(pk=user.pk).exists()
