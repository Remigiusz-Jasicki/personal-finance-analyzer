"""Konta użytkowników i izolacja danych."""
from datetime import date

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.urls import get_resolver, reverse

from finance.models import (Account, AnomalyResult, Budget, Category, CategoryRule, ForecastRun, ImportProfile,
                            ImportSession, Transaction, TransferGroup)
from finance.services import transfers

from .base import FinanceTestCase


class AccessTests(FinanceTestCase):
    def test_every_page_requires_login(self):
        self.client.logout()
        public = {"login", "register", "logout"}
        for name, patterns in get_resolver("finance.urls").reverse_dict.lists():
            if not isinstance(name, str) or name in public:
                continue
            _, params = patterns[0][0][0]
            args = ["00000000-0000-0000-0000-000000000000" if f"{name}".startswith(("import_", "forecast_", "api_forecast"))
                    and name != "import_profile_delete" else 1 for _ in params]
            response = self.client.get(reverse(name, args=args))
            self.assertEqual(response.status_code, 302, name)
            self.assertIn(reverse("login"), response.url, name)

    def test_foreign_objects_return_404_and_stay_unchanged(self):
        category = self.category("Jedzenie", self.other)
        tx = self.tx(50, account=self.foreign, category=category)
        rule = CategoryRule.objects.filter(category__user=self.other).first()
        budget = Budget.objects.create(user=self.other, category=category, month=date(2026, 3, 1), limit_amount=10)
        run = ForecastRun.objects.create(user=self.other, currency="PLN", horizon=1)
        anomaly = AnomalyResult.objects.create(transaction=tx, method="iqr", score=2)
        session = ImportSession.objects.create(user=self.other, account=self.foreign, filename="a.csv")
        done = ImportSession.objects.create(user=self.other, account=self.foreign, filename="b.csv", status="done")
        profile = ImportProfile.objects.create(user=self.other, name="P", delimiter=",", encoding="utf-8",
                                               decimal_separator=".", date_format="%Y-%m-%d")
        targets = {
            "transaction": tx, "transaction_edit": tx, "transaction_delete": tx, "account_edit": self.foreign,
            "account_delete": self.foreign, "category_edit": category, "category_delete": category,
            "rule_edit": rule, "budget_edit": budget, "budget_delete": budget, "api_forecast": run,
            "import_configure": session, "import_review": session, "import_result": done}
        posts = {**targets, "transaction_category": tx, "transaction_mark_transfer": tx, "transaction_unlink": tx,
                 "rule_toggle": rule, "rule_delete": rule, "forecast_delete": run, "anomaly_review": anomaly,
                 "import_cancel": session, "import_profile_delete": profile}
        for name, obj in targets.items():
            self.assertEqual(self.client.get(reverse(name, args=[obj.pk])).status_code, 404, name)
        for name, obj in posts.items():
            self.assertEqual(self.client.post(reverse(name, args=[obj.pk])).status_code, 404, name)
        for obj in posts.values():
            self.assertTrue(type(obj).objects.filter(pk=obj.pk).exists())

    def test_foreign_objects_cannot_be_used_in_forms(self):
        data = {"transaction_type": "expense", "account": self.foreign.pk, "date": "2026-03-01", "amount": "10",
                "description": "x", "category": self.category("Jedzenie", self.other).pk}
        response = self.client.post(reverse("transaction_new"), data)
        self.assertEqual(set(response.context["form"].errors), {"account", "category"})
        self.assertFalse(Transaction.objects.exists())

    def test_foreign_filter_values_do_not_leak(self):
        self.tx(777, account=self.foreign, text="Tajny zakup")
        for url in (f"{reverse('transactions')}?account={self.foreign.pk}", f"{reverse('dashboard')}?account={self.foreign.pk}"):
            self.assertNotContains(self.client.get(url), "Tajny zakup")
        data = self.client.get(f"{reverse('api_summary')}?account={self.foreign.pk}").json()
        self.assertEqual(data["count"], 0)

    def test_database_rejects_foreign_category(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            tx = self.tx(10)
            Transaction.objects.filter(pk=tx.pk).update(category=self.category("Jedzenie", self.other))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Budget.objects.create(user=self.user, category=self.category("Jedzenie", self.other),
                                  month=date(2026, 3, 1), limit_amount=10)


class ProfileTests(FinanceTestCase):
    def test_register_hashes_password_and_creates_defaults(self):
        self.client.logout()
        response = self.client.post(reverse("register"), {
            "username": "nowa", "email": "nowa@example.com", "password1": "Bardzo-Trudne-9", "password2": "Bardzo-Trudne-9"})
        self.assertRedirects(response, reverse("account_new"))
        user = get_user_model().objects.get(username="nowa")
        self.assertNotIn("Bardzo-Trudne-9", user.password)
        self.assertTrue(user.check_password("Bardzo-Trudne-9"))
        self.assertEqual(user.categories.count(), 16)
        self.assertTrue(CategoryRule.objects.filter(category__user=user, keyword="Biedronka").exists())

    def test_email_is_unique(self):
        self.client.logout()
        response = self.client.post(reverse("register"), {
            "username": "x", "email": "ANNA@example.com", "password1": "Bardzo-Trudne-9", "password2": "Bardzo-Trudne-9"})
        self.assertIn("email", response.context["form"].errors)

    def test_settings_update(self):
        self.client.post(reverse("settings"), {"username": "anna2", "email": "a2@example.com", "base_currency": "EUR"})
        self.user.refresh_from_db()
        self.assertEqual((self.user.username, self.user.finance_settings.base_currency), ("anna2", "EUR"))

    def test_delete_profile_removes_everything(self):
        out = self.tx(100, text="Przelew własny")
        incoming = self.tx(100, kind="income", account=self.savings)
        transfers.link(out, incoming)
        self.tx(20, category=self.category("Jedzenie"))
        self.client.post(reverse("profile_delete"), {"password": "zle"})
        self.assertTrue(get_user_model().objects.filter(pk=self.user.pk).exists())
        self.client.post(reverse("profile_delete"), {"password": "Trudne-Haslo-1"})
        self.assertFalse(get_user_model().objects.filter(pk=self.user.pk).exists())
        self.assertFalse(Account.objects.filter(name="Konto A").exists())
        self.assertFalse(Transaction.objects.exists() or TransferGroup.objects.exists())
        self.assertFalse(Category.objects.exclude(user=self.other).exists())
