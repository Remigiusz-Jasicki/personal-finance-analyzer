from django.contrib import messages
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from ..forms import CategoryDeleteForm, CategoryForm, RuleForm
from ..models import Category, CategoryRule


def index(request):
    categories = (Category.objects.filter(user=request.user)
                  .annotate(used=Count("transactions", distinct=True), rule_count=Count("rules", distinct=True)))
    return render(request, "finance/categories.html", {
        "groups": [("Wydatki", [c for c in categories if c.category_type == "expense"]),
                   ("Przychody", [c for c in categories if c.category_type == "income"])],
        "rules": CategoryRule.objects.filter(category__user=request.user).select_related("category")})


def _own(request, pk):
    return get_object_or_404(Category, pk=pk, user=request.user, is_system=False)


def edit(request, pk=None):
    category = _own(request, pk) if pk else None
    form = CategoryForm(request.POST or None, instance=category, user=request.user,
                        initial=None if pk else {"category_type": "expense"})
    if form.is_valid():
        form.save()
        messages.success(request, "Kategoria zapisana." if pk else "Kategoria dodana.")
        return redirect("categories")
    return render(request, "finance/form.html", {
        "form": form, "title": "Edytuj kategorię" if pk else "Nowa kategoria",
        "submit": "Zapisz zmiany" if pk else "Dodaj kategorię", "back": reverse("categories")})


def delete(request, pk):
    category = _own(request, pk)
    used, budgets = category.transactions.count(), category.budgets.count()
    form = CategoryDeleteForm(request.POST or None, category=category) if used else None
    if request.method == "POST" and (form is None or form.is_valid()):
        if form:
            category.transactions.update(category=form.cleaned_data["move_to"])
        category.delete()
        messages.success(request, f"Kategoria „{category.name}” usunięta.")
        return redirect("categories")
    text = "Razem z kategorią usuniemy jej reguły, zapisane prognozy"
    text += f" i budżety (liczba: {budgets})." if budgets else "."
    if used:
        text = (f"Do tej kategorii należą transakcje (liczba: {used}). Wybierz, dokąd je przenieść. " + text)
    return render(request, "finance/confirm.html", {
        "title": f"Usuń kategorię „{category.name}”", "text": text, "form": form,
        "submit": "Usuń kategorię", "back": reverse("categories")})


def rule_edit(request, pk=None):
    rule = get_object_or_404(CategoryRule, pk=pk, category__user=request.user) if pk else None
    form = RuleForm(request.POST or None, instance=rule, user=request.user)
    if form.is_valid():
        form.save()
        messages.success(request, "Reguła zapisana. Aby objęła wcześniejsze transakcje, wybierz "
                                  "„Zastosuj reguły ponownie”.")
        return redirect("categories")
    return render(request, "finance/form.html", {
        "form": form, "title": "Edytuj regułę" if pk else "Nowa reguła",
        "submit": "Zapisz zmiany" if pk else "Dodaj regułę", "back": reverse("categories")})


@require_POST
def rule_toggle(request, pk):
    rule = get_object_or_404(CategoryRule, pk=pk, category__user=request.user)
    rule.is_active = not rule.is_active
    rule.save(update_fields=["is_active"])
    messages.success(request, f"Reguła „{rule.keyword}” {'włączona' if rule.is_active else 'wyłączona'}.")
    return redirect("categories")


@require_POST
def rule_delete(request, pk):
    rule = get_object_or_404(CategoryRule, pk=pk, category__user=request.user)
    rule.delete()
    messages.success(request, f"Reguła „{rule.keyword}” usunięta.")
    return redirect("categories")
