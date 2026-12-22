from datetime import date, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from planner.models import PackingItem, Trip

TODAY = date.today()


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="t1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="t2", password="pass12345")


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("trips", "trip_new"):
        assert client.get(reverse(name)).status_code == 302


@pytest.mark.django_db
def test_empty_page_invites_a_first_trip(client, user):
    client.force_login(user)
    html = client.get(reverse("trips")).content.decode()
    assert "Încă nu ai nicio călătorie" in html and reverse("trip_new") in html


@pytest.mark.django_db
def test_create_with_and_without_dates(client, user):
    client.force_login(user)
    client.post(reverse("trip_new"), {"destination": "  Lisabona ", "status": "booked", "start_date": "2027-05-10", "end_date": "2027-05-15", "note": " Pastéis de nata "})
    client.post(reverse("trip_new"), {"destination": "Islanda"})
    lis, isl = Trip.objects.get(destination="Lisabona"), Trip.objects.get(destination="Islanda")
    assert (lis.status, lis.start_date, lis.end_date, lis.note) == ("booked", date(2027, 5, 10), date(2027, 5, 15), "Pastéis de nata")
    assert (isl.status, isl.start_date) == ("dreaming", None)


@pytest.mark.django_db
def test_validation(client, user):
    client.force_login(user)
    url = reverse("trip_new")
    for bad in ({"destination": " "}, {"destination": "x", "status": "nope"}, {"destination": "x", "start_date": "ieri"},
                {"destination": "x", "start_date": "2027-05-10", "end_date": "2027-05-01"}, {"destination": "x", "start_date": "1900-01-01"},
                {"destination": "x", "end_date": "2500-01-01"}):
        client.post(url, bad)
    assert not Trip.objects.exists()
    client.post(url, {"destination": "d" * 300, "note": "n" * 3000})
    t = Trip.objects.get()
    assert (len(t.destination), len(t.note)) == (80, 1000)


@pytest.mark.django_db
def test_limit_of_one_hundred(client, user):
    client.force_login(user)
    Trip.objects.bulk_create([Trip(user=user, destination=f"d{n}") for n in range(100)])
    client.post(reverse("trip_new"), {"destination": "în plus"})
    assert Trip.objects.filter(user=user).count() == 100


@pytest.mark.django_db
def test_database_rejects_return_before_departure(user):
    with pytest.raises(IntegrityError), transaction.atomic():
        Trip.objects.create(user=user, destination="x", start_date=TODAY, end_date=TODAY - timedelta(days=1))


@pytest.mark.django_db
def test_list_order_countdown_and_filter(client, user):
    client.force_login(user)
    Trip.objects.create(user=user, destination="Veche", status="been", start_date=TODAY - timedelta(days=400))
    Trip.objects.create(user=user, destination="Recentă", status="been", start_date=TODAY - timedelta(days=30))
    Trip.objects.create(user=user, destination="Vis", status="dreaming")
    Trip.objects.create(user=user, destination="Peste o lună", status="booked", start_date=TODAY + timedelta(days=30))
    Trip.objects.create(user=user, destination="Peste o săptămână", status="booked", start_date=TODAY + timedelta(days=7))
    response = client.get(reverse("trips"))
    assert [t.destination for t in response.context["trips"]] == ["Peste o săptămână", "Peste o lună", "Vis", "Recentă", "Veche"]
    html = response.content.decode()
    assert "Peste 7 zile" in html and "Peste 30 zile" in html
    assert [t.destination for t in client.get(reverse("trips"), {"stare": "been"}).context["trips"]] == ["Recentă", "Veche"]
    assert len(client.get(reverse("trips"), {"stare": "ceva"}).context["trips"]) == 5


@pytest.mark.django_db
def test_countdown_wording_today_and_tomorrow_and_none_for_trips_taken(client, user):
    client.force_login(user)
    a = Trip.objects.create(user=user, destination="A", status="booked", start_date=TODAY)
    b = Trip.objects.create(user=user, destination="B", status="booked", start_date=TODAY + timedelta(days=1))
    c = Trip.objects.create(user=user, destination="C", status="been", start_date=TODAY + timedelta(days=5))
    assert "Pleci azi" in client.get(reverse("trip", args=[a.id])).content.decode()
    assert "Pleci mâine" in client.get(reverse("trip", args=[b.id])).content.decode()
    html = client.get(reverse("trip", args=[c.id])).content.decode()
    assert "Pleci" not in html and "Peste 5 zile" not in html


