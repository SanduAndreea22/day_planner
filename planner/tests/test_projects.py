from datetime import date, timedelta

import pytest
from django.urls import reverse

from planner.models import Project, ProjectStep

GOOD = {"name": "Mă mut în casa nouă", "description": "Cutii, contracte, perdele", "status": "planning",
        "category": "home", "color": "sage", "deadline": ""}


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="p1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="p2", password="pass12345")


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("projects", "project_new"):
        assert client.get(reverse(name)).status_code == 302


@pytest.mark.django_db
def test_empty_list_links_to_the_new_project_page(client, user):
    client.force_login(user)
    html = client.get(reverse("projects")).content.decode()
    assert reverse("project_new") in html and "Începe cu ceva ce îți tot dai în cap" in html
    assert "Un proiect" in client.get(reverse("project_new")).content.decode()


@pytest.mark.django_db
def test_create_a_project(client, user):
    client.force_login(user)
    response = client.post(reverse("project_new"), {**GOOD, "deadline": "2027-03-15"})
    assert response.url == reverse("projects")
    p = Project.objects.get()
    assert (p.user, p.name, p.category, p.color, p.progress, p.deadline) == (user, "Mă mut în casa nouă", "home", "sage", 0, date(2027, 3, 15))
    assert "Mă mut în casa nouă" in client.get(reverse("projects")).content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("bad", [
    {"name": "  "}, {"status": "nope"}, {"category": "nope"}, {"color": "#ff0000"},
    {"deadline": "ieri"}, {"deadline": "1900-01-01"}, {"deadline": "2999-01-01"},
])
def test_bad_input_creates_nothing(client, user, bad):
    client.force_login(user)
    client.post(reverse("project_new"), {**GOOD, **bad})
    assert not Project.objects.exists()


@pytest.mark.django_db
def test_creating_as_done_starts_at_100_and_the_limit_is_50(client, user):
    client.force_login(user)
    client.post(reverse("project_new"), {**GOOD, "status": "done"})
    assert Project.objects.get().progress == 100
    Project.objects.bulk_create([Project(user=user, name=f"p{n}") for n in range(49)])
    client.post(reverse("project_new"), {**GOOD, "name": "unul în plus"})
    assert Project.objects.filter(user=user).count() == 50


@pytest.mark.django_db
def test_progress_steps_and_status_follow_it(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="x")
    url = reverse("project_progress", args=[p.id])
    client.post(url, {"direction": "up"})
    p.refresh_from_db()
    assert (p.progress, p.status) == (10, "in_progress")          # planning -> in progress once started
    p.progress = 90
    p.save()
    client.post(url, {"direction": "up"})
    p.refresh_from_db()
    assert (p.progress, p.status) == (100, "done")
    client.post(url, {"direction": "up"})                           # can't pass 100
    p.refresh_from_db()
    assert p.progress == 100
    client.post(url, {"direction": "down"})
    p.refresh_from_db()
    assert (p.progress, p.status) == (90, "in_progress")            # a finished project reopens


@pytest.mark.django_db
def test_progress_never_goes_below_zero_and_a_paused_project_stays_paused(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="x", status="paused", progress=5)
    client.post(reverse("project_progress", args=[p.id]), {"direction": "down"})
    p.refresh_from_db()
    assert (p.progress, p.status) == (0, "paused")


@pytest.mark.django_db
def test_progress_keeps_the_filter_the_user_was_on(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="x", status="in_progress")
    response = client.post(reverse("project_progress", args=[p.id]), {"direction": "up", "stare": "in_progress"})
    assert response.url.endswith("?stare=in_progress")
    assert client.post(reverse("project_progress", args=[p.id]), {"direction": "up", "stare": "<x>"}).url == reverse("projects")


