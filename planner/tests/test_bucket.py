from datetime import date, timedelta

import pytest
from django.urls import reverse

from planner.models import BucketItem


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="b1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="b2", password="pass12345")


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("bucket", "bucket_new"):
        assert client.get(reverse(name)).status_code == 302


@pytest.mark.django_db
def test_empty_list_invites_a_first_wish(client, user):
    client.force_login(user)
    html = client.get(reverse("bucket")).content.decode()
    assert "Încă nu ai nicio dorință" in html and reverse("bucket_new") in html


@pytest.mark.django_db
def test_create_validate_and_limit(client, user):
    client.force_login(user)
    url = reverse("bucket_new")
    client.post(url, {"text": "   "})
    client.post(url, {"text": "x", "category": "nope"})
    assert not BucketItem.objects.exists()
    client.post(url, {"text": "  Să văd   aurora ", "category": "travel"})
    item = BucketItem.objects.get()
    assert (item.text, item.category, item.done) == ("Să văd aurora", "travel", False)
    client.post(url, {"text": "t" * 300})
    assert BucketItem.objects.order_by("-id").first().text == "t" * 100
    BucketItem.objects.bulk_create([BucketItem(user=user, text=f"w{n}") for n in range(198)])
    client.post(url, {"text": "în plus"})
    assert BucketItem.objects.filter(user=user).count() == 200


@pytest.mark.django_db
def test_quick_tick_sets_today_and_unticking_clears_the_date(client, user):
    client.force_login(user)
    item = BucketItem.objects.create(user=user, text="x")
    client.post(reverse("bucket_toggle", args=[item.id]))
    item.refresh_from_db()
    assert item.done and item.done_date == date.today()
    client.post(reverse("bucket_toggle", args=[item.id]))
    item.refresh_from_db()
    assert not item.done and item.done_date is None


@pytest.mark.django_db
def test_toggle_redirect_only_stays_inside_the_bucket_list(client, user):
    client.force_login(user)
    item = BucketItem.objects.create(user=user, text="x")
    assert client.post(reverse("bucket_toggle", args=[item.id]), {"next": "https://evil.example/"}).url == reverse("bucket")
    assert client.post(reverse("bucket_toggle", args=[item.id]), {"next": "/bucket-list/?stare=done"}).url == "/bucket-list/?stare=done"


@pytest.mark.django_db
def test_done_with_date_and_memory_then_edit_memory_then_reopen(client, user):
    client.force_login(user)
    item = BucketItem.objects.create(user=user, text="Aurora")
    url = reverse("bucket_item", args=[item.id])
    client.post(url, {"action": "done", "text": "Aurora", "category": "travel", "done_date": "2026-03-10", "memory": "  A fost magic  "})
    item.refresh_from_db()
    assert (item.done, item.done_date, item.memory) == (True, date(2026, 3, 10), "A fost magic")
    html = client.get(url).content.decode()
    assert "A fost magic" in html and "Amintirea ta" in html
    client.post(url, {"action": "save_memory", "text": "Aurora", "category": "travel", "done_date": "2026-03-10", "memory": "m" * 2000})
    item.refresh_from_db()
    assert len(item.memory) == 600
    client.post(url, {"action": "reopen", "text": "Aurora", "category": "travel"})
    item.refresh_from_db()
    assert not item.done and item.done_date is None
    assert item.memory                                           # the memory is kept in case she changes her mind


@pytest.mark.django_db
def test_done_date_cannot_be_in_the_future_or_invalid(client, user):
    client.force_login(user)
    item = BucketItem.objects.create(user=user, text="x")
    url = reverse("bucket_item", args=[item.id])
    for bad in ((date.today() + timedelta(days=1)).isoformat(), "ieri", "1990-01-01"):
        client.post(url, {"action": "done", "text": "x", "category": "other", "done_date": bad})
        item.refresh_from_db()
        assert not item.done
    client.post(url, {"action": "done", "text": "x", "category": "other"})       # no date: defaults to today
    item.refresh_from_db()
    assert item.done and item.done_date == date.today()


@pytest.mark.django_db
def test_edit_text_blank_refused_and_delete(client, user):
    client.force_login(user)
    item = BucketItem.objects.create(user=user, text="vechi")
    url = reverse("bucket_item", args=[item.id])
    client.post(url, {"action": "save", "text": "nou", "category": "creative"})
    item.refresh_from_db()
    assert (item.text, item.category) == ("nou", "creative")
    client.post(url, {"action": "save", "text": " ", "category": "creative"})
    item.refresh_from_db()
    assert item.text == "nou"
    client.post(url, {"action": "delete"})
    assert not BucketItem.objects.exists()


@pytest.mark.django_db
def test_filters(client, user):
    client.force_login(user)
    BucketItem.objects.create(user=user, text="Drum", category="travel")
    BucketItem.objects.create(user=user, text="Pictură", category="creative")
    BucketItem.objects.create(user=user, text="Făcut", category="travel", done=True, done_date=date.today())
    names = lambda **q: sorted(i.text for i in client.get(reverse("bucket"), q).context["items"])
    assert names() == ["Drum", "Făcut", "Pictură"]
    assert names(stare="open") == ["Drum", "Pictură"]
    assert names(stare="done") == ["Făcut"]
    assert names(categorie="travel") == ["Drum", "Făcut"]
    assert names(stare="open", categorie="travel") == ["Drum"]
    assert len(names(categorie="ceva", stare="ceva")) == 3


@pytest.mark.django_db
def test_another_users_wish_is_off_limits(client, user, other):
    item = BucketItem.objects.create(user=other, text="Secret", memory="privat")
    client.force_login(user)
    assert client.get(reverse("bucket_item", args=[item.id])).status_code == 404
    assert client.post(reverse("bucket_item", args=[item.id]), {"action": "delete"}).status_code == 404
    assert client.post(reverse("bucket_toggle", args=[item.id])).status_code == 404
    assert "Secret" not in client.get(reverse("bucket")).content.decode()
    item.refresh_from_db()
    assert not item.done and item.memory == "privat"


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    item = BucketItem.objects.create(user=user, text="<script>alert(1)</script>", done=True, done_date=date.today(), memory="</textarea><script>alert(2)</script>")
    for url in (reverse("bucket"), reverse("bucket_item", args=[item.id])):
        html = client.get(url).content.decode()
        assert "<script>alert(1)</script>" not in html and "<script>alert(2)</script>" not in html


@pytest.mark.django_db
def test_toggle_is_post_only(client, user):
    client.force_login(user)
    item = BucketItem.objects.create(user=user, text="x")
    assert client.get(reverse("bucket_toggle", args=[item.id])).status_code == 405


@pytest.mark.django_db
def test_search_menu_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    item = BucketItem.objects.create(user=user, text="Aurora boreală", done=True, done_date=date.today(), memory="Norvegia, în martie")
    assert reverse("bucket_item", args=[item.id]) in client.get(reverse("search"), {"q": "norvegia"}).content.decode()
    assert f'href="{reverse("bucket")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "Norvegia, în martie" in zf.read("bucket_list.csv").decode()
    user.delete()
    assert not BucketItem.objects.exists()
