"""Logowanie, eksport, generator danych i niezależna kontrola wyników."""
import csv
import io
import json
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

from django.test import SimpleTestCase
from django.urls import reverse

from finance.models import Transaction
from finance.services import csv_import as ci
from finance.services import forecasting as fc
from finance.services import transfers
from finance.testdata import evaluation, generator, loader

from .base import FinanceTestCase

END = date(2026, 11, 1)


class SessionTests(FinanceTestCase):
    def test_login_and_logout(self):
        self.client.logout()
        login, dashboard = reverse("login"), reverse("dashboard")
        response = self.client.post(login, {"username": "anna", "password": "zle-haslo"})
        self.assertTrue(response.context["form"].errors)
        self.assertRedirects(self.client.post(login, {"username": "anna", "password": "Trudne-Haslo-1"}), dashboard)
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)
        self.client.post(reverse("logout"))
        self.assertRedirects(self.client.get(dashboard), f"{login}?next=/")


class ExportTests(FinanceTestCase):
    def rows(self, name, **params):
        response = self.client.get(reverse(name), params)
        self.assertIn("attachment", response["Content-Disposition"])
        return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))

    def test_transactions_respect_filters_and_owner(self):
        for index in range(30):  # więcej niż jedna strona listy
            self.tx("1234.50", text=f"Lidl żółty {index}")
        self.tx(9, text="Orlen")
        self.tx(777, text="Lidl cudzy", account=self.foreign)
        rows = self.rows("transactions_export", q="lidl")
        self.assertEqual(len(rows), 30)
        self.assertEqual((rows[0]["Kwota"], rows[0]["Kategoria"], rows[0]["Data"]), ("-1234,50", "Jedzenie", "2026-03-10"))
        self.assertNotIn("Lidl cudzy", {r["Opis"] for r in rows})

    def test_formula_is_neutralised(self):
        self.tx(5, text="=HYPERLINK(\"http://zly.example\")")
        self.assertTrue(self.rows("transactions_export")[0]["Opis"].startswith("'="))

    def test_exported_file_can_be_imported(self):
        self.tx("12.34", text="Lidl; promocja")
        self.tx(3000, kind="income", text="Pensja")
        content = self.client.get(reverse("transactions_export")).content
        _, rows = ci.validate(content, ci.detect(content), self.savings)
        self.assertEqual(sorted((str(r.amount), r.transaction_type, tuple(r.errors)) for r in rows),
                         [("12.34", "expense", ()), ("3000.00", "income", ())])

    def test_analysis_excludes_transfers(self):
        self.tx(100, text="Lidl")
        transfers.link(self.tx(500), self.tx(500, kind="income", account=self.savings))
        rows = self.rows("analysis_export", period="custom", start="2026-03-01", end="2026-03-31")
        self.assertEqual(rows[-1]["Wydatki (PLN)"], "100,00")


class GeneratorTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.users = [generator.generate_user(i, END) for i in range(5)]
        cls.rows = [r for user in cls.users for r in user]

    def test_size_and_structure(self):
        self.assertTrue(9500 <= len(self.rows) <= 10500, len(self.rows))
        self.assertEqual(len({r.category for r in self.rows if r.category}), 12)
        for user in self.users:
            self.assertEqual(len({(r.day.year, r.day.month) for r in user}), 48)
            self.assertIn(len({r.account for r in user}), (2, 3))
            self.assertGreaterEqual(sum(r.category == "Wynagrodzenie" for r in user), 48)
            self.assertTrue(all(count == 2 for count in Counter(r.group for r in user if r.group).values()))
            self.assertEqual(sum(bool(r.anomaly) for r in user), 30)
            self.assertEqual(set(Counter(r.duplicate for r in user if r.duplicate).values()), {2})

    def test_repeatable(self):
        self.assertEqual(generator.generate_user(2, END), self.users[2])


class EvaluationTests(FinanceTestCase):
    def test_import_matches_expected_file(self):
        for result in evaluation.import_accuracy(self.account):
            self.assertEqual(result["correct"], result["total"], result["file"])

    def test_application_matches_independent_reference(self):
        records = generator.generate_user(1, END, months=48)
        user, pairs = loader.create_user_with_data("wzorzec", "x", records)
        for area, (total, good) in evaluation.check_finance(user, records, date(2025, 1, 15), date(2026, 3, 10)).items():
            self.assertEqual(good, total, area)

        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(loader.write_labels(Path(folder), {"wzorzec": pairs}), [30, 16])
        stored = json.dumps(list(Transaction.objects.filter(account__user=user).values()), default=str)
        for label in generator.ANOMALIES:  # etykiety nie mogą trafić do bazy
            self.assertNotIn(label, stored)

        self.client.force_login(user)
        page = self.client.get(reverse("transactions"), {"duplicates": "on"}).context["page"]
        self.assertGreaterEqual(page.paginator.count, 16)

    def test_scoring(self):
        with tempfile.NamedTemporaryFile("w", suffix=".csv") as file:
            file.write("transaction_id,label\n1,a\n2,a\n3,b\n4,b\n")
            file.flush()
            row = evaluation.score_anomalies({"M": {1, 2, 3, 9}}, file.name)[0]
        self.assertEqual((row["precision"], row["recall"], row["by_kind"]), (0.75, 0.75, {"a": (2, 2), "b": (1, 2)}))

    def test_horizons_share_test_origins(self):
        values = [100.0 + i % 12 * 10 + i for i in range(48)]
        self.assertEqual({fc.compare(values, h, align=6)["origins"] for h in (1, 3, 6)}, {19})
