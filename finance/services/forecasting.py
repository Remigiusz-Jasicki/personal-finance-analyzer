"""Prognozowanie miesięcznych wydatków i ocena jakości metod.

Wszystkie metody dostają ten sam szereg miesięczny i ten sam horyzont. Ocena (rolling-origin)
trenuje model wyłącznie na danych sprzed punktu odcięcia.
"""
import logging
import warnings

import numpy as np
import pandas as pd
from django.db.models import Max, Min
from django.utils import timezone
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from ..models import ForecastResult, ForecastRun, Transaction
from .analytics import load_frame, monthly_table, scope
from .periods import add_months, month_end

logger = logging.getLogger(__name__)
SEASON = 12
MIN_HISTORY = {"naive": 1, "seasonal_naive": SEASON, "holt_winters": 2 * SEASON}
MAX_ORIGINS = 24
LABELS = dict(ForecastResult.Method.choices)


class NotEnoughData(ValueError):
    pass


def naive(train, horizon):
    return np.repeat(train[-1], horizon), {}


def seasonal_naive(train, horizon):
    return np.array([train[len(train) - SEASON + step % SEASON] for step in range(horizon)]), {
        "długość sezonu": SEASON}


def holt_winters(train, horizon):
    """Addytywny model Holta-Wintersa: poziom + trend + sezonowość o długości 12."""
    if np.ptp(train) == 0:
        # Szereg stały: poziom równa się wartości, a trend i sezonowość są zerowe.
        return np.repeat(train[-1], horizon), {"uwaga": "szereg stały", "długość sezonu": SEASON}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        # Stany początkowe z heurystyki: przy 24 obserwacjach estymowanie ich razem
        # z parametrami wygładzania prowadziłoby do przeuczenia.
        fit = ExponentialSmoothing(
            train, trend="add", seasonal="add", seasonal_periods=SEASON,
            initialization_method="heuristic",
        ).fit(optimized=True)
        predicted = np.asarray(fit.forecast(horizon), dtype=float)
    if not np.all(np.isfinite(predicted)):
        raise NotEnoughData("Model nie zbiegł się dla tych danych.")
    return np.maximum(predicted, 0), {  # wydatki nie mogą być ujemne
        "alfa (poziom)": round(float(fit.params["smoothing_level"]), 4),
        "beta (trend)": round(float(fit.params["smoothing_trend"]), 4),
        "gamma (sezonowość)": round(float(fit.params["smoothing_seasonal"]), 4),
        "długość sezonu": SEASON,
    }


METHODS = {"naive": naive, "seasonal_naive": seasonal_naive, "holt_winters": holt_winters}


def predict(method, train, horizon):
    train = np.asarray(train, dtype=float)
    if len(train) < MIN_HISTORY[method]:
        raise NotEnoughData(
            f"{LABELS[method]}: potrzeba co najmniej {MIN_HISTORY[method]} mies. historii, "
            f"a wybrany okres ma {len(train)}.")
    try:
        return METHODS[method](train, horizon)
    except NotEnoughData:
        raise
    except (ValueError, ArithmeticError, np.linalg.LinAlgError) as error:
        logger.warning("Błąd obliczeń metody %s", method, exc_info=True)
        raise NotEnoughData(f"{LABELS[method]}: nie udało się obliczyć prognozy dla tych danych. "
                            "Wybierz inny okres analizy lub inną metodę.") from error


def seasonal_scale(train):
    """Mianownik MASE: średni bezwzględny błąd sezonowej metody naiwnej na danych treningowych."""
    train = np.asarray(train, dtype=float)
    if len(train) <= SEASON:
        return None
    scale = float(np.mean(np.abs(train[SEASON:] - train[:-SEASON])))
    return scale if scale > 0 else None


