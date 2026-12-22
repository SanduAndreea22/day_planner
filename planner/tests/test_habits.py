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
    # gone from the active list, listed only under "Puse deoparte"
    assert "Puse deoparte" in page and page.count("Stretch") >= 1
    assert 'aria-labelledby="habit-%d"' % habit.id not in page
    assert HabitLog.objects.filter(habit=habit).count() == 1


@pytest.mark.django_db
def test_habit_page_shows_a_streak_in_romanian(client, user):
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Stretch")
    for n in range(5):
        HabitLog.objects.create(habit=habit, date=date.today() - timedelta(days=n))
    body = client.get(reverse("habits")).content.decode()
    assert "5 zile la rând" in body


@pytest.mark.django_db
def test_a_lost_streak_is_worded_kindly(client, user):
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Stretch")
    for n in (3, 4, 5):
        HabitLog.objects.create(habit=habit, date=date.today() - timedelta(days=n))
    body = client.get(reverse("habits")).content.decode()
    assert "Cel mai bun: 3 zile" in body
    assert "fără probleme" in body
    assert "eșec" not in body.lower() and "ai pierdut" not in body.lower()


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


# ---------------------------------------------------------------- streaks

from planner.habit_stats import month_grid, parse_month, streak_numbers, today_overview


def _days(*offsets, today=date(2027, 1, 20)):
    return {today - timedelta(days=n): 1 for n in offsets}


def test_streak_counts_back_from_today_when_today_is_done():
    assert streak_numbers(_days(0, 1, 2), 1, date(2027, 1, 20)) == (3, 3)


def test_streak_survives_until_the_day_is_over():
    # Nothing ticked yet today: yesterday's streak is still alive.
    assert streak_numbers(_days(1, 2, 3), 1, date(2027, 1, 20)) == (3, 3)


def test_streak_restarts_after_a_missed_day_but_keeps_the_best():
    # done today and yesterday, missed the day before, then 4 days in a row earlier
    assert streak_numbers(_days(0, 1, 3, 4, 5, 6), 1, date(2027, 1, 20)) == (2, 4)


def test_streak_is_zero_with_no_recent_days_but_remembers_the_best():
    assert streak_numbers(_days(5, 6), 1, date(2027, 1, 20)) == (0, 2)
    assert streak_numbers({}, 1, date(2027, 1, 20)) == (0, 0)


def test_a_partial_day_does_not_count_toward_a_target():
    today = date(2027, 1, 20)
    counts = {today: 5, today - timedelta(days=1): 8, today - timedelta(days=2): 8}
    assert streak_numbers(counts, 8, today) == (2, 2)     # today is 5 of 8: not done yet
    counts[today] = 8
    assert streak_numbers(counts, 8, today) == (3, 3)


@pytest.mark.django_db
def test_overview_only_reads_the_given_habits(user, django_user_model):
    other = django_user_model.objects.create_user(username="h9", password="pass12345")
    mine = Habit.objects.create(user=user, name="Mine")
    theirs = Habit.objects.create(user=other, name="Theirs")
    HabitLog.objects.create(habit=theirs, date=date.today())
    [row] = today_overview([mine], date.today())
    assert row["streak"] == 0 and row["count"] == 0 and row["done"] is False


def test_parse_month_accepts_recent_months_only():
    today = date(2027, 3, 15)
    assert parse_month("2027-01", today) == date(2027, 1, 1)
    assert parse_month("2027-03", today) == date(2027, 3, 1)
    assert parse_month("2027-04", today) == date(2027, 3, 1)      # future
    assert parse_month("2019-01", today) == date(2027, 3, 1)      # too far back
    for junk in ("", "abc", "2027-13", "2027", "2027-1-1", None):
        assert parse_month(junk, today) == date(2027, 3, 1)


@pytest.mark.django_db
def test_month_grid_marks_done_partial_empty_and_future(user):
    habit = Habit.objects.create(user=user, name="Apă", target=8)
    HabitLog.objects.create(habit=habit, date=date(2027, 1, 4), count=8)
    HabitLog.objects.create(habit=habit, date=date(2027, 1, 5), count=3)
    days, [row] = month_grid([habit], date(2027, 1, 1), date(2027, 1, 10), 14)
    states = {c["date"].day: c["state"] for c in row["cells"]}
    assert len(days) == 31
    assert states[4] == "done" and states[5] == "partial" and states[6] == "empty" and states[11] == "future"
    assert row["done_days"] == 1
    assert [c["is_today"] for c in row["cells"]].count(True) == 1


# ---------------------------------------------------------------- targets