@pytest.mark.django_db
def test_packing_list_starter_add_toggle_delete_and_limits(client, user):
    client.force_login(user)
    t = Trip.objects.create(user=user, destination="x")
    client.post(reverse("packing_add", args=[t.id]), {"action": "starter"})
    n = t.packing.count()
    assert n >= 5
    client.post(reverse("packing_add", args=[t.id]), {"action": "starter"})              # only on an empty list
    assert t.packing.count() == n
    client.post(reverse("packing_add", args=[t.id]), {"text": " Pălărie  de soare "})
    client.post(reverse("packing_add", args=[t.id]), {"text": "  "})
    assert t.packing.count() == n + 1 and t.packing.last().text == "Pălărie de soare"
    item = t.packing.first()
    client.post(reverse("packing_item", args=[item.id]), {"action": "toggle"})
    item.refresh_from_db()
    assert item.packed
    assert client.get(reverse("trips")).context["trips"][0].packing_done == 1
    client.post(reverse("packing_item", args=[item.id]), {"action": "delete"})
    assert t.packing.count() == n
    PackingItem.objects.bulk_create([PackingItem(trip=t, text=f"p{k}", position=k) for k in range(60 - t.packing.count())])
    client.post(reverse("packing_add", args=[t.id]), {"text": "în plus"})
    assert t.packing.count() == 60


@pytest.mark.django_db
def test_edit_and_delete(client, user):
    client.force_login(user)
    t = Trip.objects.create(user=user, destination="vechi")
    client.post(reverse("trip_edit", args=[t.id]), {"destination": "nou", "status": "been", "start_date": "2026-01-01", "end_date": "2026-01-03"})
    t.refresh_from_db()
    assert (t.destination, t.status) == ("nou", "been")
    client.post(reverse("trip_edit", args=[t.id]), {"destination": " "})
    t.refresh_from_db()
    assert t.destination == "nou"
    PackingItem.objects.create(trip=t, text="a")
    client.post(reverse("trip_edit", args=[t.id]), {"action": "delete"})
    assert not (Trip.objects.exists() or PackingItem.objects.exists())


@pytest.mark.django_db
def test_another_users_trip_is_off_limits(client, user, other):
    t = Trip.objects.create(user=other, destination="Secretă", note="privat")
    item = PackingItem.objects.create(trip=t, text="bagaj privat")
    client.force_login(user)
    assert client.get(reverse("trip", args=[t.id])).status_code == 404
    assert client.get(reverse("trip_edit", args=[t.id])).status_code == 404
    assert client.post(reverse("trip_edit", args=[t.id]), {"action": "delete"}).status_code == 404
    assert client.post(reverse("packing_add", args=[t.id]), {"text": "x"}).status_code == 404
    assert client.post(reverse("packing_item", args=[item.id]), {"action": "delete"}).status_code == 404
    assert "Secretă" not in client.get(reverse("trips")).content.decode()
    assert t.packing.count() == 1


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    t = Trip.objects.create(user=user, destination="<script>alert(1)</script>", note="</textarea><script>alert(2)</script>")
    PackingItem.objects.create(trip=t, text="<script>alert(3)</script>")
    for url in (reverse("trips"), reverse("trip", args=[t.id]), reverse("trip_edit", args=[t.id])):
        html = client.get(url).content.decode()
        for n in "123":
            assert f"<script>alert({n})</script>" not in html


@pytest.mark.django_db
def test_mutating_endpoints_are_post_only(client, user):
    client.force_login(user)
    t = Trip.objects.create(user=user, destination="x")
    i = PackingItem.objects.create(trip=t, text="a")
    assert client.get(reverse("packing_add", args=[t.id])).status_code == 405
    assert client.get(reverse("packing_item", args=[i.id])).status_code == 405


@pytest.mark.django_db
def test_search_menu_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    t = Trip.objects.create(user=user, destination="Lisabona", note="tramvaiul 28")
    PackingItem.objects.create(trip=t, text="Pălărie", packed=True)
    assert reverse("trip", args=[t.id]) in client.get(reverse("search"), {"q": "tramvaiul"}).content.decode()
    assert f'href="{reverse("trips")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "[x] Pălărie" in zf.read("trips.csv").decode()
    user.delete()
    assert not (Trip.objects.exists() or PackingItem.objects.exists())
