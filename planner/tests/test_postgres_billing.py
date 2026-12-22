"""Checks that only mean something on PostgreSQL, the database production runs on.

Run: pytest --ds=core.settings_test_postgres   (skipped on SQLite)
"""
import threading
from datetime import date, time, timedelta

import pytest
from django.db import IntegrityError, connection, connections, transaction
from django.utils import timezone

from planner import billing
from planner.models import Subscription

pytestmark = pytest.mark.postgres
S = Subscription.Status


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="pg1", email="pg1@example.com", password="pass12345")


def _definitions(sql, params=()):
    with connection.cursor() as cur:
        cur.execute(sql, params)
        return [row[0] for row in cur.fetchall()]


# ------------------------------------------------------------ schema as PostgreSQL stored it
@pytest.mark.django_db
def test_database_is_really_postgresql():
    assert connection.vendor == "postgresql"


@pytest.mark.django_db
def test_check_constraint_exists_in_postgres_with_the_expected_rule():
    defs = _definitions(
        "SELECT pg_get_constraintdef(oid) FROM pg_constraint "
        "WHERE conname = 'subscription_trial_ends_after_start' AND contype = 'c'"
    )
    assert len(defs) == 1
    assert "trial_ends_at > trial_started_at" in defs[0]


@pytest.mark.django_db
def test_partial_unique_index_exists_in_postgres_and_is_partial():
    defs = _definitions(
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'subscription_unique_provider_subscription'"
    )
    assert len(defs) == 1
    assert "UNIQUE" in defs[0] and "WHERE" in defs[0] and "provider_subscription_id" in defs[0]


# ------------------------------------------------------------ CHECK constraint behaviour
@pytest.mark.django_db
@pytest.mark.parametrize("delta", [timedelta(0), timedelta(seconds=-1), timedelta(days=-30)])
def test_trial_ending_at_or_before_its_start_is_rejected_by_the_database(user, delta):
    now = timezone.now()
    with pytest.raises(IntegrityError), transaction.atomic():
        Subscription.objects.create(user=user, trial_started_at=now, trial_ends_at=now + delta)
    assert not Subscription.objects.exists()


@pytest.mark.django_db
def test_valid_and_incomplete_trial_dates_are_accepted(django_user_model):
    now = timezone.now()
    cases = [
        (now, now + timedelta(seconds=1)),
        (None, now),
        (now, None),
        (None, None),
    ]
    for i, (start, end) in enumerate(cases):
        u = django_user_model.objects.create_user(username=f"ok{i}", password="pass12345")
        Subscription.objects.create(user=u, trial_started_at=start, trial_ends_at=end)
    assert Subscription.objects.count() == len(cases)


@pytest.mark.django_db
def test_check_constraint_also_blocks_a_bad_update(user):
    sub = Subscription.start_trial(user)
    with pytest.raises(IntegrityError), transaction.atomic():
        Subscription.objects.filter(pk=sub.pk).update(trial_ends_at=sub.trial_started_at - timedelta(days=1))
    sub.refresh_from_db()
    assert sub.trial_ends_at > sub.trial_started_at


# ------------------------------------------------------------ partial unique index behaviour
@pytest.mark.django_db
def test_same_provider_subscription_cannot_belong_to_two_users(django_user_model):
    a = django_user_model.objects.create_user(username="a", password="pass12345")
    b = django_user_model.objects.create_user(username="b", password="pass12345")
    Subscription.objects.create(user=a, provider_subscription_id="sub_123")
    with pytest.raises(IntegrityError), transaction.atomic():
        Subscription.objects.create(user=b, provider_subscription_id="sub_123")
    assert Subscription.objects.count() == 1


@pytest.mark.django_db
def test_many_unlinked_rows_and_different_ids_are_fine(django_user_model):
    for i in range(5):
        u = django_user_model.objects.create_user(username=f"blank{i}", password="pass12345")
        Subscription.objects.create(user=u, provider_subscription_id="")
    for i in range(3):
        u = django_user_model.objects.create_user(username=f"linked{i}", password="pass12345")
        Subscription.objects.create(user=u, provider_subscription_id=f"sub_{i}")
    assert Subscription.objects.count() == 8


# ------------------------------------------------------------ concurrency
def _run_together(n, work):
    """Run `work(i)` in n threads that all start at the same instant. Returns (results, errors)."""
    barrier = threading.Barrier(n)
    results, errors = [None] * n, []

    def runner(i):
        try:
            barrier.wait(timeout=10)
            results[i] = work(i)
        except Exception as exc:                       # noqa: BLE001 - reported to the test
            errors.append(exc)
        finally:
            connections.close_all()                    # each thread has its own connection

    threads = [threading.Thread(target=runner, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    return results, errors


@pytest.mark.django_db(transaction=True)
def test_many_simultaneous_start_trial_calls_create_exactly_one_row(django_user_model):
    user = django_user_model.objects.create_user(username="race", password="pass12345")
    results, errors = _run_together(12, lambda i: Subscription.start_trial(user).pk)
    assert errors == []
    assert len(set(results)) == 1
    assert Subscription.objects.filter(user=user).count() == 1


@pytest.mark.django_db(transaction=True)
def test_simultaneous_first_requests_of_an_account_without_a_row_make_one_trial(django_user_model, settings):
    settings.BILLING_ENFORCED = True
    user = django_user_model.objects.create_user(username="legacy", password="pass12345")

    def first_request(i):
        fresh = django_user_model.objects.get(pk=user.pk)       # a new request loads the user afresh
        state = billing.get_state(fresh)
        return state.has_access, state.status

    results, errors = _run_together(10, first_request)
    assert errors == []
    assert set(results) == {(True, "trialing")}
    assert Subscription.objects.filter(user=user).count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_trials_for_different_users_do_not_interfere(django_user_model):
    users = [django_user_model.objects.create_user(username=f"u{i}", password="pass12345") for i in range(8)]
    results, errors = _run_together(8, lambda i: Subscription.start_trial(users[i]).user_id)
    assert errors == []
    assert sorted(results) == sorted(u.pk for u in users)
    assert Subscription.objects.count() == 8


@pytest.mark.django_db(transaction=True)
def test_two_users_cannot_claim_the_same_provider_subscription_at_once(django_user_model):
    users = [django_user_model.objects.create_user(username=f"c{i}", password="pass12345") for i in range(2)]
    for u in users:
        Subscription.start_trial(u)

    def claim(i):
        Subscription.objects.filter(user=users[i]).update(provider_subscription_id="sub_same")
        return True

    results, errors = _run_together(2, claim)
    assert len(errors) == 1 and isinstance(errors[0], IntegrityError)
    assert Subscription.objects.filter(provider_subscription_id="sub_same").count() == 1
