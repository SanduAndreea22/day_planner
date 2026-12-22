import io
import zipfile
from datetime import date, timedelta
from decimal import Decimal as D

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse

from planner import money
from planner.models import BudgetLine, Expense, MonthIncome
from planner.templatetags.planner_extras import lei

TODAY = date.today()
FIRST = TODAY.replace(day=1)


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(username="m1", password="pass12345")


@pytest.fixture
def other(django_user_model):
    return django_user_model.objects.create_user(username="m2", password="pass12345")


def spend(user, amount, category="food", day=TODAY, note=""):
    return Expense.objects.create(user=user, amount=D(str(amount)), category=category, date=day, note=note)


# ---- pure helpers -----------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("45,50", D("45.50")), ("45.5", D("45.50")), ("1.234,50", D("1234.50")), (" 12 ", D("12.00")), ("0,005", D("0.01")),
    ("1.000", D("1000.00")), ("1.250.000", D("1250000.00")), ("12.500.000", None), ("0.005", D("0.01")), ("1.50", D("1.50")), ("1.5", D("1.50")),
    ("0", None), ("-5", None), ("abc", None), ("", None), ("NaN", None), ("Infinity", None), ("10000000", None), ("1e3", D("1000.00")),
])
def test_parse_amount(raw, expected):
    assert money.parse_amount(raw) == expected


def test_lei_formatting():
    assert lei(D("1234.5")) == "1.234,50 lei" and lei(D("0")) == "0,00 lei" and lei(None) == ""


def test_month_helpers():
    assert money.shift_month(date(2027, 1, 1), -1) == date(2026, 12, 1)
    assert money.shift_month(date(2027, 12, 1), 1) == date(2028, 1, 1)
    assert money.parse_month("2027-03", date(2028, 5, 9)) == date(2027, 3, 1)
    for junk in ("", "x", "2027", "2027-13", "1900-01", "2999-01"):
        assert money.parse_month(junk, date(2028, 5, 9)) == date(2028, 5, 1)


# ---- the page ---------------------------------------------------------------------------------

@pytest.mark.django_db
def test_requires_login(client):
    assert client.get(reverse("money")).status_code == 302
    assert client.post(reverse("expense_add"), {"amount": "5"}).status_code == 302


@pytest.mark.django_db
def test_empty_month(client, user):
    client.force_login(user)
    html = client.get(reverse("money")).content.decode()
    assert "Nicio cheltuială notată luna asta" in html and "0,00 lei" in html


@pytest.mark.django_db
def test_add_expense_and_validation(client, user):
    client.force_login(user)
    url = reverse("expense_add")
    client.post(url, {"amount": "1.234,50", "category": "home", "date": TODAY.isoformat(), "note": "  chirie   parțială "})
    e = Expense.objects.get()
    assert (e.amount, e.category, e.date, e.note) == (D("1234.50"), "home", TODAY, "chirie parțială")
    for bad in ({"amount": "x"}, {"amount": "0"}, {"amount": "5", "category": "nope"}, {"amount": "5", "date": (TODAY + timedelta(days=1)).isoformat()},
                {"amount": "5", "date": "1990-01-01"}):
        client.post(url, {"category": "food", **bad})
    assert Expense.objects.count() == 1
    client.post(url, {"amount": "5", "category": "food", "note": "n" * 500})
    assert len(Expense.objects.latest("id").note) == money.NOTE_MAX


@pytest.mark.django_db
def test_expense_limit(client, user):
    client.force_login(user)
    Expense.objects.bulk_create([Expense(user=user, amount=D("1"), date=TODAY) for _ in range(money.MAX_EXPENSES)])
    client.post(reverse("expense_add"), {"amount": "5", "category": "food"})
    assert Expense.objects.filter(user=user).count() == money.MAX_EXPENSES


@pytest.mark.django_db
def test_database_rules(user):
    for make in (lambda: Expense.objects.create(user=user, amount=D("0"), date=TODAY),
                 lambda: Expense.objects.create(user=user, amount=D("-1"), date=TODAY),
                 lambda: BudgetLine.objects.create(user=user, category="food", limit=D("0")),
                 lambda: MonthIncome.objects.create(user=user, month=FIRST, amount=D("-1")),
                 lambda: MonthIncome.objects.create(user=user, month=FIRST + timedelta(days=1), amount=D("1"))):
        with pytest.raises(IntegrityError), transaction.atomic():
            make()
    BudgetLine.objects.create(user=user, category="food", limit=D("10"))
    with pytest.raises(IntegrityError), transaction.atomic():
        BudgetLine.objects.create(user=user, category="food", limit=D("20"))


@pytest.mark.django_db
def test_totals_left_and_per_category(client, user):
    client.force_login(user)
    MonthIncome.objects.create(user=user, month=FIRST, amount=D("4000"))
    spend(user, "100.25", "food")
    spend(user, "50", "food")
    spend(user, "300", "home")
    spend(user, "999", "food", day=FIRST - timedelta(days=1))                      # last month, must not count
    s = client.get(reverse("money")).context["summary"]
    assert (s["total"], s["left"], s["income"]) == (D("450.25"), D("3549.75"), D("4000"))
    by = {r["key"]: r["spent"] for r in s["rows"]}
    assert by["food"] == D("150.25") and by["home"] == D("300") and by["fun"] == D("0")


