"""Pomiary jakości i wydajności. Funkcje zwracają liczby, a raport składa polecenie evaluate_app."""
import csv
import json
import platform
import statistics
import time
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import numpy as np
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse

from ..models import Account, ImportSession, Transaction
from ..services import anomalies, csv_import, forecasting
from ..services.analytics import analyze
from ..services.periods import Period, add_months, month_end

SAMPLES = Path(settings.BASE_DIR) / "sample_data"
HORIZONS = (1, 3, 6)


def environment():
    with connection.cursor() as cursor:
        cursor.execute("SHOW server_version")
        database = cursor.fetchone()[0]
    import os

    import django
    return {"system": f"{platform.system()} {platform.machine()}", "procesory": os.cpu_count(),
            "python": platform.python_version(), "django": django.get_version(), "postgresql": database.split()[0]}


# --- 15.2 Import ----------------------------------------------------------------------------

def _outcome(row):
    if row.errors:
        return "blad"
    if row.duplicate:
        return "duplikat"
    return f"ok|{row.date}|{row.amount:.2f}|{row.transaction_type}"


def import_accuracy(account):
    """Procent rekordów potraktowanych zgodnie z sample_data/expected.json."""
    results = []
    for name, expected in json.loads((SAMPLES / "expected.json").read_text(encoding="utf-8")).items():
        content = (SAMPLES / name).read_bytes()
        try:
            _, rows = csv_import.validate(content, csv_import.detect(content), account)
            actual = {str(r.line): _outcome(r) for r in rows}
        except csv_import.CsvError:
            actual = "odrzucony"
        if isinstance(expected, str) or isinstance(actual, str):
            total, correct = 1, int(expected == actual)
        else:
            total = len(expected.keys() | actual.keys())
            correct = sum(actual.get(line) == value for line, value in expected.items())
        results.append({"file": name, "total": total, "correct": correct})
    return results


# --- 15.3 Analiza finansowa -----------------------------------------------------------------

def reference_summary(records, start, end):
    """Wartości referencyjne liczone w czystym Pythonie z rekordów generatora, bez kodu aplikacji."""
    chosen = [r for r in records if start <= r.day <= end and r.kind != "internal_transfer"]
    total = {k: sum((r.amount for r in chosen if r.kind == k), Decimal(0)) for k in ("income", "expense")}
    months, categories = defaultdict(lambda: [Decimal(0), Decimal(0)]), defaultdict(Decimal)
    for r in chosen:
        months[r.day.year, r.day.month][r.kind == "expense"] += r.amount
        if r.kind == "expense":
            categories[r.category] += r.amount
    shares = {name: (value * 100 / total["expense"]).quantize(Decimal("0.1"), ROUND_HALF_UP)
              for name, value in categories.items()}
    return {**total, "balance": total["income"] - total["expense"], "months": months, "categories": categories,
            "shares": shares}


def check_finance(user, records, start, end):
    """Zwraca {obszar: (liczba porównań, liczba zgodnych)}."""
    expected, actual = reference_summary(records, start, end), analyze(user, Period("custom", start, end))
    money = lambda value: Decimal(str(value))  # noqa: E731
    checks = {name: [expected[key] == money(actual[key])]
              for name, key in (("Suma przychodów", "income"), ("Suma wydatków", "expense"), ("Saldo", "balance"))}
    months = list(expected["months"])
    first = date(start.year, start.month, 1)
    position = {(add_months(first, i).year, add_months(first, i).month): m for i, m in enumerate(actual["months"])}
    checks["Agregacje miesięczne"] = [
        expected["months"][key] == [money(position[key]["income"]), money(position[key]["expense"])] for key in months]
    categories = {c["name"]: c for c in actual["categories"]}
    checks["Agregacje według kategorii"] = [
        name in categories and money(categories[name]["amount"]) == value for name, value in expected["categories"].items()]
    checks["Udziały procentowe"] = [
        name in categories and abs(money(categories[name]["share"]) - value) <= Decimal("0.1")
        for name, value in expected["shares"].items()]
    # Kontrola wykluczenia: po doliczeniu transferów sumy muszą być inne niż w aplikacji.
    transfers = sum((r.amount for r in records if r.kind == "internal_transfer" and r.direction == "out"
                     and start <= r.day <= end), Decimal(0))
    checks["Wykluczenie transferów"] = [transfers > 0 and money(actual["expense"]) == expected["expense"]
                                        and money(actual["expense"]) != expected["expense"] + transfers]
    return {name: (len(values), sum(values)) for name, values in checks.items()}


# --- 15.4 Prognozy --------------------------------------------------------------------------

