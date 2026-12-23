import importlib

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.urls import reverse

from planner.forms import RegisterForm

User = get_user_model()
migration = importlib.import_module("planner.migrations.0050_unique_email")

PASSWORD = "Zq9!vLmPw2x"


@pytest.mark.django_db
def test_the_database_refuses_a_second_account_with_the_same_email_in_any_letter_case():
    User.objects.create_user("a", email="ana@example.com", password=PASSWORD)
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create_user("b", email="Ana@Example.com", password=PASSWORD)
    assert User.objects.filter(email__iexact="ana@example.com").count() == 1


@pytest.mark.django_db
def test_accounts_without_an_email_are_still_allowed_side_by_side():
    User.objects.create_user("x1", email="", password=PASSWORD)
    User.objects.create_user("x2", email="", password=PASSWORD)
    assert User.objects.filter(email="").count() == 2


@pytest.mark.django_db
def test_two_sign_ups_at_the_same_moment_make_one_account_and_the_loser_is_told(client, monkeypatch):
    # Simulate the race: both requests passed the "is it taken?" check before either saved.
    monkeypatch.setattr(RegisterForm, "clean_email", lambda self: self.cleaned_data["email"].lower())
    data = {"email": "race@example.com", "password1": PASSWORD, "password2": PASSWORD}
    first = client.post(reverse("register"), data)
    assert first.status_code == 302
    client.logout()
    second = client.post(reverse("register"), data)
    assert second.status_code == 200
    assert "Există deja un cont cu acest email" in second.content.decode()
    assert User.objects.filter(email="race@example.com").count() == 1
    assert not second.wsgi_request.user.is_authenticated


@pytest.mark.django_db
def test_sign_up_also_refuses_an_address_that_differs_only_in_case(client):
    User.objects.create_user("c", email="Mixed@Example.com", password=PASSWORD)   # e.g. made in the admin
    r = client.post(reverse("register"), {"email": "mixed@example.com", "password1": PASSWORD, "password2": PASSWORD})
    assert r.status_code == 200 and "Există deja un cont" in r.content.decode()


@pytest.mark.django_db
def test_signing_in_finds_the_account_whatever_the_letter_case(client):
    User.objects.create_user("d", email="Mixed@Example.com", password=PASSWORD)
    r = client.post(reverse("login"), {"email": "MIXED@example.com", "password": PASSWORD})
    assert r.status_code == 302


@pytest.mark.django_db
def test_unknown_email_and_wrong_password_give_the_same_message(client):
    User.objects.create_user("e", email="real@example.com", password=PASSWORD)
    unknown = client.post(reverse("login"), {"email": "nobody@example.com", "password": PASSWORD}).content.decode()
    wrong = client.post(reverse("login"), {"email": "real@example.com", "password": "nope-nope-1"}).content.decode()
    assert "Email sau parolă greșită." in unknown and "Email sau parolă greșită." in wrong


def test_migration_finds_shared_addresses_ignoring_case_and_blanks():
    rows = [(1, "a@x.com"), (2, "A@X.com"), (3, "b@x.com"), (4, ""), (5, ""), (6, "c@x.com"), (7, "c@x.com"), (8, "c@x.com")]
    assert migration.find_duplicates(rows) == {"a@x.com": [1, 2], "c@x.com": [6, 7, 8]}
    assert migration.find_duplicates([(1, "a@x.com"), (2, "b@x.com")]) == {}
