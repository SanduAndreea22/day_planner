from datetime import date

import pytest
from django.core.cache import cache
from django.urls import reverse

from planner.models import Habit, HabitLog, JournalEntry, SleepLog


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
def test_the_too_many_attempts_message_is_in_romanian(client):
    for _ in range(12):
        client.post(reverse("register"), {"email": "x@example.com", "password1": "a", "password2": "b"})
    html = client.get(reverse("register")).content.decode()
    assert "Prea multe încercări" in html and "Too many attempts" not in html


@pytest.mark.django_db
def test_moods_and_sleep_feelings_do_not_assume_a_gender():
    labels = [label for _, label in JournalEntry.MOOD_CHOICES] + [label for _, label in SleepLog.RESTED_CHOICES]
    for word in ("Liniștită", "Energică", "Obosită", "Recunoscătoare", "odihnită", "Epuizată"):
        assert not any(word.lower() in label.lower() for label in labels), word


@pytest.mark.django_db
def test_every_page_keeps_the_scroll_position_after_a_post(client, django_user_model):
    user = django_user_model.objects.create_user("sc", email="sc@example.com", password="pw-12345-pw")
    client.force_login(user)
    assert "zori-scroll" in client.get(reverse("habits")).content.decode()


@pytest.mark.django_db
def test_the_sun_explains_itself_only_until_the_first_habit_is_ticked(client, django_user_model):
    user = django_user_model.objects.create_user("su", email="su@example.com", password="pw-12345-pw")
    client.force_login(user)
    habit = Habit.objects.create(user=user, name="Apă")
    assert "Soarele răsare când bifezi primul obicei." in client.get(reverse("home")).content.decode()
    HabitLog.objects.create(habit=habit, date=date.today(), count=1)
    assert "Soarele răsare când bifezi" not in client.get(reverse("home")).content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["home", "login", "register", "guide", "privacy_policy", "terms"])
def test_public_pages_use_romanian_names(client, name):
    import re
    raw = client.get(reverse(name)).content.decode()
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    html = re.sub(r"<[^>]+>", " ", raw).lower()          # visible text only, not class names or URLs
    for word in ("brain dump", "bucket list", "feedback", "streak", "task-uri", "plannerul"):
        assert word not in html, (name, word)


@pytest.mark.django_db
def test_signed_in_menu_uses_romanian_names(client, django_user_model):
    user = django_user_model.objects.create_user("ro", email="ro@example.com", password="pw-12345-pw")
    client.force_login(user)
    html = client.get(reverse("habits")).content.decode()
    for old in ("Brain dump", "Bucket list", ">Feedback<", "Spune-ne ce crezi"):
        assert old not in html, old
    for new in ("Gânduri", "Lista de vise", "Părerea ta"):
        assert new in html, new


@pytest.mark.django_db
def test_contact_email_comes_from_one_setting(client, settings):
    settings.CONTACT_EMAIL = "contact@zori.example"
    for name in ("home", "login", "privacy_policy", "terms"):
        html = client.get(reverse(name)).content.decode()
        assert "contact@zori.example" in html, name
        assert "lexu22deea" not in html, name


@pytest.mark.django_db
def test_saving_day_color_mood_and_journal_confirm_in_romanian():
    from pathlib import Path
    src = Path("planner/views.py").read_text(encoding="utf-8")
    for english in ("Saved: ", "Subscribing isn", "End time must"):
        assert english not in src
    assert "End time must" not in Path("planner/models.py").read_text(encoding="utf-8")


@pytest.mark.django_db
@pytest.mark.parametrize("days, expected", [(30, "mai ai 30 de zile"), (12, "mai ai 12 zile"), (1, "mai ai 1 zi")])
def test_trial_days_use_de_from_twenty_up(client, django_user_model, days, expected):
    from datetime import timedelta
    from django.utils import timezone
    from planner.models import Subscription
    user = django_user_model.objects.create_user("tr", email="tr@example.com", password="pw-12345-pw")
    now = timezone.now()
    Subscription.objects.create(user=user, status=Subscription.Status.TRIALING, trial_started_at=now,
                                trial_ends_at=now + timedelta(days=days - 1, hours=12))
    client.force_login(user)
    html = client.get(reverse("subscription")).content.decode()
    assert expected in html and "până pe" not in html


@pytest.mark.django_db
@pytest.mark.parametrize("name", ["home", "login", "register", "guide", "privacy_policy", "terms"])
def test_tab_titles_name_zori_once(client, name):
    import re
    title = re.search(r"<title>(.*?)</title>", client.get(reverse(name)).content.decode(), re.S).group(1)
    assert title.count("Zori") == 1, title


@pytest.mark.django_db
def test_visitor_header_footer_and_register_page(client):
    html = client.get(reverse("home")).content.decode()
    assert 'class="nav-item nav-cta"' in html                       # sign-up button in the desktop header too
    assert reverse("login") in html.split("<footer>")[1] and "mailto:" in html.split("<footer>")[1]
    for name in ("register", "login"):                              # no second sign-up button on these pages
        page = client.get(reverse(name)).content.decode()
        assert "nav-cta" not in page and "nav-mobile-cta" not in page
    assert "30 de zile gratis, fără card" in client.get(reverse("register")).content.decode()


@pytest.mark.django_db
def test_guide_names_pages_as_links_only_for_people_who_can_open_them(client, django_user_model):
    visitor = client.get(reverse("guide")).content.decode()
    assert reverse("habits") not in visitor and 'class="pagename">Obiceiuri' in visitor
    assert reverse("register") in visitor                           # ends with a way to start
    user = django_user_model.objects.create_user("gl", email="gl@example.com", password="pw-12345-pw")
    client.force_login(user)
    member = client.get(reverse("guide")).content.decode()
    assert f'href="{reverse("habits")}"' in member and reverse("feedback") in member


@pytest.mark.django_db
def test_terms_state_the_trial_length_and_the_demo_date_is_today(client):
    from planner.ro import date_ro
    assert "de 30 de zile" in client.get(reverse("terms")).content.decode()
    assert date_ro(date.today()).split(",")[-1].strip().split()[-1] in client.get(reverse("home")).content.decode()
