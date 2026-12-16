from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from planner.models import Subscription


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="pw1", email="secret.person@example.com", password="pass12345")


def run(*args):
    out = StringIO()
    call_command("launch_subscriptions", *args, stdout=out)
    return out.getvalue()


@pytest.fixture
def terminal(monkeypatch):
    """Pretend to be an interactive terminal; the test sets what the person types."""
    def _set(answer):
        monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
        monkeypatch.setattr("builtins.input", lambda prompt="": answer)
    return _set


@pytest.mark.django_db
def test_dry_run_changes_nothing_and_asks_nothing(user, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("dry run must not ask"))
    out = run("--dry-run")
    assert not Subscription.objects.exists()
    assert "Dry run: nothing was changed" in out
    assert "1 account(s)" in out and f"ids: {user.pk}" in out


@pytest.mark.django_db
def test_output_never_shows_email_addresses(user, terminal):
    terminal("yes")
    out = run("--dry-run") + run()
    assert "secret.person" not in out and "@" not in out and user.username not in out


@pytest.mark.django_db
def test_asks_and_starts_trial_from_the_moment_it_runs_on_yes(user, django_user_model, terminal):
    other = django_user_model.objects.create_user(username="pw2", password="pass12345")
    existing = Subscription.start_trial(other, now=timezone.now() - timedelta(days=5))
    terminal("yes")
    before = timezone.now()
    out = run()
    after = timezone.now()
    sub = Subscription.objects.get(user=user)
    assert before <= sub.trial_started_at <= after
    assert sub.trial_ends_at - sub.trial_started_at == timedelta(days=30)
    assert Subscription.objects.get(pk=existing.pk).trial_started_at == existing.trial_started_at
    assert f"Started 1 trial(s) (ids: {user.pk})" in out


@pytest.mark.django_db
@pytest.mark.parametrize("answer", ["no", "", "y", "yess", "maybe"])
def test_anything_but_yes_cancels(user, terminal, answer):
    terminal(answer)
    out = run()
    assert not Subscription.objects.exists()
    assert "Cancelled" in out


@pytest.mark.django_db
def test_no_terminal_and_no_yes_flag_refuses(user, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    with pytest.raises(CommandError, match="--yes"):
        run()
    assert not Subscription.objects.exists()


@pytest.mark.django_db
def test_yes_flag_skips_the_question(user, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("--yes must not ask"))
    run("--yes", "--days", "10")
    sub = Subscription.objects.get(user=user)
    assert sub.trial_ends_at - sub.trial_started_at == timedelta(days=10)


@pytest.mark.django_db
def test_end_of_input_counts_as_no(user, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    def eof(prompt=""):
        raise EOFError
    monkeypatch.setattr("builtins.input", eof)
    assert "Cancelled" in run()
    assert not Subscription.objects.exists()


@pytest.mark.django_db
def test_safe_to_run_twice(user):
    run("--yes")
    first = Subscription.objects.get(user=user)
    assert "Nothing to do" in run("--yes")
    assert Subscription.objects.get(user=user).trial_started_at == first.trial_started_at


@pytest.mark.django_db
@pytest.mark.parametrize("bad", ["0", "-5", "366", "abc", "2.5", "99999"])
def test_days_validated_with_clear_error_and_no_changes(user, bad):
    with pytest.raises(CommandError, match="--days"):
        run("--yes", "--days", bad)
    assert not Subscription.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("good,expected", [("1", 1), ("365", 365)])
def test_days_edges_accepted(user, good, expected):
    run("--yes", "--days", good)
    sub = Subscription.objects.get(user=user)
    assert sub.trial_ends_at - sub.trial_started_at == timedelta(days=expected)
