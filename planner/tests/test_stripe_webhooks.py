"""Stripe webhooks: signatures, idempotency, out-of-order delivery, failed payments,
cancel/renew. Access must follow signed subscription events and nothing else."""
import json
import time
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from planner import billing
from planner.models import BillingEvent, Subscription
from planner.tests.stripe_helpers import SECRET, event, post, sign, sub_event, sub_object

S = Subscription.Status
NOW = int(time.time())


@pytest.fixture(autouse=True)
def stripe_settings(settings):
    settings.STRIPE_WEBHOOK_SECRET = SECRET
    settings.STRIPE_SECRET_KEY = "sk_test_x"
    settings.STRIPE_PRICE_ID = "price_x"


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="s1", email="s1@example.com", password="pass12345")


@pytest.fixture
def trial_user(user):
    return Subscription.start_trial(user).user


@pytest.fixture
def expired_user(user):
    now = timezone.now()
    Subscription.objects.create(user=user, status=S.TRIALING, trial_started_at=now - timedelta(days=40),
                                trial_ends_at=now - timedelta(days=10))
    return user


def state_of(user):
    """What the next request would see (a request loads the user afresh)."""
    return billing.get_state(type(user).objects.get(pk=user.pk))


def row(user):
    return Subscription.objects.get(user=user)


# ------------------------------------------------------------------ signature
@pytest.mark.django_db
def test_a_correctly_signed_event_is_accepted_and_applied(client, trial_user):
    r = sub_event(client, "customer.subscription.created", user_id=trial_user.pk)
    assert r.status_code == 200 and r.content == b"applied"
    assert row(trial_user).status == S.ACTIVE


@pytest.mark.django_db
def test_works_without_a_csrf_token_and_without_login():
    c = Client(enforce_csrf_checks=True)
    assert post(c, event("ping", {"id": "x"})).status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize("make_request", [
    lambda c, evt: post(c, evt, signature=""),
    lambda c, evt: post(c, evt, signature="t=1,v1=deadbeef"),
    lambda c, evt: post(c, evt, secret="whsec_somebody_elses"),
    lambda c, evt: post(c, evt, timestamp=NOW - 3600),                       # replayed hours later
    lambda c, evt: post(c, evt, raw=json.dumps(evt).encode() + b" ", signature=sign(json.dumps(evt).encode())),  # body altered after signing
    lambda c, evt: c.post("/stripe/webhook/", data=json.dumps(evt), content_type="application/json"),      # no header at all
])
def test_unsigned_or_wrongly_signed_requests_change_nothing(client, trial_user, make_request):
    evt = event("customer.subscription.created", sub_object(user_id=trial_user.pk))
    assert make_request(client, evt).status_code == 400
    assert row(trial_user).status == S.TRIALING and row(trial_user).provider_subscription_id == ""
    assert not BillingEvent.objects.exists()


@pytest.mark.django_db
def test_validly_signed_garbage_is_rejected(client):
    for raw in (b"not json", b"[]", b'{"id": "e"}', b'{"id":"e","type":"x","data":{"object":5}}'):
        assert post(client, None, raw=raw).status_code == 400
    assert not BillingEvent.objects.exists()


@pytest.mark.django_db
def test_get_is_not_allowed(client):
    assert client.get("/stripe/webhook/").status_code == 405


@pytest.mark.django_db
def test_without_a_configured_secret_nothing_is_ever_accepted(client, settings, trial_user):
    settings.STRIPE_WEBHOOK_SECRET = ""
    evt = event("customer.subscription.created", sub_object(user_id=trial_user.pk))
    assert post(client, evt, secret="").status_code == 503
    assert row(trial_user).status == S.TRIALING


# ------------------------------------------------------------------ what grants access
@pytest.mark.django_db
def test_subscription_event_grants_access_and_keeps_the_trial_dates(client, expired_user, settings):
    settings.BILLING_ENFORCED = True
    assert state_of(expired_user).locked
    sub_event(client, "customer.subscription.created", user_id=expired_user.pk, sub_id="sub_9", customer="cus_9",
              period_end=NOW + 30 * 86400)
    r = row(expired_user)
    assert (r.status, r.provider, r.provider_subscription_id, r.provider_customer_id) == (S.ACTIVE, "stripe", "sub_9", "cus_9")
    assert r.trial_ends_at is not None                      # the history of the trial stays
    state = state_of(expired_user)
    assert state.has_access and not state.locked and state.status == "active"


@pytest.mark.django_db
def test_checkout_completed_alone_links_the_customer_but_grants_nothing(client, expired_user, settings):
    settings.BILLING_ENFORCED = True
    obj = {"id": "cs_1", "mode": "subscription", "client_reference_id": str(expired_user.pk),
           "customer": "cus_7", "subscription": "sub_7", "payment_status": "paid"}
    r = post(client, event("checkout.session.completed", obj))
    assert r.status_code == 200
    assert row(expired_user).provider_customer_id == "cus_7"
    assert row(expired_user).status == S.TRIALING and state_of(expired_user).locked


