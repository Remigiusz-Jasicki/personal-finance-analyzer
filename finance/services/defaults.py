"""Startowe kategorie i reguły nowego użytkownika. Można je potem dowolnie zmieniać."""
from ..models import UNASSIGNED, Category, CategoryRule, UserSettings

EXPENSE = ["Jedzenie", "Transport", "Mieszkanie", "Rachunki", "Zdrowie", "Rozrywka",
           "Zakupy", "Edukacja", "Subskrypcje", "Inne"]
INCOME = ["Wynagrodzenie", "Premie", "Dodatkowe przychody", "Inne przychody"]
RULES = {
    "Jedzenie": ["Biedronka", "Lidl", "Auchan"],
    "Transport": ["Orlen", "Shell", "Circle K"],
    "Subskrypcje": ["Netflix", "Spotify"],
    "Zakupy": ["Allegro"],
}


def create_user_defaults(user):
    UserSettings.objects.get_or_create(user=user)
    categories = [Category(user=user, name=n, category_type="expense") for n in EXPENSE]
    categories += [Category(user=user, name=n, category_type="income") for n in INCOME]
    categories += [Category(user=user, name=UNASSIGNED, category_type=t, is_system=True)
                   for t in ("expense", "income")]
    created = {c.name: c for c in Category.objects.bulk_create(categories)}
    CategoryRule.objects.bulk_create(
        CategoryRule(category=created[name], keyword=word)
        for name, words in RULES.items() for word in words
    )
