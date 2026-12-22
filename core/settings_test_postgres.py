"""Settings for running the tests against a real PostgreSQL, the database production uses.

Used only for tests (`pytest --ds=core.settings_test_postgres`). It starts from the
normal settings and only swaps the database, so no production setting (SSL
redirect, secure cookies, HSTS, ssl_require) is changed or weakened anywhere.

It refuses any database that is not on this machine or a CI service, so it can
never be pointed at the real Neon database by accident.
"""
import os

from django.core.exceptions import ImproperlyConfigured

from core.settings import *  # noqa: F401,F403

_HOST = os.environ.get("TEST_PG_HOST", "127.0.0.1")
if _HOST not in {"127.0.0.1", "localhost", "::1"}:
    raise ImproperlyConfigured(
        f"TEST_PG_HOST={_HOST!r}: the PostgreSQL test settings only run against a local database."
    )

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("TEST_PG_NAME", "day_planner"),
        "USER": os.environ.get("TEST_PG_USER", "postgres"),
        "PASSWORD": os.environ.get("TEST_PG_PASSWORD", ""),
        "HOST": _HOST,
        "PORT": os.environ.get("TEST_PG_PORT", "5432"),
    }
}
