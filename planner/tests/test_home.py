from datetime import date, time

import pytest
from django.urls import reverse

from planner.models import Day, Habit, HabitLog, TimeBlock
from planner.ro import date_ro, greeting
from planner.views import MOOD_CHECKINS


@pytest.mark.django_db
def test_guest_home_renders_landing_in_romanian(client):
    response = client.get(reverse("home"))
    assert response.status_code == 200
    html = response.content.decode()
    assert '<html lang="ro">' in html
    assert "Ziua ta, <em>în ordine</em>, cu blândețe." in html
    assert reverse("register") in html
    assert reverse("privacy_policy") in html


@pytest.mark.django_db
def test_landing_shows_placeholders_until_the_offer_is_configured(client, settings):
    settings.ZORI_PRICE_YEAR = ""
    settings.ZORI_PRICE_MONTH = ""
    settings.ZORI_REFUND_DAYS = ""
    html = client.get(reverse("home")).content.decode()
    assert "[PREȚ] lei" in html
    assert "[NUMĂR] zile" in html


@pytest.mark.django_db
def test_landing_promises_the_free_trial_the_app_really_gives(client, settings):
    settings.TRIAL_DAYS = 21
    html = client.get(reverse("home")).content.decode()
    assert "21 de zile gratis, fără card" in html
    assert "Fără reclame · Fără conectare la bancă · Datele tale, descărcabile oricând" in html


@pytest.mark.django_db
def test_landing_shows_real_screens_with_descriptions(client):
    from django.contrib.staticfiles import finders
    html = client.get(reverse("home")).content.decode()
    for name in ("azi", "sapt", "luna"):
        assert finders.find(f"planner/img/zori-{name}.webp"), name
        assert f"zori-{name}" in html
    assert html.count("<figure") == 3
    assert "Ecrane reale din aplicație, cu date de exemplu." in html
    assert "alt=\"Ecranul Azi din Zori" in html


@pytest.mark.django_db
def test_landing_hero_card_can_be_ticked_without_any_script(client):
    html = client.get(reverse("home")).content.decode()
    assert html.count('type="checkbox" class="demo-input"') == 3
    assert "Fără presiune, fără scoruri." in html
    assert "mailto:" in html.split('id="intrebari"')[1]


@pytest.mark.django_db
def test_landing_never_invents_a_note_or_a_testimonial(client, settings):
    settings.ZORI_FOUNDER_NOTE = ""
    settings.ZORI_QUOTE = ""
    html = client.get(reverse("home")).content.decode()
    assert 'id="de-ce"' not in html and "why-quote" not in html


@pytest.mark.django_db
def test_landing_shows_the_note_and_the_quote_once_they_are_set_and_escapes_them(client, settings):
    settings.ZORI_FOUNDER_NOTE = "Am făcut Zori pentru mine.<script>alert(1)</script>"
    settings.ZORI_QUOTE = "Mi-a prins bine."
    settings.ZORI_QUOTE_BY = "Maria"
    html = client.get(reverse("home")).content.decode()
    assert 'id="de-ce"' in html and "Am făcut Zori pentru mine." in html
    assert "<script>alert(1)</script>" not in html
    assert "Mi-a prins bine." in html and "Maria" in html


@pytest.mark.django_db
def test_landing_uses_one_call_to_action(client):
    html = client.get(reverse("home")).content.decode()
    assert html.count("Încep gratuit") >= 3
    for old in ("Vreau plannerul", "Încep lunar", "Încep acum"):
        assert old not in html


@pytest.mark.django_db
def test_landing_shows_the_configured_offer(client, settings):
    settings.ZORI_PRICE_YEAR = "149"
    settings.ZORI_PRICE_MONTH = "19"
    settings.ZORI_REFUND_DAYS = "14"
    html = client.get(reverse("home")).content.decode()
    assert "149 lei" in html and "19 lei" in html and "14 zile" in html
    assert "[PREȚ]" not in html and "[NUMĂR]" not in html


@pytest.mark.django_db
def test_signed_in_home_is_azi_with_todays_habits_and_schedule(client, django_user_model):
    user = django_user_model.objects.create_user(username="u1", password="pass12345", first_name="Ana")
    skincare = Habit.objects.create(user=user, name="Skincare de dimineață")
    Habit.objects.create(user=user, name="8 pahare cu apă")
    HabitLog.objects.create(habit=skincare, date=date.today())
    day = Day.objects.create(user=user, date=date.today())
    TimeBlock.objects.create(day=day, title="Pilates", start_time=time(8, 0), end_time=time(9, 0))
    client.force_login(user)

    response = client.get(reverse("home"))
    html = response.content.decode()
    assert response.status_code == 200
    assert "Ana" in html
    assert "Obiceiurile de azi" in html and "1 din 2" in html
    assert "Skincare de dimineață" in html and "8 pahare cu apă" in html
    assert "Programul zilei" in html and "08:00" in html and "Pilates" in html
    assert reverse("brain_dump") in html
    assert response.context["day_complete"] is False


