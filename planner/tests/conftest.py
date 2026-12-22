import pytest
from django.core.cache import cache


@pytest.fixture(autouse=True)
def _clean_cache():
    """The rate limiters count in the cache; start and end every test with it empty."""
    cache.clear()
    yield
    cache.clear()


def pytest_collection_modifyitems(config, items):
    """Tests marked `postgres` only make sense on PostgreSQL; skip them elsewhere."""
    from django.conf import settings

    if "postgresql" in settings.DATABASES["default"]["ENGINE"]:
        return
    skip = pytest.mark.skip(reason="needs PostgreSQL: run with --ds=core.settings_test_postgres")
    for item in items:
        if "postgres" in item.keywords:
            item.add_marker(skip)
