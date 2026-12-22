from datetime import date, timedelta

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from planner.models import BrainDumpItem, Day, JournalEntry, Note, Project


@pytest.fixture
def user(db):
    return User.objects.create_user(username="s1", email="s1@example.com", password="pass12345")


@pytest.mark.django_db
def test_search_requires_login(client):
    assert client.get(reverse("search")).status_code == 302


@pytest.mark.django_db
def test_empty_search_explains_what_it_covers(client, user):
    client.force_login(user)
    html = client.get(reverse("search")).content.decode()
    assert "note, jurnal, proiecte și brain dump" in html


@pytest.mark.django_db
def test_finds_text_in_every_place_and_groups_it(client, user):
    client.force_login(user)
    Note.objects.create(user=user, title="Rețete", text="clătite cu dentist de sezon")
    JournalEntry.objects.create(user=user, date=date.today(), text="Azi am fost la dentist")
    Project.objects.create(user=user, name="Vizită dentist", notes="programare")
    BrainDumpItem.objects.create(user=user, text="sun dentistul", kind="task")
    Day.objects.create(user=user, date=date.today() - timedelta(days=5), notes="dentist dimineața")
    response = client.get(reverse("search"), {"q": "DENTIST"})
    assert [g["label"] for g in response.context["groups"]] == ["Note", "Jurnal", "Proiecte", "Brain dump", "Zile mai vechi"]
    assert response.context["total"] == 5
    assert "5 rezultate" in response.content.decode()


@pytest.mark.django_db
def test_matches_in_a_note_title_and_links_to_the_note(client, user):
    client.force_login(user)
    note = Note.objects.create(user=user, title="Idei de cadouri", text="")
    response = client.get(reverse("search"), {"q": "cadouri"})
    assert reverse("note_edit", args=[note.id]) in response.content.decode()


@pytest.mark.django_db
def test_nothing_found_message_and_no_error_for_odd_characters(client, user):
    client.force_login(user)
    assert "Nimic găsit" in client.get(reverse("search"), {"q": "zzz"}).content.decode()
    for odd in ("%", "_", "\\", "<script>", "a" * 500):
        assert client.get(reverse("search"), {"q": odd}).status_code == 200


@pytest.mark.django_db
def test_query_is_echoed_escaped(client, user):
    client.force_login(user)
    html = client.get(reverse("search"), {"q": "<script>alert(1)</script>"}).content.decode()
    assert "<script>alert(1)</script>" not in html


@pytest.mark.django_db
def test_a_percent_sign_is_a_literal_not_a_wildcard(client, user):
    client.force_login(user)
    Note.objects.create(user=user, title="x", text="fără procente")
    assert client.get(reverse("search"), {"q": "%"}).context["total"] == 0


@pytest.mark.django_db
def test_search_only_returns_own_data(client, user):
    other = User.objects.create_user(username="s2", email="s2@example.com", password="pass12345")
    Note.objects.create(user=other, title="secret", text="secret")
    JournalEntry.objects.create(user=other, date=date.today(), text="secret")
    Project.objects.create(user=other, name="secret", notes="secret")
    BrainDumpItem.objects.create(user=other, text="secret")
    Day.objects.create(user=other, date=date.today(), notes="secret")
    client.force_login(user)
    response = client.get(reverse("search"), {"q": "secret"})
    assert response.context["total"] == 0 and response.context["groups"] == []
    assert "Nimic găsit" in response.content.decode()


@pytest.mark.django_db
def test_each_group_is_capped(client, user):
    client.force_login(user)
    Note.objects.bulk_create([Note(user=user, title=f"cafea {n}") for n in range(40)])
    response = client.get(reverse("search"), {"q": "cafea"})
    assert response.context["total"] == 15
