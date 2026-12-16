"""Webhook races that only a real PostgreSQL can show: the same event delivered by several
requests at once, and different events for one account arriving together."""
import threading
import time

import pytest
from django.db import connections
from django.test import Client

from planner.models import BillingEvent, Subscription
from planner.tests.stripe_helpers import SECRET, event, post, sub_object

pytestmark = pytest.mark.postgres
S = Subscription.Status
NOW = int(time.time())


@pytest.fixture(autouse=True)
def stripe_settings(settings):
    settings.STRIPE_WEBHOOK_SECRET = SECRET


def run_together(n, work):
    barrier, results, errors = threading.Barrier(n), [None] * n, []

    def runner(i):
        try:
            barrier.wait(timeout=10)
            results[i] = work(i)
        except Exception as exc:                          # noqa: BLE001
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=runner, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join(timeout=30) for t in threads]
    return results, errors


@pytest.fixture
def user(django_user_model, transactional_db):
    u = django_user_model.objects.create_user(username="wh", email="wh@example.com", password="pass12345")
    Subscription.start_trial(u)
    return u


@pytest.mark.django_db(transaction=True)
def test_the_same_event_delivered_ten_times_at_once_is_applied_exactly_once(user):
    evt = event("customer.subscription.created", sub_object(user_id=user.pk), event_id="evt_race")
    results, errors = run_together(10, lambda i: post(Client(), evt).content)
    assert errors == []
    assert sorted(results).count(b"applied") == 1 and results.count(b"duplicate") == 9
    assert BillingEvent.objects.filter(event_id="evt_race").count() == 1
    assert Subscription.objects.get(user=user).status == S.ACTIVE


@pytest.mark.django_db(transaction=True)
def test_different_events_for_one_account_arriving_together_end_in_the_newest_state(user):
    base = [
        event("customer.subscription.created", sub_object(user_id=user.pk, status="active"), created=NOW - 40),
        event("customer.subscription.updated", sub_object(user_id=user.pk, cancel_at_period_end=True), created=NOW - 30),
        event("customer.subscription.updated", sub_object(user_id=user.pk, cancel_at_period_end=False), created=NOW - 20),
        event("customer.subscription.updated", sub_object(user_id=user.pk, status="past_due"), created=NOW - 10),
    ]
    for round_ in range(5):                                # several rounds: races are about luck
        Subscription.objects.filter(user=user).update(status=S.TRIALING, provider_subscription_id="", last_provider_event_at=None)
        BillingEvent.objects.all().delete()
        # each event is a different id per round so it is not a duplicate of the last round
        evts = [dict(e, id=f"{e['id']}_r{round_}") for e in base]
        _, errors = run_together(len(evts), lambda i: post(Client(), evts[i]).status_code)
        assert errors == []
        sub = Subscription.objects.get(user=user)
        assert sub.status == S.PAST_DUE, f"round {round_}: {sub.status}"      # the newest event wins whatever the order
        assert BillingEvent.objects.count() == len(evts)


@pytest.mark.django_db(transaction=True)
def test_duplicate_and_new_events_mixed_do_not_deadlock_or_error(user):
    created = event("customer.subscription.created", sub_object(user_id=user.pk), event_id="evt_c", created=NOW - 5)
    updated = event("customer.subscription.updated", sub_object(user_id=user.pk, cancel_at_period_end=True), event_id="evt_u", created=NOW)
    results, errors = run_together(12, lambda i: post(Client(), (created, updated)[i % 2]).status_code)
    assert errors == [] and set(results) == {200}
    assert BillingEvent.objects.count() == 2
    assert Subscription.objects.get(user=user).status == S.CANCELED
