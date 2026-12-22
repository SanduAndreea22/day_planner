import pytest
from django.core.checks import run_checks


def ids():
    return {e.id for e in run_checks()}


@pytest.fixture
def stripe_keys(settings):
    settings.STRIPE_SECRET_KEY = "sk_test_x"
    settings.STRIPE_WEBHOOK_SECRET = "whsec_x"
    settings.STRIPE_PRICE_ID = "price_x"


def test_everything_off_is_fine():
    assert not {i for i in ids() if i.startswith("planner.")}


def test_checkout_on_without_keys_stops_startup(settings):
    settings.BILLING_CHECKOUT_ENABLED = True
    assert {"planner.E002", "planner.E003", "planner.E004"} <= ids()


@pytest.mark.parametrize("missing,check", [("STRIPE_SECRET_KEY", "planner.E002"),
                                          ("STRIPE_WEBHOOK_SECRET", "planner.E003"),
                                          ("STRIPE_PRICE_ID", "planner.E004")])
def test_each_missing_key_is_reported(settings, stripe_keys, missing, check):
    settings.BILLING_CHECKOUT_ENABLED = True
    setattr(settings, missing, "")
    assert check in ids()


def test_checkout_on_with_all_keys_passes(settings, stripe_keys):
    settings.BILLING_CHECKOUT_ENABLED = True
    assert not {i for i in ids() if i.startswith("planner.")}


def test_enforcing_without_a_way_to_pay_stops_startup(settings):
    settings.BILLING_ENFORCED = True
    assert "planner.E005" in ids()


def test_enforcing_with_checkout_ready_passes(settings, stripe_keys):
    settings.BILLING_ENFORCED = True
    settings.BILLING_CHECKOUT_ENABLED = True
    assert not {i for i in ids() if i.startswith("planner.")}
