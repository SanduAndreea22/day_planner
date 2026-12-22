from datetime import date, timedelta

import pytest
from django.urls import reverse

from planner.models import Goal, GoalStep


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="g1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="g2", password="pass12345")


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("goals", "goal_new"):
        assert client.get(reverse(name)).status_code == 302


@pytest.mark.django_db
def test_empty_list_invites_a_first_goal(client, user):
    client.force_login(user)
    html = client.get(reverse("goals")).content.decode()
    assert "Încă nu ai niciun obiectiv" in html and reverse("goal_new") in html


@pytest.mark.django_db
def test_create_goes_to_its_page_and_appears_in_the_list(client, user):
    client.force_login(user)
    response = client.post(reverse("goal_new"), {"name": "  Alerg   5 km ", "why": "energie", "category": "health", "deadline": "2027-06-01"})
    goal = Goal.objects.get()
    assert response.url == reverse("goal", args=[goal.id])
    assert (goal.name, goal.why, goal.category, goal.deadline) == ("Alerg 5 km", "energie", "health", date(2027, 6, 1))
    html = client.get(reverse("goals")).content.decode()
    assert "Alerg 5 km" in html and "Până la 1 iunie 2027" in html


@pytest.mark.django_db
def test_validation_and_limits(client, user):
    client.force_login(user)
    url = reverse("goal_new")
    client.post(url, {"name": "  "})
    client.post(url, {"name": "x", "category": "nope"})
    client.post(url, {"name": "x", "deadline": "ieri"})
    client.post(url, {"name": "x", "deadline": "1999-01-01"})
    assert not Goal.objects.exists()
    client.post(url, {"name": "n" * 200, "why": "w" * 400})
    goal = Goal.objects.get()
    assert len(goal.name) == 80 and len(goal.why) == 160
    Goal.objects.bulk_create([Goal(user=user, name=f"g{n}") for n in range(49)])
    client.post(url, {"name": "unul în plus"})
    assert Goal.objects.filter(user=user).count() == 50


@pytest.mark.django_db
def test_goal_without_steps_is_marked_reached_by_hand(client, user):
    client.force_login(user)
    goal = Goal.objects.create(user=user, name="x")
    client.post(reverse("goal_toggle", args=[goal.id]))
    goal.refresh_from_db()
    assert goal.done
    assert "Atins" in client.get(reverse("goals")).content.decode()
    client.post(reverse("goal_toggle", args=[goal.id]))
    goal.refresh_from_db()
    assert not goal.done


@pytest.mark.django_db
def test_steps_drive_progress_and_completion(client, user):
    client.force_login(user)
    goal = Goal.objects.create(user=user, name="x")
    for text in ("a", "b", "c", "d"):
        client.post(reverse("goal_step_add", args=[goal.id]), {"text": text})
    steps = list(goal.steps.all())
    client.post(reverse("goal_step", args=[steps[0].id]), {"action": "toggle"})
    assert client.get(reverse("goals")).context["goals"][0].progress == 25
    for step in steps[1:]:
        client.post(reverse("goal_step", args=[step.id]), {"action": "toggle"})
    goal.refresh_from_db()
    assert goal.done
    client.post(reverse("goal_step", args=[steps[3].id]), {"action": "toggle"})        # unticking reopens
    goal.refresh_from_db()
    assert not goal.done
    client.post(reverse("goal_step", args=[steps[3].id]), {"action": "delete"})         # 3 of 3 done: reached
    goal.refresh_from_db()
    assert goal.done


@pytest.mark.django_db
def test_a_new_step_reopens_a_reached_goal(client, user):
    client.force_login(user)
    goal = Goal.objects.create(user=user, name="x")
    client.post(reverse("goal_step_add", args=[goal.id]), {"text": "a"})
    client.post(reverse("goal_step", args=[goal.steps.get().id]), {"action": "toggle"})
    goal.refresh_from_db()
    assert goal.done
    client.post(reverse("goal_step_add", args=[goal.id]), {"text": "b"})
    goal.refresh_from_db()
    assert not goal.done


@pytest.mark.django_db
def test_toggle_by_hand_is_ignored_when_the_goal_has_steps(client, user):
    client.force_login(user)
    goal = Goal.objects.create(user=user, name="x")
    GoalStep.objects.create(goal=goal, text="a")
    client.post(reverse("goal_toggle", args=[goal.id]))
    goal.refresh_from_db()
    assert not goal.done


