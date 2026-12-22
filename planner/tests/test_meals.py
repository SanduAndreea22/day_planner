from datetime import date, timedelta

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from planner.models import MealEntry, Recipe

TODAY = date.today()


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="m1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="m2", password="pass12345")


def recipe(user, name="Clătite", **kw):
    return Recipe.objects.create(user=user, name=name, **kw)


@pytest.mark.django_db
def test_requires_login(client):
    for name in ("meals", "recipes", "recipe_new"):
        assert client.get(reverse(name)).status_code == 302
    assert client.post(reverse("meal_day"), {"date": TODAY.isoformat()}).status_code == 302


@pytest.mark.django_db
def test_empty_states(client, user):
    client.force_login(user)
    assert "Încă nu ai rețete salvate" in client.get(reverse("meals")).content.decode()
    assert "Încă nu ai nicio rețetă" in client.get(reverse("recipes")).content.decode()


@pytest.mark.django_db
def test_create_recipe_cleans_the_fields(client, user):
    client.force_login(user)
    response = client.post(reverse("recipe_new"), {"name": "  Clătite   cu brânză ", "tag": "breakfast", "minutes": "30", "servings": "4",
                                                    "ingredients": " 2 ouă \n\n  250 g făină  \n", "steps": "  Amestecă.\nPrăjește.  "})
    r = Recipe.objects.get()
    assert response.url == reverse("recipe", args=[r.id])
    assert (r.name, r.tag, r.minutes, r.servings) == ("Clătite cu brânză", "breakfast", 30, 4)
    assert r.ingredients == "2 ouă\n250 g făină" and r.steps == "Amestecă.\nPrăjește."
    html = client.get(response.url).content.decode()
    assert "<li>250 g făină</li>" in html and "Prăjește." in html


@pytest.mark.django_db
def test_recipe_validation_and_limits(client, user):
    client.force_login(user)
    url = reverse("recipe_new")
    for bad in ({"name": " "}, {"name": "x", "tag": "nope"}, {"name": "x", "minutes": "abc"}, {"name": "x", "minutes": "0"},
                {"name": "x", "minutes": "2000"}, {"name": "x", "servings": "99"}):
        client.post(url, bad)
    assert not Recipe.objects.exists()
    client.post(url, {"name": "n" * 300, "ingredients": "i" * 5000, "steps": "s" * 9000})
    r = Recipe.objects.get()
    assert len(r.name) == 80 and len(r.ingredients) <= 2000 and len(r.steps) == 4000
    Recipe.objects.bulk_create([Recipe(user=user, name=f"r{n}") for n in range(199)])
    client.post(url, {"name": "în plus"})
    assert Recipe.objects.filter(user=user).count() == 200


@pytest.mark.django_db
def test_recipe_list_filter_and_search(client, user):
    client.force_login(user)
    recipe(user, "Supă", tag="lunch", ingredients="morcovi\ncartofi")
    recipe(user, "Tort", tag="dessert")
    assert [r.name for r in client.get(reverse("recipes"), {"tip": "dessert"}).context["recipes"]] == ["Tort"]
    assert len(client.get(reverse("recipes"), {"tip": "ceva"}).context["recipes"]) == 2
    assert "Supă" in client.get(reverse("search"), {"q": "cartofi"}).content.decode()


@pytest.mark.django_db
def test_edit_recipe(client, user):
    client.force_login(user)
    r = recipe(user)
    client.post(reverse("recipe_edit", args=[r.id]), {"name": "Nou", "tag": "dinner", "ingredients": "a", "steps": "b"})
    r.refresh_from_db()
    assert (r.name, r.tag) == ("Nou", "dinner")
    client.post(reverse("recipe_edit", args=[r.id]), {"name": " "})
    r.refresh_from_db()
    assert r.name == "Nou"


@pytest.mark.django_db
def test_plan_a_day_with_a_recipe_and_free_text(client, user):
    client.force_login(user)
    r = recipe(user)
    response = client.post(reverse("meal_day"), {"date": TODAY.isoformat(), "recipe_breakfast": str(r.id), "text_lunch": "  salată   mare ", "text_dinner": ""})
    assert response.status_code == 302
    entries = {e.slot: e for e in MealEntry.objects.filter(user=user)}
    assert set(entries) == {"breakfast", "lunch"}
    assert entries["breakfast"].recipe == r and entries["lunch"].text == "salată mare"
    html = client.get(reverse("meals")).content.decode()
    assert "salată mare" in html and "selected" in html


