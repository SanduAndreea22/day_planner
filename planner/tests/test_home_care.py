import io
import zipfile
from datetime import date, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from planner.models import Chore, RepairItem

TODAY = date.today()


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="h1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="h2", password="pass12345")


def chore(user, name="Rufe", every=7, last=None):
    return Chore.objects.create(user=user, name=name, every_days=every, last_done=last)


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("home_care", "chore_new"):
        assert client.get(reverse(name)).status_code == 302


@pytest.mark.django_db
def test_empty_page_invites_a_first_chore(client, user):
    client.force_login(user)
    assert "Încă nu ai nicio treabă" in client.get(reverse("home_care")).content.decode()


@pytest.mark.django_db
def test_create_and_validation(client, user):
    client.force_login(user)
    url = reverse("chore_new")
    client.post(url, {"name": "  Schimb   așternuturile ", "room": "bedroom", "every_days": "14"})
    c = Chore.objects.get()
    assert (c.name, c.room, c.every_days, c.last_done) == ("Schimb așternuturile", "bedroom", 14, None)
    for bad in ({"name": " ", "room": "kitchen", "every_days": "7"}, {"name": "x", "room": "nope", "every_days": "7"},
                {"name": "x", "room": "kitchen", "every_days": "5"}, {"name": "x", "room": "kitchen", "every_days": "abc"},
                {"name": "x", "room": "kitchen", "every_days": ""}):
        client.post(url, bad)
    assert Chore.objects.count() == 1
    client.post(url, {"name": "n" * 300, "room": "other", "every_days": "1"})
    assert len(Chore.objects.latest("id").name) == 80


@pytest.mark.django_db
def test_limit_of_one_hundred_chores(client, user):
    client.force_login(user)
    Chore.objects.bulk_create([Chore(user=user, name=f"c{n}") for n in range(100)])
    client.post(reverse("chore_new"), {"name": "în plus", "room": "other", "every_days": "7"})
    assert Chore.objects.filter(user=user).count() == 100


@pytest.mark.django_db
def test_database_rejects_a_zero_interval(user):
    with pytest.raises(IntegrityError), transaction.atomic():
        Chore.objects.create(user=user, name="x", every_days=0)


@pytest.mark.django_db
def test_due_dates(user):
    assert chore(user, "nouă").due_date == timezone.localdate(Chore.objects.get(name="nouă").created_at)
    assert chore(user, "veche", every=7, last=date(2027, 1, 1)).due_date == date(2027, 1, 8)


@pytest.mark.django_db
def test_sections_and_gentle_wording(client, user):
    client.force_login(user)
    chore(user, "Azi", 7, TODAY - timedelta(days=7))
    chore(user, "Ieri", 7, TODAY - timedelta(days=8))
    chore(user, "Demult", 7, TODAY - timedelta(days=17))
    chore(user, "Mâine", 7, TODAY - timedelta(days=6))
    chore(user, "Curând", 30, TODAY - timedelta(days=1))
    r = client.get(reverse("home_care"))
    assert [c.name for c in r.context["due"]] == ["Demult", "Ieri", "Azi"]
    assert [c.name for c in r.context["coming"]] == ["Mâine", "Curând"]
    html = r.content.decode()
    assert "făcută azi" not in html
    assert "te așteaptă de ieri" in html and "te așteaptă de 10 zile" in html and "mâine" in html and "peste 29 zile" in html
    assert "întârziat" not in html.lower() and "restant" not in html.lower()


@pytest.mark.django_db
def test_ticking_moves_it_and_ticking_again_undoes_it(client, user):
    client.force_login(user)
    c = chore(user, "Rufe", 7, TODAY - timedelta(days=10))
    client.post(reverse("chore_done", args=[c.id]))
    c.refresh_from_db()
    assert c.last_done == TODAY and c.previous_done == TODAY - timedelta(days=10)
    assert c.due_date == TODAY + timedelta(days=7)
    assert "făcută azi" in client.get(reverse("home_care")).content.decode()
    client.post(reverse("chore_done", args=[c.id]))
    c.refresh_from_db()
    assert c.last_done == TODAY - timedelta(days=10) and c.previous_done is None


