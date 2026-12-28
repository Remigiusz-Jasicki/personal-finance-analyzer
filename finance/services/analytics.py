"""Wskaźniki i zestawienia finansowe.

Transfery wewnętrzne są pomijane już przy pobieraniu danych, więc nie wpływają na żaden wskaźnik.
Kwoty liczone są w groszach (int64), dzięki czemu sumy w pandas są dokładne.
"""
from datetime import timedelta
from decimal import Decimal

import pandas as pd
from django.db.models import Sum
from django.utils import timezone

from ..models import Account, Budget, Transaction
from .periods import add_months, month_end, month_label

COLUMNS = ["date", "amount", "transaction_type", "category_id", "category__name"]
PALETTE_SIZE = 8


def base_currency(user):
    return user.finance_settings.base_currency


def scope(user, account=None):
    """Zwraca (rachunki, waluta, pominięte). Kwot w różnych walutach nigdy nie sumujemy."""
    if account:
        return [account], account.currency, []
    currency = base_currency(user)
    accounts = list(Account.objects.filter(user=user))
    return ([a for a in accounts if a.currency == currency], currency,
            [a for a in accounts if a.currency != currency])


def load_frame(accounts, start=None, end=None):
    queryset = Transaction.objects.filter(
        account__in=accounts, transaction_type__in=["income", "expense"])
    if start:
        queryset = queryset.filter(date__gte=start)
    if end:
        queryset = queryset.filter(date__lte=end)
    frame = pd.DataFrame.from_records(queryset.values_list(*COLUMNS), columns=COLUMNS)
    frame["date"] = pd.to_datetime(frame["date"])
    frame["cents"] = pd.Series([int(a * 100) for a in frame["amount"]], dtype="int64",
                               index=frame.index)
    return frame


def zl(cents):
    return round(int(cents) / 100, 2)


def _sum(frame, kind):
    return int(frame.loc[frame["transaction_type"] == kind, "cents"].sum())


def monthly_table(frame, start, end):
    """Suma przychodów i wydatków dla każdego miesiąca zakresu, również pustego."""
    months = pd.period_range(start, end, freq="M")
    table = pd.DataFrame(0, index=months, columns=["income", "expense"], dtype="int64")
    if not frame.empty:
        grouped = (frame.groupby([frame["date"].dt.to_period("M"), "transaction_type"])["cents"]
                   .sum().unstack(fill_value=0))
        table = grouped.reindex(index=months, columns=["income", "expense"], fill_value=0).astype("int64")
    return table


def average_months(accounts, start, end, today=None):
    """Miesiące, z których liczymy średnią.

    Bierzemy tylko pełne, zakończone miesiące od pierwszej transakcji, żeby trwający miesiąc
    nie zaniżał wyniku. Jeśli takich nie ma, używamy wszystkich miesięcy zakresu.
    """
    today = today or timezone.localdate()
    first = (Transaction.objects.filter(account__in=accounts).order_by("date")
             .values_list("date", flat=True).first())
    months, month = [], start.replace(day=1)
    while month <= end:
        months.append(month)
        month = add_months(month, 1)
    active = [m for m in months if first and month_end(m) >= first] or months
    full = [m for m in active if m >= start and month_end(m) <= end and month_end(m) < today]
    return (full, True) if full else (active, False)


def category_breakdown(frame, user_category_ids):
    """Wydatki według kategorii z udziałem procentowym i stałym numerem koloru."""
    expenses = frame[frame["transaction_type"] == "expense"]
    total = int(expenses["cents"].sum())
    if not total:
        return []
    grouped = (expenses.groupby(["category_id", "category__name"])["cents"].sum()
               .sort_values(ascending=False))
    rows, used = [], set()
    preferred = {pk: i for i, pk in enumerate(user_category_ids)}
    for (category_id, name), cents in grouped.items():
        # Kategoria zachowuje swój kolor niezależnie od filtra; zajęty kolor zastępuje kolejny wolny.
        slot = preferred.get(int(category_id), 0) % PALETTE_SIZE
        while slot in used and len(used) < PALETTE_SIZE:
            slot = (slot + 1) % PALETTE_SIZE
        if len(used) < PALETTE_SIZE:
            used.add(slot)
        rows.append({"id": int(category_id), "name": name, "amount": zl(cents),
                     "share": round(cents / total * 100, 1), "color": slot})
    return rows


