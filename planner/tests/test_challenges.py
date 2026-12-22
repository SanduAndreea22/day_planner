from datetime import date, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from planner.challenges import DURATIONS, PRESETS
from planner.models import Challenge, ChallengeLog

TODAY = date.today()


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="c1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="c2", password="pass12345")


def make(user, days=7, start=None, name="Mișcare"):
    return Challenge.objects.create(user=user, name=name, days=days, start_date=start or TODAY)


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("challenges", "challenge_new"):
        assert client.get(reverse(name)).status_code == 302


@pytest.mark.django_db
def test_empty_page_invites_a_first_challenge(client, user):
    client.force_login(user)
    html = client.get(reverse("challenges")).content.decode()
    assert "Încă nu ai nicio provocare" in html and reverse("challenge_new") in html


@pytest.mark.django_db
def test_presets_are_valid_and_prefill_the_form(client, user):
    client.force_login(user)
    assert all(p["days"] in DURATIONS for p in PRESETS)
    first = PRESETS[0]
    html = client.get(reverse("challenge_new"), {"model": first["slug"]}).content.decode()
    assert first["name"] in html and first["description"] in html
    assert client.get(reverse("challenge_new"), {"model": "inexistent"}).status_code == 200


@pytest.mark.django_db
def test_create_and_validation(client, user):
    client.force_login(user)
    url = reverse("challenge_new")
    for bad in ({"name": " ", "days": "7"}, {"name": "x", "days": "5"}, {"name": "x", "days": "abc"},
                {"name": "x", "days": "7", "start_date": "ieri"},
                {"name": "x", "days": "7", "start_date": (TODAY - timedelta(days=30)).isoformat()},
                {"name": "x", "days": "7", "start_date": (TODAY + timedelta(days=200)).isoformat()}):
        client.post(url, bad)
    assert not Challenge.objects.exists()
    response = client.post(url, {"name": "  30 de  zile ", "description": "d" * 400, "days": "30"})
    ch = Challenge.objects.get()
    assert response.url == reverse("challenge", args=[ch.id])
    assert (ch.name, ch.days, ch.start_date, len(ch.description)) == ("30 de zile", 30, TODAY, 160)


@pytest.mark.django_db
def test_limit_of_thirty(client, user):
    client.force_login(user)
    Challenge.objects.bulk_create([Challenge(user=user, name=f"c{n}", days=7, start_date=TODAY) for n in range(30)])
    client.post(reverse("challenge_new"), {"name": "în plus", "days": "7"})
    assert Challenge.objects.filter(user=user).count() == 30


@pytest.mark.django_db
def test_grouped_by_state_with_day_numbers(client, user):
    client.force_login(user)
    make(user, 10, TODAY - timedelta(days=2), "În curs")
    make(user, 7, TODAY + timedelta(days=5), "Urmează")
    make(user, 7, TODAY - timedelta(days=20), "Gata")
    response = client.get(reverse("challenges"))
    assert [c.name for c in response.context["active"]] == ["În curs"]
    assert [c.name for c in response.context["upcoming"]] == ["Urmează"]
    assert [c.name for c in response.context["finished"]] == ["Gata"]
    assert "Ziua 3 din 10" in response.content.decode()


@pytest.mark.django_db
def test_tick_and_untick_a_day_and_the_count(client, user):
    client.force_login(user)
    ch = make(user, 10, TODAY - timedelta(days=3))
    url = reverse("challenge_day", args=[ch.id])
    client.post(url, {"date": TODAY.isoformat()})
    client.post(url, {"date": (TODAY - timedelta(days=2)).isoformat()})
    assert ch.logs.count() == 2
    assert client.get(reverse("challenge", args=[ch.id])).context["done_count"] == 2
    client.post(url, {"date": TODAY.isoformat()})
    assert ch.logs.count() == 1


@pytest.mark.django_db
def test_missed_days_do_not_end_the_challenge(client, user):
    client.force_login(user)
    ch = make(user, 10, TODAY - timedelta(days=5))
    response = client.get(reverse("challenge", args=[ch.id]))
    assert response.context["state"] == "active" and response.context["done_count"] == 0
    assert "O zi ratată nu strică nimic" in response.content.decode()


