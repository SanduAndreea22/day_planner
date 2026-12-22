from datetime import date, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from planner.models import Workout

TODAY = date.today()


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="w1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="w2", password="pass12345")


def add(user, minutes=30, kind="walk", day=None, **kw):
    return Workout.objects.create(user=user, date=day or TODAY, kind=kind, minutes=minutes, **kw)


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("workouts", "workout_new"):
        assert client.get(reverse(name)).status_code == 302


@pytest.mark.django_db
def test_empty_page_is_encouraging_not_blaming(client, user):
    client.force_login(user)
    html = client.get(reverse("workouts")).content.decode()
    assert "O plimbare de zece minute tot contează" in html and "Niciun antrenament notat" in html


@pytest.mark.django_db
def test_create_with_all_fields(client, user):
    client.force_login(user)
    response = client.post(reverse("workout_new"), {"date": TODAY.isoformat(), "kind": "yoga", "minutes": "45", "feeling": "3", "note": "  În   parc  "})
    assert response.url == reverse("workouts")
    w = Workout.objects.get()
    assert (w.kind, w.minutes, w.feeling, w.note, w.date) == ("yoga", 45, 3, "În parc", TODAY)


@pytest.mark.django_db
def test_feeling_and_note_are_optional_and_date_defaults_to_today(client, user):
    client.force_login(user)
    client.post(reverse("workout_new"), {"kind": "run", "minutes": "20"})
    w = Workout.objects.get()
    assert (w.feeling, w.note, w.date) == (None, "", TODAY)


@pytest.mark.django_db
def test_validation(client, user):
    client.force_login(user)
    url = reverse("workout_new")
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    for bad in ({"kind": "x", "minutes": "30"}, {"kind": "run", "minutes": "0"}, {"kind": "run", "minutes": "601"},
                {"kind": "run", "minutes": "abc"}, {"kind": "run", "minutes": ""},
                {"kind": "run", "minutes": "30", "date": tomorrow}, {"kind": "run", "minutes": "30", "date": "1990-01-01"},
                {"kind": "run", "minutes": "30", "date": "ieri"}, {"kind": "run", "minutes": "30", "feeling": "9"},
                {"kind": "run", "minutes": "30", "feeling": "x"}):
        client.post(url, bad)
    assert not Workout.objects.exists()


@pytest.mark.django_db
def test_limit_of_ten_per_day_but_other_days_are_free(client, user):
    client.force_login(user)
    Workout.objects.bulk_create([Workout(user=user, date=TODAY, kind="walk", minutes=10) for _ in range(10)])
    client.post(reverse("workout_new"), {"kind": "run", "minutes": "20"})
    assert Workout.objects.filter(user=user, date=TODAY).count() == 10
    client.post(reverse("workout_new"), {"kind": "run", "minutes": "20", "date": (TODAY - timedelta(days=1)).isoformat()})
    assert Workout.objects.filter(user=user).count() == 11


@pytest.mark.django_db
def test_week_and_month_summaries(client, user):
    client.force_login(user)
    monday = TODAY - timedelta(days=TODAY.weekday())
    add(user, 30, "walk", monday)
    add(user, 45, "yoga", monday)
    add(user, 20, "walk", TODAY)
    add(user, 60, "run", monday - timedelta(days=1))                  # last week
    response = client.get(reverse("workouts"))
    week = response.context["week_summary"]
    assert (week["count"], week["minutes"], week["days"]) == (3 if TODAY != monday else 3, 95, 2 if TODAY != monday else 1)
    html = response.content.decode()
    assert "Săptămâna aceasta" in html


@pytest.mark.django_db
def test_month_navigation_and_bounds(client, user):
    client.force_login(user)
    old = TODAY.replace(day=1) - timedelta(days=40)
    add(user, 33, "swim", old)
    response = client.get(reverse("workouts"), {"luna": old.strftime("%Y-%m")})
    assert [w.minutes for w in response.context["workouts"]] == [33]
    assert response.context["next"] is not None
    current = client.get(reverse("workouts"))
    assert current.context["next"] is None and current.context["workouts"] == []
    for bad in ("2999-01", "1999-01", "abc", "2026-13", ""):
        assert client.get(reverse("workouts"), {"luna": bad}).context["is_current"]


@pytest.mark.django_db
def test_edit_and_delete(client, user):
    client.force_login(user)
    w = add(user)
    url = reverse("workout_edit", args=[w.id])
    client.post(url, {"date": TODAY.isoformat(), "kind": "dance", "minutes": "50", "feeling": "2", "note": "x"})
    w.refresh_from_db()
    assert (w.kind, w.minutes, w.feeling) == ("dance", 50, 2)
    client.post(url, {"date": TODAY.isoformat(), "kind": "dance", "minutes": "0"})
    w.refresh_from_db()
    assert w.minutes == 50
    client.post(url, {"action": "delete"})
    assert not Workout.objects.exists()


@pytest.mark.django_db
def test_database_rejects_impossible_values(user):
    for kw in ({"minutes": 0}, {"minutes": 601}, {"minutes": 30, "feeling": 7}):
        with pytest.raises(IntegrityError), transaction.atomic():
            add(user, **{"minutes": kw["minutes"], **({"feeling": kw["feeling"]} if "feeling" in kw else {})})


@pytest.mark.django_db
def test_another_users_workouts_are_never_shown_or_changed(client, user, other):
    w = add(other, 77, note="privat")
    client.force_login(user)
    assert client.get(reverse("workout_edit", args=[w.id])).status_code == 404
    assert client.post(reverse("workout_edit", args=[w.id]), {"action": "delete"}).status_code == 404
    response = client.get(reverse("workouts"))
    assert response.context["workouts"] == [] and response.context["week_summary"]["count"] == 0
    assert "privat" not in response.content.decode()
    assert Workout.objects.filter(id=w.id).exists()


@pytest.mark.django_db
def test_note_is_escaped(client, user):
    client.force_login(user)
    w = add(user, note="<script>alert(1)</script>")
    for url in (reverse("workouts"), reverse("workout_edit", args=[w.id])):
        assert "<script>alert(1)</script>" not in client.get(url).content.decode()


@pytest.mark.django_db
def test_search_menu_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    w = add(user, 40, "bike", note="Pe malul râului")
    assert reverse("workout_edit", args=[w.id]) in client.get(reverse("search"), {"q": "râului"}).content.decode()
    assert f'href="{reverse("workouts")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "Pe malul râului" in zf.read("workouts.csv").decode()
    user.delete()
    assert not Workout.objects.exists()


def test_month_style_of_the_date_filter():
    from planner.templatetags.planner_extras import data_ro
    assert data_ro(date(2028, 3, 5), "luna") == "martie 2028"