def series(frame, start, end, granularity):
    """Szereg czasowy przychodów i wydatków: tygodniowy albo miesięczny."""
    if granularity == "month":
        table = monthly_table(frame, start, end)
        labels = [month_label(p.start_time.date()) for p in table.index]
    else:
        monday = start - timedelta(days=start.weekday())
        weeks = pd.date_range(monday, end, freq="W-MON")
        table = pd.DataFrame(0, index=weeks, columns=["income", "expense"], dtype="int64")
        if not frame.empty:
            week = frame["date"] - pd.to_timedelta(frame["date"].dt.weekday, unit="D")
            table = (frame.groupby([week, "transaction_type"])["cents"].sum()
                     .unstack(fill_value=0)
                     .reindex(index=weeks, columns=["income", "expense"], fill_value=0))
        labels = [f"od {d.day:02d}.{d.month:02d}.{d.year % 100:02d}" for d in weeks]
    return {"labels": labels, "income": [zl(v) for v in table["income"]],
            "expense": [zl(v) for v in table["expense"]]}


def analyze(user, period, account=None, granularity=""):
    accounts, currency, skipped = scope(user, account)
    frame = load_frame(accounts, period.start, period.end)
    income, expense = _sum(frame, "income"), _sum(frame, "expense")

    months, complete = average_months(accounts, period.start, period.end)
    table = monthly_table(frame, period.start, period.end)
    in_average = table.loc[[pd.Period(m, freq="M") for m in months]]
    count = len(months)

    if granularity not in ("week", "month"):
        granularity = "week" if period.days <= 62 else "month"

    changes, previous = [], None
    for month, row in table.iterrows():
        diff = None if previous is None else int(row["expense"]) - previous
        changes.append({
            "label": month_label(month.start_time.date()),
            "income": zl(row["income"]), "expense": zl(row["expense"]),
            "balance": zl(row["income"] - row["expense"]),
            "change": None if diff is None else zl(diff),
            "change_pct": round(diff / previous * 100, 1) if diff is not None and previous else None,
        })
        previous = int(row["expense"])

    category_ids = user.categories.filter(category_type="expense").order_by("pk").values_list("pk", flat=True)
    return {
        "currency": currency,
        "period": {"key": period.key, "start": period.start.isoformat(), "end": period.end.isoformat()},
        "empty": frame.empty,
        "count": len(frame),
        "income": zl(income), "expense": zl(expense), "balance": zl(income - expense),
        "avg_income": zl(round(in_average["income"].sum() / count)),
        "avg_expense": zl(round(in_average["expense"].sum() / count)),
        "avg_months": count, "avg_complete": complete,
        "categories": category_breakdown(frame, list(category_ids)),
        "granularity": granularity,
        "series": series(frame, period.start, period.end, granularity),
        "months": changes,
        "skipped_accounts": [f"{a.name} ({a.currency})" for a in skipped],
    }


def budget_status(user, month):
    """Wykorzystanie budżetów w danym miesiącu, liczone w walucie podstawowej."""
    accounts, currency, _ = scope(user)
    spent = dict(
        Transaction.objects.filter(account__in=accounts, transaction_type="expense",
                                   date__range=(month, month_end(month)))
        .order_by().values_list("category").annotate(total=Sum("amount"))
    )
    rows = []
    for budget in Budget.objects.filter(user=user, month=month).select_related("category"):
        used = spent.get(budget.category_id, Decimal("0"))
        percent = used / budget.limit_amount * 100
        state = "over" if used > budget.limit_amount else "near" if percent >= 80 else "ok"
        rows.append({"budget": budget, "name": budget.category.name, "limit": budget.limit_amount,
                     "spent": used, "left": budget.limit_amount - used,
                     "percent": round(float(percent), 1), "bar": min(round(float(percent), 1), 100),
                     "state": state})
    rows.sort(key=lambda r: -r["percent"])
    limit = sum((r["limit"] for r in rows), Decimal("0"))
    used = sum((r["spent"] for r in rows), Decimal("0"))
    return {
        "rows": rows, "currency": currency, "limit": limit, "spent": used, "left": limit - used,
        "percent": round(float(used / limit * 100), 1) if limit else None,
        "over": sum(r["state"] == "over" for r in rows),
    }