@pytest.mark.django_db
def test_period_end_is_read_from_the_items_in_newer_api_versions(client, trial_user):
    sub_event(client, user_id=trial_user.pk, new_api_shape=True, period_end=NOW + 12345)
    assert int(row(trial_user).current_period_end.timestamp()) == NOW + 12345


@pytest.mark.django_db
def test_active_without_any_period_end_gives_no_access(client, trial_user):
    obj = sub_object(user_id=trial_user.pk)
    del obj["current_period_end"]
    post(client, event("customer.subscription.updated", obj))
    r = row(trial_user)
    assert r.status == S.ACTIVE and r.current_period_end is None
    assert not r.has_access()                               # fail closed


# ------------------------------------------------------------------ idempotency
@pytest.mark.django_db
def test_the_same_event_twice_is_applied_once(client, trial_user):
    evt = event("customer.subscription.created", sub_object(user_id=trial_user.pk), event_id="evt_same")
    first, second = post(client, evt), post(client, evt)
    assert (first.content, second.content) == (b"applied", b"duplicate")
    assert second.status_code == 200                        # Stripe must not retry a duplicate
    assert BillingEvent.objects.filter(event_id="evt_same").count() == 1
    updated = row(trial_user).updated_at
    post(client, evt)
    assert row(trial_user).updated_at == updated            # nothing was written again


@pytest.mark.django_db
def test_a_replayed_old_event_cannot_undo_what_came_after(client, trial_user):
    created = NOW - 100
    old = event("customer.subscription.created", sub_object(user_id=trial_user.pk, status="active"), created=created, event_id="evt_a")
    new = event("customer.subscription.updated", sub_object(user_id=trial_user.pk, cancel_at_period_end=True), created=created + 50)
    post(client, old); post(client, new)
    assert row(trial_user).status == S.CANCELED
    assert post(client, old).content == b"duplicate"
    assert row(trial_user).status == S.CANCELED


@pytest.mark.django_db
def test_an_event_that_crashed_half_way_is_processed_on_retry(client, trial_user, monkeypatch):
    from planner import webhooks
    evt = event("customer.subscription.created", sub_object(user_id=trial_user.pk), event_id="evt_crash")
    real = webhooks._subscription_event
    monkeypatch.setattr(webhooks, "_subscription_event", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        post(Client(raise_request_exception=True), evt)
    assert not BillingEvent.objects.filter(event_id="evt_crash").exists()       # rolled back, so Stripe's retry works
    assert row(trial_user).status == S.TRIALING
    monkeypatch.setattr(webhooks, "_subscription_event", real)
    assert post(client, evt).content == b"applied"
    assert row(trial_user).status == S.ACTIVE


# ------------------------------------------------------------------ order of delivery
@pytest.mark.django_db
def test_an_older_update_arriving_late_is_ignored(client, trial_user):
    sub_event(client, user_id=trial_user.pk, status="past_due", created=NOW)                 # newer, arrives first
    r = sub_event(client, "customer.subscription.created", user_id=trial_user.pk, status="active", created=NOW - 60)
    assert r.content == b"stale"
    assert row(trial_user).status == S.PAST_DUE


@pytest.mark.django_db
def test_deleted_arriving_before_an_older_update_still_ends_the_plan(client, trial_user):
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, created=NOW - 100)
    sub_event(client, "customer.subscription.deleted", user_id=trial_user.pk, status="canceled", created=NOW)
    r = sub_event(client, user_id=trial_user.pk, status="active", created=NOW - 50)
    assert r.content == b"stale"
    assert row(trial_user).status == S.EXPIRED and not row(trial_user).has_access()


@pytest.mark.django_db
def test_events_for_one_plan_in_every_possible_order_end_in_the_same_state(client, django_user_model):
    import itertools
    timeline = [("customer.subscription.created", "active", False, NOW - 300),
                ("customer.subscription.updated", "active", True, NOW - 200),     # cancel scheduled
                ("customer.subscription.updated", "active", False, NOW - 100)]    # renewed again
    for i, order in enumerate(itertools.permutations(timeline)):
        u = django_user_model.objects.create_user(username=f"perm{i}", password="pass12345")
        Subscription.start_trial(u)
        for type_, status, cancel, created in order:
            sub_event(client, type_, user_id=u.pk, sub_id=f"sub_perm{i}", status=status,
                      cancel_at_period_end=cancel, created=created)
        assert row(u).status == S.ACTIVE and row(u).cancel_at_period_end is False, order


