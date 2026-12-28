from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from ..forms import BudgetForm, MonthField
from ..models import Budget
from ..services.analytics import budget_status
from ..services.periods import add_months, month_label


def _month(value):
    field = MonthField(required=False)
    try:
        month = field.clean(value)
    except Exception:  # niepoprawny parametr adresu traktujemy jak brak wyboru
        month = None
    return month if month and 1970 <= month.year <= 2100 else timezone.localdate().replace(day=1)


def _url(month):
    return f"{reverse('budgets')}?month={month:%Y-%m}"


def index(request):
    month = _month(request.GET.get("month"))
    previous = add_months(month, -1)
    return render(request, "finance/budgets.html", {
        "month": month, "label": month_label(month), "previous": previous, "next": add_months(month, 1),
        "status": budget_status(request.user, month),
        "can_copy": Budget.objects.filter(user=request.user, month=previous).exists()})


def api_budgets(request):
    month = _month(request.GET.get("month"))
    status = budget_status(request.user, month)
    return JsonResponse({"currency": status["currency"], "rows": [
        {"name": r["name"], "limit": float(r["limit"]), "spent": float(r["spent"]),
         "percent": r["percent"], "state": r["state"]} for r in status["rows"]]})


def edit(request, pk=None):
    budget = get_object_or_404(Budget, pk=pk, user=request.user) if pk else None
    initial = None if pk else {"month": _month(request.GET.get("month"))}
    form = BudgetForm(request.POST or None, instance=budget, user=request.user, initial=initial)
    if form.is_valid():
        saved = form.save()
        messages.success(request, "Budżet zapisany." if pk else "Budżet dodany.")
        return redirect(_url(saved.month))
    return render(request, "finance/form.html", {
        "form": form, "title": "Edytuj budżet" if pk else "Nowy budżet",
        "submit": "Zapisz zmiany" if pk else "Dodaj budżet",
        "back": _url(budget.month if budget else initial["month"])})


def delete(request, pk):
    budget = get_object_or_404(Budget.objects.select_related("category"), pk=pk, user=request.user)
    if request.method == "POST":
        budget.delete()
        messages.success(request, "Budżet usunięty.")
        return redirect(_url(budget.month))
    return render(request, "finance/confirm.html", {
        "title": f"Usuń budżet: {budget.category}, {month_label(budget.month)}", "submit": "Usuń budżet",
        "back": _url(budget.month), "text": "Transakcje w tej kategorii pozostaną bez zmian."})


@require_POST
def copy_previous(request):
    """Kopiuje limity z poprzedniego miesiąca; istniejących budżetów nie nadpisuje."""
    month = _month(request.POST.get("month"))
    existing = set(Budget.objects.filter(user=request.user, month=month).values_list("category_id", flat=True))
    new = [Budget(user=request.user, category_id=b.category_id, month=month, limit_amount=b.limit_amount)
           for b in Budget.objects.filter(user=request.user, month=add_months(month, -1))
           if b.category_id not in existing]
    Budget.objects.bulk_create(new)
    messages.success(request, f"Skopiowane budżety: {len(new)}.")
    return redirect(_url(month))
