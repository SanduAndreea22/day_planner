"""One account per email address, enforced by the database.

Until now "this email is taken" was only checked in Python, so two sign-ups sent at the
same moment (a double click is enough) could both pass and create two accounts with the
same address. Signing in looks the account up by email, so both became impossible to open.

The unique index ignores letter case and empty emails (an admin-created account may have
none). If accounts that already share an email exist, this migration stops with their ids
and changes nothing: they must be sorted out by hand first, because choosing which one to
keep is not a decision to take silently.
"""
from collections import defaultdict

from django.conf import settings
from django.db import migrations

INDEX = "planner_user_email_lower_uniq"


def find_duplicates(rows):
    """rows: (id, email) pairs. Returns {lowercase email: [ids]} for addresses used more than once."""
    seen = defaultdict(list)
    for pk, email in rows:
        if email:
            seen[email.strip().lower()].append(pk)
    return {email: ids for email, ids in seen.items() if len(ids) > 1}


def refuse_if_duplicates(apps, schema_editor):
    app_label, model_name = settings.AUTH_USER_MODEL.split(".")
    User = apps.get_model(app_label, model_name)
    duplicates = find_duplicates(User.objects.exclude(email="").values_list("pk", "email"))
    if duplicates:
        groups = "; ".join(", ".join(str(i) for i in ids) for ids in duplicates.values())
        raise RuntimeError(
            "Cannot make emails unique: several accounts share an address. "
            f"Account ids per shared address: {groups}. "
            "Merge or delete the extra accounts (Django admin), then run migrate again."
        )


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("planner", "0049_neutral_labels"),
    ]

    operations = [
        migrations.RunPython(refuse_if_duplicates, migrations.RunPython.noop),
        migrations.RunSQL(
            sql=f"CREATE UNIQUE INDEX {INDEX} ON auth_user (lower(email)) WHERE email <> ''",
            reverse_sql=f"DROP INDEX {INDEX}",
        ),
    ]
