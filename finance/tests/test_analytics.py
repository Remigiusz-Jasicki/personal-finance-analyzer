from datetime import date
from unittest.mock import patch

import numpy as np
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from finance.models import Account, AnomalyResult, ForecastResult, ForecastRun, Transaction
from finance.services import anomalies, forecasting as fc, transfers
from finance.services.analytics import analyze
from finance.services.periods import Period, add_months, resolve_period

from .base import FinanceTestCase

YEAR = Period("custom", date(2026, 1, 1), date(2026, 3, 31))


class PeriodTests(SimpleTestCase):
    def test_ranges(self):
        today = date(2026, 1, 31)
        expected = {"current_month": (date(2026, 1, 1), date(2026, 1, 31)),
                    "previous_month": (date(2025, 12, 1), date(2025, 12, 31)),
                    "last_3": (date(2025, 11, 1), date(2026, 1, 31)), "last_12": (date(2025, 2, 1), date(2026, 1, 31))}
        for key, bounds in expected.items():
            period = resolve_period({"period": key}, today=today)
            self.assertEqual((period.start, period.end), bounds)
        self.assertTrue(resolve_period({"period": "custom", "start": "2026-02-01", "end": "2026-01-01"}).error)
        self.assertTrue(resolve_period({"period": "custom", "start": "2026-02-31", "end": "x"}).error)


class AnalyticsTests(FinanceTestCase):
    def test_transfers_do_not_affect_results(self):
        self.tx(3000, kind="income", day=date(2026, 1, 1))
        self.tx("0.10", text="Lidl", day=date(2026, 1, 2))
        self.tx("0.20", text="Orlen", day=date(2026, 2, 2))
        transfers.link(self.tx(500), self.tx(500, kind="income", account=self.savings))
        data = analyze(self.user, YEAR)
        self.assertEqual((data["income"], data["expense"], data["balance"]), (3000, 0.3, 2999.7))
        self.assertEqual({c["name"]: c["share"] for c in data["categories"]}, {"Transport": 66.7, "Jedzenie": 33.3})
        self.assertEqual((data["avg_months"], data["avg_income"]), (3, 1000))
        self.assertEqual([m["change"] for m in data["months"]], [None, 0.1, -0.2])

    def test_currencies_are_not_mixed(self):
        euro = Account.objects.create(user=self.user, name="Euro", currency="EUR")
        self.tx(100)
        self.tx(70, account=euro)
        data = analyze(self.user, YEAR)
        self.assertEqual((data["expense"], data["skipped_accounts"]), (100, ["Euro (EUR)"]))
        self.assertEqual(analyze(self.user, YEAR, euro)["expense"], 70)

    def test_weekly_series_covers_everything(self):
        self.tx(10, day=date(2026, 1, 1))
        self.tx(15, day=date(2026, 3, 31))
        self.assertEqual(sum(analyze(self.user, YEAR, granularity="week")["series"]["expense"]), 25)

    def test_pages_and_api_work_without_and_with_data(self):
        for _ in range(2):
            for name in ("dashboard", "analysis", "transactions", "transfers", "categories", "budgets", "forecast",
                         "anomalies", "import", "settings", "accounts", "api_summary", "api_budgets"):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
            self.tx(10, day=timezone.localdate())
        self.assertEqual(self.client.get(reverse("api_compare_months"), {"a": "2026-02", "b": "2026-03"}).status_code, 200)
        self.assertEqual(self.client.get(reverse("api_compare_months"), {"a": "x"}).status_code, 400)


class ForecastMethodTests(SimpleTestCase):
    season = np.array([10, 20, 30, 40, 50, 60, 50, 40, 30, 20, 10, 0], dtype=float)

    def test_naive_methods(self):
        self.assertEqual(list(fc.predict("naive", [1, 2, 7], 3)[0]), [7, 7, 7])
        values = list(range(1, 25))
        self.assertEqual(list(fc.predict("seasonal_naive", values, 3)[0]), [13, 14, 15])

    def test_holt_winters_recovers_trend_and_season(self):
        trend = 1000 + 5 * np.arange(48)
        series = trend + np.tile(self.season, 4)
        predicted, parameters = fc.predict("holt_winters", series[:42], 6)
        np.testing.assert_allclose(predicted, series[42:], rtol=0.01)
        self.assertEqual(parameters["długość sezonu"], 12)

    def test_minimum_history(self):
        for method, length in (("holt_winters", 23), ("seasonal_naive", 11)):
            with self.assertRaises(fc.NotEnoughData):
                fc.predict(method, np.arange(length), 1)
            self.assertEqual(len(fc.predict(method, np.arange(length + 1) + 5.0, 1)[0]), 1)

    def test_metrics_match_manual_calculation(self):
        values = np.arange(1.0, 27)  # trend liniowy: błąd naiwny rośnie o 1 na krok
        with patch.object(fc, "holt_winters", wraps=fc.holt_winters):
            result = fc.compare(values, 1)
        self.assertEqual(result["origins"], 2)
        rows = {r["method"]: r for r in result["rows"]}
        self.assertEqual((rows["naive"]["mae"], rows["naive"]["rmse"]), (1, 1))
        self.assertEqual(rows["naive"]["mase"], round(1 / 12, 3))
        self.assertEqual((rows["seasonal_naive"]["mae"], rows["seasonal_naive"]["mase"]), (12, 1))

    def test_training_never_sees_test_data(self):
        values, seen = np.arange(1.0, 31), []

        def spy(train, horizon):
            seen.append(train.copy())
            return np.repeat(train[-1], horizon), {}

        with patch.dict(fc.METHODS, {m: spy for m in fc.METHODS}):
            fc.compare(values, 3)
        lengths = [len(t) for t in seen]
        self.assertEqual(lengths, [24, 25, 26, 27] * 3)  # te same punkty odcięcia dla każdej metody
        self.assertTrue(all(np.array_equal(t, values[:len(t)]) for t in seen))

    def test_insufficient_data_gives_messages(self):
        self.assertFalse(fc.compare(np.arange(10.0), 3)["available"])
        partial = {r["method"]: r for r in fc.compare(np.arange(1.0, 21), 3)["rows"]}
        self.assertIsNone(partial["holt_winters"]["mae"])
        self.assertIn("Wymaga", partial["holt_winters"]["message"])
        constant = fc.compare(np.repeat(100.0, 30), 1)
        self.assertEqual(constant["metric"], "MAE")
        self.assertIsNone(constant["rows"][0]["mase"])


