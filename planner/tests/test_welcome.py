import pytest
from django.urls import reverse

from planner.models import Habit, Routine, UserProfile
from planner.views import MAX_HABITS


@pytest.fixture
def newcomer(client, django_user_model):
    user = django_user_model.objects.create_user("new", email="new@example.com", password="pw-12345-pw")
    UserProfile.objects.update_or_create(user=user, defaults={"welcome_done": False})
    client.force_login(user)
    return user


@pytest.mark.django_db
def test_new_sign_up_goes_through_the_welcome_page_and_home_waits(client, newcomer):
    assert client.get(reverse("home")).url == reverse("welcome")
    html = client.get(reverse("welcome")).content.decode()
    assert "Bun venit în <em>Zori</em>" in html and "Sar peste, încep de la zero" in html


@pytest.mark.django_db
def test_existing_accounts_never_see_it(client, django_user_model):
    user = django_user_model.objects.create_user("old", email="old@example.com", password="pw-12345-pw")
    client.force_login(user)                       # no flag set: default is "done"
    assert client.get(reverse("home")).status_code == 200
    assert client.get(reverse("welcome")).url == reverse("home")


@pytest.mark.django_db
def test_choices_become_habits_a_routine_and_a_name_and_nothing_else(client, newcomer):
    r = client.post(reverse("welcome"), {"vreau": ["grija", "citit"], "dimineata": "calma", "nume": "  Ana   Maria "})
    assert r.url == reverse("home")
    names = set(Habit.objects.filter(user=newcomer).values_list("name", flat=True))
    assert names == {"8 pahare cu apă", "O plimbare de 20 de minute", "10 minute doar pentru mine", "10 pagini citite"}
    routine = Routine.objects.get(user=newcomer)
    assert routine.name == "Dimineața" and routine.steps.count() == 3
    profile = UserProfile.objects.get(user=newcomer)
    assert profile.nickname == "Ana Maria" and profile.welcome_done
    assert client.get(reverse("home")).status_code == 200


@pytest.mark.django_db
def test_skip_creates_nothing_and_does_not_ask_again(client, newcomer):
    r = client.post(reverse("welcome"), {"action": "skip", "vreau": ["grija"], "dimineata": "calma"})
    assert r.url == reverse("home")
    assert not Habit.objects.filter(user=newcomer).exists() and not Routine.objects.filter(user=newcomer).exists()
    assert client.get(reverse("welcome")).url == reverse("home")


@pytest.mark.django_db
def test_unknown_choices_are_ignored_and_a_second_post_adds_nothing(client, newcomer):
    client.post(reverse("welcome"), {"vreau": ["nu-exista", "<script>"], "dimineata": "ceva", "nume": "x" * 200})
    assert not Habit.objects.filter(user=newcomer).exists() and not Routine.objects.filter(user=newcomer).exists()
    assert len(UserProfile.objects.get(user=newcomer).nickname) == 50
    client.post(reverse("welcome"), {"vreau": ["citit"]})          # already done: redirected, nothing created
    assert not Habit.objects.filter(user=newcomer).exists()


@pytest.mark.django_db
def test_it_respects_the_habit_limit_and_never_duplicates(client, newcomer):
    for i in range(MAX_HABITS - 1):
        Habit.objects.create(user=newcomer, name=f"Al meu {i}")
    Habit.objects.create(user=newcomer, name="10 pagini citite")
    client.post(reverse("welcome"), {"vreau": ["grija", "citit"]})
    assert Habit.objects.filter(user=newcomer, archived=False).count() == MAX_HABITS
    assert Habit.objects.filter(user=newcomer, name="10 pagini citite").count() == 1


@pytest.mark.django_db
def test_one_person_finishing_does_not_change_another_account(client, newcomer, django_user_model):
    other = django_user_model.objects.create_user("other", email="other@example.com", password="pw-12345-pw")
    UserProfile.objects.update_or_create(user=other, defaults={"welcome_done": False})
    client.post(reverse("welcome"), {"vreau": ["citit"], "nume": "Ea"})
    assert not UserProfile.objects.get(user=other).welcome_done
    assert not Habit.objects.filter(user=other).exists()


@pytest.mark.django_db
def test_welcome_needs_a_login(client):
    assert client.get(reverse("welcome")).status_code == 302
    assert "login" in client.get(reverse("welcome")).url