def forecast_quality(users):
    """Średnie miary po użytkownikach; wszystkie horyzonty i metody mają wspólne punkty odcięcia."""
    results = []
    for horizon in HORIZONS:
        runs = []
        for user in users:
            history, _, _ = forecasting.monthly_history(user)
            runs.append(forecasting.compare([v for _, v in history], horizon, align=max(HORIZONS)))
        for position, method in enumerate(forecasting.METHODS):
            rows = [run["rows"][position] for run in runs]
            results.append({"horizon": horizon, "method": forecasting.LABELS[method], "origins": runs[0]["origins"],
                            **{m: float(np.mean([r[m] for r in rows])) for m in ("mae", "rmse", "mase")},
                            "wins": sum(r["best"] for r in rows)})
    return results


# --- 15.5 Anomalie --------------------------------------------------------------------------

def detect_anomalies(users):
    """Uruchamia oba algorytmy z ustawieniami domyślnymi. Funkcja nie zna etykiet ani ich pliku."""
    flagged = {"IQR": set(), "Isolation Forest": set()}
    for user in users:
        frame = anomalies.load(list(Account.objects.filter(user=user)))
        flagged["IQR"] |= set(anomalies.detect_iqr(frame)[0])
        flagged["Isolation Forest"] |= set(anomalies.detect_isolation_forest(frame))
    return flagged


def score_anomalies(flagged, labels_file):
    """Porównuje gotowe wskazania z etykietami wczytanymi dopiero teraz."""
    with open(labels_file, encoding="utf-8") as file:
        labels = {int(row["transaction_id"]): row["label"] for row in csv.DictReader(file)}
    results = []
    for method, found in flagged.items():
        hits = found & labels.keys()
        kinds = {kind: [pk for pk, label in labels.items() if label == kind] for kind in sorted(set(labels.values()))}
        results.append({
            "method": method, "flagged": len(found), "tp": len(hits), "fp": len(found) - len(hits),
            "fn": len(labels) - len(hits), "precision": len(hits) / len(found) if found else None,
            "recall": len(hits) / len(labels),
            "by_kind": {kind: (sum(pk in found for pk in pks), len(pks)) for kind, pks in kinds.items()}})
    return results


# --- 15.6 Wydajność -------------------------------------------------------------------------

def big_csv(start, count):
    """Poprawny plik CSV z niepowtarzalnymi rekordami rozłożonymi na 48 miesięcy."""
    names = ["Biedronka zakupy", "Orlen paliwo", "Allegro zamówienie", "Apteka", "Kino bilety", "Czynsz", "Nieznany sklep"]
    lines = ["Data;Opis;Kwota"]
    for i in range(count):
        sign = "" if i % 25 == 0 else "-"
        lines.append(f"{start + timedelta(days=i * 1460 // count)};{names[i % 7]} {i};{sign}{20 + i % 180},{i % 100:02d}")
    return "\n".join(lines).encode()


@override_settings(ALLOWED_HOSTS=["localhost"])
def performance(username, password, start, repeats=7):
    """Mierzy pełne żądania HTTP przez aplikację (middleware, baza, szablony), bez czasu sieci i przeglądarki."""
    user = get_user_model().objects.create_user(username, f"{username}@example.com", password)
    account = Account.objects.create(user=user, name="Konto")
    client = Client(SERVER_NAME="localhost")
    client.force_login(user)

    def timed(action):
        begin = time.perf_counter()
        response = action()
        elapsed = time.perf_counter() - begin
        if response.status_code not in (200, 302):
            raise RuntimeError(f"Nieoczekiwany kod odpowiedzi: {response.status_code}")
        return elapsed

    imports = []
    for part in range(2):  # drugi import trafia na konto, które ma już 5000 transakcji
        content = big_csv(start + timedelta(days=part), 5000)
        steps = {"Wczytanie i rozpoznanie": timed(lambda: client.post(reverse("import"), {
            "account": account.pk, "file": SimpleUploadedFile("duzy.csv", content)}))}
        session = ImportSession.objects.get(user=user, status="draft")
        url = reverse("import_review", args=[session.pk])
        steps["Walidacja i podgląd"] = timed(lambda: client.get(url))
        steps["Zapis do bazy"] = timed(lambda: client.post(url))
        session.refresh_from_db()
        imports.append({"saved": session.summary["saved"], "steps": steps, "total": sum(steps.values())})

    anomalies.analyze([account])
    forecasting.run_forecast(user, list(forecasting.METHODS), 3)
    pages = []
    for label, params in (("Bieżący miesiąc", {"period": "current_month"}), ("Ostatnie 12 miesięcy", {"period": "last_12"}),
                          ("Całe 48 miesięcy", {"period": "custom", "start": start, "end": start + timedelta(days=1500)})):
        # Pulpit to strona oraz jedno zapytanie o dane, z którego korzystają oba wykresy.
        times = [timed(lambda: client.get(reverse("dashboard"), params)) + timed(lambda: client.get(reverse("api_summary"), params))
                 for _ in range(repeats)]
        pages.append({"period": label, "first": times[0], "median": statistics.median(times), "max": max(times)})
    return {"imports": imports, "pages": pages, "transactions": Transaction.objects.filter(account=account).count(),
            "repeats": repeats}