class ForecastViewTests(FinanceTestCase):
    def history(self, months):
        first = add_months(timezone.localdate(), -months)
        for index in range(months + 1):
            self.tx(100 + index % 12, day=add_months(first, index), text="Lidl")

    def post(self, **data):
        return self.client.post(reverse("forecast"), {"method": "all", "horizon": 3, "history": "all", **data})

    def test_run_is_saved_and_skips_current_month(self):
        self.history(30)
        run_url = self.post(category=self.category("Jedzenie").pk).url
        run = ForecastRun.objects.get()
        self.assertEqual(len(run.history), 30)
        self.assertEqual(ForecastResult.objects.count(), 9)
        self.assertEqual(run.results.first().forecast_month, timezone.localdate().replace(day=1))
        self.assertContains(self.client.get(run_url), "Najlepszy wynik")
        self.assertEqual(len(self.client.get(reverse("api_forecast", args=[run.pk])).json()["forecasts"]), 3)

    def test_short_history(self):
        self.history(14)
        self.assertContains(self.post(method="holt_winters"), "potrzeba co najmniej 24")
        self.assertFalse(ForecastRun.objects.exists())
        self.post()
        self.assertEqual({r.method for r in ForecastResult.objects.all()}, {"naive", "seasonal_naive"})

    def test_transfers_are_ignored_and_empty_is_reported(self):
        transfers.link(self.tx(500), self.tx(500, kind="income", account=self.savings))
        self.assertTrue(self.post().context["form"].errors)


class AnomalyTests(FinanceTestCase):
    def fill(self):
        for index in range(60):
            self.tx(40 + index % 10, day=add_months(date(2026, 1, 1), index % 6).replace(day=index % 27 + 1),
                    text="Lidl zakupy")
            if index < 12:
                self.tx(2000 + index, day=add_months(date(2025, 6, 1), index), text="Czynsz",
                        category=self.category("Mieszkanie"))
        return self.tx(900, text="Lidl impreza")

    def test_both_methods_find_outlier_in_category_context(self):
        outlier = self.fill()
        before = Transaction.objects.count()
        anomalies.analyze([self.account])
        self.assertEqual(set(AnomalyResult.objects.filter(transaction=outlier).values_list("method", flat=True)),
                         {"iqr", "isolation_forest"})
        self.assertFalse(AnomalyResult.objects.filter(method="iqr", transaction__description="Czynsz").exists())
        self.assertEqual(Transaction.objects.count(), before)

    def test_iqr_bounds(self):
        for amount in (10, 11, 12, 13, 14, 15, 16, 17):
            self.tx(amount)
        # Q1 = 11,75; Q3 = 15,25; IQR = 3,5; górna granica = 20,5
        inside, outside = self.tx("18.00"), self.tx(40)
        found, _ = anomalies.detect_iqr(anomalies.load([self.account]))
        self.assertIn(outside.pk, found)
        self.assertNotIn(inside.pk, found)

    def test_review_survives_reanalysis(self):
        outlier = self.fill()
        self.client.post(reverse("anomalies_run"), {"contamination": "0.02"})
        result = AnomalyResult.objects.get(transaction=outlier, method="iqr")
        self.client.post(reverse("anomaly_review", args=[result.pk]), {"decision": "reject"})
        self.client.post(reverse("anomalies_run"), {"contamination": "0.02"})
        result.refresh_from_db()
        self.assertEqual(result.review_status, "rejected")

    def test_small_dataset(self):
        self.tx(10)
        response = self.client.post(reverse("anomalies_run"), {"contamination": "0.02"}, follow=True)
        self.assertContains(response, "Isolation Forest wymaga co najmniej 50")