@pytest.mark.django_db
def test_subscription_events_before_the_checkout_event_still_find_the_account(client, trial_user):
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, customer="cus_5")
    assert row(trial_user).status == S.ACTIVE
    obj = {"id": "cs_1", "mode": "subscription", "client_reference_id": str(trial_user.pk), "customer": "cus_5"}
    assert post(client, event("checkout.session.completed", obj)).status_code == 200
    assert row(trial_user).status == S.ACTIVE and row(trial_user).provider_customer_id == "cus_5"


@pytest.mark.django_db
def test_later_events_without_metadata_find_the_account_by_subscription_id(client, trial_user):
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, created=NOW - 10)
    sub_event(client, user_id=None, status="past_due", created=NOW)
    assert row(trial_user).status == S.PAST_DUE


@pytest.mark.django_db
def test_an_invoice_before_the_subscription_exists_is_recorded_and_harmless(client, trial_user):
    r = post(client, event("invoice.paid", {"id": "in_1", "customer": "cus_1", "subscription": "sub_1"}))
    assert r.status_code == 200 and r.content == b"ignored"
    assert row(trial_user).status == S.TRIALING


@pytest.mark.django_db
def test_two_events_in_the_same_second_are_both_applied(client, trial_user):
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, created=NOW)
    r = sub_event(client, user_id=trial_user.pk, cancel_at_period_end=True, created=NOW)
    assert r.content == b"applied" and row(trial_user).status == S.CANCELED


@pytest.mark.django_db
def test_a_late_event_about_an_old_plan_cannot_touch_the_new_one(client, trial_user):
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, sub_id="sub_old", created=NOW - 500)
    sub_event(client, "customer.subscription.deleted", user_id=trial_user.pk, sub_id="sub_old", status="canceled", created=NOW - 400)
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, sub_id="sub_new", created=NOW - 300)
    assert (row(trial_user).provider_subscription_id, row(trial_user).status) == ("sub_new", S.ACTIVE)
    r = sub_event(client, "customer.subscription.deleted", user_id=trial_user.pk, sub_id="sub_old", status="canceled", created=NOW)
    assert r.content in (b"ignored", b"stale", b"duplicate_subscription")
    assert (row(trial_user).provider_subscription_id, row(trial_user).status) == ("sub_new", S.ACTIVE)


@pytest.mark.django_db
def test_a_second_live_plan_does_not_replace_the_first_and_is_flagged(client, trial_user):
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, sub_id="sub_a", created=NOW - 20)
    r = sub_event(client, "customer.subscription.created", user_id=trial_user.pk, sub_id="sub_b", created=NOW)
    assert r.content == b"duplicate_subscription"
    assert row(trial_user).provider_subscription_id == "sub_a"
    assert BillingEvent.objects.filter(outcome="duplicate_subscription").count() == 1


@pytest.mark.django_db
def test_a_new_plan_replaces_one_that_already_ended(client, trial_user):
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, sub_id="sub_a", created=NOW - 500)
    sub_event(client, "customer.subscription.deleted", user_id=trial_user.pk, sub_id="sub_a", status="canceled", created=NOW - 400)
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, sub_id="sub_b", created=NOW - 600)  # older clock than the old plan's
    r = row(trial_user)
    assert (r.provider_subscription_id, r.status) == ("sub_b", S.ACTIVE)


# ------------------------------------------------------------------ failed payments
@pytest.mark.django_db
@pytest.mark.parametrize("stripe_status", ["incomplete", "incomplete_expired"])
def test_a_failed_first_payment_does_not_take_a_running_trial_away(client, trial_user, stripe_status, settings):
    settings.BILLING_ENFORCED = True
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, status=stripe_status, customer="cus_f")
    r = row(trial_user)
    assert r.status == S.TRIALING and r.provider_subscription_id == ""
    assert r.provider_customer_id == "cus_f"                        # remembered, so a retry reuses the customer
    assert state_of(trial_user).has_access


@pytest.mark.django_db
def test_a_failed_first_payment_leaves_an_ended_trial_ended(client, expired_user, settings):
    settings.BILLING_ENFORCED = True
    sub_event(client, "customer.subscription.created", user_id=expired_user.pk, status="incomplete")
    state = state_of(expired_user)
    assert state.locked and state.ended == "trial"


@pytest.mark.django_db
def test_failed_renewal_pauses_access_and_recovery_restores_it(client, trial_user, settings):
    settings.BILLING_ENFORCED = True
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, created=NOW - 300)
    assert state_of(trial_user).has_access

    post(client, event("invoice.payment_failed", {"id": "in_9", "customer": "cus_1", "subscription": "sub_1"}, created=NOW - 250))
    assert state_of(trial_user).has_access, "an invoice event alone is only recorded"

    sub_event(client, status="past_due", created=NOW - 200)
    state = state_of(trial_user)
    assert (state.status, state.has_access, state.locked) == ("past_due", False, True)

    sub_event(client, status="active", created=NOW - 100)               # card fixed, retry succeeded
    assert state_of(trial_user).has_access


