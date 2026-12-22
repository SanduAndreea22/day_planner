import io
import zipfile

import pytest
from django.urls import reverse

from planner.models import Recipe, ShoppingItem


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="s1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="s2", password="pass12345")


@pytest.mark.django_db
def test_requires_login(client):
    assert client.get(reverse("shopping")).status_code == 302
    assert client.post(reverse("shopping_add"), {"text": "x"}).status_code == 302


@pytest.mark.django_db
def test_empty_page(client, user):
    client.force_login(user)
    assert "Lista e goală" in client.get(reverse("shopping")).content.decode()


@pytest.mark.django_db
def test_add_validation_and_dedupe(client, user):
    client.force_login(user)
    url = reverse("shopping_add")
    client.post(url, {"text": "  Lapte   de ovăz ", "section": "dairy"})
    client.post(url, {"text": "lapte de ovăz", "section": "dairy"})      # already waiting
    client.post(url, {"text": "  ", "section": "dairy"})
    client.post(url, {"text": "Sare", "section": "nu-exista"})
    assert list(ShoppingItem.objects.values_list("text", "section")) == [("Lapte de ovăz", "dairy"), ("Sare", "other")]
    client.post(url, {"text": "x" * 300})
    assert len(ShoppingItem.objects.latest("id").text) == 80


@pytest.mark.django_db
def test_can_add_again_after_it_was_bought(client, user):
    client.force_login(user)
    ShoppingItem.objects.create(user=user, text="Ouă", bought=True)
    client.post(reverse("shopping_add"), {"text": "ouă"})
    assert ShoppingItem.objects.filter(user=user).count() == 2


@pytest.mark.django_db
def test_sections_in_shop_order_and_bought_at_the_end(client, user):
    client.force_login(user)
    ShoppingItem.objects.create(user=user, text="Detergent", section="home")
    ShoppingItem.objects.create(user=user, text="Roșii", section="veg")
    ShoppingItem.objects.create(user=user, text="Pâine", section="bakery", bought=True)
    r = client.get(reverse("shopping"))
    assert [g["label"] for g in r.context["groups"]] == ["Legume și fructe", "Curățenie și casă"]
    assert [i.text for i in r.context["bought"]] == ["Pâine"]


@pytest.mark.django_db
def test_toggle_delete_and_clear_bought(client, user):
    client.force_login(user)
    a = ShoppingItem.objects.create(user=user, text="a")
    b = ShoppingItem.objects.create(user=user, text="b")
    c = ShoppingItem.objects.create(user=user, text="c")
    client.post(reverse("shopping_item", args=[a.id]), {"action": "toggle"})
    client.post(reverse("shopping_item", args=[b.id]), {"action": "toggle"})
    a.refresh_from_db()
    assert a.bought
    client.post(reverse("shopping_item", args=[b.id]), {"action": "toggle"})
    client.post(reverse("shopping_clear"))
    assert list(ShoppingItem.objects.values_list("text", flat=True)) == ["b", "c"]
    client.post(reverse("shopping_item", args=[c.id]), {"action": "delete"})
    assert list(ShoppingItem.objects.values_list("text", flat=True)) == ["b"]


@pytest.mark.django_db
def test_limit_of_two_hundred(client, user):
    client.force_login(user)
    ShoppingItem.objects.bulk_create([ShoppingItem(user=user, text=f"i{n}") for n in range(200)])
    client.post(reverse("shopping_add"), {"text": "în plus"})
    assert ShoppingItem.objects.filter(user=user).count() == 200


@pytest.mark.django_db
def test_recipe_ingredients_go_on_the_list_without_duplicates(client, user):
    client.force_login(user)
    r = Recipe.objects.create(user=user, name="Clătite", ingredients="Făină\n  Lapte \n\nOuă\n")
    ShoppingItem.objects.create(user=user, text="lapte")
    client.post(reverse("recipe_to_shopping", args=[r.id]))
    assert sorted(ShoppingItem.objects.values_list("text", flat=True)) == ["Făină", "Ouă", "lapte"]
    client.post(reverse("recipe_to_shopping", args=[r.id]))
    assert ShoppingItem.objects.count() == 3
    assert "Adaugă pe lista de cumpărături" in client.get(reverse("recipe", args=[r.id])).content.decode()


@pytest.mark.django_db
def test_recipe_without_ingredients(client, user):
    client.force_login(user)
    r = Recipe.objects.create(user=user, name="Goală")
    client.post(reverse("recipe_to_shopping", args=[r.id]))
    assert not ShoppingItem.objects.exists()
    assert "Adaugă pe lista de cumpărături" not in client.get(reverse("recipe", args=[r.id])).content.decode()


@pytest.mark.django_db
def test_recipe_limit_is_respected(client, user):
    client.force_login(user)
    ShoppingItem.objects.bulk_create([ShoppingItem(user=user, text=f"i{n}") for n in range(199)])
    r = Recipe.objects.create(user=user, name="R", ingredients="unu\ndoi\ntrei")
    client.post(reverse("recipe_to_shopping", args=[r.id]))
    assert ShoppingItem.objects.filter(user=user).count() == 200


@pytest.mark.django_db
def test_another_users_data_is_off_limits(client, user, other):
    item = ShoppingItem.objects.create(user=other, text="Secret")
    r = Recipe.objects.create(user=other, name="R", ingredients="privat")
    client.force_login(user)
    assert client.post(reverse("shopping_item", args=[item.id]), {"action": "delete"}).status_code == 404
    assert client.post(reverse("recipe_to_shopping", args=[r.id])).status_code == 404
    client.post(reverse("shopping_clear"))
    assert ShoppingItem.objects.filter(id=item.id).exists()
    assert "Secret" not in client.get(reverse("shopping")).content.decode()


@pytest.mark.django_db
def test_clear_only_touches_own_bought_items(client, user, other):
    ShoppingItem.objects.create(user=other, text="al ei", bought=True)
    ShoppingItem.objects.create(user=user, text="al meu", bought=True)
    client.force_login(user)
    client.post(reverse("shopping_clear"))
    assert list(ShoppingItem.objects.values_list("text", flat=True)) == ["al ei"]


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    ShoppingItem.objects.create(user=user, text="<script>alert(1)</script>")
    assert "<script>alert(1)</script>" not in client.get(reverse("shopping")).content.decode()


@pytest.mark.django_db
def test_post_only(client, user):
    client.force_login(user)
    i = ShoppingItem.objects.create(user=user, text="a")
    r = Recipe.objects.create(user=user, name="R", ingredients="x")
    for url in (reverse("shopping_add"), reverse("shopping_clear"), reverse("shopping_item", args=[i.id]), reverse("recipe_to_shopping", args=[r.id])):
        assert client.get(url).status_code == 405


@pytest.mark.django_db
def test_search_menu_export_and_account_deletion(client, user):
    client.force_login(user)
    ShoppingItem.objects.create(user=user, text="Detergent rufe", section="home")
    assert "Detergent rufe" in client.get(reverse("search"), {"q": "detergent"}).content.decode()
    assert f'href="{reverse("shopping")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "Detergent rufe" in zf.read("shopping.csv").decode()
    user.delete()
    assert not ShoppingItem.objects.exists()
