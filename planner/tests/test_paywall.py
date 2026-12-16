import io
import zipfile
from datetime import date, time, timedelta

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from planner.models import Day, Subscription, TimeBlock

TODAY = date.today()
S = Subscription.Status


@pytest.fixture
def enforced(settings):
    settings.BILLING_ENFORCED = True


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="pw1", email="pw1@example.com", password="pass12345")


@pytest.fixture
def expired_user(user):
    now = timezone.now()
    Subscription.objects.create(user=user, status=S.TRIALING, trial_started_at=now - timedelta(days=40), trial_ends_at=now - timedelta(days=10))
    return user


@pytest.fixture
def journal(user):
    """Some real data, so we can prove it survives."""
    day = Day.objects.create(user=user, date=TODAY, mood="good", notes="Slow morning, good walk.")
    block = TimeBlock.objects.create(day=day, title="Walk", start_time=time(8), end_time=time(9))
    return day, block


def day_url():
    return reverse("day_detail", args=[TODAY.year, TODAY.month, TODAY.day])


# ---------------------------------------------------------------- switch OFF (the default)

@pytest.mark.django_db
def test_billing_is_off_by_default(settings):
    assert settings.BILLING_ENFORCED is False


@pytest.mark.django_db
def test_with_the_switch_off_an_expired_user_is_not_blocked(client, expired_user):
    client.force_login(expired_user)
    for url in (reverse("home"), day_url(), reverse("calendar"), reverse("search"), reverse("weekly_score")):
        assert client.get(url).status_code == 200


@pytest.mark.django_db
def test_with_the_switch_off_pages_do_not_even_look_up_the_subscription(client, expired_user):
    client.force_login(expired_user)
    with CaptureQueriesContext(connection) as ctx:
        client.get(reverse("search"))
    assert not any("planner_subscription" in q["sql"] for q in ctx.captured_queries)


@pytest.mark.django_db
def test_with_the_switch_off_no_trial_banner_and_normal_menu(client, user):
    Subscription.start_trial(user, days=3)
    client.force_login(user)
    html = client.get(reverse("home")).content.decode()
    assert "trial-banner" not in html and 'href="/calendar/"' in html


# ---------------------------------------------------------------- switch ON, trial over

BLOCKED_GET = ["home", "today", "calendar", "monthly_overview", "weekly_score", "mood_chart", "productivity_chart", "search"]


@pytest.mark.django_db
@pytest.mark.parametrize("name", BLOCKED_GET)
def test_expired_user_is_sent_to_the_subscription_page(client, enforced, expired_user, name):
    client.force_login(expired_user)
    r = client.get(reverse(name))
    assert r.status_code == 302 and r["Location"] == reverse("subscription")


@pytest.mark.django_db
def test_expired_user_cannot_open_a_day_or_the_evening_page(client, enforced, expired_user):
    client.force_login(expired_user)
    for url in (day_url(), reverse("evening_reflection", args=[TODAY.year, TODAY.month, TODAY.day])):
        r = client.get(url)
        assert r.status_code == 302 and r["Location"] == reverse("subscription")


@pytest.mark.django_db
def test_expired_user_cannot_change_anything(client, enforced, expired_user, journal):
    day, block = journal
    client.force_login(expired_user)
    posts = [
        (reverse("set_day_mood"), {"day_id": day.id, "mood": "very_bad"}),
        (reverse("set_day_color"), {"day_id": day.id, "color": "red"}),
        (reverse("update_day_text"), {"day_id": day.id, "notes": "overwritten"}),
        (reverse("add_timeblock"), {"day_id": day.id, "title": "New", "start_time": "10:00", "end_time": "11:00"}),
        (reverse("toggle_timeblock", args=[block.id]), {}),
        (reverse("delete_timeblock", args=[block.id]), {}),
    ]
    for url, data in posts:
        r = client.post(url, data)
        assert r.status_code == 302 and r["Location"] == reverse("subscription"), url
    day.refresh_from_db(); block.refresh_from_db()
    assert (day.mood, day.color, day.notes) == ("good", None, "Slow morning, good walk.")
    assert block.completed is False and TimeBlock.objects.filter(day=day).count() == 1