@pytest.mark.django_db
def test_edit_keeps_status_and_progress_consistent(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="x", progress=40, status="in_progress")
    url = reverse("project_edit", args=[p.id])
    client.post(url, {**GOOD, "name": "Nou", "status": "done"})
    p.refresh_from_db()
    assert (p.name, p.status, p.progress) == ("Nou", "done", 100)
    client.post(url, {**GOOD, "status": "paused"})
    p.refresh_from_db()
    assert (p.status, p.progress) == ("paused", 90)                 # not 100 unless done
    client.post(url, {**GOOD, "status": "planning"})
    p.refresh_from_db()
    assert (p.status, p.progress) == ("planning", 90)               # planning keeps what was there below 100
    p.progress = 100
    p.save()
    client.post(url, {**GOOD, "status": "planning"})
    p.refresh_from_db()
    assert p.progress == 0


@pytest.mark.django_db
def test_delete(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="x")
    client.post(reverse("project_edit", args=[p.id]), {"action": "delete"})
    assert not Project.objects.exists()


@pytest.mark.django_db
def test_cannot_see_or_touch_another_users_project(client, user, other):
    p = Project.objects.create(user=other, name="Proiect secret", progress=30)
    client.force_login(user)
    assert client.get(reverse("project_edit", args=[p.id])).status_code == 404
    assert client.post(reverse("project_edit", args=[p.id]), {"action": "delete"}).status_code == 404
    assert client.post(reverse("project_progress", args=[p.id]), {"direction": "up"}).status_code == 404
    assert "Proiect secret" not in client.get(reverse("projects")).content.decode()
    p.refresh_from_db()
    assert p.progress == 30


@pytest.mark.django_db
def test_filter_by_status_and_unknown_filter_shows_all(client, user):
    client.force_login(user)
    Project.objects.create(user=user, name="Unu", status="done", progress=100)
    Project.objects.create(user=user, name="Doi", status="paused")
    html = client.get(reverse("projects") + "?stare=done").content.decode()
    assert "Unu" in html and "Doi" not in html
    html = client.get(reverse("projects") + "?stare=zzz").content.decode()
    assert "Unu" in html and "Doi" in html


@pytest.mark.django_db
def test_passed_deadline_is_marked_gently_and_text_is_escaped(client, user):
    client.force_login(user)
    Project.objects.create(user=user, name="<script>alert(1)</script>", deadline=date.today() - timedelta(days=3))
    html = client.get(reverse("projects")).content.decode()
    assert "<script>alert(1)</script>" not in html and "a trecut" in html
    assert "întârziat" not in html.lower() and "eșec" not in html.lower()


@pytest.mark.django_db
def test_menu_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    Project.objects.create(user=user, name="Lansez ghidul", progress=20)
    assert f'href="{reverse("projects")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "Lansez ghidul" in zf.read("projects.csv").decode()
    user.delete()
    assert not Project.objects.exists()


@pytest.mark.django_db
def test_database_refuses_progress_over_100(user):
    from django.db import IntegrityError, transaction
    with pytest.raises(IntegrityError), transaction.atomic():
        Project.objects.create(user=user, name="x", progress=101)


# ---------------------------------------------------------------- the project page

@pytest.mark.django_db
def test_project_page_shows_details_steps_and_notes(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="Mutare", description="Cutii", notes="Sună la firma de mutări", deadline=date(2027, 3, 15))
    ProjectStep.objects.create(project=p, text="Cer oferte")
    html = client.get(reverse("project", args=[p.id])).content.decode()
    for text in ("Mutare", "Cutii", "Sună la firma de mutări", "Cer oferte", "15 martie 2027"):
        assert text in html


@pytest.mark.django_db
def test_project_cards_link_to_the_project_page(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="Mutare")
    assert reverse("project", args=[p.id]) in client.get(reverse("projects")).content.decode()


@pytest.mark.django_db
def test_steps_drive_the_progress_and_the_status(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="x")
    for text in ("a", "b", "c", "d"):
        client.post(reverse("project_step_add", args=[p.id]), {"text": text})
    p.refresh_from_db()
    assert (p.progress, p.status) == (0, "planning")
    steps = list(p.steps.all())
    client.post(reverse("project_step", args=[steps[0].id]), {"action": "toggle"})
    p.refresh_from_db()
    assert (p.progress, p.status) == (25, "in_progress")
    for step in steps[1:]:
        client.post(reverse("project_step", args=[step.id]), {"action": "toggle"})
    p.refresh_from_db()
    assert (p.progress, p.status) == (100, "done")
    client.post(reverse("project_step", args=[steps[3].id]), {"action": "toggle"})
    p.refresh_from_db()
    assert (p.progress, p.status) == (75, "in_progress")          # reopens when something is unticked
    client.post(reverse("project_step", args=[steps[3].id]), {"action": "delete"})
    p.refresh_from_db()
    assert p.progress == 100                                        # 3 of 3 left