@pytest.mark.django_db
def test_unpaid_also_pauses_access(client, trial_user):
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, created=NOW - 100)
    sub_event(client, status="unpaid", created=NOW)
    assert row(trial_user).status == S.PAST_DUE and not row(trial_user).has_access()


# ------------------------------------------------------------------ cancel / renew / sync
@pytest.mark.django_db
def test_cancel_at_period_end_keeps_access_until_the_period_ends_then_expires(client, trial_user):
    end = NOW + 10 * 86400
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, period_end=end, created=NOW - 100)
    sub_event(client, cancel_at_period_end=True, period_end=end, created=NOW)
    r = row(trial_user)
    assert (r.status, r.cancel_at_period_end) == (S.CANCELED, True)
    before_end, after_end = timezone.now() + timedelta(days=9), timezone.now() + timedelta(days=11)
    assert r.has_access(before_end) and r.effective_status(before_end) == S.CANCELED
    assert not r.has_access(after_end) and r.effective_status(after_end) == S.EXPIRED
    assert r.ended_kind(after_end) == "subscription"


@pytest.mark.django_db
def test_renewing_after_cancelling_brings_the_plan_back(client, trial_user):
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, created=NOW - 200)
    sub_event(client, cancel_at_period_end=True, created=NOW - 100)
    sub_event(client, cancel_at_period_end=False, created=NOW)
    assert (row(trial_user).status, row(trial_user).cancel_at_period_end) == (S.ACTIVE, False)


@pytest.mark.django_db
def test_a_renewal_moves_the_period_end_forward(client, trial_user):
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, period_end=NOW + 86400, created=NOW - 100)
    sub_event(client, period_end=NOW + 31 * 86400, created=NOW)
    assert int(row(trial_user).current_period_end.timestamp()) == NOW + 31 * 86400


@pytest.mark.django_db
def test_deleted_ends_access_at_once_even_inside_the_paid_period(client, trial_user, settings):
    settings.BILLING_ENFORCED = True
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk, period_end=NOW + 20 * 86400, created=NOW - 100)
    sub_event(client, "customer.subscription.deleted", status="canceled", created=NOW)
    state = state_of(trial_user)
    assert (state.status, state.ended, state.locked) == ("expired", "subscription", True)


# ------------------------------------------------------------------ strangers and odd input
@pytest.mark.django_db
def test_event_for_an_unknown_account_is_acknowledged_and_recorded(client):
    r = sub_event(client, user_id=424242, sub_id="sub_ghost")
    assert r.status_code == 200 and r.content == b"unknown_user"
    assert BillingEvent.objects.get().outcome == "unknown_user"


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["abc", "", "1e3", "-1", "9" * 40])
def test_a_garbage_user_id_in_the_metadata_does_not_crash(client, trial_user, bad):
    obj = sub_object(user_id="x"); obj["metadata"]["user_id"] = bad
    assert post(client, event("customer.subscription.created", obj)).status_code == 200
    assert row(trial_user).status == S.TRIALING


@pytest.mark.django_db
def test_an_account_from_before_billing_that_pays_gets_a_row(client, django_user_model):
    legacy = django_user_model.objects.create_user(username="legacy", password="pass12345")
    assert not Subscription.objects.filter(user=legacy).exists()
    sub_event(client, "customer.subscription.created", user_id=legacy.pk)
    assert row(legacy).status == S.ACTIVE


@pytest.mark.django_db
def test_events_that_do_not_matter_are_acknowledged(client):
    for type_ in ("customer.created", "payment_intent.succeeded", "charge.refunded"):
        assert post(client, event(type_, {"id": "x"})).content == b"ignored"


@pytest.mark.django_db
def test_a_subscription_id_cannot_be_claimed_by_a_second_account(client, django_user_model):
    a = django_user_model.objects.create_user(username="a", password="pass12345"); Subscription.start_trial(a)
    b = django_user_model.objects.create_user(username="b", password="pass12345"); Subscription.start_trial(b)
    sub_event(client, "customer.subscription.created", user_id=a.pk, sub_id="sub_x", created=NOW - 10)
    sub_event(client, user_id=b.pk, sub_id="sub_x", status="past_due", created=NOW)       # metadata says b, id says a
    assert row(a).status == S.PAST_DUE and row(b).status == S.TRIALING


@pytest.mark.django_db
def test_deleting_the_account_keeps_the_event_history_without_the_person(client, trial_user):
    sub_event(client, "customer.subscription.created", user_id=trial_user.pk)
    trial_user.delete()
    ev = BillingEvent.objects.get()
    assert ev.user is None and ev.event_type == "customer.subscription.created"
