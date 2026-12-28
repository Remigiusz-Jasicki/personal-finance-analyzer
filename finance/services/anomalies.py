"""Wykrywanie nietypowych transakcji. Wynik to wskazówka – transakcje nie są zmieniane."""
import numpy as np
import pandas as pd
from django.db import transaction as db
from sklearn.ensemble import IsolationForest

from ..models import AnomalyResult, Transaction
from .fingerprint import normalize_text

MIN_PER_CATEGORY = 8
MIN_FOR_FOREST = 50
WEEKDAYS = ["poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela"]


def payee_key(description):
    """Uproszczona nazwa odbiorcy: pierwsze dwa wyrazy opisu bez liczb."""
    words = [w for w in normalize_text(description).split() if not any(c.isdigit() for c in w)]
    return " ".join(words[:2]) or "brak"


def load(accounts):
    rows = (Transaction.objects.filter(account__in=accounts)
            .exclude(transaction_type="internal_transfer")
            .values_list("pk", "date", "amount", "description", "category_id", "category__name",
                         "transaction_type"))
    frame = pd.DataFrame.from_records(
        rows, columns=["pk", "date", "amount", "description", "category_id", "category", "type"])
    frame["amount"] = frame["amount"].astype(float)
    frame["date"] = pd.to_datetime(frame["date"])
    # Kategoria należy do jednego typu, więc grupowanie po niej rozdziela też przychody i wydatki.
    frame["group"] = frame["category_id"].fillna(0).astype(int).astype(str) + frame["type"]
    return frame


def money(value):
    return f"{value:,.2f}".replace(",", "\u00a0").replace(".", ",")


def detect_iqr(frame):
    """Zwraca ({pk: (wynik, powód)}, [pominięte kategorie]). Granice liczone są w każdej kategorii."""
    found, skipped = {}, []
    for _, group in frame.groupby("group"):
        name = group["category"].iloc[0] or "bez kategorii"
        if len(group) < MIN_PER_CATEGORY:
            skipped.append(name)
            continue
        q1, q3 = np.percentile(group["amount"], [25, 75])
        iqr = q3 - q1
        low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        # Przy IQR = 0 granice wynoszą Q1 i Q3; wtedy wynik skalujemy 5% wartości typowej.
        unit = iqr if iqr > 0 else max(abs(q3) * 0.05, 0.01)
        for row in group[(group["amount"] < low) | (group["amount"] > high)].itertuples():
            distance = (row.amount - q3) if row.amount > high else (q1 - row.amount)
            found[row.pk] = (
                round(float(distance / unit), 2),
                f"Typowy zakres w kategorii {name}: {money(max(low, 0))}–{money(high)}",
            )
    return found, skipped


def build_features(frame):
    """Macierz cech modelu: kwota, kwota na tle kategorii, kategoria, kalendarz, częstotliwość."""
    log_amount = np.log1p(frame["amount"])
    median = log_amount.groupby(frame["group"]).transform("median")
    deviation = (log_amount - median).abs().groupby(frame["group"]).transform("median")
    features = pd.DataFrame(index=frame.index)
    features["amount"] = frame["amount"]
    if abs(frame["amount"].skew()) > 1:  # logarytm tylko przy wyraźnie skośnym rozkładzie
        features["log_amount"] = log_amount
    # Odchylenie od typowej kwoty w kategorii: czynsz nie jest porównywany z zakupami spożywczymi.
    features["amount_vs_category"] = (log_amount - median) / (deviation + 0.1)
    # Kodowanie cykliczne: niedziela sąsiaduje z poniedziałkiem, a 31. dzień z 1.
    for name, value, cycle in (("weekday", frame["date"].dt.weekday, 7),
                               ("monthday", frame["date"].dt.day - 1, 31)):
        features[f"{name}_sin"] = np.sin(2 * np.pi * value / cycle)
        features[f"{name}_cos"] = np.cos(2 * np.pi * value / cycle)
    payee = frame["description"].map(payee_key)
    features["payee_frequency"] = np.log1p(payee.map(payee.value_counts()))
    # Kategorię kodujemy częstością. Kilkanaście kolumn one-hot rozmyłoby losowe podziały drzew:
    # model oznaczałby całe rzadkie kategorie zamiast nietypowych kwot w ich obrębie.
    features["category_frequency"] = np.log1p(frame["group"].map(frame["group"].value_counts()))
    return features


def detect_isolation_forest(frame, contamination=0.02):
    """Zwraca {pk: (wynik, powód)}. Wynik z zakresu 0–1, im wyższy, tym bardziej nietypowa.

    Przychody i wydatki mają osobne modele: we wspólnym każda regularna pensja wyglądałaby
    na anomalię tylko dlatego, że jest znacznie większa od codziennych zakupów.
    """
    found = {}
    for _, part in frame.groupby("type"):
        if len(part) >= MIN_FOR_FOREST:
            found |= _forest(part, contamination)
    return found


def _forest(frame, contamination):
    features = build_features(frame).to_numpy()
    model = IsolationForest(n_estimators=300, contamination=contamination, random_state=42)
    flags = model.fit_predict(features) == -1
    scores = -model.score_samples(features)
    medians = frame.groupby("group")["amount"].transform("median")
    payee = frame["description"].map(payee_key)
    frequency = payee.map(payee.value_counts())
    found = {}
    for index in np.flatnonzero(flags):
        row = frame.iloc[index]
        count = int(frequency.iloc[index])
        reason = (f"Mediana w kategorii {row['category'] or 'bez kategorii'}: {money(medians.iloc[index])}; "
                  f"{WEEKDAYS[row['date'].weekday()]}, {row['date'].day}. dzień miesiąca; "
                  f"transakcje o podobnym opisie: {count}")
        found[int(row["pk"])] = (round(float(scores[index]), 3), reason)
    return found


@db.atomic
def analyze(accounts, contamination=0.02):
    """Przelicza anomalie wskazanych rachunków, zachowując decyzje użytkownika."""
    frame = load(accounts)
    info = {"transactions": len(frame), "skipped": [], "forest_ran": bool(len(frame)) and bool(frame["type"].value_counts().max() >= MIN_FOR_FOREST),
            "new": 0, "total": 0}
    iqr, info["skipped"] = detect_iqr(frame) if len(frame) else ({}, [])
    results = {"iqr": iqr, "isolation_forest": detect_isolation_forest(frame, contamination)}

    existing = {(a.transaction_id, a.method): a
                for a in AnomalyResult.objects.filter(transaction__account__in=accounts)}
    create, update = [], []
    for method, found in results.items():
        for pk, (score, reason) in found.items():
            current = existing.pop((pk, method), None)
            if current:
                current.score, current.reason = score, reason
                update.append(current)
            else:
                create.append(AnomalyResult(transaction_id=pk, method=method, score=score, reason=reason))
    # Znikają tylko niezweryfikowane oznaczenia, których ponowna analiza nie potwierdziła.
    AnomalyResult.objects.filter(
        pk__in=[a.pk for a in existing.values() if a.review_status == "pending"]).delete()
    AnomalyResult.objects.bulk_update(update, ["score", "reason"])
    AnomalyResult.objects.bulk_create(create)
    info["new"], info["total"] = len(create), len(create) + len(update)
    return info
