"""Zakresy dat używane w analizach."""
from dataclasses import dataclass
from datetime import date, timedelta

from django.utils import timezone
from django.utils.dateparse import parse_date

CHOICES = [
    ("current_month", "Bieżący miesiąc"),
    ("previous_month", "Poprzedni miesiąc"),
    ("last_3", "Ostatnie 3 miesiące"),
    ("last_6", "Ostatnie 6 miesięcy"),
    ("last_12", "Ostatnie 12 miesięcy"),
    ("custom", "Wybrany zakres dat"),
]
MONTHS = ["sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru"]


@dataclass(frozen=True)
class Period:
    key: str
    start: date
    end: date
    error: str = ""

    @property
    def days(self):
        return (self.end - self.start).days + 1


def add_months(day, count):
    """Pierwszy dzień miesiąca przesuniętego o `count` względem miesiąca daty `day`."""
    index = day.year * 12 + day.month - 1 + count
    return date(index // 12, index % 12 + 1, 1)


def month_end(day):
    return add_months(day, 1) - timedelta(days=1)


def month_label(day):
    return f"{MONTHS[day.month - 1]} {day.year}"


def resolve_period(params, default="last_12", today=None):
    """Zamienia parametry zapytania na zakres dat. „Ostatnie N miesięcy” zawiera bieżący miesiąc."""
    today = today or timezone.localdate()
    first = today.replace(day=1)
    key = params.get("period") or default
    if key == "custom":
        try:
            start, end = parse_date(params.get("start", "")), parse_date(params.get("end", ""))
        except ValueError:
            start = end = None
        if start and end and start <= end and start.year >= 1970 and end.year <= 2100:
            return Period("custom", start, end)
        fallback = resolve_period({}, default, today)
        return Period("custom", fallback.start, fallback.end,
                      "Podaj poprawny zakres: data początkowa nie może być późniejsza niż końcowa.")
    if key == "previous_month":
        return Period(key, add_months(first, -1), first - timedelta(days=1))
    months = {"current_month": 1, "last_3": 3, "last_6": 6, "last_12": 12}
    if key not in months:
        key = default
    return Period(key, add_months(first, 1 - months[key]), month_end(first))
