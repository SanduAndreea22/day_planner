from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.urls import reverse

from planner.body import parse_hours, sleep_overview
from planner.models import SleepLog


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="s1", password="pass12345")


def test_parse_hours_accepts_commas_and_rounds_to_half_hours():
    assert parse_hours("7") == Decimal("7")
    assert parse_hours("7,5") == Decimal("7.5")
    assert parse_hours("7.2") == Decimal("7.0")
    assert parse_hours("7.3") == Decimal("7.5")
    assert parse_hours("0") == Decimal("0")
    for bad in ("", "abc", "-1", "17", "nan", "inf", "7 ore"):
        assert parse_hours(bad) is None


@pytest.mark.django_db
def test_requires_login_and_post_only(client, user):
    assert client.post(reverse("sleep_save"), {"hours": "7"}).status_code == 302
    client.force_login(user)
    assert client.get(reverse("sleep_save")).status_code == 405


@pytest.mark.django_db
def test_save_creates_then_updates_one_night(client, user):
    client.force_login(user)
    client.post(reverse("sleep_save"), {"hours": "7,5", "rested": "ok", "energy": "4"})
    log = SleepLog.objects.get(user=user)
    assert (log.date, log.hours, log.rested, log.energy) == (date.today(), Decimal("7.5"), "ok", 4)
    client.post(reverse("sleep_save"), {"hours": "6", "rested": "tired", "energy": "2"})
    assert SleepLog.objects.count() == 1 and SleepLog.objects.get().hours == Decimal("6.0")


@pytest.mark.django_db
def test_any_one_field_is_enough_and_an_empty_save_clears_the_night(client, user):
    client.force_login(user)
    client.post(reverse("sleep_save"), {"energy": "3"})
    log = SleepLog.objects.get()
    assert log.hours is None and log.rested == "" and log.energy == 3
    client.post(reverse("sleep_save"), {"hours": "", "rested": "", "energy": ""})
    assert not SleepLog.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("data", [{"hours": "abc"}, {"hours": "20"}, {"hours": "7", "energy": "9"}, {"hours": "7", "energy": "x"}, {"energy": "-2"}])
def test_bad_values_save_nothing(client, user, data):
    client.force_login(user)
    client.post(reverse("sleep_save"), data)
    assert not SleepLog.objects.exists()


@pytest.mark.django_db
def test_unknown_rested_value_is_dropped(client, user):
    client.force_login(user)
    client.post(reverse("sleep_save"), {"hours": "7", "rested": "wonderful"})
    assert SleepLog.objects.get().rested == ""


@pytest.mark.django_db
def test_only_recent_past_nights_can_be_noted(client, user):
    client.force_login(user)
    ok = (date.today() - timedelta(days=3)).isoformat()
    client.post(reverse("sleep_save"), {"date": ok, "hours": "8"})
    assert SleepLog.objects.get().date == date.today() - timedelta(days=3)
    for bad in ((date.today() + timedelta(days=1)).isoformat(), (date.today() - timedelta(days=60)).isoformat()):
        assert client.post(reverse("sleep_save"), {"date": bad, "hours": "8"}).status_code == 404
    assert SleepLog.objects.count() == 1


@pytest.mark.django_db
def test_never_touches_or_shows_another_users_nights(client, user, django_user_model):
    other = django_user_model.objects.create_user(username="s2", password="pass12345")
    SleepLog.objects.create(user=other, date=date.today(), hours=Decimal("3.5"), rested="drained", energy=1)
    client.force_login(user)
    client.post(reverse("sleep_save"), {"hours": "8"})
    assert SleepLog.objects.get(user=other).hours == Decimal("3.5")
    html = client.get(reverse("habits")).content.decode()
    assert "3,5" not in html and "3.5" not in html


@pytest.mark.django_db
def test_overview_averages_the_last_week_only(user):
    today = date.today()
    for n, hours in enumerate((8, 6, 7)):
        SleepLog.objects.create(user=user, date=today - timedelta(days=n), hours=Decimal(hours), energy=n + 3)
    SleepLog.objects.create(user=user, date=today - timedelta(days=10), hours=Decimal(2))   # older than a week
    info = sleep_overview(user, today)
    assert info["avg_hours"] == Decimal(7) and info["avg_days"] == 3
    assert len(info["bars"]) == 14 and info["bars"][-1]["hours"] == Decimal(8)


@pytest.mark.django_db
def test_page_shows_the_card_and_the_average(client, user):
    client.force_login(user)
    assert "Notează câteva dimineți" in client.get(reverse("habits")).content.decode()
    SleepLog.objects.create(user=user, date=date.today(), hours=Decimal("7.5"), energy=4)
    html = client.get(reverse("habits")).content.decode()
    assert "Corpul" in html and "7,5 ore" in html and "1 zi notate" in html


@pytest.mark.django_db
def test_database_refuses_out_of_range_values(user):
    from django.db import IntegrityError, transaction
    with pytest.raises(IntegrityError), transaction.atomic():
        SleepLog.objects.create(user=user, date=date.today(), hours=Decimal("17"))
    with pytest.raises(IntegrityError), transaction.atomic():
        SleepLog.objects.create(user=user, date=date.today(), energy=6)
    SleepLog.objects.create(user=user, date=date.today(), hours=Decimal("7"))
    with pytest.raises(IntegrityError), transaction.atomic():
        SleepLog.objects.create(user=user, date=date.today(), hours=Decimal("8"))


@pytest.mark.django_db
def test_export_has_sleep_and_deleting_the_account_removes_it(client, user):
    import io, zipfile
    client.force_login(user)
    SleepLog.objects.create(user=user, date=date.today(), hours=Decimal("7"), rested="ok", energy=3)
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "Odihnă bună" in zf.read("sleep.csv").decode()
    user.delete()
    assert not SleepLog.objects.exists()
