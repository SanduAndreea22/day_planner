from datetime import date, timedelta

import pytest
from django.urls import reverse

from planner.models import Habit, HabitLog


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="h1", password="pass12345")


@pytest.mark.django_db
def test_habits_requires_login(client):
    response = client.get(reverse("habits"))
    assert response.status_code == 302
    assert "/login/" in response["Location"]


@pytest.mark.django_db
def test_add_habit_and_show_it(client, user):
    client.force_login(user)
    client.post(reverse("habits"), {"name": "  Drink   water "})
    assert Habit.objects.get(user=user).name == "Drink water"
    assert "Drink water" in client.get(reverse("habits")).content.decode()


@pytest.mark.django_db
def test_add_habit_rejects_empty_and_duplicate(client, user):
    client.force_login(user)
    client.post(reverse("habits"), {"name": "   "})
    client.post(reverse("habits"), {"name": "Walk"})
    client.post(reverse("habits"), {"name": "walk"})
    assert Habit.objects.filter(user=user).count() == 1


@pytest.mark.django_db
def test_toggle_marks_and_unmarks_today(client, user):
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Read")
    url = reverse("toggle_habit", args=[habit.id])
    client.post(url, {"date": date.today().isoformat()})
    assert HabitLog.objects.filter(habit=habit, date=date.today()).exists()
    client.post(url, {"date": date.today().isoformat()})
    assert not HabitLog.objects.filter(habit=habit).exists()


@pytest.mark.django_db
def test_toggle_ignores_future_and_too_old_dates(client, user):
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Read")
    url = reverse("toggle_habit", args=[habit.id])
    client.post(url, {"date": (date.today() + timedelta(days=1)).isoformat()})
    client.post(url, {"date": (date.today() - timedelta(days=60)).isoformat()})
    assert HabitLog.objects.count() == 0


@pytest.mark.django_db
def test_toggle_is_post_only(client, user):
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Read")
    assert client.get(reverse("toggle_habit", args=[habit.id])).status_code == 405


@pytest.mark.django_db
def test_cannot_touch_another_users_habit(client, user, django_user_model):
    other = django_user_model.objects.create_user(username="h2", password="pass12345")
    habit = Habit.objects.create(user=other, name="Private")
    client.force_login(user)
    assert client.post(reverse("toggle_habit", args=[habit.id])).status_code == 404
    assert client.post(reverse("archive_habit", args=[habit.id])).status_code == 404


@pytest.mark.django_db
def test_archive_hides_habit_but_keeps_logs(client, user):
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Stretch")
    HabitLog.objects.create(habit=habit, date=date.today())
    client.post(reverse("archive_habit", args=[habit.id]))
    page = client.get(reverse("habits")).content.decode()
    # gone from the active list, listed only under "Put away"
    assert "Put away" in page and page.count("Stretch") >= 1
    assert 'aria-label="Last 7 days for Stretch"' not in page
    assert HabitLog.objects.filter(habit=habit).count() == 1


@pytest.mark.django_db
def test_habit_page_has_no_streak_wording(client, user):
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Stretch")
    for n in range(5):
        HabitLog.objects.create(habit=habit, date=date.today() - timedelta(days=n))
    body = client.get(reverse("habits")).content.decode().lower()
    assert "streak" not in body.replace("no streak to protect", "")


@pytest.mark.django_db
def test_database_refuses_duplicate_active_habit_names(user):
    from django.db import IntegrityError, transaction
    Habit.objects.create(user=user, name="Walk")
    with pytest.raises(IntegrityError), transaction.atomic():
        Habit.objects.create(user=user, name="WALK")
    # a put-away habit does not block reusing the name
    Habit.objects.filter(user=user).update(archived=True)
    Habit.objects.create(user=user, name="Walk")


@pytest.mark.django_db
def test_total_habit_limit_counts_put_away_ones(client, user):
    client.force_login(user)
    Habit.objects.bulk_create([Habit(user=user, name=f"h{n}", archived=True) for n in range(100)])
    client.post(reverse("habits"), {"name": "One more"})
    assert Habit.objects.filter(user=user).count() == 100


@pytest.mark.django_db
def test_restore_and_delete_put_away_habit(client, user):
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Stretch", archived=True)
    HabitLog.objects.create(habit=habit, date=date.today())
    client.post(reverse("restore_habit", args=[habit.id]))
    habit.refresh_from_db()
    assert not habit.archived
    # an active habit can't be deleted directly, only after being put away
    assert client.post(reverse("delete_habit", args=[habit.id])).status_code == 404
    client.post(reverse("archive_habit", args=[habit.id]))
    client.post(reverse("delete_habit", args=[habit.id]))
    assert not Habit.objects.exists() and not HabitLog.objects.exists()


@pytest.mark.django_db
def test_restore_refused_when_active_duplicate_exists(client, user):
    client.force_login(user)
    old = Habit.objects.create(user=user, name="Walk", archived=True)
    Habit.objects.create(user=user, name="Walk")
    client.post(reverse("restore_habit", args=[old.id]))
    old.refresh_from_db()
    assert old.archived
