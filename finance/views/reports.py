from datetime import datetime

from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone

from ..models import Account, AnomalyResult, ForecastRun, Transaction
from ..services.analytics import analyze, budget_status, load_frame, scope, zl
from ..services.periods import CHOICES, add_months, month_end, month_label, resolve_period


def _filters(request, default):
    period = resolve_period(request.GET, default)
    value = request.GET.get("account", "")
    account = (Account.objects.filter(user=request.user, pk=value).first()
               if value.isdecimal() and len(value) < 19 else None)
    return period, account


def _context(request, default):
    period, account = _filters(request, default)
    return period, account, {
        "period": period, "periods": CHOICES, "account": account,
        "accounts": Account.objects.filter(user=request.user),
        "data": analyze(request.user, period, account, request.GET.get("granularity", ""))}


def filters_from(request, default="last_12"):
    return _filters(request, default)


def dashboard(request):
    period, account, context = _context(request, "current_month")
    transactions = Transaction.objects.filter(account__user=request.user).select_related("account", "category")
    if account:
        transactions = transactions.filter(account=account)
    today = timezone.localdate()
    # Budżety są miesięczne: pokazujemy ostatni miesiąc wybranego okresu.
    budget_month = min(period.end, today).replace(day=1)
    data = context["data"]
    run = ForecastRun.objects.filter(user=request.user).select_related("category", "account").first()
    if run:
        results = list(run.results.all())
        best = next((r["method"] for r in run.comparison.get("rows", []) if r.get("best")), None)
        method = best if any(r.method == best for r in results) else results[0].method
        context["forecast"] = {"run": run, "is_best": method == best,
                               "rows": [r for r in results if r.method == method]}
    anomalies = AnomalyResult.objects.filter(transaction__account__user=request.user)
    if account:
        anomalies = anomalies.filter(transaction__account=account)
    top = max(data["income"], data["expense"]) or 1
    context.update({
        "recent": transactions.filter(date__range=(period.start, period.end))[:7],
        "has_accounts": bool(context["accounts"]),
        "budget": budget_status(request.user, budget_month), "budget_label": month_label(budget_month),
        "budget_month": budget_month,
        "anomaly_count": anomalies.values("transaction").distinct().count(),
        "anomaly_pending": anomalies.filter(review_status="pending").values("transaction").distinct().count(),
        "income_width": round(data["income"] / top * 100, 1),
        "expense_width": round(data["expense"] / top * 100, 1)})
    return render(request, "finance/dashboard.html", context)


def analysis(request):
    _, _, context = _context(request, "last_12")
    this_month = timezone.localdate().replace(day=1)
    context.update({"month_a": add_months(this_month, -2), "month_b": add_months(this_month, -1)})
    return render(request, "finance/analysis.html", context)


def api_summary(request):
    period, account = _filters(request, "last_12")
    return JsonResponse(analyze(request.user, period, account, request.GET.get("granularity", "")))


def api_compare_months(request):
    """Wydatki według kategorii w dwóch wskazanych miesiącach."""
    try:
        months = [datetime.strptime(request.GET.get(k, ""), "%Y-%m").date() for k in ("a", "b")]
        if any(not 1970 <= m.year <= 2100 for m in months):
            raise ValueError
    except ValueError:
        return JsonResponse({"error": "Wybierz dwa miesiące."}, status=400)
    _, account = _filters(request, "last_12")
    accounts, currency, _ = scope(request.user, account)
    sums = []
    for month in months:
        frame = load_frame(accounts, month, month_end(month))
        sums.append(frame[frame["transaction_type"] == "expense"].groupby("category__name")["cents"].sum().to_dict())
    names = sorted(set(sums[0]) | set(sums[1]), key=lambda n: -max(sums[0].get(n, 0), sums[1].get(n, 0)))
    return JsonResponse({
        "currency": currency, "labels": names,
        "series": [{"label": month_label(m), "values": [zl(s.get(n, 0)) for n in names],
                    "total": zl(sum(s.values()))} for m, s in zip(months, sums)]})
