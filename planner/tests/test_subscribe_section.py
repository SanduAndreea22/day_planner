from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from planner.billing import get_state
from planner.models import Subscription

S = Subscription.Status


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="sub1", email="sub1@example.com", password="pass12345")


def make(user, **fields):
    now = timezone.now()
    defaults = dict(status=S.TRIALING, trial_started_at=now - timedelta(days=3), trial_ends_at=now + timedelta(days=27))
    defaults.update(fields)
    return Subscription.objects.create(user=user, **defaults)


def page(client, user):
    client.force_login(user)
    return client.get(reverse("subscription")).content.decode()


@pytest.mark.django_db
def test_trial_user_sees_that_subscribing_will_be_possible_without_a_button(client, user):
    make(user)
    html = page(client, user)
    assert "including during your free trial" in html
    assert "isn’t available yet" in html
    assert "<button" not in html.split("<h2>Subscribe</h2>")[1]          # no button that would do nothing
    assert "checkout" not in html


@pytest.mark.django_db
def test_no_promise_about_remaining_trial_days(client, user):
    make(user)
    html = page(client, user).lower()
    for phrase in ("remaining", "carry over", "carried over", "keep your trial", "not lost", "won’t lose", "bonus"):
        assert phrase not in html.split("<h2>subscribe</h2>")[1]


@pytest.mark.django_db
def test_expired_user_sees_the_section_too_without_the_trial_wording(client, user):
    make(user, trial_started_at=timezone.now() - timedelta(days=40), trial_ends_at=timezone.now() - timedelta(days=10))
    html = page(client, user)
    assert "<h2>Subscribe</h2>" in html and "isn’t available yet" in html
    assert "including during your free trial" not in html


@pytest.mark.django_db
def test_active_subscriber_gets_no_subscribe_section(client, user):
    make(user, status=S.ACTIVE, current_period_end=timezone.now() + timedelta(days=20))
    assert "<h2>Subscribe</h2>" not in page(client, user)


@pytest.mark.django_db
@pytest.mark.parametrize("fields,expected", [
    ({}, True),
    ({"status": S.ACTIVE, "current_period_end": "future"}, False),
    # A paid plan that still exists at Stripe is managed in the portal; a second checkout would charge twice.
    ({"status": S.CANCELED, "current_period_end": "future"}, False),
    ({"status": S.PAST_DUE}, False),
    ({"status": S.TRIALING, "trial_ends_at": "past"}, True),
])
def test_can_subscribe_by_status(user, fields, expected):
    fields = {k: (timezone.now() + timedelta(days=5) if v == "future" else timezone.now() - timedelta(days=1) if v == "past" else v)
              for k, v in fields.items()}
    if fields.get("trial_ends_at") and fields["trial_ends_at"] < timezone.now():
        fields["trial_started_at"] = timezone.now() - timedelta(days=31)
    make(user, **fields)
    assert get_state(user).can_subscribe is expected


@pytest.mark.django_db
def test_checkout_enabled_follows_the_setting(user, settings):
    make(user)
    assert get_state(user).checkout_enabled is False
    settings.BILLING_CHECKOUT_ENABLED = True
    assert get_state(user).checkout_enabled is True


@pytest.mark.django_db
def test_button_posts_to_checkout_when_the_switch_is_on(client, user, settings):
    settings.BILLING_CHECKOUT_ENABLED = True
    make(user)
    html = page(client, user)
    assert 'action="/subscription/checkout/"' in html and ">Subscribe</button>" in html
    assert "isn’t available yet" not in html