@pytest.mark.django_db
def test_empty_step_refused_and_steps_limited_to_twenty(client, user):
    client.force_login(user)
    goal = Goal.objects.create(user=user, name="x")
    client.post(reverse("goal_step_add", args=[goal.id]), {"text": "  "})
    assert not goal.steps.exists()
    GoalStep.objects.bulk_create([GoalStep(goal=goal, text=f"s{n}", position=n) for n in range(20)])
    client.post(reverse("goal_step_add", args=[goal.id]), {"text": "în plus"})
    assert goal.steps.count() == 20


@pytest.mark.django_db
def test_overdue_deadline_is_worded_gently(client, user):
    client.force_login(user)
    Goal.objects.create(user=user, name="x", deadline=date.today() - timedelta(days=3))
    html = client.get(reverse("goals")).content.decode()
    assert "a trecut. Îl poți muta oricând" in html


@pytest.mark.django_db
def test_filter_by_state(client, user):
    client.force_login(user)
    Goal.objects.create(user=user, name="Deschis")
    Goal.objects.create(user=user, name="Gata", done=True)
    assert [g.name for g in client.get(reverse("goals"), {"stare": "active"}).context["goals"]] == ["Deschis"]
    assert [g.name for g in client.get(reverse("goals"), {"stare": "done"}).context["goals"]] == ["Gata"]
    assert len(client.get(reverse("goals"), {"stare": "ceva"}).context["goals"]) == 2


@pytest.mark.django_db
def test_edit_and_delete(client, user):
    client.force_login(user)
    goal = Goal.objects.create(user=user, name="vechi")
    client.post(reverse("goal_edit", args=[goal.id]), {"name": "nou", "why": "", "category": "money", "deadline": ""})
    goal.refresh_from_db()
    assert (goal.name, goal.category) == ("nou", "money")
    client.post(reverse("goal_edit", args=[goal.id]), {"name": " ", "category": "money"})
    goal.refresh_from_db()
    assert goal.name == "nou"
    client.post(reverse("goal_edit", args=[goal.id]), {"action": "delete"})
    assert not Goal.objects.exists()


@pytest.mark.django_db
def test_another_users_goal_is_off_limits(client, user, other):
    goal = Goal.objects.create(user=other, name="Secret", why="privat")
    step = GoalStep.objects.create(goal=goal, text="pas privat")
    client.force_login(user)
    assert client.get(reverse("goal", args=[goal.id])).status_code == 404
    assert client.get(reverse("goal_edit", args=[goal.id])).status_code == 404
    assert client.post(reverse("goal_edit", args=[goal.id]), {"action": "delete"}).status_code == 404
    assert client.post(reverse("goal_toggle", args=[goal.id])).status_code == 404
    assert client.post(reverse("goal_step_add", args=[goal.id]), {"text": "x"}).status_code == 404
    assert client.post(reverse("goal_step", args=[step.id]), {"action": "delete"}).status_code == 404
    assert "Secret" not in client.get(reverse("goals")).content.decode()
    goal.refresh_from_db()
    assert goal.name == "Secret" and goal.steps.count() == 1


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    goal = Goal.objects.create(user=user, name="<script>alert(1)</script>", why="<script>alert(2)</script>")
    GoalStep.objects.create(goal=goal, text="<script>alert(3)</script>")
    for url in (reverse("goals"), reverse("goal", args=[goal.id]), reverse("goal_edit", args=[goal.id])):
        html = client.get(url).content.decode()
        for n in "123":
            assert f"<script>alert({n})</script>" not in html


@pytest.mark.django_db
def test_mutating_endpoints_are_post_only(client, user):
    client.force_login(user)
    goal = Goal.objects.create(user=user, name="x")
    step = GoalStep.objects.create(goal=goal, text="a")
    for url in (reverse("goal_toggle", args=[goal.id]), reverse("goal_step_add", args=[goal.id]), reverse("goal_step", args=[step.id])):
        assert client.get(url).status_code == 405


@pytest.mark.django_db
def test_search_menu_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    goal = Goal.objects.create(user=user, name="Merg la munte", why="aer curat")
    GoalStep.objects.create(goal=goal, text="Cumpăr bocanci", done=True)
    assert reverse("goal", args=[goal.id]) in client.get(reverse("search"), {"q": "munte"}).content.decode()
    assert f'href="{reverse("goals")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "[x] Cumpăr bocanci" in zf.read("goals.csv").decode()
    user.delete()
    assert not (Goal.objects.exists() or GoalStep.objects.exists())