@pytest.mark.django_db
def test_cannot_tick_future_or_out_of_range_or_invalid_days(client, user):
    client.force_login(user)
    ch = make(user, 10, TODAY - timedelta(days=3))
    url = reverse("challenge_day", args=[ch.id])
    for bad in ((TODAY + timedelta(days=1)).isoformat(), (TODAY - timedelta(days=4)).isoformat(), "ieri", ""):
        client.post(url, {"date": bad})
    assert not ch.logs.exists()


@pytest.mark.django_db
def test_future_days_are_not_clickable_and_upcoming_has_no_buttons(client, user):
    client.force_login(user)
    ch = make(user, 7, TODAY + timedelta(days=3))
    html = client.get(reverse("challenge", args=[ch.id])).content.decode()
    assert "Începe pe" in html and 'name="date"' not in html


@pytest.mark.django_db
def test_finished_message_is_kind_even_with_nothing_ticked(client, user):
    client.force_login(user)
    ch = make(user, 7, TODAY - timedelta(days=30))
    html = client.get(reverse("challenge", args=[ch.id])).content.decode()
    assert "0 din 7 zile bifate" in html and "Poți începe oricând una nouă" in html


@pytest.mark.django_db
def test_database_rejects_a_duplicate_day_and_bad_length(user):
    ch = make(user)
    ChallengeLog.objects.create(challenge=ch, date=TODAY)
    with pytest.raises(IntegrityError), transaction.atomic():
        ChallengeLog.objects.create(challenge=ch, date=TODAY)
    with pytest.raises(IntegrityError), transaction.atomic():
        Challenge.objects.create(user=user, name="x", days=101, start_date=TODAY)


@pytest.mark.django_db
def test_edit_name_only_and_delete(client, user):
    client.force_login(user)
    ch = make(user, 7)
    client.post(reverse("challenge_edit", args=[ch.id]), {"name": "Nou", "description": "d", "days": "100", "start_date": "2030-01-01"})
    ch.refresh_from_db()
    assert (ch.name, ch.days, ch.start_date) == ("Nou", 7, TODAY)
    client.post(reverse("challenge_edit", args=[ch.id]), {"name": " "})
    ch.refresh_from_db()
    assert ch.name == "Nou"
    client.post(reverse("challenge_edit", args=[ch.id]), {"action": "delete"})
    assert not Challenge.objects.exists()


@pytest.mark.django_db
def test_another_users_challenge_is_off_limits(client, user, other):
    ch = make(other, name="Secretă")
    ChallengeLog.objects.create(challenge=ch, date=TODAY)
    client.force_login(user)
    assert client.get(reverse("challenge", args=[ch.id])).status_code == 404
    assert client.get(reverse("challenge_edit", args=[ch.id])).status_code == 404
    assert client.post(reverse("challenge_edit", args=[ch.id]), {"action": "delete"}).status_code == 404
    assert client.post(reverse("challenge_day", args=[ch.id]), {"date": TODAY.isoformat()}).status_code == 404
    assert "Secretă" not in client.get(reverse("challenges")).content.decode()
    assert ch.logs.count() == 1


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    ch = Challenge.objects.create(user=user, name="<script>alert(1)</script>", description="<script>alert(2)</script>", days=7, start_date=TODAY)
    for url in (reverse("challenges"), reverse("challenge", args=[ch.id]), reverse("challenge_edit", args=[ch.id])):
        html = client.get(url).content.decode()
        assert "<script>alert(1)</script>" not in html and "<script>alert(2)</script>" not in html


@pytest.mark.django_db
def test_tick_is_post_only(client, user):
    client.force_login(user)
    ch = make(user)
    assert client.get(reverse("challenge_day", args=[ch.id])).status_code == 405


@pytest.mark.django_db
def test_search_menu_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    ch = make(user, 7, TODAY - timedelta(days=1), "Apă zilnică")
    ChallengeLog.objects.create(challenge=ch, date=TODAY)
    assert reverse("challenge", args=[ch.id]) in client.get(reverse("search"), {"q": "apă"}).content.decode()
    assert f'href="{reverse("challenges")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    text = zf.read("challenges.csv").decode()
    assert "Apă zilnică" in text and TODAY.isoformat() in text
    user.delete()
    assert not (Challenge.objects.exists() or ChallengeLog.objects.exists())