def compare(values, horizon, align=None):
    """Rolling-origin: rosnące okno treningowe, te same punkty odcięcia dla każdej metody.

    `align` to najdłuższy z porównywanych horyzontów; dzięki niemu różne horyzonty mają wspólne
    punkty odcięcia.
    """
    align = max(horizon, align or horizon)
    values = np.asarray(values, dtype=float)
    n = len(values)
    if n >= MIN_HISTORY["holt_winters"] + align:
        first_origin, methods = MIN_HISTORY["holt_winters"], list(METHODS)
    elif n >= SEASON + 1 + align:
        first_origin, methods = SEASON + 1, ["naive", "seasonal_naive"]
    else:
        return {"available": False, "message": (
            f"Porównanie wymaga co najmniej {SEASON + 1 + horizon} mies. historii przy tym horyzoncie "
            f"(dla modelu Holt-Winters {2 * SEASON + horizon}), a wybrany okres ma {n}.")}

    origins = list(range(first_origin, n - align + 1))[-MAX_ORIGINS:]
    scales = [seasonal_scale(values[:o]) for o in origins]
    rows = []
    for method in METHODS:
        row = {"method": method, "label": LABELS[method], "mae": None, "rmse": None, "mase": None,
               "message": ""}
        rows.append(row)
        if method not in methods:
            row["message"] = f"Wymaga co najmniej {2 * SEASON + horizon} mies. historii"
            continue
        try:
            errors = np.array([predict(method, values[:o], horizon)[0] - values[o:o + horizon]
                               for o in origins])
        except (NotEnoughData, ValueError, np.linalg.LinAlgError):
            row["message"] = "Modelu nie udało się dopasować do części danych"
            continue
        row["mae"] = round(float(np.mean(np.abs(errors))), 2)
        row["rmse"] = round(float(np.sqrt(np.mean(errors ** 2))), 2)
        if all(scales):
            row["mase"] = round(float(np.mean(np.abs(errors) / np.array(scales)[:, None])), 3)
        else:
            row["message"] = "MASE niedostępne: sezonowy błąd naiwny na danych treningowych wynosi 0"

    metric = "mase" if any(r["mase"] is not None for r in rows) else "mae"
    best_value = min(r[metric] for r in rows if r[metric] is not None)
    for row in rows:
        row["best"] = row[metric] == best_value
    return {"available": True, "rows": rows, "metric": metric.upper(), "origins": len(origins),
            "horizon": horizon, "first_origin": first_origin}


def monthly_history(user, account=None, category=None, start=None, end=None):
    """Miesięczne wydatki jako lista (miesiąc, kwota) oraz ostrzeżenia o jakości danych.

    Trwający miesiąc jest pomijany, bo jest niepełny. Miesiące bez wydatków mają wartość 0.
    """
    accounts, currency, skipped = scope(user, account)
    today = timezone.localdate()
    bounds = Transaction.objects.filter(account__in=accounts).aggregate(first=Min("date"), last=Max("date"))
    if not bounds["first"]:
        return [], currency, []
    first = max(filter(None, [bounds["first"].replace(day=1), start]))
    last_complete = add_months(today, -1)
    last = min(filter(None, [last_complete, bounds["last"].replace(day=1), end]))
    if first > last:
        return [], currency, []
    frame = load_frame(accounts, first, month_end(last))
    any_activity = set(frame["date"].dt.to_period("M"))
    if category:
        frame = frame[frame["category_id"] == category.pk]
    table = monthly_table(frame, first, last)
    messages = []
    if skipped:
        messages.append("Pominięto rachunki w innej walucie: "
                        + ", ".join(f"{a.name} ({a.currency})" for a in skipped) + ".")
    gaps = sum(month not in any_activity for month in table.index)
    if gaps:
        messages.append(f"Miesięcy bez żadnych transakcji: {gaps}. Przyjęto w nich wydatki 0, "
                        "co może zniekształcać prognozę.")
    return ([(p.start_time.date(), int(v) / 100) for p, v in table["expense"].items()],
            currency, messages)


def run_forecast(user, methods, horizon, account=None, category=None, months=None, start=None, end=None):
    """Liczy prognozę, porównuje metody i zapisuje wynik. Zwraca ForecastRun."""
    history, currency, messages = monthly_history(user, account, category, start, end)
    if months:
        history = history[-months:]
    if not history:
        raise NotEnoughData("W wybranym zakresie nie ma żadnego zakończonego miesiąca z transakcjami. "
                            "Dodaj lub zaimportuj transakcje albo zmień okres analizy.")
    values = [v for _, v in history]
    if not any(values):
        raise NotEnoughData("W wybranym okresie nie ma takich wydatków. Zmień kategorię, rachunek lub okres.")

    training = f"{history[0][0]:%Y-%m} – {history[-1][0]:%Y-%m}"
    predictions = {}
    for method in methods:
        try:
            predictions[method] = predict(method, values, horizon)
        except NotEnoughData as error:
            messages.append(str(error))
    if not predictions:
        raise NotEnoughData(messages[-1])

    run = ForecastRun.objects.create(
        user=user, account=account, category=category, currency=currency, horizon=horizon,
        history=[[f"{m:%Y-%m}", v] for m, v in history],
        comparison=compare(values, horizon), messages=messages,
    )
    ForecastResult.objects.bulk_create(
        ForecastResult(
            run=run, user=user, category=category, method=method, horizon=horizon,
            forecast_month=add_months(history[-1][0], step + 1),
            predicted_amount=round(float(amount), 2), parameters=parameters, training_period=training,
        )
        for method, (amounts, parameters) in predictions.items()
        for step, amount in enumerate(amounts)
    )
    return run