@pytest.mark.django_db
def test_edit_and_delete(client, user):
    client.force_login(user)
    c = chore(user, "vechi")
    client.post(reverse("chore_edit", args=[c.id]), {"name": "nou", "room": "bathroom", "every_days": "30"})
    c.refresh_from_db()
    assert (c.name, c.room, c.every_days) == ("nou", "bathroom", 30)
    client.post(reverse("chore_edit", args=[c.id]), {"name": " ", "room": "bathroom", "every_days": "30"})
    c.refresh_from_db()
    assert c.name == "nou"
    client.post(reverse("chore_edit", args=[c.id]), {"action": "delete"})
    assert not Chore.objects.exists()


@pytest.mark.django_db
def test_repairs_add_toggle_delete_and_limit(client, user):
    client.force_login(user)
    url = reverse("repair_add")
    client.post(url, {"text": " Becul   de pe hol "})
    client.post(url, {"text": "  "})
    r = RepairItem.objects.get()
    assert r.text == "Becul de pe hol"
    client.post(reverse("repair", args=[r.id]), {"action": "toggle"})
    r.refresh_from_db()
    assert r.done
    assert [x.text for x in client.get(reverse("home_care")).context["repairs_done"]] == ["Becul de pe hol"]
    client.post(reverse("repair", args=[r.id]), {"action": "delete"})
    assert not RepairItem.objects.exists()
    RepairItem.objects.bulk_create([RepairItem(user=user, text=f"r{n}") for n in range(100)])
    client.post(url, {"text": "în plus"})
    assert RepairItem.objects.filter(user=user).count() == 100


@pytest.mark.django_db
def test_another_users_data_is_off_limits(client, user, other):
    c = chore(other, "Secretă")
    r = RepairItem.objects.create(user=other, text="privat")
    client.force_login(user)
    assert client.get(reverse("chore_edit", args=[c.id])).status_code == 404
    assert client.post(reverse("chore_edit", args=[c.id]), {"action": "delete"}).status_code == 404
    assert client.post(reverse("chore_done", args=[c.id])).status_code == 404
    assert client.post(reverse("repair", args=[r.id]), {"action": "delete"}).status_code == 404
    html = client.get(reverse("home_care")).content.decode()
    assert "Secretă" not in html and "privat" not in html
    c.refresh_from_db()
    assert c.last_done is None and RepairItem.objects.filter(id=r.id).exists()


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    c = chore(user, "<script>alert(1)</script>")
    RepairItem.objects.create(user=user, text="<script>alert(2)</script>")
    for url in (reverse("home_care"), reverse("chore_edit", args=[c.id])):
        html = client.get(url).content.decode()
        assert "<script>alert(1)</script>" not in html and "<script>alert(2)</script>" not in html


@pytest.mark.django_db
def test_mutating_endpoints_are_post_only(client, user):
    client.force_login(user)
    c = chore(user)
    r = RepairItem.objects.create(user=user, text="a")
    assert client.get(reverse("chore_done", args=[c.id])).status_code == 405
    assert client.get(reverse("repair_add")).status_code == 405
    assert client.get(reverse("repair", args=[r.id])).status_code == 405


@pytest.mark.django_db
def test_search_menu_export_and_account_deletion(client, user):
    client.force_login(user)
    c = chore(user, "Spălat geamuri")
    RepairItem.objects.create(user=user, text="Robinet")
    assert reverse("chore_edit", args=[c.id]) in client.get(reverse("search"), {"q": "geamuri"}).content.decode()
    assert f'href="{reverse("home_care")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "Spălat geamuri" in zf.read("chores.csv").decode() and "Robinet" in zf.read("home_repairs.csv").decode()
    user.delete()
    assert not (Chore.objects.exists() or RepairItem.objects.exists())
