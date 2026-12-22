import io
import zipfile
from datetime import date, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from planner.models import Person

TODAY = date.today()


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="p1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="p2", password="pass12345")


def person(user, name="Ana", **kw):
    return Person.objects.create(user=user, name=name, **kw)


def bday(days):
    d = TODAY + timedelta(days=days)
    return {"birth_day": d.day, "birth_month": d.month}


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("people", "person_new"):
        assert client.get(reverse(name)).status_code == 302


@pytest.mark.django_db
def test_empty_page(client, user):
    client.force_login(user)
    assert "Încă nu ai adăugat pe nimeni" in client.get(reverse("people")).content.decode()


@pytest.mark.django_db
def test_create_minimal_and_full(client, user):
    client.force_login(user)
    url = reverse("person_new")
    client.post(url, {"name": "  Maria  ", "relation": "family"})
    m = Person.objects.get()
    assert (m.name, m.birth_day, m.contact_every, m.last_contact) == ("Maria", None, None, None)
    client.post(url, {"name": "Ioana", "relation": "friends", "birth_day": "29", "birth_month": "2", "birth_year": "1995",
                      "contact_every": "30", "last_contact": "2026-01-05", "gift_ideas": " o carte ", "note": " draguță "})
    i = Person.objects.get(name="Ioana")
    assert (i.birth_day, i.birth_month, i.birth_year, i.contact_every, i.last_contact, i.gift_ideas, i.note) == (29, 2, 1995, 30, date(2026, 1, 5), "o carte", "draguță")


@pytest.mark.django_db
def test_validation(client, user):
    client.force_login(user)
    url = reverse("person_new")
    base = {"name": "x", "relation": "friends"}
    for bad in ({"name": " "}, {"relation": "nope"}, {"birth_day": "31", "birth_month": "2"}, {"birth_day": "5"}, {"birth_month": "5"},
                {"birth_day": "x", "birth_month": "5"}, {"birth_day": "5", "birth_month": "13"}, {"birth_year": "1990"},
                {"birth_day": "5", "birth_month": "5", "birth_year": "1800"}, {"contact_every": "5"}, {"contact_every": "abc"},
                {"last_contact": "ieri"}, {"last_contact": (TODAY + timedelta(days=1)).isoformat()}, {"last_contact": "1900-01-01"}):
        client.post(url, {**base, **bad})
    assert not Person.objects.exists()
    client.post(url, {**base, "name": "n" * 200, "note": "z" * 2000, "gift_ideas": "g" * 2000})
    p = Person.objects.get()
    assert (len(p.name), len(p.note), len(p.gift_ideas)) == (60, 500, 500)


@pytest.mark.django_db
def test_limit_of_two_hundred(client, user):
    client.force_login(user)
    Person.objects.bulk_create([Person(user=user, name=f"p{n}") for n in range(200)])
    client.post(reverse("person_new"), {"name": "în plus", "relation": "friends"})
    assert Person.objects.filter(user=user).count() == 200


@pytest.mark.django_db
def test_database_rejects_half_a_birthday_and_a_lone_year(user):
    for kw in ({"birth_day": 5}, {"birth_month": 5}, {"birth_year": 1990}, {"birth_day": 5, "birth_month": 13}, {"birth_day": 5, "birth_month": 5, "birth_year": 1800}):
        with pytest.raises(IntegrityError), transaction.atomic():
            person(user, **kw)


@pytest.mark.django_db
def test_next_birthday_rolls_over_and_handles_leap_day(user):
    p = person(user, birth_day=1, birth_month=1, birth_year=2000)
    assert p.next_birthday(date(2027, 1, 1)) == date(2027, 1, 1)
    assert p.next_birthday(date(2027, 1, 2)) == date(2028, 1, 1)
    assert p.turning(date(2027, 1, 2)) == 28
    leap = person(user, "Bisect", birth_day=29, birth_month=2)
    assert leap.next_birthday(date(2027, 2, 20)) == date(2027, 2, 28)
    assert leap.next_birthday(date(2027, 3, 1)) == date(2028, 2, 29)
    assert person(user, "Fără").next_birthday(TODAY) is None
    assert leap.turning(TODAY) is None


@pytest.mark.django_db
def test_birthdays_soon_section(client, user):
    client.force_login(user)
    person(user, "Azi", **bday(0))
    person(user, "Mâine", **bday(1))
    person(user, "Curând", **bday(12), birth_year=1990)
    person(user, "Departe", **bday(60))
    person(user, "Fără data")
    r = client.get(reverse("people"))
    assert [p.name for p in r.context["birthdays"]] == ["Azi", "Mâine", "Curând"]
    html = r.content.decode()
    assert "Zile de naștere în curând" in html and "azi" in html and "mâine" in html and "peste 12 zile" in html and "împlinește" in html


