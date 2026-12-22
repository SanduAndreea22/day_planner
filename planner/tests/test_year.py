from datetime import date

import pytest
from django.urls import reverse

from planner.models import MonthTheme, YearGoal, YearPlan

THIS = date.today().year


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="y1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="y2", password="pass12345")


@pytest.mark.django_db
def test_requires_login(client):
    assert client.get(reverse("year")).status_code == 302
    assert client.post(reverse("year_of", args=[THIS]), {"action": "year", "word": "x"}).status_code == 302


@pytest.mark.django_db
def test_opens_on_the_current_year_with_a_selector(client, user):
    client.force_login(user)
    response = client.get(reverse("year"))
    assert response.context["year"] == THIS
    html = response.content.decode()
    assert f"‹ {THIS - 1}" in html and f"{THIS + 1} ›" in html


@pytest.mark.django_db
def test_works_for_2028_and_beyond_without_changing_the_code(client, user):
    client.force_login(user)
    response = client.get(reverse("year_of", args=[2028]) if THIS + 3 >= 2028 else reverse("year_of", args=[THIS + 3]))
    assert response.status_code == 200
    assert "Anul tău" in response.content.decode()


@pytest.mark.django_db
def test_years_outside_the_range_are_404(client, user):
    client.force_login(user)
    assert client.get(reverse("year_of", args=[THIS + 4])).status_code == 404
    assert client.get(reverse("year_of", args=[THIS - 6])).status_code == 404
    assert client.post(reverse("year_of", args=[1900]), {"action": "year", "word": "x"}).status_code == 404
    assert client.get(reverse("year_of", args=[THIS - 5])).status_code == 200


@pytest.mark.django_db
def test_word_and_feeling_are_saved_cleaned_cut_and_kept_per_year(client, user):
    client.force_login(user)
    client.post(reverse("year_of", args=[THIS]), {"action": "year", "word": "  Blândețe  ", "feeling": "x" * 500})
    client.post(reverse("year_of", args=[THIS + 1]), {"action": "year", "word": "Curaj"})
    plan = YearPlan.objects.get(user=user, year=THIS)
    assert plan.word == "Blândețe" and len(plan.feeling) == 160
    assert YearPlan.objects.get(user=user, year=THIS + 1).word == "Curaj"
    assert YearPlan.objects.filter(user=user).count() == 2
    client.post(reverse("year_of", args=[THIS]), {"action": "year", "word": "Altul"})      # saving again updates, no duplicate
    assert YearPlan.objects.filter(user=user, year=THIS).count() == 1


@pytest.mark.django_db
def test_month_themes_save_update_and_clear(client, user):
    client.force_login(user)
    url = reverse("year_of", args=[THIS])
    client.post(url, {"action": "months", "m1": "Odihnă", "m2": "  Mișcare ", "m12": "Recapitulare"})
    assert dict(MonthTheme.objects.filter(user=user, year=THIS).values_list("month", "theme")) == {1: "Odihnă", 2: "Mișcare", 12: "Recapitulare"}
    client.post(url, {"action": "months", "m1": "Altceva", "m2": ""})
    assert dict(MonthTheme.objects.filter(user=user, year=THIS).values_list("month", "theme")) == {1: "Altceva"}


@pytest.mark.django_db
def test_goals_add_toggle_delete_and_limit(client, user):
    client.force_login(user)
    url = reverse("year_of", args=[THIS])
    client.post(url, {"action": "goal_add", "text": "  Citesc 12 cărți "})
    client.post(url, {"action": "goal_add", "text": "   "})
    goal = YearGoal.objects.get()
    assert goal.text == "Citesc 12 cărți" and goal.year == THIS
    client.post(reverse("year_goal", args=[goal.id]), {"action": "toggle"})
    goal.refresh_from_db()
    assert goal.done
    assert "1 din 1" in client.get(url).content.decode()
    for n in range(20):
        client.post(url, {"action": "goal_add", "text": f"g{n}"})
    assert YearGoal.objects.filter(user=user, year=THIS).count() == 12
    client.post(reverse("year_goal", args=[goal.id]), {"action": "delete"})
    assert not YearGoal.objects.filter(id=goal.id).exists()


@pytest.mark.django_db
def test_goals_belong_to_their_year(client, user):
    client.force_login(user)
    YearGoal.objects.create(user=user, year=THIS + 1, text="Anul viitor")
    assert "Anul viitor" not in client.get(reverse("year_of", args=[THIS])).content.decode()
    assert "Anul viitor" in client.get(reverse("year_of", args=[THIS + 1])).content.decode()


@pytest.mark.django_db
def test_review_is_for_the_current_or_past_years_only(client, user):
    client.force_login(user)
    assert "Ce a mers bine" in client.get(reverse("year_of", args=[THIS])).content.decode()
    assert "Ce a mers bine" not in client.get(reverse("year_of", args=[THIS + 1])).content.decode()
    client.post(reverse("year_of", args=[THIS + 1]), {"action": "review", "review_well": "prea devreme"})
    assert not YearPlan.objects.filter(user=user, year=THIS + 1).exists()
    client.post(reverse("year_of", args=[THIS]), {"action": "review", "review_well": "  Am început  ", "review_leave": "x" * 5000})
    plan = YearPlan.objects.get(user=user, year=THIS)
    assert plan.review_well == "Am început" and len(plan.review_leave) == 2000


@pytest.mark.django_db
def test_another_users_data_is_never_shown_or_changed(client, user, other):
    YearPlan.objects.create(user=other, year=THIS, word="Secret", review_well="privat")
    MonthTheme.objects.create(user=other, year=THIS, month=3, theme="temă privată")
    goal = YearGoal.objects.create(user=other, year=THIS, text="obiectiv privat")
    client.force_login(user)
    html = client.get(reverse("year")).content.decode()
    for text in ("Secret", "privat", "temă privată", "obiectiv privat"):
        assert text not in html
    assert client.post(reverse("year_goal", args=[goal.id]), {"action": "delete"}).status_code == 404
    client.post(reverse("year_of", args=[THIS]), {"action": "year", "word": "Al meu"})
    assert YearPlan.objects.get(user=other, year=THIS).word == "Secret"


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    YearPlan.objects.create(user=user, year=THIS, word="<script>alert(1)</script>", review_well="</textarea><script>alert(2)</script>")
    MonthTheme.objects.create(user=user, year=THIS, month=1, theme='"><script>alert(3)</script>')
    YearGoal.objects.create(user=user, year=THIS, text="<script>alert(4)</script>")
    html = client.get(reverse("year")).content.decode()
    for n in "1234":
        assert f"<script>alert({n})</script>" not in html


@pytest.mark.django_db
def test_goal_action_is_post_only(client, user):
    client.force_login(user)
    goal = YearGoal.objects.create(user=user, year=THIS, text="x")
    assert client.get(reverse("year_goal", args=[goal.id])).status_code == 405


@pytest.mark.django_db
def test_menu_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    YearPlan.objects.create(user=user, year=THIS, word="Blândețe")
    MonthTheme.objects.create(user=user, year=THIS, month=4, theme="Aer curat")
    YearGoal.objects.create(user=user, year=THIS, text="Merg la munte")
    assert f'href="{reverse("year")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "Blândețe" in zf.read("year_plans.csv").decode()
    assert "Aer curat" in zf.read("year_month_themes.csv").decode()
    assert "Merg la munte" in zf.read("year_goals.csv").decode()
    user.delete()
    assert not (YearPlan.objects.exists() or MonthTheme.objects.exists() or YearGoal.objects.exists())
