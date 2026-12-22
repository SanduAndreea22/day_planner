from datetime import date, time, timedelta

import pytest
from django.urls import reverse

from planner.models import BrainDumpItem, Day, Habit, HabitLog, TimeBlock, WeekPriority
from planner.week import clamp_week, monday_of


def monday():
    return monday_of(date.today())


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="w1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="w2", password="pass12345")


def test_weeks_start_on_monday():
    assert monday_of(date(2027, 1, 3)) == date(2026, 12, 28)      # a Sunday belongs to the week before
    assert monday_of(date(2027, 1, 4)) == date(2027, 1, 4)
    assert clamp_week(date(2027, 1, 6), date(2027, 1, 6)) == date(2027, 1, 4)
    assert clamp_week(date(2040, 1, 1), date(2027, 1, 6)) is None
    assert clamp_week(date(2010, 1, 1), date(2027, 1, 6)) is None


@pytest.mark.django_db
def test_requires_login(client):
    assert client.get(reverse("week")).status_code == 302


@pytest.mark.django_db
def test_page_shows_seven_days_from_monday_in_romanian(client, user):
    client.force_login(user)
    response = client.get(reverse("week"))
    html = response.content.decode()
    cols = response.context["columns"]
    assert [c["date"] for c in cols] == [monday() + timedelta(days=n) for n in range(7)]
    assert cols[0]["weekday"] == "luni" and cols[6]["weekday"] == "duminică"
    assert "Ce contează cel mai mult" in html and sum(c["is_today"] for c in cols) == 1


@pytest.mark.django_db
def test_week_navigation_and_limits(client, user):
    client.force_login(user)
    old = monday() - timedelta(days=7)
    page = client.get(reverse("week_of", args=[old.year, old.month, old.day]))
    assert page.status_code == 200 and "Înapoi la săptămâna curentă" in page.content.decode()
    far = date.today() + timedelta(days=800)
    assert client.get(reverse("week_of", args=[far.year, far.month, far.day])).status_code == 404
    assert client.get(reverse("week_of", args=[2027, 2, 31])).status_code == 404


@pytest.mark.django_db
def test_priorities_add_toggle_delete_and_limit_of_three(client, user):
    client.force_login(user)
    for text in ("a", "b", "c", "d"):
        client.post(reverse("week_priority_add"), {"week": monday().isoformat(), "text": text})
    assert WeekPriority.objects.filter(user=user).count() == 3
    first = WeekPriority.objects.first()
    assert first.week_start == monday()
    client.post(reverse("week_priority", args=[first.id]), {"action": "toggle"})
    first.refresh_from_db()
    assert first.done
    client.post(reverse("week_priority", args=[first.id]), {"action": "delete"})
    assert WeekPriority.objects.filter(user=user).count() == 2


@pytest.mark.django_db
def test_a_priority_is_attached_to_the_monday_of_the_chosen_day(client, user):
    client.force_login(user)
    wednesday = monday() + timedelta(days=2)
    client.post(reverse("week_priority_add"), {"week": wednesday.isoformat(), "text": "Ceva"})
    assert WeekPriority.objects.get().week_start == monday()


@pytest.mark.django_db
def test_empty_or_bad_priority_is_refused(client, user):
    client.force_login(user)
    client.post(reverse("week_priority_add"), {"week": monday().isoformat(), "text": "  "})
    client.post(reverse("week_priority_add"), {"week": "nu-e-data", "text": "x"})
    assert not WeekPriority.objects.exists()


@pytest.mark.django_db
def test_add_block_creates_the_day_and_shows_it(client, user):
    client.force_login(user)
    target = monday() + timedelta(days=1)
    client.post(reverse("week_block_add"), {"date": target.isoformat(), "week": monday().isoformat(),
                                            "title": "Pilates", "start_time": "08:00", "end_time": "09:00"})
    block = TimeBlock.objects.get()
    assert block.day.user == user and block.day.date == target and block.start_time == time(8, 0)
    assert "Pilates" in client.get(reverse("week")).content.decode()


@pytest.mark.django_db
def test_overlapping_and_backwards_blocks_are_refused(client, user):
    client.force_login(user)
    day = monday().isoformat()
    post = lambda title, a, b: client.post(reverse("week_block_add"), {"date": day, "title": title, "start_time": a, "end_time": b})
    post("Unu", "10:00", "11:00")
    post("Se suprapune", "10:30", "11:30")
    post("Invers", "15:00", "14:00")
    post("Gol", "", "")
    post("", "12:00", "13:00")
    assert list(TimeBlock.objects.values_list("title", flat=True)) == ["Unu"]
    post("Lipit", "11:00", "12:00")          # touching is fine
    assert TimeBlock.objects.count() == 2