@pytest.mark.django_db
def test_reach_out_section_and_gentle_wording(client, user):
    client.force_login(user)
    person(user, "Demult", contact_every=7, last_contact=TODAY - timedelta(days=20))
    person(user, "Ieri", contact_every=7, last_contact=TODAY - timedelta(days=1))
    person(user, "Recent", contact_every=30, last_contact=TODAY - timedelta(days=3))
    person(user, "Fără ritm", last_contact=TODAY - timedelta(days=400))
    nou = person(user, "Nouă", contact_every=7)                       # never talked: due a week after being added
    r = client.get(reverse("people"))
    assert [p.name for p in r.context["reach"]] == ["Demult"]
    Person.objects.filter(id=nou.id).update(created_at=nou.created_at - timedelta(days=9))
    r = client.get(reverse("people"))
    assert {p.name for p in r.context["reach"]} == {"Demult", "Nouă"}
    html = r.content.decode()
    assert "ultima oară acum 20 zile" in html and "nu ai notat încă nicio discuție" in html
    assert "întârziat" not in html.lower() and "ai uitat" not in html.lower()


@pytest.mark.django_db
def test_talked_today_from_list_and_from_page(client, user):
    client.force_login(user)
    p = person(user, "Demult", contact_every=7, last_contact=TODAY - timedelta(days=20))
    client.post(reverse("person_contacted", args=[p.id]), {"next": "people"})
    p.refresh_from_db()
    assert p.last_contact == TODAY
    assert client.get(reverse("people")).context["reach"] == []
    assert "Ați vorbit azi" in client.get(reverse("person", args=[p.id])).content.decode()
    resp = client.post(reverse("person_contacted", args=[p.id]))
    assert resp.url == reverse("person", args=[p.id])


@pytest.mark.django_db
def test_filter_by_relation(client, user):
    client.force_login(user)
    person(user, "Mama", relation="family")
    person(user, "Dana", relation="friends")
    assert [p.name for p in client.get(reverse("people"), {"relatie": "family"}).context["people"]] == ["Mama"]
    assert len(client.get(reverse("people"), {"relatie": "xyz"}).context["people"]) == 2


@pytest.mark.django_db
def test_edit_and_delete(client, user):
    client.force_login(user)
    p = person(user, "Vechi", birth_day=1, birth_month=1)
    client.post(reverse("person_edit", args=[p.id]), {"name": "Nou", "relation": "work"})
    p.refresh_from_db()
    assert (p.name, p.relation, p.birth_day) == ("Nou", "work", None)         # clearing the birthday works
    client.post(reverse("person_edit", args=[p.id]), {"name": " ", "relation": "work"})
    p.refresh_from_db()
    assert p.name == "Nou"
    client.post(reverse("person_edit", args=[p.id]), {"action": "delete"})
    assert not Person.objects.exists()


@pytest.mark.django_db
def test_another_users_people_are_off_limits(client, user, other):
    p = person(other, "Secretă", note="privat")
    client.force_login(user)
    assert client.get(reverse("person", args=[p.id])).status_code == 404
    assert client.get(reverse("person_edit", args=[p.id])).status_code == 404
    assert client.post(reverse("person_edit", args=[p.id]), {"action": "delete"}).status_code == 404
    assert client.post(reverse("person_contacted", args=[p.id])).status_code == 404
    assert "Secretă" not in client.get(reverse("people")).content.decode()
    p.refresh_from_db()
    assert p.last_contact is None


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    p = person(user, "<script>alert(1)</script>", note="<script>alert(2)</script>", gift_ideas="</textarea><script>alert(3)</script>")
    for url in (reverse("people"), reverse("person", args=[p.id]), reverse("person_edit", args=[p.id])):
        html = client.get(url).content.decode()
        for n in "123":
            assert f"<script>alert({n})</script>" not in html


@pytest.mark.django_db
def test_contacted_is_post_only(client, user):
    client.force_login(user)
    p = person(user)
    assert client.get(reverse("person_contacted", args=[p.id])).status_code == 405


@pytest.mark.django_db
def test_search_menu_export_and_account_deletion(client, user):
    client.force_login(user)
    p = person(user, "Ioana", gift_ideas="ceainic albastru")
    assert reverse("person", args=[p.id]) in client.get(reverse("search"), {"q": "ceainic"}).content.decode()
    assert f'href="{reverse("people")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "ceainic albastru" in zf.read("people.csv").decode()
    user.delete()
    assert not Person.objects.exists()
