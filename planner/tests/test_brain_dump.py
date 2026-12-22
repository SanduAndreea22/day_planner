import pytest
from django.urls import reverse

from planner.braindump import classify, split_dump
from planner.models import BrainDumpItem


def test_split_dump_handles_bullets_blank_lines_and_semicolons():
    raw = "- sun dentistul\n\n2. cumpăr lapte; pilates la 8\n   \n* idee: seară de film"
    assert split_dump(raw) == ["sun dentistul", "cumpăr lapte", "pilates la 8", "idee: seară de film"]


def test_a_single_run_on_line_is_split_on_commas():
    raw = "mâine pilates la 8, trebuie să iau un cadou pentru mama, vreau să citesc 20 de cărți anul ăsta, sun dentistul, idee: o seară de film cu fetele"
    assert len(split_dump(raw)) == 5


def test_commas_inside_separate_lines_are_left_alone():
    assert split_dump("lapte, ouă\npâine") == ["lapte, ouă", "pâine"]
    assert split_dump("doar o propoziție, cu o virgulă") == ["doar o propoziție, cu o virgulă"]


def test_split_dump_caps_items_and_length():
    assert len(split_dump("\n".join(f"item {n}" for n in range(100)))) == 30
    assert len(split_dump("x" * 1000)[0]) == 300


@pytest.mark.parametrize("text,kind", [
    ("mâine pilates la 8", "task"),
    ("pilates la 8", "task"),
    ("Sună dentistul", "task"),
    ("suna dentistul", "task"),              # typed without diacritics
    ("trebuie să iau un cadou pentru mama", "task"),
    ("trebuie sa platesc chiria", "task"),
    ("vineri cina cu fetele", "task"),
    ("vreau să citesc 20 de cărți anul ăsta", "wish"),
    ("vreau sa citesc 20 de carti anul asta", "wish"),
    ("Aș vrea să învăț să înot", "wish"),
    ("într-o zi o să merg în Japonia", "wish"),
    ("idee: o seară de film cu fetele", "note"),
    ("lapte", "note"),
])
def test_classify(text, kind):
    assert classify(text) == kind


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="b1", password="pass12345")


@pytest.mark.django_db
def test_requires_login(client):
    assert client.get(reverse("brain_dump")).status_code == 302


@pytest.mark.django_db
def test_dump_creates_sorted_items(client, user):
    client.force_login(user)
    client.post(reverse("brain_dump"), {"dump": "pilates la 8\nvreau să citesc 20 de cărți anul ăsta\no seară de film"})
    kinds = dict(BrainDumpItem.objects.filter(user=user).values_list("text", "kind"))
    assert kinds == {
        "pilates la 8": "task",
        "vreau să citesc 20 de cărți anul ăsta": "wish",
        "o seară de film": "note",
    }


@pytest.mark.django_db
def test_empty_dump_creates_nothing(client, user):
    client.force_login(user)
    client.post(reverse("brain_dump"), {"dump": "  \n "})
    assert BrainDumpItem.objects.count() == 0


@pytest.mark.django_db
def test_per_user_limit(client, user):
    client.force_login(user)
    BrainDumpItem.objects.bulk_create([BrainDumpItem(user=user, text=f"t{n}") for n in range(199)])
    client.post(reverse("brain_dump"), {"dump": "a\nb\nc"})
    assert BrainDumpItem.objects.filter(user=user).count() == 200


@pytest.mark.django_db
def test_move_toggle_delete_and_clear_done(client, user):
    client.force_login(user)
    item = BrainDumpItem.objects.create(user=user, text="x", kind="note")
    url = reverse("brain_dump_item", args=[item.id])
    client.post(url, {"action": "move", "kind": "task"})
    client.post(url, {"action": "move", "kind": "bogus"})
    item.refresh_from_db()
    assert item.kind == "task"
    client.post(url, {"action": "toggle"})
    item.refresh_from_db()
    assert item.done
    client.post(reverse("brain_dump_clear_done"))
    assert not BrainDumpItem.objects.exists()


@pytest.mark.django_db
def test_cannot_touch_another_users_item(client, user, django_user_model):
    other = django_user_model.objects.create_user(username="b2", password="pass12345")
    item = BrainDumpItem.objects.create(user=other, text="secret")
    client.force_login(user)
    assert client.post(reverse("brain_dump_item", args=[item.id]), {"action": "delete"}).status_code == 404
    assert BrainDumpItem.objects.filter(id=item.id).exists()


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    BrainDumpItem.objects.create(user=user, text="<script>alert(1)</script>")
    assert "<script>alert(1)</script>" not in client.get(reverse("brain_dump")).content.decode()


@pytest.mark.django_db
def test_export_includes_new_files(client, user):
    import io, zipfile
    client.force_login(user)
    response = client.get(reverse("export_data"))
    names = zipfile.ZipFile(io.BytesIO(response.content)).namelist()
    assert "habits.csv" in names and "brain_dump.csv" in names


@pytest.mark.django_db
def test_page_shows_only_first_items_until_show_all(client, user):
    client.force_login(user)
    BrainDumpItem.objects.bulk_create([BrainDumpItem(user=user, text=f"task {n}", kind="task") for n in range(60)])
    page = client.get(reverse("brain_dump")).content.decode()
    assert page.count('class="dump-item') == 25
    assert "Arată toate cele 60" in page
    assert client.get(reverse("brain_dump") + "?all=task").content.decode().count('class="dump-item') == 60


@pytest.mark.django_db
def test_page_is_in_romanian_with_the_three_lists(client, user):
    client.force_login(user)
    BrainDumpItem.objects.create(user=user, text="x", kind="task")
    page = client.get(reverse("brain_dump")).content.decode()
    for label in ("Golește-ți", "Sortează-mi gândurile", "De făcut", "Dorințe și obiective", "Note și idei"):
        assert label in page
    assert client.post(reverse("brain_dump"), {"dump": ""}, follow=True).content.decode().count("Scrie ceva mai întâi") == 1