@pytest.mark.django_db
def test_in_page_saves_get_a_402_json_answer(client, enforced, expired_user, journal):
    day, _ = journal
    client.force_login(expired_user)
    r = client.post(reverse("set_day_mood"), {"day_id": day.id, "mood": "bad"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
    assert r.status_code == 402 and r.json() == {"ok": False, "error": "subscription_required"}


# ---------------------------------------------------------------- what must stay open

@pytest.mark.django_db
@pytest.mark.parametrize("name", ["subscription", "profile", "delete_account", "export_data", "feedback", "guide", "privacy_policy", "terms", "demo"])
def test_account_data_and_public_pages_stay_open_after_expiry(client, enforced, expired_user, name):
    client.force_login(expired_user)
    assert client.get(reverse(name)).status_code == 200


@pytest.mark.django_db
def test_export_still_returns_all_the_data_after_expiry(client, enforced, expired_user, journal):
    client.force_login(expired_user)
    r = client.get(reverse("export_data"))
    assert r.status_code == 200 and r["Content-Type"] == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(r.content))
    assert "Slow morning, good walk." in archive.read("days.csv").decode()
    assert "Walk" in archive.read("time_blocks.csv").decode()


@pytest.mark.django_db
def test_profile_can_still_be_edited_after_expiry(client, enforced, expired_user):
    client.force_login(expired_user)
    r = client.post(reverse("profile"), {"nickname": "Andi", "bio": "Still me"})
    assert r.status_code == 200
    assert expired_user.profile.nickname == "Andi"


@pytest.mark.django_db
def test_account_can_still_be_deleted_after_expiry(client, enforced, expired_user, journal, django_user_model):
    client.force_login(expired_user)
    client.post(reverse("delete_account"), {"password": "pass12345", "confirm_text": "DELETE"})
    assert not django_user_model.objects.filter(pk=expired_user.pk).exists()
    assert not Day.objects.exists() and not Subscription.objects.exists()


@pytest.mark.django_db
def test_logout_still_works_after_expiry(client, enforced, expired_user):
    client.force_login(expired_user)
    client.post(reverse("logout"))
    assert "_auth_user_id" not in client.session


@pytest.mark.django_db
def test_the_admin_is_never_redirected_to_the_subscription_page(client, enforced, expired_user):
    client.force_login(expired_user)
    r = client.get("/admin/")
    assert r.status_code == 302 and r["Location"].startswith("/admin/login/")


@pytest.mark.django_db
def test_the_data_is_still_there_after_expiry_and_blocked_requests(client, enforced, expired_user, journal):
    client.force_login(expired_user)
    for name in BLOCKED_GET:
        client.get(reverse(name))
    assert Day.objects.filter(user=expired_user, notes="Slow morning, good walk.").exists()
    assert TimeBlock.objects.filter(day__user=expired_user).count() == 1


@pytest.mark.django_db
def test_locked_user_sees_a_reduced_menu_and_the_subscription_page_explains(client, enforced, expired_user):
    client.force_login(expired_user)
    html = client.get(reverse("profile")).content.decode()
    assert 'href="/subscription/"' in html and 'href="/calendar/"' not in html and "tabbar" not in html
    page = client.get(reverse("subscription")).content.decode()
    assert "free trial ended" in page and "Your data is safe" in page and reverse("export_data") in page


# ---------------------------------------------------------------- switch ON, access granted

@pytest.mark.django_db
def test_users_inside_their_trial_are_not_blocked(client, enforced, user):
    Subscription.start_trial(user)
    client.force_login(user)
    assert client.get(reverse("search")).status_code == 200 and client.get(day_url()).status_code == 200


@pytest.mark.django_db
def test_trial_warning_shows_only_in_the_last_week(client, enforced, user):
    sub = Subscription.start_trial(user)
    client.force_login(user)
    assert "trial-banner" not in client.get(reverse("search")).content.decode()      # 30 days left
    now = timezone.now()
    Subscription.objects.filter(pk=sub.pk).update(trial_started_at=now - timedelta(days=26), trial_ends_at=now + timedelta(days=4))
    html = client.get(reverse("search")).content.decode()
    assert "trial-banner" in html and "ends in 4 days" in html


@pytest.mark.django_db
def test_paid_user_has_access_and_a_canceled_one_keeps_it_until_the_period_ends(client, enforced, user):
    now = timezone.now()
    sub = Subscription.objects.create(user=user, status=S.ACTIVE, current_period_end=now + timedelta(days=10))
    client.force_login(user)
    assert client.get(reverse("search")).status_code == 200
    Subscription.objects.filter(pk=sub.pk).update(status=S.CANCELED, cancel_at_period_end=True)
    assert client.get(reverse("search")).status_code == 200                           # paid up until the end
    Subscription.objects.filter(pk=sub.pk).update(current_period_end=now - timedelta(minutes=1))
    assert client.get(reverse("search")).status_code == 302                           # period over


@pytest.mark.django_db
def test_failed_payment_locks_the_journal_but_not_the_data_pages(client, enforced, user):
    Subscription.objects.create(user=user, status=S.PAST_DUE)
    client.force_login(user)
    assert client.get(reverse("search")).status_code == 302
    assert client.get(reverse("export_data")).status_code == 200


@pytest.mark.django_db
def test_an_account_without_a_record_starts_its_trial_when_billing_is_enforced(client, enforced, user, settings):
    settings.TRIAL_DAYS = 30
    assert not Subscription.objects.exists()
    client.force_login(user)
    assert client.get(reverse("search")).status_code == 200                           # not locked out
    sub = Subscription.objects.get(user=user)
    assert sub.trial_ends_at - sub.trial_started_at == timedelta(days=30)
    first_end = sub.trial_ends_at
    client.get(reverse("search"))
    sub.refresh_from_db()
    assert sub.trial_ends_at == first_end                                              # started once, never reset


@pytest.mark.django_db
def test_new_registration_lands_inside_the_app_when_billing_is_enforced(client, enforced, django_user_model):
    r = client.post(reverse("register"), {"email": "fresh@example.com", "password1": "Zq9!vLmPw2x", "password2": "Zq9!vLmPw2x"}, follow=True)
    assert r.status_code == 200 and r.request["PATH_INFO"] == "/"
    assert django_user_model.objects.get(email="fresh@example.com").subscription.has_access()


# ---------------------------------------------------------------- launch command

@pytest.mark.django_db
def test_launch_command_dry_run_changes_nothing(user, capsys):
    call_command("launch_subscriptions", "--dry-run")
    assert not Subscription.objects.exists()
    assert "Would start a trial for pw1@example.com" in capsys.readouterr().out


@pytest.mark.django_db
def test_launch_command_starts_the_trial_from_the_moment_it_runs(user, django_user_model):
    # The account exists long before launch and gets no trial while we develop...
    assert not Subscription.objects.filter(user=user).exists()
    other = django_user_model.objects.create_user(username="pw2", password="pass12345")
    existing = Subscription.start_trial(other, now=timezone.now() - timedelta(days=5))
    before, after = timezone.now(), None
    call_command("launch_subscriptions")
    after = timezone.now()
    sub = Subscription.objects.get(user=user)
    # ...and the 30 days count from the day the command runs.
    assert before <= sub.trial_started_at <= after
    assert sub.trial_ends_at - sub.trial_started_at == timedelta(days=30)
    existing_after = Subscription.objects.get(pk=existing.pk)
    assert existing_after.trial_started_at == existing.trial_started_at              # others untouched


@pytest.mark.django_db
def test_launch_command_is_safe_to_run_twice_and_accepts_a_length(user, capsys):
    call_command("launch_subscriptions", "--days", "10")
    first = Subscription.objects.get(user=user)
    assert first.trial_ends_at - first.trial_started_at == timedelta(days=10)
    capsys.readouterr()
    call_command("launch_subscriptions")
    assert "Nothing to do" in capsys.readouterr().out
    assert Subscription.objects.get(user=user).trial_started_at == first.trial_started_at
