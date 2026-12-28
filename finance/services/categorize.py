"""Automatyczna kategoryzacja na podstawie reguł słów kluczowych."""
from ..models import UNASSIGNED, Category, CategoryRule, Transaction
from .fingerprint import normalize_text


class Categorizer:
    """Wczytuje reguły raz, dzięki czemu nadaje się do przetwarzania wielu rekordów."""

    def __init__(self, user):
        self.unassigned = {
            c.category_type: c
            for c in Category.objects.filter(user=user, is_system=True, name=UNASSIGNED)
        }
        rules = (CategoryRule.objects.filter(category__user=user, is_active=True)
                 .select_related("category"))
        # Kolejność: priorytet, potem dłuższe (bardziej szczegółowe) słowo, potem starsza reguła.
        self.rules = [
            (f" {normalize_text(r.keyword)}", r.category)
            for r in sorted(rules, key=lambda r: (-r.priority, -len(r.keyword), r.pk))
            if normalize_text(r.keyword)
        ]

    def match(self, description, transaction_type):
        """Zwraca kategorię; słowo kluczowe musi zaczynać się na początku wyrazu w opisie."""
        haystack = f" {normalize_text(description)}"
        for keyword, category in self.rules:
            if category.category_type == transaction_type and keyword in haystack:
                return category
        return self.unassigned.get(transaction_type)


def assign_auto_category(transaction, categorizer=None):
    """Ustawia kategorię z reguł. Nie zapisuje obiektu."""
    if transaction.is_transfer:
        transaction.category, transaction.category_source = None, ""
        return
    categorizer = categorizer or Categorizer(transaction.account.user)
    transaction.category = categorizer.match(transaction.description, transaction.transaction_type)
    transaction.category_source = Transaction.CategorySource.AUTO


def reapply_rules(user):
    """Ponownie stosuje reguły. Kategorie przypisane ręcznie pozostają bez zmian."""
    categorizer = Categorizer(user)
    changed = []
    queryset = (Transaction.objects.filter(account__user=user, category_source="auto")
                .exclude(transaction_type="internal_transfer"))
    for transaction in queryset:
        category = categorizer.match(transaction.description, transaction.transaction_type)
        if category and category.pk != transaction.category_id:
            transaction.category = category
            changed.append(transaction)
    Transaction.objects.bulk_update(changed, ["category"], batch_size=500)
    return len(changed)
