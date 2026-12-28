import logging

from django.contrib import messages
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from ..forms import AnomalyForm
from ..models import Account, AnomalyResult
from ..services import anomalies as service

logger = logging.getLogger(__name__)
STATUSES = {"confirm": "confirmed", "reject": "rejected", "reset": "pending"}


def index(request):
    base = AnomalyResult.objects.filter(transaction__account__user=request.user)
    counts = {key: base.filter(review_status=key).count() for key in AnomalyResult.ReviewStatus.values}
    status = request.GET.get("status", "pending")
    method = request.GET.get("method", "")
    results = base.select_related("transaction__account", "transaction__category")
    if status in counts:
        results = results.filter(review_status=status)
    else:
        status = "all"
    if method in AnomalyResult.Method.values:
        results = results.filter(method=method)
    else:
        method = ""
    tabs = [(key, label, counts[key]) for key, label in AnomalyResult.ReviewStatus.choices]
    return render(request, "finance/anomalies.html", {
        "page": Paginator(results, 25).get_page(request.GET.get("page")), "status": status, "method": method,
        "methods": AnomalyResult.Method.choices, "tabs": [*tabs, ("all", "Wszystkie", sum(counts.values()))],
        "form": AnomalyForm(user=request.user), "ever_run": sum(counts.values()) > 0})


@require_POST
def run(request):
    form = AnomalyForm(request.POST, user=request.user)
    if not form.is_valid():
        messages.error(request, "Wybierz poprawny rachunek i czułość.")
        return redirect("anomalies")
    account = form.cleaned_data["account"]
    accounts = [account] if account else list(Account.objects.filter(user=request.user))
    # Kwoty w różnych walutach nie są porównywalne, więc każdą walutę analizujemy osobno.
    totals = {"transactions": 0, "new": 0, "total": 0}
    skipped, no_forest = set(), []
    for currency in sorted({a.currency for a in accounts}):
        try:
            info = service.analyze([a for a in accounts if a.currency == currency],
                                   form.cleaned_data["contamination"])
        except (ValueError, ArithmeticError):
            logger.warning("Błąd analizy anomalii", exc_info=True)
            messages.error(request, f"Nie udało się przeanalizować transakcji w walucie {currency}. "
                                    "Wybierz jeden rachunek albo inną czułość i spróbuj ponownie.")
            return redirect("anomalies")
        for key in totals:
            totals[key] += info[key]
        skipped |= set(info["skipped"])
        if info["transactions"] and not info["forest_ran"]:
            no_forest.append(currency)
    if not totals["transactions"]:
        messages.info(request, "Brak transakcji do przeanalizowania.")
        return redirect("anomalies")
    messages.success(request, f"Przeanalizowane transakcje: {totals['transactions']}. "
                              f"Oznaczenia: {totals['total']}, w tym nowe: {totals['new']}.")
    if skipped:
        messages.info(request, f"Metoda IQR pominęła kategorie z mniej niż {service.MIN_PER_CATEGORY} "
                               f"transakcjami: {', '.join(sorted(skipped))}.")
    if no_forest:
        messages.info(request, f"Isolation Forest wymaga co najmniej {service.MIN_FOR_FOREST} przychodów lub wydatków. "
                               f"Za mało danych w walucie: {', '.join(no_forest)}.")
    return redirect("anomalies")


@require_POST
def review(request, pk):
    result = get_object_or_404(AnomalyResult, pk=pk, transaction__account__user=request.user)
    if status := STATUSES.get(request.POST.get("decision")):
        result.review_status = status
        result.save(update_fields=["review_status"])
        messages.success(request, f"Status oznaczenia: {result.get_review_status_display().lower()}.")
    target = request.POST.get("status", "pending")
    return redirect(f"{reverse('anomalies')}?status={target if target in AnomalyResult.ReviewStatus.values else 'all'}")
