from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from ..forms import TransactionFilterForm, TransactionForm
from ..models import Account, Category, DismissedTransfer, Transaction
from ..services import transfers as transfer_service
from ..services.categorize import assign_auto_category, reapply_rules

SORTS = {"date": "date", "description": "description", "category": "category__name",
         "account": "account__name", "type": "transaction_type", "amount": "amount"}
COLUMNS = [("date", "Data"), ("description", "Opis"), ("category", "Kategoria"), ("account", "Rachunek"),
           ("type", "Typ"), ("amount", "Kwota")]


def _own(request, pk):
    return get_object_or_404(
        Transaction.objects.select_related("account", "account__user", "category", "transfer_group"),
        pk=pk, account__user=request.user)


def _back(request, default):
    """Adres powrotu z parametru `next`, ale tylko w obrębie aplikacji."""
    target = request.POST.get("next") or request.GET.get("next") or ""
    if url_has_allowed_host_and_scheme(target, {request.get_host()}, request.is_secure()):
        return target
    return reverse(default)


def filtered(request):
    """Wspólne filtrowanie i sortowanie listy oraz eksportu."""
    form = TransactionFilterForm(request.GET, user=request.user)
    queryset = form.apply(
        Transaction.objects.filter(account__user=request.user).select_related("account", "category"), request.user)
    sort = request.GET.get("sort", "-date")
    key, descending = sort.lstrip("-"), sort.startswith("-")
    if key not in SORTS:
        sort, key, descending = "-date", "date", True
    queryset = queryset.order_by(("-" if descending else "") + SORTS[key], "-date", "-id")
    return form, queryset, sort, key, descending


def index(request):
    form, queryset, sort, key, descending = filtered(request)
    page = Paginator(queryset, 25).get_page(request.GET.get("page"))
    columns = [{"key": k, "label": label, "active": k == key, "descending": descending,
                "next": k if k == key and descending else f"-{k}"} for k, label in COLUMNS]
    return render(request, "finance/transactions.html", {
        "form": form, "page": page, "columns": columns, "sort": sort,
        "categories": Category.objects.filter(user=request.user),
        "filtered": any(v for k, v in request.GET.items() if k not in ("sort", "page")),
        "has_accounts": Account.objects.filter(user=request.user).exists()})


def detail(request, pk):
    tx = _own(request, pk)
    other = tx.counterpart
    return render(request, "finance/transaction_detail.html", {
        "tx": tx, "other": other,
        "candidates": [] if other else transfer_service.possible_counterparts(tx),
        "same": Transaction.objects.filter(account=tx.account, fingerprint=tx.fingerprint).exclude(pk=tx.pk)})


def edit(request, pk=None):
    tx = _own(request, pk) if pk else None
    if not Account.objects.filter(user=request.user).exists():
        messages.info(request, "Najpierw dodaj rachunek, do którego przypiszesz transakcje.")
        return redirect("account_new")
    initial = None if pk else {"date": timezone.localdate(), "transaction_type": "expense"}
    if not pk and Account.objects.filter(user=request.user).count() == 1:
        initial["account"] = Account.objects.get(user=request.user)
    form = TransactionForm(request.POST or None, instance=tx, user=request.user, initial=initial)
    back = _back(request, "transactions")
    if form.is_valid():
        form.save()
        messages.success(request, "Transakcja zapisana." if pk else "Transakcja dodana.")
        return redirect(back)
    return render(request, "finance/transaction_form.html", {"form": form, "tx": tx, "back": back})


def delete(request, pk):
    tx = _own(request, pk)
    back = _back(request, "transactions")
    if request.method == "POST":
        other = tx.counterpart
        tx.delete()
        if other:
            messages.info(request, f"Druga strona transferu pozostała na rachunku „{other.account}”.")
        messages.success(request, "Transakcja usunięta.")
        return redirect(back)
    return render(request, "finance/confirm.html", {
        "title": "Usuń transakcję", "submit": "Usuń transakcję", "back": back, "tx": tx,
        "text": "Usuniętej transakcji nie można przywrócić."})


@require_POST
def set_category(request, pk):
    """Ręczna zmiana kategorii z poziomu listy. Pusta wartość przywraca dobór automatyczny."""
    tx = _own(request, pk)
    if tx.is_transfer:
        return JsonResponse({"error": "Transfer nie ma kategorii."}, status=400)
    value = request.POST.get("category", "")
    if value:
        category = Category.objects.filter(
            user=request.user, category_type=tx.transaction_type,
            pk=value if value.isdecimal() and len(value) < 19 else 0).first()
        if not category:
            return JsonResponse({"error": "Nie ma takiej kategorii dla tego typu transakcji."}, status=400)
        tx.category, tx.category_source = category, "manual"
    else:
        assign_auto_category(tx)
    tx.save()
    tx.anomalies.all().delete()
    return JsonResponse({"category": tx.category_id, "source": tx.get_category_source_display()})


@require_POST
def reapply(request):
    changed = reapply_rules(request.user)
    messages.success(request, f"Reguły zastosowane. Zmienione kategorie: {changed}. "
                              "Kategorie przypisane ręcznie pozostały bez zmian.")
    return redirect("categories")


# --- Transfery ------------------------------------------------------------------------------

def transfers(request):
    pairs = (Transaction.objects.filter(account__user=request.user, transaction_type="internal_transfer")
             .select_related("account", "transfer_group").order_by("-date", "-id"))
    groups = {}
    for tx in pairs:
        # Klucz „pojedynczy” zabezpiecza transfery, których grupa została usunięta.
        entry = groups.setdefault(tx.transfer_group_id or f"tx{tx.pk}", {"date": tx.date, "any": tx})
        entry[tx.transfer_direction] = tx
    for entry in groups.values():
        entry["complete"] = "in" in entry and "out" in entry
    page = Paginator(list(groups.values()), 25).get_page(request.GET.get("page"))
    return render(request, "finance/transfers.html", {
        "suggestions": transfer_service.suggest(request.user), "page": page})


@require_POST
def transfer_decision(request):
    def own(name):
        value = request.POST.get(name, "")
        return _own(request, int(value) if value.isdecimal() and len(value) < 19 else 0)

    out, incoming = own("out"), own("in")
    if request.POST.get("decision") == "confirm":
        try:
            transfer_service.link(out, incoming)
            messages.success(request, "Transakcje połączone w transfer. Nie liczą się już do przychodów i wydatków.")
        except ValidationError as error:
            messages.error(request, " ".join(error.messages))
    else:
        DismissedTransfer.objects.get_or_create(outgoing=out, incoming=incoming)
        messages.success(request, "Propozycja odrzucona. Transakcje pozostały bez zmian.")
    return redirect("transfers")


@require_POST
def mark_transfer(request, pk):
    tx = _own(request, pk)
    other = request.POST.get("counterpart", "")
    try:
        if other:
            transfer_service.link(tx, _own(request, int(other) if other.isdecimal() and len(other) < 19 else 0))
            messages.success(request, "Obie strony transferu zostały połączone.")
        else:
            transfer_service.mark_single(tx)
            messages.success(request, "Transakcja oznaczona jako transfer wewnętrzny.")
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    return redirect("transaction", pk=pk)


@require_POST
def unlink_transfer(request, pk):
    tx = _own(request, pk)
    if tx.is_transfer:
        transfer_service.unlink(tx)
        messages.success(request, "Transfer rozłączony. Transakcje są znów zwykłym przychodem i wydatkiem.")
    return redirect("transaction", pk=pk)