@pytest.mark.django_db
def test_a_paused_project_stays_paused_while_steps_are_ticked(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="x", status="paused")
    client.post(reverse("project_step_add", args=[p.id]), {"text": "a"})
    client.post(reverse("project_step_add", args=[p.id]), {"text": "b"})
    client.post(reverse("project_step", args=[p.steps.first().id]), {"action": "toggle"})
    p.refresh_from_db()
    assert (p.progress, p.status) == (50, "paused")


@pytest.mark.django_db
def test_empty_step_is_refused_and_steps_are_limited_to_thirty(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="x")
    client.post(reverse("project_step_add", args=[p.id]), {"text": "  "})
    assert not p.steps.exists()
    ProjectStep.objects.bulk_create([ProjectStep(project=p, text=f"s{n}", position=n) for n in range(30)])
    client.post(reverse("project_step_add", args=[p.id]), {"text": "unul în plus"})
    assert p.steps.count() == 30


@pytest.mark.django_db
def test_card_shows_steps_instead_of_plus_minus_buttons(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="Cu pași")
    ProjectStep.objects.create(project=p, text="a", done=True)
    ProjectStep.objects.create(project=p, text="b")
    html = client.get(reverse("projects")).content.decode()
    assert "1 din 2 pași" in html and "+10%" not in html


@pytest.mark.django_db
def test_notes_save_and_are_cut_to_the_limit(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="x")
    client.post(reverse("project", args=[p.id]), {"notes": "  idei  "})
    p.refresh_from_db()
    assert p.notes == "idei"
    client.post(reverse("project", args=[p.id]), {"notes": "a" * 9000})
    p.refresh_from_db()
    assert len(p.notes) == 5000


@pytest.mark.django_db
def test_notes_and_steps_are_escaped(client, user):
    client.force_login(user)
    p = Project.objects.create(user=user, name="x", notes="</textarea><script>alert(1)</script>")
    ProjectStep.objects.create(project=p, text="<script>alert(2)</script>")
    html = client.get(reverse("project", args=[p.id])).content.decode()
    assert "<script>alert(1)</script>" not in html and "<script>alert(2)</script>" not in html


@pytest.mark.django_db
def test_another_users_project_page_and_steps_are_off_limits(client, user, other):
    p = Project.objects.create(user=other, name="Secret", notes="notițe private")
    step = ProjectStep.objects.create(project=p, text="pas privat")
    client.force_login(user)
    assert client.get(reverse("project", args=[p.id])).status_code == 404
    assert client.post(reverse("project", args=[p.id]), {"notes": "furat"}).status_code == 404
    assert client.post(reverse("project_step_add", args=[p.id]), {"text": "x"}).status_code == 404
    assert client.post(reverse("project_step", args=[step.id]), {"action": "delete"}).status_code == 404
    p.refresh_from_db()
    assert p.notes == "notițe private" and p.steps.count() == 1


@pytest.mark.django_db
def test_projects_are_ordered_by_what_you_are_working_on(client, user):
    client.force_login(user)
    for name, status in (("Terminat", "done"), ("Pauză", "paused"), ("Plan", "planning"), ("Lucru", "in_progress")):
        Project.objects.create(user=user, name=name, status=status)
    order = [p.name for p in client.get(reverse("projects")).context["projects"]]
    assert order == ["Lucru", "Plan", "Pauză", "Terminat"]


def test_romanian_dates_have_lowercase_months():
    from planner.templatetags.planner_extras import data_ro
    assert data_ro(date(2027, 3, 15)) == "15 martie 2027"
    assert data_ro(date(2027, 3, 15), "scurt") == "15 martie"
    assert data_ro(date(2027, 3, 15), "zi") == "luni, 15 martie"
    assert data_ro(None) == ""
