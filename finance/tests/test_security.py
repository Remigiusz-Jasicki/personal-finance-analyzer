"""Bezpieczeństwo i obsługa błędów (wymagania 16 i 17)."""
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import get_resolver, reverse

from finance.models import ForecastRun, Transaction
from finance.services import forecasting as fc

from .base import FinanceTestCase


class SecurityTests(FinanceTestCase):
    def test_password_is_hashed(self):
        self.assertTrue(self.user.password.startswith("pbkdf2_sha256$"))
        self.assertNotIn("Trudne-Haslo-1", self.user.password)

    def test_forms_without_csrf_token_are_rejected(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        tx = self.tx(10)
        for name, args in (("transaction_delete", [tx.pk]), ("account_delete", [self.account.pk]), ("profile_delete", []),
                           ("import", []), ("transaction_category", [tx.pk])):
            response = client.post(reverse(name, args=args))
            self.assertContains(response, "Formularz wygasł", status_code=403)
        self.assertTrue(Transaction.objects.filter(pk=tx.pk).exists())

    def test_user_text_is_escaped_everywhere(self):
        attack = "<script>alert(1)</script>"
        tx = self.tx(10, text=attack)
        self.account.name = attack
        self.account.save()
        category = self.category("Zakupy")
        category.name = attack
        category.save()
        tx.category = category
        tx.save()
        for url in (reverse("transactions"), reverse("transaction", args=[tx.pk]), reverse("accounts"),
                    reverse("categories"), reverse("transactions") + "?q=" + attack,
                    reverse("analysis") + "?period=custom&start=2026-03-01&end=2026-03-31",
                    reverse("transaction_edit", args=[tx.pk])):
            response = self.client.get(url)
            self.assertNotContains(response, attack, msg_prefix=url)
            self.assertContains(response, "&lt;script&gt;", msg_prefix=url)

    def test_imported_text_is_escaped(self):
        self.client.post(reverse("import"), {"account": self.account.pk, "file": SimpleUploadedFile(
            "a.csv", b"Data;Opis;Kwota\n2026-03-01;<img src=x onerror=alert(1)>;-5,00\n2026-03-01;<b>zla;abc\n")})
        session = self.user.import_sessions.get()
        for name in ("import_configure", "import_review"):
            response = self.client.get(reverse(name, args=[session.pk]))
            self.assertNotContains(response, "<img src=x")
            self.assertNotContains(response, "<b>zla")

    def test_security_headers(self):
        response = self.client.get(reverse("dashboard"))
        self.assertIn("script-src 'self'", response["Content-Security-Policy"])
        self.assertEqual((response["X-Frame-Options"], response["X-Content-Type-Options"]), ("DENY", "nosniff"))
        self.client.logout()
        self.assertTrue(self.client.post(reverse("login"), {"username": "anna", "password": "Trudne-Haslo-1"})
                        .cookies["sessionid"]["httponly"])


class ErrorTests(FinanceTestCase):
    def test_not_found_is_friendly(self):
        for path in ("/brak/", "/transakcje/999999/", "/transakcje/99999999999999999999999/"):
            response = self.client.get(path)
            self.assertContains(response, "Nie znaleziono strony", status_code=404)
            self.assertNotContains(response, "Traceback", status_code=404)

    def test_server_error_hides_details(self):
        client = Client(raise_request_exception=False)
        client.force_login(self.user)
        with patch("finance.views.accounts.render", side_effect=RuntimeError("tajny szczegół")), self.assertLogs("django.request"):
            response = client.get(reverse("accounts"))
        self.assertContains(response, "Wystąpił błąd serwera", status_code=500)
        self.assertNotContains(response, "tajny", status_code=500)

    def test_strange_parameters_never_break_pages(self):
        self.tx(10)
        nasty = ["abc", "-1", "0", "99999999999999999999", "2026-13", "9999-12", "\x00", "'; DROP TABLE x;--", "²"]
        params = ["account", "category", "period", "granularity", "month", "page", "sort", "type", "status", "method",
                  "run", "a", "b", "q", "date_from", "start", "end"]
        pages = ["dashboard", "analysis", "transactions", "budgets", "forecast", "anomalies", "transfers", "api_summary",
                 "api_budgets", "api_compare_months", "transactions_export", "analysis_export", "budget_new"]
        for name in pages:
            for value in nasty:
                response = self.client.get(reverse(name), {**{p: value for p in params}, "period": "custom"})
                self.assertIn(response.status_code, (200, 400), (name, value))

    def test_invalid_forecast_parameters(self):
        self.tx(10)
        response = self.client.post(reverse("forecast"), {"method": "magia", "horizon": "7", "history": "custom",
                                                          "account": self.foreign.pk})
        self.assertLessEqual({"method", "horizon", "account"}, set(response.context["form"].errors))
        self.assertFalse(ForecastRun.objects.exists())

    def test_no_data_messages(self):
        response = self.client.post(reverse("forecast"), {"method": "all", "horizon": 3, "history": "all"})
        self.assertContains(response, "Dodaj lub zaimportuj transakcje")
        response = self.client.post(reverse("anomalies_run"), {"contamination": "0.02"}, follow=True)
        self.assertContains(response, "Brak transakcji do przeanalizowania")

    def test_calculation_errors_become_messages(self):
        with patch.dict(fc.METHODS, {"naive": lambda *_: 1 / 0}), self.assertLogs("finance"):
            with self.assertRaisesMessage(fc.NotEnoughData, "nie udało się obliczyć"):
                fc.predict("naive", [1, 2], 1)
        self.tx(10)
        with patch("finance.services.anomalies.analyze", side_effect=ValueError("szczegół")), self.assertLogs("finance"):
            response = self.client.post(reverse("anomalies_run"), {"contamination": "0.02"}, follow=True)
        self.assertContains(response, "Nie udało się przeanalizować")
        self.assertNotContains(response, "szczegół")

    def test_user_without_account_is_guided(self):
        self.user.accounts.all().delete()
        for name in ("import", "transaction_new"):
            self.assertRedirects(self.client.get(reverse(name)), reverse("account_new"))

    def test_post_only_actions_reject_get(self):
        for name in ("transactions_reapply", "anomalies_run", "budget_copy", "transfer_decision"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 405)
        self.assertGreater(len(get_resolver("finance.urls").url_patterns), 40)
