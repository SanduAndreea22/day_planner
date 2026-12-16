from datetime import timedelta

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from planner.models import Subscription

NOW = timezone.now()


def make(user, **fields):
    return Subscription.objects.create(user=user, **fields)


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="sub1", email="sub1@example.com", password="pass12345")


# ---------- trial at registration ----------

@pytest.mark.django_db
def test_registration_starts_a_30_day_trial(client, django_user_model):
    r = client.post(reverse("register"), {"email": "new@example.com", "password1": "Zq9!vLmPw2x", "password2": "Zq9!vLmPw2x"})
    assert r.status_code == 302
    sub = django_user_model.objects.get(email="new@example.com").subscription
    assert sub.status == Subscription.Status.TRIALING
    assert sub.trial_ends_at - sub.trial_started_at == timedelta(days=30)
    assert sub.has_access()


@pytest.mark.django_db
def test_trial_length_follows_the_setting(client, django_user_model, settings):
    settings.TRIAL_DAYS = 7
    client.post(reverse("register"), {"email": "seven@example.com", "password1": "Zq9!vLmPw2x", "password2": "Zq9!vLmPw2x"})
    sub = django_user_model.objects.get(email="seven@example.com").subscription
    assert sub.trial_ends_at - sub.trial_started_at == timedelta(days=7)


@pytest.mark.django_db
def test_failed_registration_creates_no_account_and_no_trial(client, django_user_model, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("database hiccup")
    monkeypatch.setattr(Subscription, "start_trial", classmethod(boom))
    with pytest.raises(RuntimeError):
        client.post(reverse("register"), {"email": "half@example.com", "password1": "Zq9!vLmPw2x", "password2": "Zq9!vLmPw2x"})
    assert not django_user_model.objects.filter(email="half@example.com").exists()   # rolled back together


@pytest.mark.django_db
def test_start_trial_is_idempotent(user):
    first = Subscription.start_trial(user, now=NOW)
    again = Subscription.start_trial(user, now=NOW + timedelta(days=10))
    assert again.pk == first.pk
    assert again.trial_started_at == first.trial_started_at          # dates are not reset
    assert Subscription.objects.filter(user=user).count() == 1


# ---------- access rules ----------

@pytest.mark.django_db
def test_trial_gives_access_until_its_end_and_not_after(user):
    sub = Subscription.start_trial(user, now=NOW, days=30)
    assert sub.has_access(NOW + timedelta(days=29, hours=23))
    assert sub.effective_status(NOW + timedelta(days=29)) == Subscription.Status.TRIALING
    assert not sub.has_access(NOW + timedelta(days=30))              # the end moment itself is already over
    assert sub.effective_status(NOW + timedelta(days=31)) == Subscription.Status.EXPIRED
    sub.refresh_from_db()
    assert sub.status == Subscription.Status.TRIALING                # expiry is read-time, nothing was rewritten


@pytest.mark.django_db
def test_paid_period_gives_access_until_period_end(user):
    sub = make(user, status=Subscription.Status.ACTIVE, current_period_end=NOW + timedelta(days=5))
    assert sub.has_access(NOW)
    assert not sub.has_access(NOW + timedelta(days=5, seconds=1))


@pytest.mark.django_db
def test_canceled_keeps_access_only_until_the_paid_period_ends(user):
    sub = make(user, status=Subscription.Status.CANCELED, cancel_at_period_end=True, current_period_end=NOW + timedelta(days=3))
    assert sub.has_access(NOW)
    assert not sub.has_access(NOW + timedelta(days=4))


@pytest.mark.django_db
def test_failed_payment_and_expired_have_no_access(user, django_user_model):
    assert not make(user, status=Subscription.Status.PAST_DUE).has_access(NOW)
    other = django_user_model.objects.create_user(username="sub2", password="pass12345")
    assert not make(other, status=Subscription.Status.EXPIRED).has_access(NOW)


@pytest.mark.django_db
def test_active_without_a_period_end_is_not_trusted(user):
    assert not make(user, status=Subscription.Status.ACTIVE).has_access(NOW)   # no evidence of payment


@pytest.mark.django_db
def test_trial_days_left_counts_a_started_day(user):
    sub = Subscription.start_trial(user, now=NOW, days=30)
    assert sub.trial_days_left(NOW) == 30
    assert sub.trial_days_left(NOW + timedelta(days=29, hours=1)) == 1
    assert sub.trial_days_left(NOW + timedelta(days=30)) == 0
    paid = Subscription(status=Subscription.Status.ACTIVE)
    assert paid.trial_days_left(NOW) == 0


# ---------- database rules ----------

@pytest.mark.django_db
def test_trial_cannot_end_before_it_starts(user):
    with pytest.raises(IntegrityError), transaction.atomic():
        make(user, trial_started_at=NOW, trial_ends_at=NOW - timedelta(days=1))


@pytest.mark.django_db
def test_one_provider_subscription_cannot_belong_to_two_users(user, django_user_model):
    other = django_user_model.objects.create_user(username="sub3", password="pass12345")
    make(user, provider_subscription_id="sub_123")
    with pytest.raises(IntegrityError), transaction.atomic():
        make(other, provider_subscription_id="sub_123")


@pytest.mark.django_db
def test_many_users_may_have_no_provider_subscription_yet(user, django_user_model):
    other = django_user_model.objects.create_user(username="sub4", password="pass12345")
    make(user)
    make(other)                                                     # both blank: allowed
    assert Subscription.objects.count() == 2


@pytest.mark.django_db
def test_deleting_the_account_deletes_the_subscription(client, user):
    Subscription.start_trial(user)
    client.force_login(user)
    client.post(reverse("delete_account"), {"password": "pass12345", "confirm_text": "DELETE"})
    assert not Subscription.objects.exists()


# ---------- existing accounts and admin ----------

@pytest.mark.django_db
def test_existing_accounts_without_a_subscription_still_work(client, user):
    client.force_login(user)                                         # no Subscription row at all
    assert client.get(reverse("home")).status_code == 200
    assert client.get(reverse("search")).status_code == 200


@pytest.mark.django_db
def test_admin_lists_subscriptions(client, django_user_model, user):
    Subscription.start_trial(user)
    admin = django_user_model.objects.create_superuser(username="boss", email="boss@example.com", password="pass12345")
    client.force_login(admin)
    r = client.get(reverse("admin:planner_subscription_changelist"))
    assert r.status_code == 200
    assert b"sub1" in r.content and b"Free trial" in r.content
