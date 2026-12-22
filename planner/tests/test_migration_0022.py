"""Migration 0022 on an empty database and on one that already holds users and journal data.

Runs on SQLite and on PostgreSQL. Uses the real migration machinery, step by step.
"""
from datetime import date, time

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

BEFORE = [("planner", "0021_day_color_label_steady")]
AFTER = [("planner", "0022_subscription")]


def migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def tables():
    return set(connection.introspection.table_names())


@pytest.fixture
def restore_latest(transactional_db):
    """Whatever the test does, leave the database fully migrated for the next test."""
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def test_applies_to_an_empty_database_and_creates_the_table(restore_latest):
    migrate(BEFORE)
    assert "planner_subscription" not in tables()
    migrate(AFTER)
    assert "planner_subscription" in tables()
    columns = {c.name for c in connection.introspection.get_table_description(connection.cursor(), "planner_subscription")}
    assert {"user_id", "status", "trial_started_at", "trial_ends_at", "current_period_end",
            "cancel_at_period_end", "provider", "provider_customer_id", "provider_subscription_id"} <= columns


def test_applies_on_top_of_existing_users_and_data_without_touching_it(restore_latest):
    old = migrate(BEFORE)
    User = old.get_model("auth", "User")
    Day, TimeBlock = old.get_model("planner", "Day"), old.get_model("planner", "TimeBlock")
    Profile = old.get_model("planner", "UserProfile")
    Reflection = old.get_model("planner", "EveningReflection")
    Feedback = old.get_model("planner", "Feedback")

    me = User.objects.create(username="andreea", email="andreea@example.com", password="x")
    other = User.objects.create(username="other", email="other@example.com", password="x")
    Profile.objects.create(user=me, nickname="A", bio="hello")
    day = Day.objects.create(user=me, date=date(2026, 12, 1), mood="good", notes="a quiet day")
    Day.objects.create(user=me, date=date(2026, 12, 2), mood="bad", notes="rough")
    Day.objects.create(user=other, date=date(2026, 12, 1), mood="good", notes="other person")
    TimeBlock.objects.create(day=day, title="Walk", start_time=time(8), end_time=time(9))
    Reflection.objects.create(day=day, drain="meetings", small_win="walk")
    Feedback.objects.create(user=me, message="lovely app")
    before = {
        "users": sorted(User.objects.values_list("pk", "email", "password")),
        "days": sorted(Day.objects.values_list("pk", "user_id", "date", "mood", "notes")),
        "blocks": sorted(TimeBlock.objects.values_list("pk", "day_id", "title")),
        "reflections": sorted(Reflection.objects.values_list("day_id", "drain", "small_win")),
        "feedback": sorted(Feedback.objects.values_list("user_id", "message")),
        "profiles": sorted(Profile.objects.values_list("user_id", "nickname", "bio")),
    }

    new = migrate(AFTER)

    assert "planner_subscription" in tables()
    assert new.get_model("planner", "Subscription").objects.count() == 0     # nobody gets a trial by migration
    User, Day = new.get_model("auth", "User"), new.get_model("planner", "Day")
    TimeBlock, Profile = new.get_model("planner", "TimeBlock"), new.get_model("planner", "UserProfile")
    Reflection, Feedback = new.get_model("planner", "EveningReflection"), new.get_model("planner", "Feedback")
    after = {
        "users": sorted(User.objects.values_list("pk", "email", "password")),
        "days": sorted(Day.objects.values_list("pk", "user_id", "date", "mood", "notes")),
        "blocks": sorted(TimeBlock.objects.values_list("pk", "day_id", "title")),
        "reflections": sorted(Reflection.objects.values_list("day_id", "drain", "small_win")),
        "feedback": sorted(Feedback.objects.values_list("user_id", "message")),
        "profiles": sorted(Profile.objects.values_list("user_id", "nickname", "bio")),
    }
    assert after == before


def test_rolling_back_removes_only_the_new_table_and_keeps_the_data(restore_latest):
    old = migrate(BEFORE)
    User = old.get_model("auth", "User")
    Day = old.get_model("planner", "Day")
    me = User.objects.create(username="keep", email="keep@example.com", password="x")
    Day.objects.create(user=me, date=date(2026, 12, 3), mood="good", notes="keep me")
    migrate(AFTER)
    assert "planner_subscription" in tables()

    back = migrate(BEFORE)
    assert "planner_subscription" not in tables()
    assert back.get_model("planner", "Day").objects.filter(notes="keep me").count() == 1
    migrate(AFTER)                                              # and forward again works
    assert "planner_subscription" in tables()


def test_0023_adds_the_event_clock_and_history_without_touching_subscriptions(restore_latest):
    """0023 on a database that already holds subscriptions created by 0022."""
    from datetime import timedelta
    from django.utils import timezone
    old = migrate(AFTER)
    User, Sub = old.get_model("auth", "User"), old.get_model("planner", "Subscription")
    me = User.objects.create(username="m", email="m@example.com", password="x")
    now = timezone.now()
    Sub.objects.create(user=me, status="trialing", trial_started_at=now, trial_ends_at=now + timedelta(days=30),
                       cancel_at_period_end=False, provider="", provider_customer_id="", provider_subscription_id="")
    assert "planner_billingevent" not in tables()

    new = migrate([("planner", "0023_billing_events_and_event_clock")])

    assert "planner_billingevent" in tables()
    kept = new.get_model("planner", "Subscription").objects.get(user_id=me.pk)
    assert kept.status == "trialing" and kept.last_provider_event_at is None
    assert kept.trial_ends_at - kept.trial_started_at == timedelta(days=30)
    migrate(AFTER)                                                    # and back: only the new things go
    assert "planner_billingevent" not in tables() and "planner_subscription" in tables()
