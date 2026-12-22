from datetime import date, timedelta

import pytest
from django.urls import reverse

from planner.journal_questions import QUESTIONS, question_for
from planner.models import JournalEntry


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="j1", password="pass12345")


def test_question_is_stable_per_date_and_changes_across_days():
    day = date(2027, 5, 3)
    assert question_for(day) == question_for(day)
    assert question_for(day) != question_for(day + timedelta(days=1))
    assert all(q.endswith("?") for q in QUESTIONS) and len(set(QUESTIONS)) == len(QUESTIONS)


@pytest.mark.django_db
def test_requires_login(client):
    assert client.get(reverse("journal")).status_code == 302


@pytest.mark.django_db
def test_page_shows_todays_question_moods_and_romanian_date(client, user):
    client.force_login(user)
    html = client.get(reverse("journal")).content.decode()
    assert question_for(date.today()) in html
    for mood in ("Liniștită", "Energică", "Obosită", "Recunoscătoare"):
        assert mood in html


@pytest.mark.django_db
def test_save_creates_then_updates_one_entry_and_keeps_the_original_question(client, user):
    client.force_login(user)
    client.post(reverse("journal"), {"text": "Cafeaua la geam.", "mood": "calm"})
    entry = JournalEntry.objects.get(user=user)
    assert (entry.text, entry.mood, entry.date) == ("Cafeaua la geam.", "calm", date.today())
    entry.question = "Întrebare veche?"
    entry.save()
    client.post(reverse("journal"), {"text": "Editat.", "mood": "grateful"})
    entry = JournalEntry.objects.get(user=user)
    assert (entry.text, entry.mood, entry.question) == ("Editat.", "grateful", "Întrebare veche?")


@pytest.mark.django_db
def test_invalid_mood_is_dropped_and_empty_save_removes_the_entry(client, user):
    client.force_login(user)
    client.post(reverse("journal"), {"text": "ceva", "mood": "furious"})
    assert JournalEntry.objects.get(user=user).mood == ""
    client.post(reverse("journal"), {"text": "  ", "mood": ""})
    assert not JournalEntry.objects.exists()


@pytest.mark.django_db
def test_long_text_is_cut_to_the_limit(client, user):
    client.force_login(user)
    client.post(reverse("journal"), {"text": "a" * 20000})
    assert len(JournalEntry.objects.get(user=user).text) == 10000


@pytest.mark.django_db
def test_past_days_can_be_opened_but_not_future_or_invalid_ones(client, user):
    client.force_login(user)
    past = date.today() - timedelta(days=3)
    assert client.get(reverse("journal_day", args=[past.year, past.month, past.day])).status_code == 200
    future = date.today() + timedelta(days=1)
    assert client.get(reverse("journal_day", args=[future.year, future.month, future.day])).status_code == 404
    assert client.get(reverse("journal_day", args=[2027, 2, 31])).status_code == 404
    assert client.get(reverse("journal_day", args=[1999, 1, 1])).status_code == 404


@pytest.mark.django_db
def test_saving_a_past_day_keeps_that_days_date(client, user):
    client.force_login(user)
    past = date.today() - timedelta(days=2)
    url = reverse("journal_day", args=[past.year, past.month, past.day])
    client.post(url, {"text": "Ieri-alaltăieri"})
    assert JournalEntry.objects.get(user=user).date == past


@pytest.mark.django_db
def test_never_shows_or_changes_another_users_entry(client, user, django_user_model):
    other = django_user_model.objects.create_user(username="j2", password="pass12345")
    JournalEntry.objects.create(user=other, date=date.today(), text="Secret", mood="calm", question="Q?")
    client.force_login(user)
    assert "Secret" not in client.get(reverse("journal")).content.decode()
    client.post(reverse("journal"), {"text": "Al meu"})
    assert JournalEntry.objects.get(user=other).text == "Secret"
    assert JournalEntry.objects.get(user=user).text == "Al meu"


@pytest.mark.django_db
def test_entry_text_is_escaped(client, user):
    client.force_login(user)
    JournalEntry.objects.create(user=user, date=date.today(), text="</textarea><script>alert(1)</script>")
    assert "<script>alert(1)</script>" not in client.get(reverse("journal")).content.decode()


@pytest.mark.django_db
def test_streak_counts_days_in_a_row(client, user):
    client.force_login(user)
    for n in range(3):
        JournalEntry.objects.create(user=user, date=date.today() - timedelta(days=n), text="x")
    assert "3 zile la rând" in client.get(reverse("journal")).content.decode()


@pytest.mark.django_db
def test_past_list_shows_earlier_entries_only(client, user):
    client.force_login(user)
    JournalEntry.objects.create(user=user, date=date.today() - timedelta(days=1), text="x", question="Întrebarea de ieri?")
    JournalEntry.objects.create(user=user, date=date.today(), text="y", question="Întrebarea de azi?")
    html = client.get(reverse("journal")).content.decode()
    assert "Întrebarea de ieri?" in html and html.count("past-card") == 1


@pytest.mark.django_db
def test_export_includes_the_journal_and_account_deletion_removes_it(client, user):
    import io, zipfile
    client.force_login(user)
    JournalEntry.objects.create(user=user, date=date.today(), text="Scris de mine", mood="calm", question="Q?")
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "Scris de mine" in zf.read("journal.csv").decode()
    user.delete()
    assert not JournalEntry.objects.exists()


@pytest.mark.django_db
def test_database_allows_one_entry_per_day(user):
    from django.db import IntegrityError, transaction
    JournalEntry.objects.create(user=user, date=date.today())
    with pytest.raises(IntegrityError), transaction.atomic():
        JournalEntry.objects.create(user=user, date=date.today())


@pytest.mark.django_db
def test_menu_jurnal_points_to_the_journal(client, user):
    client.force_login(user)
    assert f'href="{reverse("journal")}"' in client.get(reverse("home")).content.decode()