@pytest.mark.django_db
def test_saving_again_updates_and_clearing_removes(client, user):
    client.force_login(user)
    r = recipe(user)
    client.post(reverse("meal_day"), {"date": TODAY.isoformat(), "recipe_lunch": str(r.id)})
    client.post(reverse("meal_day"), {"date": TODAY.isoformat(), "text_lunch": "restaurant"})
    entry = MealEntry.objects.get()
    assert entry.recipe is None and entry.text == "restaurant"
    client.post(reverse("meal_day"), {"date": TODAY.isoformat()})
    assert not MealEntry.objects.exists()


@pytest.mark.django_db
def test_cannot_plan_with_another_users_recipe(client, user, other):
    theirs = recipe(other, "Secretă")
    client.force_login(user)
    client.post(reverse("meal_day"), {"date": TODAY.isoformat(), "recipe_lunch": str(theirs.id)})
    assert not MealEntry.objects.exists()


@pytest.mark.django_db
def test_bad_dates_are_refused(client, user):
    client.force_login(user)
    assert client.post(reverse("meal_day"), {"date": "ieri", "text_lunch": "x"}).status_code == 404
    far = (TODAY + timedelta(days=2000)).isoformat()
    assert client.post(reverse("meal_day"), {"date": far, "text_lunch": "x"}).status_code == 404
    assert not MealEntry.objects.exists()


@pytest.mark.django_db
def test_week_navigation(client, user):
    client.force_login(user)
    response = client.get(reverse("meals"))
    assert response.context["is_this_week"] and len(response.context["columns"]) == 7
    nxt = response.context["next_week"]
    assert client.get(reverse("meals_week", args=[nxt.year, nxt.month, nxt.day])).status_code == 200
    assert client.get(reverse("meals_week", args=[2999, 1, 1])).status_code == 404
    assert client.get(reverse("meals_week", args=[2026, 2, 31])).status_code == 404


@pytest.mark.django_db
def test_deleting_a_recipe_keeps_its_name_in_planned_meals(client, user):
    client.force_login(user)
    r = recipe(user, "Lasagna")
    MealEntry.objects.create(user=user, date=TODAY, slot="dinner", recipe=r)
    client.post(reverse("recipe_edit", args=[r.id]), {"action": "delete"})
    assert not Recipe.objects.exists()
    entry = MealEntry.objects.get()
    assert entry.recipe is None and entry.text == "Lasagna" and entry.label == "Lasagna"
    assert "Lasagna" in client.get(reverse("meals")).content.decode()


@pytest.mark.django_db
def test_database_allows_one_entry_per_slot(user):
    MealEntry.objects.create(user=user, date=TODAY, slot="lunch", text="a")
    with pytest.raises(IntegrityError), transaction.atomic():
        MealEntry.objects.create(user=user, date=TODAY, slot="lunch", text="b")


@pytest.mark.django_db
def test_another_users_data_is_off_limits(client, user, other):
    r = recipe(other, "Secretă", ingredients="privat")
    MealEntry.objects.create(user=other, date=TODAY, slot="lunch", text="prânz privat")
    client.force_login(user)
    assert client.get(reverse("recipe", args=[r.id])).status_code == 404
    assert client.get(reverse("recipe_edit", args=[r.id])).status_code == 404
    assert client.post(reverse("recipe_edit", args=[r.id]), {"action": "delete"}).status_code == 404
    html = client.get(reverse("meals")).content.decode() + client.get(reverse("recipes")).content.decode()
    assert "Secretă" not in html and "prânz privat" not in html
    assert Recipe.objects.filter(id=r.id).exists()
    client.post(reverse("meal_day"), {"date": TODAY.isoformat()})                  # saving an empty day must not touch her entries
    assert MealEntry.objects.filter(user=other).count() == 1


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    r = recipe(user, "<script>alert(1)</script>", ingredients="<script>alert(2)</script>", steps="<script>alert(3)</script>")
    MealEntry.objects.create(user=user, date=TODAY, slot="lunch", text="<script>alert(4)</script>")
    for url in (reverse("meals"), reverse("recipes"), reverse("recipe", args=[r.id]), reverse("recipe_edit", args=[r.id])):
        html = client.get(url).content.decode()
        for n in "1234":
            assert f"<script>alert({n})</script>" not in html


@pytest.mark.django_db
def test_menu_export_and_account_deletion(client, user):
    import io, zipfile
    client.force_login(user)
    r = recipe(user, "Supă de legume", ingredients="morcov\nțelină")
    MealEntry.objects.create(user=user, date=TODAY, slot="lunch", recipe=r)
    assert f'href="{reverse("meals")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "morcov | țelină" in zf.read("recipes.csv").decode()
    assert "Supă de legume" in zf.read("meals.csv").decode()
    user.delete()
    assert not (Recipe.objects.exists() or MealEntry.objects.exists())
