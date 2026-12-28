from decimal import Decimal

from django.contrib import messages
from django.db.models import Count, DecimalField, F, Q, Sum
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from ..forms import AccountForm
from ..models import Account


def index(request):
    def total(condition):
        return Coalesce(Sum("transactions__amount", filter=condition), Decimal("0"),
                        output_field=DecimalField(max_digits=16, decimal_places=2))

    accounts = Account.objects.filter(user=request.user).annotate(
        inflow=total(Q(transactions__transaction_type="income") | Q(transactions__transfer_direction="in")),
        outflow=total(Q(transactions__transaction_type="expense") | Q(transactions__transfer_direction="out")),
        count=Count("transactions"),
    ).annotate(balance=F("opening_balance") + F("inflow") - F("outflow"))
    return render(request, "finance/accounts.html", {"accounts": accounts})


def edit(request, pk=None):
    account = get_object_or_404(Account, pk=pk, user=request.user) if pk else None
    form = AccountForm(request.POST or None, instance=account, user=request.user)
    if form.is_valid():
        form.save()
        messages.success(request, "Rachunek zapisany." if pk else "Rachunek dodany.")
        return redirect("accounts")
    return render(request, "finance/form.html", {
        "form": form, "title": "Edytuj rachunek" if pk else "Nowy rachunek",
        "submit": "Zapisz zmiany" if pk else "Dodaj rachunek", "back": reverse("accounts")})


def delete(request, pk):
    account = get_object_or_404(Account, pk=pk, user=request.user)
    if request.method == "POST":
        account.delete()
        messages.success(request, f"Rachunek „{account.name}” usunięty.")
        return redirect("accounts")
    return render(request, "finance/confirm.html", {
        "title": f"Usuń rachunek „{account.name}”", "submit": "Usuń rachunek", "back": reverse("accounts"),
        "text": f"Razem z rachunkiem usuniemy zapisane na nim transakcje (liczba: {account.transactions.count()}). "
                "Tej operacji nie można cofnąć."})
