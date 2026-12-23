from datetime import date

import pytest
from django.core.cache import cache
from django.urls import reverse

from planner.models import Habit, HabitLog, JournalEntry, SleepLog


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
def test_the_too_many_attempts_message_is_in_romanian(client):
    for _ in range(12):
        client.post(reverse("register"), {"email": "x@example.com", "password1": "a", "password2": "b"})
    html = client.get(reverse("register")).content.decode()
    assert "Prea multe încercări" in html and "Too many attempts" not in html


@pytest.mark.django_db
def test_moods_and_sleep_feelings_do_not_assume_a_gender():
    labels = [label for _, label in JournalEntry.MOOD_CHOICES] + [label for _, label in SleepLog.RESTED_CHOICES]
    for word in ("Liniștită", "Energică", "Obosită", "Recunoscătoare", "odihnită", "Epuizată"):
        assert not any(word.lower() in label.lower() for label in labels), word


@pytest.mark.django_db
def test_every_page_keeps_the_scroll_position_after_a_post(client, django_user_model):
    user = django_user_model.objects.create_user("sc", email="sc@example.com", password="pw-12345-pw")
    client.force_login(user)
    assert "zori-scroll" in client.get(reverse("habits")).content.decode()


@pytest.mark.django_db
def test_the_sun_explains_itself_only_until_the_first_habit_is_ticked(client, django_user_model):
    user = django_user_model.objects.create_user("su", email="su@example.com", password="pw-12345-pw")
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Apă")
    assert "Soarele răsare când bifezi primul obicei." in client.get(reverse("home")).content.decode()
    HabitLog.objects.create(habit=habit, date=date.today(), count=1)
    assert "Soarele răsare când bifezi" not in client.get(reverse("home")).content.decode()