@pytest.mark.django_db
def test_add_habit_with_a_daily_target(client, user):
    client.force_login(user)
    client.post(reverse("habits"), {"name": "pahare cu apă", "target": "8"})
    assert Habit.objects.get(user=user).target == 8


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["0", "51", "-2", "abc", "2.5"])
def test_add_habit_rejects_a_bad_target(client, user, bad):
    client.force_login(user)
    client.post(reverse("habits"), {"name": "Apă", "target": bad})
    assert not Habit.objects.exists()


@pytest.mark.django_db
def test_target_defaults_to_one_when_left_empty(client, user):
    client.force_login(user)
    client.post(reverse("habits"), {"name": "Skincare", "target": ""})
    assert Habit.objects.get(user=user).target == 1


@pytest.mark.django_db
def test_toggle_counts_up_to_the_target_then_starts_the_day_over(client, user):
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Apă", target=3)
    url = reverse("toggle_habit", args=[habit.id])
    for expected in (1, 2, 3):
        client.post(url)
        assert HabitLog.objects.get(habit=habit, date=date.today()).count == expected
    client.post(url)    # one tap past the target
    assert not HabitLog.objects.filter(habit=habit).exists()


@pytest.mark.django_db
def test_dec_takes_one_back_and_removes_the_log_at_zero(client, user):
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Apă", target=3)
    HabitLog.objects.create(habit=habit, date=date.today(), count=2)
    url = reverse("toggle_habit", args=[habit.id])
    client.post(url, {"action": "dec"})
    assert HabitLog.objects.get(habit=habit).count == 1
    client.post(url, {"action": "dec"})
    assert not HabitLog.objects.exists()
    client.post(url, {"action": "dec"})           # nothing to take back: must not create anything wrong
    assert HabitLog.objects.filter(habit=habit).count() <= 1


@pytest.mark.django_db
def test_toggle_keeps_the_month_the_user_was_looking_at(client, user):
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Read")
    response = client.post(reverse("toggle_habit", args=[habit.id]), {"luna": date.today().strftime("%Y-%m")})
    assert response.url.endswith("?luna=" + date.today().strftime("%Y-%m"))
    response = client.post(reverse("toggle_habit", args=[habit.id]), {"luna": "not-a-month"})
    assert response.url == reverse("habits")


@pytest.mark.django_db
def test_database_refuses_a_target_or_count_out_of_range(user):
    from django.db import IntegrityError, transaction
    with pytest.raises(IntegrityError), transaction.atomic():
        Habit.objects.create(user=user, name="Zero", target=0)
    with pytest.raises(IntegrityError), transaction.atomic():
        Habit.objects.create(user=user, name="Mulți", target=51)
    habit = Habit.objects.create(user=user, name="Ok", target=2)
    with pytest.raises(IntegrityError), transaction.atomic():
        HabitLog.objects.create(habit=habit, date=date.today(), count=0)


@pytest.mark.django_db
def test_habits_page_month_navigation_and_future_months(client, user):
    client.force_login(user)
    Habit.objects.create(user=user, name="Read")
    now = client.get(reverse("habits")).content.decode()
    assert "Luna dinainte" in now and "Luna următoare" not in now     # already on the current month
    older = (date.today().replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
    page = client.get(reverse("habits") + f"?luna={older}").content.decode()
    assert "Luna următoare" in page
    # a future month falls back to the current one instead of showing an empty future
    future = (date.today().replace(day=28) + timedelta(days=10)).strftime("%Y-%m")
    assert "Luna următoare" not in client.get(reverse("habits") + f"?luna={future}").content.decode()


@pytest.mark.django_db
def test_azi_shows_the_streak_and_progress_of_a_target_habit(client, user):
    from django.template.loader import render_to_string  # noqa: F401  (page is rendered via the client)
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="pahare cu apă", target=8)
    for n in range(1, 4):
        HabitLog.objects.create(habit=habit, date=date.today() - timedelta(days=n), count=8)
    HabitLog.objects.create(habit=habit, date=date.today(), count=5)
    html = client.get(reverse("home")).content.decode()
    assert "5 din 8" in html
    assert "3 zile" in html            # today is not done yet, yesterday's streak is alive
    assert "1 din 1" not in html


def test_romanian_day_words():
    from planner.templatetags.planner_extras import zile
    assert [zile(n) for n in (0, 1, 2, 12, 19, 20, 21, 100, 101, 112, 120)] == [
        "0 zile", "1 zi", "2 zile", "12 zile", "19 zile", "20 de zile", "21 de zile",
        "100 de zile", "101 zile", "112 zile", "120 de zile",
    ]
