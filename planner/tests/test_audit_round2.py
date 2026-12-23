"""Audit round 2: feedback limits, throttled admin login, no personal text in the admin."""
import pytest
from django.core.cache import cache
from django.urls import reverse

from planner.models import BrainDumpItem, Day, EveningReflection, Feedback, TimeBlock

PW = "ParolaTare123!"


@pytest.fixture
def member(django_user_model):
    cache.clear()
    user = django_user_model.objects.create_user("fb", email="fb@example.com", password=PW)
    yield user
    cache.clear()


@pytest.mark.django_db
def test_feedback_is_rate_limited_per_address(client, member):
    client.force_login(member)
    for i in range(10):
        client.post(reverse("feedback"), {"message": f"mesaj {i}"})
    client.post(reverse("feedback"), {"message": "unsprezece"})
    assert Feedback.objects.filter(user=member).count() == 10


@pytest.mark.django_db
def test_feedback_is_capped_per_person(client, member):
    Feedback.objects.bulk_create([Feedback(user=member, message="x") for _ in range(50)])
    client.force_login(member)
    r = client.post(reverse("feedback"), {"message": "încă unul"}, follow=True)
    assert Feedback.objects.filter(user=member).count() == 50
    assert "Ai trimis deja multe mesaje" in r.content.decode()


@pytest.mark.django_db
def test_admin_login_is_throttled(client):
    codes = [client.post(reverse("admin:login"), {"username": "x", "password": "y"}).status_code for _ in range(12)]
    assert codes[:10] == [200] * 10
    # the eleventh try is refused with the throttle message instead of being checked
    body = client.post(reverse("admin:login"), {"username": "x", "password": "y"}, follow=True).content.decode()
    assert "Prea multe încercări" in body


@pytest.mark.django_db
def test_admin_never_shows_personal_text(client, django_user_model, member):
    day = Day.objects.create(user=member, date="2026-01-05", notes="SECRET-NOTE")
    EveningReflection.objects.create(day=day, drain="SECRET-DRAIN", small_win="SECRET-WIN")
    BrainDumpItem.objects.create(user=member, text="SECRET-GAND", kind="note")
    TimeBlock.objects.create(day=day, title="SECRET-BLOCK", start_time="09:00", end_time="10:00")
    boss = django_user_model.objects.create_superuser("boss", email="boss@example.com", password=PW)
    client.force_login(boss)
    for name in ("day", "eveningreflection", "braindumpitem", "timeblock"):
        listing = client.get(reverse(f"admin:planner_{name}_changelist")).content.decode()
        obj = {"day": day, "eveningreflection": day.evening_reflection, "braindumpitem": BrainDumpItem.objects.get(), "timeblock": TimeBlock.objects.get()}[name]
        detail = client.get(reverse(f"admin:planner_{name}_change", args=[obj.pk])).content.decode()
        assert "SECRET" not in listing and "SECRET" not in detail, name


def test_admin_address_comes_from_one_setting_and_the_paywall_follows_it():
    from django.conf import settings
    from planner import billing
    assert settings.ADMIN_URL.endswith("/") and not settings.ADMIN_URL.startswith("/")
    assert billing.ALWAYS_ALLOWED_PATH_PREFIXES == ("/" + settings.ADMIN_URL,)