@pytest.mark.django_db
def test_azi_without_habits_invites_to_add_one(client, django_user_model):
    user = django_user_model.objects.create_user(username="u2", password="pass12345")
    client.force_login(user)
    html = client.get(reverse("home")).content.decode()
    assert "Încă n-ai niciun obicei" in html
    assert "Nimic programat pentru azi." in html


@pytest.mark.django_db
def test_day_is_complete_when_every_habit_is_ticked(client, django_user_model):
    user = django_user_model.objects.create_user(username="u3", password="pass12345")
    habits = [Habit.objects.create(user=user, name=n) for n in ("A", "B")]
    for habit in habits:
        HabitLog.objects.create(habit=habit, date=date.today())
    client.force_login(user)
    response = client.get(reverse("home"))
    assert response.context["day_complete"] is True
    assert "Ai avut grijă de tine azi." in response.content.decode()


@pytest.mark.django_db
def test_ticking_a_habit_on_azi_comes_back_to_azi(client, django_user_model):
    user = django_user_model.objects.create_user(username="u4", password="pass12345")
    habit = Habit.objects.create(user=user, name="Apă")
    client.force_login(user)
    response = client.post(reverse("toggle_habit", args=[habit.id]), {"next": "home"})
    assert response.status_code == 302 and response.url == reverse("home")
    assert HabitLog.objects.filter(habit=habit, date=date.today()).exists()
    # Without the hint it still goes back to the habits page, as before.
    response = client.post(reverse("toggle_habit", args=[habit.id]))
    assert response.url == reverse("habits")


@pytest.mark.django_db
def test_azi_never_shows_another_users_habits_or_schedule(client, django_user_model):
    user = django_user_model.objects.create_user(username="u5", password="pass12345")
    other = django_user_model.objects.create_user(username="u6", password="pass12345")
    Habit.objects.create(user=other, name="Obicei secret")
    other_day = Day.objects.create(user=other, date=date.today())
    TimeBlock.objects.create(day=other_day, title="Întâlnire secretă", start_time=time(10, 0), end_time=time(11, 0))
    client.force_login(user)
    html = client.get(reverse("home")).content.decode()
    assert "Obicei secret" not in html and "Întâlnire secretă" not in html


def test_romanian_date_and_greeting():
    assert date_ro(date(2027, 1, 5)) == "marți, 5 ianuarie"
    assert date_ro(date(2027, 3, 7)) == "duminică, 7 martie"
    assert greeting(8) == "Bună dimineața"
    assert greeting(14) == "Bună ziua"
    assert greeting(20) == "Bună seara"


@pytest.mark.django_db
def test_every_checkin_maps_to_a_valid_mood():
    valid = dict(Day.MOOD_CHOICES)
    assert {m["value"] for m in MOOD_CHECKINS} <= set(valid)
    assert len(MOOD_CHECKINS) == 5



@pytest.mark.django_db
def test_menu_is_grouped_and_every_page_is_still_linked(client, django_user_model):
    user = django_user_model.objects.create_user(username="menu", password="pass12345")
    client.force_login(user)
    html = client.get(reverse("home")).content.decode()
    groups = ["Planificare", "Viața ta", "Scris", "Privire de ansamblu", "Contul tău"]
    positions = [html.index(f'<span class="nav-group">{g}</span>') for g in groups]
    assert positions == sorted(positions)
    for name in ("habits", "routines", "goals", "challenges", "projects", "bucket", "meals", "workouts", "trips", "home_care", "shopping", "people", "money",
                 "courses", "library", "notes", "brain_dump", "journal", "week", "year", "search"):
        assert f'href="{reverse(name)}"' in html, name
    # each link sits under its own group heading
    assert positions[0] < html.index(f'href="{reverse("goals")}" class="nav-item"') < positions[1]
    assert positions[1] < html.index(f'href="{reverse("trips")}" class="nav-item"') < positions[2]
    assert positions[2] < html.index(f'href="{reverse("journal")}" class="nav-item"') < positions[3]


@pytest.mark.django_db
def test_azi_sun_follows_the_habits_ticked_today(client, django_user_model):
    from planner.models import Habit, HabitLog
    user = django_user_model.objects.create_user("sun", email="sun@example.com", password="pw-12345-pw")
    client.force_login(user)
    assert 'class="sunrise' not in client.get(reverse("home")).content.decode()   # no habits, no sun
    a = Habit.objects.create(user=user, name="Apă")
    b = Habit.objects.create(user=user, name="Citit")
    html = client.get(reverse("home")).content.decode()
    assert 'data-p="0"' in html and "0 din 2 obiceiuri bifate" in html
    HabitLog.objects.create(habit=a, date=date.today(), count=1)
    html = client.get(reverse("home")).content.decode()
    assert 'data-p="50"' in html and "sunrise full" not in html
    HabitLog.objects.create(habit=b, date=date.today(), count=1)
    html = client.get(reverse("home")).content.decode()
    assert 'data-p="100"' in html and "sunrise full" in html and "Zi <em>completă</em>" in html
