from datetime import date, timedelta

import pytest
from django.urls import reverse

from planner.models import Routine, RoutineStep, RoutineStepLog
from planner.routines import routines_for_day


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="r1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="r2", password="pass12345")


def make(user, name="Dimineața", steps=("Apă caldă", "Skincare", "Întins")):
    routine = Routine.objects.create(user=user, name=name)
    return routine, [RoutineStep.objects.create(routine=routine, text=t, position=n, minutes=5) for n, t in enumerate(steps)]


@pytest.mark.django_db
def test_requires_login(client):
    assert client.get(reverse("routines")).status_code == 302


@pytest.mark.django_db
def test_empty_page_offers_a_quick_start_and_creates_a_routine(client, user):
    client.force_login(user)
    html = client.get(reverse("routines")).content.decode()
    assert "Începe cu una pe care o ai deja" in html and "Seara" in html
    client.post(reverse("routines"), {"name": "  Dimineața  "})
    assert Routine.objects.get().name == "Dimineața"


@pytest.mark.django_db
def test_names_must_be_present_unique_ignoring_case_and_limited(client, user):
    client.force_login(user)
    client.post(reverse("routines"), {"name": ""})
    client.post(reverse("routines"), {"name": "Seara"})
    client.post(reverse("routines"), {"name": "seara"})
    assert Routine.objects.count() == 1
    for n in range(10):
        client.post(reverse("routines"), {"name": f"R{n}"})
    assert Routine.objects.filter(user=user).count() == 6


@pytest.mark.django_db
def test_add_step_with_and_without_minutes_and_bad_values(client, user):
    client.force_login(user)
    routine, _ = make(user, steps=())
    url = reverse("routine", args=[routine.id])
    client.post(url, {"action": "add_step", "text": "Apă caldă", "minutes": "2"})
    client.post(url, {"action": "add_step", "text": "Cafea", "minutes": ""})
    for bad in ({"text": "x", "minutes": "0"}, {"text": "x", "minutes": "999"}, {"text": "x", "minutes": "abc"}, {"text": "  ", "minutes": ""}):
        client.post(url, {"action": "add_step", **bad})
    assert list(routine.steps.values_list("text", "minutes", "position")) == [("Apă caldă", 2, 0), ("Cafea", None, 1)]


@pytest.mark.django_db
def test_step_limit(client, user):
    client.force_login(user)
    routine, _ = make(user, steps=[f"p{n}" for n in range(15)])
    client.post(reverse("routine", args=[routine.id]), {"action": "add_step", "text": "încă unul"})
    assert routine.steps.count() == 15


@pytest.mark.django_db
def test_toggle_marks_today_only_and_unmarks(client, user):
    client.force_login(user)
    _, steps = make(user)
    url = reverse("routine_step", args=[steps[0].id])
    client.post(url, {"action": "toggle"})
    assert RoutineStepLog.objects.get().date == date.today()
    client.post(url, {"action": "toggle"})
    assert not RoutineStepLog.objects.exists()


@pytest.mark.django_db
def test_yesterdays_ticks_do_not_carry_over(user):
    _, steps = make(user)
    RoutineStepLog.objects.create(step=steps[0], date=date.today() - timedelta(days=1))
    [card] = routines_for_day(user, date.today())
    assert card["done"] == 0 and card["total"] == 3 and card["minutes"] == 15 and not card["complete"]


@pytest.mark.django_db
def test_complete_when_every_step_is_done(user):
    _, steps = make(user)
    for step in steps:
        RoutineStepLog.objects.create(step=step, date=date.today())
    [card] = routines_for_day(user, date.today())
    assert card["complete"] and card["done"] == 3


@pytest.mark.django_db
def test_an_empty_routine_is_never_complete(user):
    make(user, steps=())
    [card] = routines_for_day(user, date.today())
    assert not card["complete"]


@pytest.mark.django_db
def test_move_up_and_down_keeps_a_clean_order(client, user):
    client.force_login(user)
    routine, steps = make(user)
    client.post(reverse("routine_step", args=[steps[2].id]), {"action": "up"})
    assert [s.text for s in routine.steps.all()] == ["Apă caldă", "Întins", "Skincare"]
    client.post(reverse("routine_step", args=[steps[0].id]), {"action": "up"})       # already first: nothing changes
    client.post(reverse("routine_step", args=[steps[0].id]), {"action": "down"})
    assert [s.text for s in routine.steps.all()] == ["Întins", "Apă caldă", "Skincare"]
    assert [s.position for s in routine.steps.all()] == [0, 1, 2]


@pytest.mark.django_db
def test_delete_step_and_routine(client, user):
    client.force_login(user)
    routine, steps = make(user)
    client.post(reverse("routine_step", args=[steps[1].id]), {"action": "delete"})
    assert routine.steps.count() == 2
    client.post(reverse("routine", args=[routine.id]), {"action": "delete"})
    assert not Routine.objects.exists() and not RoutineStep.objects.exists()


@pytest.mark.django_db
def test_cannot_touch_another_users_routine(client, user, other):
    client.force_login(user)
    routine, steps = make(other)
    for name, args, data in (("routine", [routine.id], {"action": "delete"}),
                             ("routine", [routine.id], {"action": "add_step", "text": "x"}),
                             ("routine_step", [steps[0].id], {"action": "toggle"}),
                             ("routine_step", [steps[0].id], {"action": "delete"})):
        assert client.post(reverse(name, args=args), data).status_code == 404
    assert Routine.objects.count() == 1 and routine.steps.count() == 3 and not RoutineStepLog.objects.exists()
    html = client.get(reverse("routines")).content.decode()
    assert "Apă caldă" not in html


@pytest.mark.django_db
def test_azi_shows_routine_steps_and_ticking_there_returns_to_azi(client, user):
    client.force_login(user)
    _, steps = make(user)
    assert "Skincare" in client.get(reverse("home")).content.decode()
    response = client.post(reverse("routine_step", args=[steps[0].id]), {"action": "toggle", "next": "home"})
    assert response.url == reverse("home") and RoutineStepLog.objects.count() == 1
    assert "1 din 3" in client.get(reverse("home")).content.decode()
    assert client.post(reverse("routine_step", args=[steps[0].id]), {"action": "toggle"}).url == reverse("routines")


@pytest.mark.django_db
def test_text_is_escaped_and_menu_has_the_page(client, user):
    client.force_login(user)
    make(user, steps=("<script>alert(1)</script>",))
    html = client.get(reverse("routines")).content.decode()
    assert "<script>alert(1)</script>" not in html and f'href="{reverse("routines")}"' in html


@pytest.mark.django_db
def test_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    _, steps = make(user)
    RoutineStepLog.objects.create(step=steps[0], date=date.today())
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "Apă caldă" in zf.read("routines.csv").decode()
    user.delete()
    assert not Routine.objects.exists() and not RoutineStepLog.objects.exists()


@pytest.mark.django_db
def test_database_refuses_bad_minutes(user):
    from django.db import IntegrityError, transaction
    routine, _ = make(user, steps=())
    with pytest.raises(IntegrityError), transaction.atomic():
        RoutineStep.objects.create(routine=routine, text="x", minutes=0)