@pytest.mark.django_db
def test_block_toggle_delete_and_ownership(client, user, other):
    client.force_login(user)
    day = Day.objects.create(user=user, date=date.today())
    mine = TimeBlock.objects.create(day=day, title="x", start_time=time(8), end_time=time(9))
    theirs = TimeBlock.objects.create(day=Day.objects.create(user=other, date=date.today()), title="y", start_time=time(8), end_time=time(9))
    client.post(reverse("week_block", args=[mine.id]), {"action": "toggle"})
    mine.refresh_from_db()
    assert mine.completed
    assert client.post(reverse("week_block", args=[theirs.id]), {"action": "delete"}).status_code == 404
    assert TimeBlock.objects.filter(id=theirs.id).exists()
    client.post(reverse("week_block", args=[mine.id]), {"action": "delete"})
    assert not TimeBlock.objects.filter(id=mine.id).exists()


@pytest.mark.django_db
def test_closed_day_cannot_be_changed_from_the_week_page(client, user):
    client.force_login(user)
    day = Day.objects.create(user=user, date=monday(), is_closed=True)
    client.post(reverse("week_block_add"), {"date": monday().isoformat(), "title": "x", "start_time": "08:00", "end_time": "09:00"})
    assert not TimeBlock.objects.exists()


@pytest.mark.django_db
def test_week_never_shows_another_users_data(client, user, other):
    day = Day.objects.create(user=other, date=date.today())
    TimeBlock.objects.create(day=day, title="Întâlnire secretă", start_time=time(8), end_time=time(9))
    WeekPriority.objects.create(user=other, week_start=monday(), text="Prioritate secretă")
    BrainDumpItem.objects.create(user=other, text="Task secret", kind="task", planned_date=date.today())
    BrainDumpItem.objects.create(user=other, text="Alt task secret", kind="task")
    client.force_login(user)
    html = client.get(reverse("week")).content.decode()
    for secret in ("Întâlnire secretă", "Prioritate secretă", "Task secret", "Alt task secret"):
        assert secret not in html


@pytest.mark.django_db
def test_plan_and_unplan_a_brain_dump_task(client, user, other):
    client.force_login(user)
    item = BrainDumpItem.objects.create(user=user, text="Sună dentistul", kind="task")
    assert "Sună dentistul" in client.get(reverse("week")).content.decode()      # offered in the picker
    target = monday() + timedelta(days=3)
    client.post(reverse("plan_dump_item", args=[item.id]), {"date": target.isoformat(), "week": monday().isoformat()})
    item.refresh_from_db()
    assert item.planned_date == target
    response = client.get(reverse("week"))
    assert [i.text for c in response.context["columns"] for i in c["planned"]] == ["Sună dentistul"]
    assert not response.context["plannable"]            # no longer offered once planned
    client.post(reverse("plan_dump_item", args=[item.id]), {"date": ""})
    item.refresh_from_db()
    assert item.planned_date is None
    # someone else's item cannot be planned, and bad dates are rejected
    stranger = BrainDumpItem.objects.create(user=other, text="al ei", kind="task")
    assert client.post(reverse("plan_dump_item", args=[stranger.id]), {"date": target.isoformat()}).status_code == 404
    assert client.post(reverse("plan_dump_item", args=[item.id]), {"date": "gunoi"}).status_code == 404
    assert client.post(reverse("plan_dump_item", args=[item.id]), {"date": "2040-01-01"}).status_code == 404


@pytest.mark.django_db
def test_planned_task_for_today_shows_on_azi(client, user):
    client.force_login(user)
    BrainDumpItem.objects.create(user=user, text="Cadou pentru mama", kind="task", planned_date=date.today())
    assert "Cadou pentru mama" in client.get(reverse("home")).content.decode()


@pytest.mark.django_db
def test_habits_per_day_use_the_daily_target(client, user):
    client.force_login(user)
    easy = Habit.objects.create(user=user, name="Skincare")
    water = Habit.objects.create(user=user, name="Apă", target=8)
    today = date.today()
    HabitLog.objects.create(habit=easy, date=today)
    HabitLog.objects.create(habit=water, date=today, count=5)         # not at target yet
    cols = client.get(reverse("week")).context["columns"]
    row = next(c for c in cols if c["date"] == today)
    assert (row["habits_done"], row["habits_total"]) == (1, 2)


@pytest.mark.django_db
def test_text_is_escaped_and_menu_points_to_the_week(client, user):
    client.force_login(user)
    WeekPriority.objects.create(user=user, week_start=monday(), text="<script>alert(1)</script>")
    html = client.get(reverse("week")).content.decode()
    assert "<script>alert(1)</script>" not in html
    assert f'href="{reverse("week")}"' in html


@pytest.mark.django_db
def test_write_endpoints_are_post_only(client, user):
    client.force_login(user)
    for name in ("week_priority_add", "week_block_add"):
        assert client.get(reverse(name)).status_code == 405
