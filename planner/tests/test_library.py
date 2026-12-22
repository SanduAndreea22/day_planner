from datetime import date, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from planner.models import Book

TODAY = date.today()


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="l1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="l2", password="pass12345")


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("library", "book_new"):
        assert client.get(reverse(name)).status_code == 302


@pytest.mark.django_db
def test_empty_page_invites_a_first_book(client, user):
    client.force_login(user)
    html = client.get(reverse("library")).content.decode()
    assert "Încă nu ai nicio carte" in html and reverse("book_new") in html


@pytest.mark.django_db
def test_create_a_book_to_read(client, user):
    client.force_login(user)
    client.post(reverse("book_new"), {"title": "  Despre   scris ", "author": " Stephen King ", "status": "to_read"})
    b = Book.objects.get()
    assert (b.title, b.author, b.status, b.rating, b.finished_date) == ("Despre scris", "Stephen King", "to_read", None, None)


@pytest.mark.django_db
def test_a_read_book_defaults_to_today_and_keeps_rating_and_takeaway(client, user):
    client.force_login(user)
    client.post(reverse("book_new"), {"title": "x", "status": "read", "rating": "4", "takeaway": "  Mi-a plăcut finalul  "})
    b = Book.objects.get()
    assert (b.finished_date, b.rating, b.takeaway) == (TODAY, 4, "Mi-a plăcut finalul")
    assert "carte citită în" in client.get(reverse("library")).content.decode()


@pytest.mark.django_db
def test_finished_date_is_cleared_when_not_read(client, user):
    client.force_login(user)
    b = Book.objects.create(user=user, title="x", status="read", finished_date=TODAY)
    client.post(reverse("book_edit", args=[b.id]), {"title": "x", "status": "reading", "finished_date": TODAY.isoformat()})
    b.refresh_from_db()
    assert b.status == "reading" and b.finished_date is None


@pytest.mark.django_db
def test_validation_and_limits(client, user):
    client.force_login(user)
    url = reverse("book_new")
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    for bad in ({"title": " "}, {"title": "x", "status": "nope"}, {"title": "x", "rating": "6"}, {"title": "x", "rating": "0"},
                {"title": "x", "rating": "abc"}, {"title": "x", "status": "read", "finished_date": tomorrow},
                {"title": "x", "status": "read", "finished_date": "1900-01-01"}, {"title": "x", "status": "read", "finished_date": "ieri"}):
        client.post(url, bad)
    assert not Book.objects.exists()
    client.post(url, {"title": "t" * 300, "author": "a" * 300, "takeaway": "k" * 2000})
    b = Book.objects.get()
    assert (len(b.title), len(b.author), len(b.takeaway)) == (100, 80, 600)
    Book.objects.bulk_create([Book(user=user, title=f"b{n}") for n in range(499)])
    client.post(url, {"title": "în plus"})
    assert Book.objects.filter(user=user).count() == 500


@pytest.mark.django_db
def test_filters_and_counts(client, user):
    client.force_login(user)
    Book.objects.create(user=user, title="A", status="to_read")
    Book.objects.create(user=user, title="B", status="reading")
    Book.objects.create(user=user, title="C", status="read", finished_date=TODAY)
    Book.objects.create(user=user, title="D", status="read", finished_date=date(2020, 1, 1))
    response = client.get(reverse("library"), {"stare": "read"})
    assert sorted(b.title for b in response.context["books"]) == ["C", "D"]
    assert response.context["counts"] == {"to_read": 1, "reading": 1, "read": 2}
    assert response.context["read_this_year"] == 1
    assert len(client.get(reverse("library"), {"stare": "ceva"}).context["books"]) == 4


@pytest.mark.django_db
def test_edit_and_delete(client, user):
    client.force_login(user)
    b = Book.objects.create(user=user, title="vechi")
    client.post(reverse("book_edit", args=[b.id]), {"title": "nou", "status": "reading"})
    b.refresh_from_db()
    assert (b.title, b.status) == ("nou", "reading")
    client.post(reverse("book_edit", args=[b.id]), {"title": " ", "status": "read"})
    b.refresh_from_db()
    assert b.title == "nou"
    client.post(reverse("book_edit", args=[b.id]), {"action": "delete"})
    assert not Book.objects.exists()


@pytest.mark.django_db
def test_form_shows_the_current_rating(client, user):
    client.force_login(user)
    b = Book.objects.create(user=user, title="x", status="read", rating=3, finished_date=TODAY)
    html = client.get(reverse("book_edit", args=[b.id])).content.decode()
    assert 'value="3" checked' in html and 'value="4" checked' not in html


@pytest.mark.django_db
def test_database_rejects_a_rating_outside_one_to_five(user):
    for bad in (0, 6):
        with pytest.raises(IntegrityError), transaction.atomic():
            Book.objects.create(user=user, title="x", rating=bad)


@pytest.mark.django_db
def test_another_users_book_is_off_limits(client, user, other):
    b = Book.objects.create(user=other, title="Secretă", takeaway="privat")
    client.force_login(user)
    assert client.get(reverse("book_edit", args=[b.id])).status_code == 404
    assert client.post(reverse("book_edit", args=[b.id]), {"action": "delete"}).status_code == 404
    assert client.post(reverse("book_edit", args=[b.id]), {"title": "furat", "status": "read"}).status_code == 404
    assert "Secretă" not in client.get(reverse("library")).content.decode()
    b.refresh_from_db()
    assert b.title == "Secretă"


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    b = Book.objects.create(user=user, title="<script>alert(1)</script>", author="<script>alert(2)</script>", takeaway="</textarea><script>alert(3)</script>")
    for url in (reverse("library"), reverse("book_edit", args=[b.id])):
        html = client.get(url).content.decode()
        for n in "123":
            assert f"<script>alert({n})</script>" not in html


@pytest.mark.django_db
def test_search_menu_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    b = Book.objects.create(user=user, title="Atomic Habits", author="James Clear", takeaway="Sisteme, nu scopuri")
    assert reverse("book_edit", args=[b.id]) in client.get(reverse("search"), {"q": "sisteme"}).content.decode()
    assert f'href="{reverse("library")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "James Clear" in zf.read("library.csv").decode()
    user.delete()
    assert not Book.objects.exists()
