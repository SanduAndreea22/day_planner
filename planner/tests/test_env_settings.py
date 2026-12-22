"""Billing switches are read strictly: a typo must stop the app, never silently change behaviour."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.core.exceptions import ImproperlyConfigured

from core.envparse import parse_bool, parse_int

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("raw", ["true", "True", "TRUE", " true ", "1", "yes", "YES", "on", "On"])
def test_bool_true_values(raw):
    assert parse_bool("X", raw) is True


@pytest.mark.parametrize("raw", ["false", "False", "FALSE", " false ", "0", "no", "NO", "off", "Off"])
def test_bool_false_values(raw):
    assert parse_bool("X", raw) is False


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_bool_unset_uses_default(raw):
    assert parse_bool("X", raw) is False
    assert parse_bool("X", raw, default=True) is True


@pytest.mark.parametrize("raw", ["tru", "activ", "2", "enabled", "truee", "t", "y", "-1"])
def test_bool_invalid_raises_clear_error(raw):
    with pytest.raises(ImproperlyConfigured) as exc:
        parse_bool("BILLING_ENFORCED", raw)
    assert "BILLING_ENFORCED" in str(exc.value)
    assert repr(raw) in str(exc.value)


def test_int_valid_and_default():
    assert parse_int("N", "30", 7, 1, 365) == 30
    assert parse_int("N", " 45 ", 7, 1, 365) == 45
    assert parse_int("N", None, 7, 1, 365) == 7
    assert parse_int("N", "", 7, 1, 365) == 7


@pytest.mark.parametrize("raw", ["abc", "3.5", "0", "-5", "366", "1e3", "thirty"])
def test_int_invalid_raises_clear_error(raw):
    with pytest.raises(ImproperlyConfigured) as exc:
        parse_int("TRIAL_DAYS", raw, 30, 1, 365)
    assert "TRIAL_DAYS" in str(exc.value)


def _load_settings(**env):
    """Import core.settings in a fresh process with exactly these billing variables."""
    clean = {k: v for k, v in os.environ.items()
             if k not in ("BILLING_ENFORCED", "BILLING_CHECKOUT_ENABLED", "TRIAL_DAYS", "DATABASE_URL")}
    clean.update(env)
    code = (
        "import django.conf, os; os.environ['DJANGO_SETTINGS_MODULE']='core.settings'; "
        "from django.conf import settings; "
        "print(settings.BILLING_ENFORCED, settings.BILLING_CHECKOUT_ENABLED, settings.TRIAL_DAYS)"
    )
    return subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); {code}"],
                          env=clean, cwd=ROOT, capture_output=True, text=True)


def test_settings_default_everything_off():
    r = _load_settings()
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["False", "False", "30"]


def test_settings_accept_lowercase_true():
    r = _load_settings(BILLING_ENFORCED="true", BILLING_CHECKOUT_ENABLED="Yes", TRIAL_DAYS="14")
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["True", "True", "14"]


@pytest.mark.parametrize("name,value", [
    ("BILLING_ENFORCED", "tru"),
    ("BILLING_CHECKOUT_ENABLED", "enabled"),
    ("TRIAL_DAYS", "thirty"),
    ("TRIAL_DAYS", "0"),
])
def test_settings_refuse_to_start_on_invalid_value(name, value):
    r = _load_settings(**{name: value})
    assert r.returncode != 0
    assert "ImproperlyConfigured" in r.stderr and name in r.stderr


def _settings_dump(settings_module, **env):
    clean = {k: v for k, v in os.environ.items() if k not in ("DATABASE_URL", "TEST_PG_HOST")}
    clean.update(env)
    code = (
        f"import sys; sys.path.insert(0, {str(ROOT)!r}); import os; "
        f"os.environ['DJANGO_SETTINGS_MODULE']={settings_module!r}; "
        "from django.conf import settings as s; "
        "print(s.SECURE_SSL_REDIRECT, s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, s.SECURE_HSTS_SECONDS, "
        "s.DATABASES['default'].get('OPTIONS', {}).get('sslmode'))"
    )
    return subprocess.run([sys.executable, "-I", "-c", code], env=clean, cwd=ROOT, capture_output=True, text=True)


def test_production_security_settings_are_unchanged_by_the_test_settings_file():
    """With DATABASE_URL set (as on Render) the normal settings still force SSL everywhere."""
    r = _settings_dump("core.settings", DATABASE_URL="postgres://u:p@db.example.com/x", SECRET_KEY="k" * 60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["True", "True", "True", "31536000", "require"]


def test_postgres_test_settings_refuse_a_remote_database():
    r = _settings_dump("core.settings_test_postgres", TEST_PG_HOST="ep-example.neon.tech")
    assert r.returncode != 0 and "local database" in r.stderr


def test_postgres_test_settings_accept_localhost():
    r = _settings_dump("core.settings_test_postgres", TEST_PG_HOST="127.0.0.1")
    assert r.returncode == 0, r.stderr
