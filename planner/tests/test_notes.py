import pytest
from django.urls import reverse

from planner.models import Note


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="n1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="n2", password="pass12345")


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("notes", "note_new"):
        assert client.get(reverse(name)).status_code == 302


@pytest.mark.django_db
def test_empty_page_invites_a_first_note_and_links_to_the_new_note_page(client, user):
    client.force_login(user)
    html = client.get(reverse("notes")).content.decode()
    assert "Încă nu ai nicio notă" in html and reverse("note_new") in html


@pytest.mark.django_db
def test_create_with_title_text_and_pin(client, user):
    client.force_login(user)
    response = client.post(reverse("note_new"), {"title": "  Rețeta   de clătite ", "text": "Făină, ouă, lapte", "pinned": "on"})
    assert response.url == reverse("notes")
    note = Note.objects.get()
    assert (note.user, note.title, note.text, note.pinned) == (user, "Rețeta de clătite", "Făină, ouă, lapte", True)
    assert "Rețeta de clătite" in client.get(reverse("notes")).content.decode()


@pytest.mark.django_db
def test_title_or_text_alone_is_enough_but_both_empty_is_refused(client, user):
    client.force_login(user)
    client.post(reverse("note_new"), {"title": "Doar titlu"})
    client.post(reverse("note_new"), {"text": "Doar text"})
    client.post(reverse("note_new"), {"title": "  ", "text": "  "})
    assert Note.objects.count() == 2


@pytest.mark.django_db
def test_lengths_are_cut_and_the_limit_is_300(client, user):
    client.force_login(user)
    client.post(reverse("note_new"), {"title": "t" * 200, "text": "x" * 20000})
    note = Note.objects.get()
    assert len(note.title) == 80 and len(note.text) == 10000
    Note.objects.bulk_create([Note(user=user, title=f"n{n}") for n in range(299)])
    client.post(reverse("note_new"), {"title": "unul în plus"})
    assert Note.objects.filter(user=user).count() == 300


@pytest.mark.django_db
def test_edit_pin_toggle_and_delete(client, user):
    client.force_login(user)
    note = Note.objects.create(user=user, title="a", text="b")
    client.post(reverse("note_edit", args=[note.id]), {"title": "nou", "text": "text nou", "pinned": "on"})
    note.refresh_from_db()
    assert (note.title, note.text, note.pinned) == ("nou", "text nou", True)
    client.post(reverse("note_pin", args=[note.id]))
    note.refresh_from_db()
    assert not note.pinned
    client.post(reverse("note_edit", args=[note.id]), {"title": "", "text": ""})        # emptied: refused, kept
    note.refresh_from_db()
    assert note.title == "nou"
    client.post(reverse("note_edit", args=[note.id]), {"action": "delete"})
    assert not Note.objects.exists()


@pytest.mark.django_db
def test_pinned_notes_come_first_in_their_own_group(client, user):
    client.force_login(user)
    Note.objects.create(user=user, title="Obișnuită")
    Note.objects.create(user=user, title="Importantă", pinned=True)
    response = client.get(reverse("notes"))
    assert [n.title for n in response.context["pinned"]] == ["Importantă"]
    assert [n.title for n in response.context["others"]] == ["Obișnuită"]
    assert "Fixate" in response.content.decode()


@pytest.mark.django_db
def test_pin_is_post_only(client, user):
    client.force_login(user)
    note = Note.objects.create(user=user, title="a")
    assert client.get(reverse("note_pin", args=[note.id])).status_code == 405


@pytest.mark.django_db
def test_cannot_see_or_change_another_users_note(client, user, other):
    note = Note.objects.create(user=other, title="Secretă", text="privat")
    client.force_login(user)
    assert client.get(reverse("note_edit", args=[note.id])).status_code == 404
    assert client.post(reverse("note_edit", args=[note.id]), {"action": "delete"}).status_code == 404
    assert client.post(reverse("note_edit", args=[note.id]), {"title": "furat", "text": "x"}).status_code == 404
    assert client.post(reverse("note_pin", args=[note.id])).status_code == 404
    note.refresh_from_db()
    assert (note.title, note.pinned) == ("Secretă", False)
    assert "Secretă" not in client.get(reverse("notes")).content.decode()


@pytest.mark.django_db
def test_text_is_escaped_on_the_list_and_in_the_form(client, user):
    client.force_login(user)
    note = Note.objects.create(user=user, title="<b>x</b>", text="</textarea><script>alert(1)</script>")
    for url in (reverse("notes"), reverse("note_edit", args=[note.id])):
        html = client.get(url).content.decode()
        assert "<script>alert(1)</script>" not in html


@pytest.mark.django_db
def test_menu_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    Note.objects.create(user=user, title="Idei", text="o seară de film")
    assert f'href="{reverse("notes")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "o seară de film" in zf.read("notes.csv").decode()
    user.delete()
    assert not Note.objects.exists()