@pytest.mark.django_db
def test_income_set_replace_and_clear_and_validation(client, user):
    client.force_login(user)
    url = reverse("income_save")
    client.post(url, {"month": FIRST.strftime("%Y-%m"), "amount": "4.500,00"})
    client.post(url, {"month": FIRST.strftime("%Y-%m"), "amount": "5000"})
    assert MonthIncome.objects.get().amount == D("5000.00")
    client.post(url, {"month": FIRST.strftime("%Y-%m"), "amount": "abc"})
    assert MonthIncome.objects.get().amount == D("5000.00")
    client.post(url, {"month": FIRST.strftime("%Y-%m"), "amount": ""})
    assert not MonthIncome.objects.exists()


@pytest.mark.django_db
def test_limits_gentle_wording_when_over(client, user):
    client.force_login(user)
    client.post(reverse("money_limits"), {"limit_food": "100", "limit_fun": "", "limit_home": "1.000"})
    assert dict(BudgetLine.objects.values_list("category", "limit")) == {"food": D("100.00"), "home": D("1000.00")}
    spend(user, "130", "food")
    spend(user, "40", "home")
    html = client.get(reverse("money")).content.decode()
    assert "Peste plan cu 30,00 lei" in html and "Mai ai 960,00 lei" in html
    for word in ("depășit", "eșec", "risipă", "vină"):
        assert word not in html.lower().replace("se întâmplă", "")
    rows = {r["key"]: r for r in client.get(reverse("money")).context["summary"]["rows"]}
    assert rows["food"]["pct"] == 100 and rows["home"]["pct"] == 4


@pytest.mark.django_db
def test_limits_replace_and_reject_bad_input(client, user):
    client.force_login(user)
    url = reverse("money_limits")
    client.post(url, {"limit_food": "100"})
    client.post(url, {"limit_food": "oops", "limit_home": "50"})                   # nothing changes on a bad value
    assert dict(BudgetLine.objects.values_list("category", "limit")) == {"food": D("100.00")}
    client.post(url, {})
    assert not BudgetLine.objects.exists()


@pytest.mark.django_db
def test_month_navigation_and_past_month(client, user):
    client.force_login(user)
    past = date(2027, 3, 14) if date(2027, 3, 14) < TODAY else FIRST - timedelta(days=40)
    spend(user, "77", "fun", day=past)
    r = client.get(reverse("money"), {"luna": past.strftime("%Y-%m")})
    assert r.context["summary"]["total"] == D("77") and r.context["next"]
    assert client.get(reverse("money")).context["next"] == ""                       # no months from the future


@pytest.mark.django_db
def test_delete_expense(client, user):
    client.force_login(user)
    e = spend(user, "10")
    resp = client.post(reverse("expense_delete", args=[e.id]))
    assert not Expense.objects.exists() and "luna=" in resp.url


# ---- privacy and safety -----------------------------------------------------------------------

@pytest.mark.django_db
def test_another_users_money_is_never_shown_or_touched(client, user, other):
    e = spend(other, "777.77", note="secret")
    MonthIncome.objects.create(user=other, month=FIRST, amount=D("9999"))
    BudgetLine.objects.create(user=other, category="food", limit=D("123"))
    client.force_login(user)
    html = client.get(reverse("money")).content.decode()
    assert "777,77" not in html and "secret" not in html and "9.999" not in html
    assert client.post(reverse("expense_delete", args=[e.id])).status_code == 404
    client.post(reverse("income_save"), {"month": FIRST.strftime("%Y-%m"), "amount": "1"})
    client.post(reverse("money_limits"), {})
    assert MonthIncome.objects.get(user=other).amount == D("9999.00") and BudgetLine.objects.filter(user=other).exists() and Expense.objects.filter(id=e.id).exists()


@pytest.mark.django_db
def test_money_is_not_in_search_home_or_week(client, user):
    client.force_login(user)
    spend(user, "5", note="cuvântbani")
    assert client.get(reverse("search"), {"q": "cuvântbani"}).context["groups"] == []
    for name in ("home", "week"):
        assert "cuvântbani" not in client.get(reverse(name)).content.decode()


@pytest.mark.django_db
def test_text_is_escaped(client, user):
    client.force_login(user)
    spend(user, "5", note="<script>alert(1)</script>")
    assert "<script>alert(1)</script>" not in client.get(reverse("money")).content.decode()


@pytest.mark.django_db
def test_post_only(client, user):
    client.force_login(user)
    e = spend(user, "5")
    for url in (reverse("expense_add"), reverse("income_save"), reverse("expense_delete", args=[e.id])):
        assert client.get(url).status_code == 405


@pytest.mark.django_db
def test_menu_export_and_account_deletion(client, user):
    client.force_login(user)
    spend(user, "12.30", "food", note="piață")
    MonthIncome.objects.create(user=user, month=FIRST, amount=D("3000"))
    BudgetLine.objects.create(user=user, category="food", limit=D("500"))
    assert f'href="{reverse("money")}"' in client.get(reverse("home")).content.decode()
    zf = zipfile.ZipFile(io.BytesIO(client.get(reverse("export_data")).content))
    assert "12.30" in zf.read("money_expenses.csv").decode() and "piață" in zf.read("money_expenses.csv").decode()
    budget = zf.read("money_budget.csv").decode()
    assert "3000" in budget and "500" in budget
    user.delete()
    assert not (Expense.objects.exists() or MonthIncome.objects.exists() or BudgetLine.objects.exists())
