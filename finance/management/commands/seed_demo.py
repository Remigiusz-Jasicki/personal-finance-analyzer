"""Tworzy użytkownika demonstracyjnego z ponad trzyletnią, syntetyczną historią transakcji."""
import calendar
import random
from datetime import date

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction as db
from django.utils import timezone

from finance.models import Account, Budget, Category, CategoryRule, Transaction, TransferGroup
from finance.services import anomalies, forecasting
from finance.services.categorize import Categorizer
from finance.services.fingerprint import build_fingerprint
from finance.services.periods import add_months

RULES = {
    "Jedzenie": ["Żabka", "Piekarnia", "Bistro", "Targ"], "Transport": ["MPK", "PKP", "Myjnia"],
    "Mieszkanie": ["Czynsz", "Castorama"], "Rachunki": ["Energia", "Gaz", "Internet domowy", "Telefon"],
    "Zdrowie": ["Apteka", "Dentysta", "Przychodnia"], "Rozrywka": ["Kino", "Teatr", "Noclegi", "Koncert"],
    "Zakupy": ["Odzież", "Elektronika"], "Edukacja": ["Kurs", "Księgarnia"],
    "Wynagrodzenie": ["Wynagrodzenie"], "Premie": ["Premia"], "Dodatkowe przychody": ["Umowa zlecenie"],
    "Inne przychody": ["Odsetki", "Zwrot"],
}


class Command(BaseCommand):
    help = "Tworzy konto demonstracyjne z syntetycznymi danymi"

    def add_arguments(self, parser):
        parser.add_argument("--username", default="demo")
        parser.add_argument("--password", default="Demo-Finanse-2026")
        parser.add_argument("--months", type=int, default=42, help="Długość historii w miesiącach")
        parser.add_argument("--reset", action="store_true", help="Usuń i utwórz ponownie istniejące konto")

    @db.atomic
    def handle(self, *args, username, password, months, reset, **options):
        if not settings.ALLOW_TEST_DATA:
            raise CommandError("Dane demonstracyjne można utworzyć tylko przy ALLOW_TEST_DATA=true.")
        if not 3 <= months <= 120:
            raise CommandError("Podaj od 3 do 120 miesięcy.")
        User = get_user_model()
        if User.objects.filter(username=username).exists():
            if not reset:
                raise CommandError(f"Użytkownik {username} już istnieje. Dodaj --reset, aby usunąć go razem z danymi.")
            User.objects.get(username=username).delete()
        self.user = User.objects.create_user(username, f"{username}@example.com", password)
        self.rng = random.Random(2026)
        self.today = timezone.localdate()
        self.rows = []
        categories = {c.name: c for c in Category.objects.filter(user=self.user)}
        CategoryRule.objects.bulk_create(
            CategoryRule(category=categories[name], keyword=word) for name, words in RULES.items() for word in words)
        self.main = Account.objects.create(user=self.user, name="Konto osobiste", opening_balance=3500,
                                           number="PL00 1111 2222 3333 4444 5555 6666")
        self.savings = Account.objects.create(user=self.user, name="Oszczędności", account_type="savings",
                                              opening_balance=8000, number="PL00 7777 8888 9999 0000 1111 2222")
        self.cash = Account.objects.create(user=self.user, name="Gotówka", account_type="cash", opening_balance=200)

        first = add_months(self.today, 1 - months)
        for index in range(months):
            self.month(add_months(first, index), index, months)
        self.save(categories)
        self.budgets(categories, months)
        anomalies.analyze([self.main, self.savings, self.cash])
        forecasting.run_forecast(self.user, list(forecasting.METHODS), 3)
        self.stdout.write(self.style.SUCCESS(
            f"Gotowe. Login: {username}, hasło: {password}, "
            f"transakcje: {Transaction.objects.filter(account__user=self.user).count()}"))

    def add(self, month, day, account, description, amount, kind="expense", **extra):
        day = date(month.year, month.month, min(day, calendar.monthrange(month.year, month.month)[1]))
        if day <= self.today:
            self.rows.append((day, account, description, round(max(amount, 1), 2), kind, extra))

    def transfer(self, month, day, target, amount, linked=True):
        text = "Wypłata z bankomatu" if target is self.cash else "Przelew własny na oszczędności"
        for account, direction in ((self.main, "out"), (target, "in")):
            kind = "internal_transfer" if linked else ("expense" if direction == "out" else "income")
            self.add(month, day, account, text, amount, kind, direction=direction if linked else "",
                     key=(month, target.pk, day))

    def month(self, month, index, months):
        rng, m = self.rng, month.month
        prices = 1 + 0.045 * index / 12  # umiarkowany wzrost cen
        winter = {11: 0.7, 12: 0.9, 1: 1.0, 2: 0.9, 3: 0.6}.get(m, 0.0)
        main, add = self.main, self.add

        add(month, 1, main, "Wynagrodzenie za pracę", 7400 * (1 + 0.06 * (index // 12)), "income")
        if m in (3, 12):
            add(month, 18, main, "Premia kwartalna" if m == 3 else "Premia świąteczna", rng.uniform(1500, 2400), "income")
        if rng.random() < 0.35:
            add(month, rng.randint(8, 26), main, "Umowa zlecenie, projekt graficzny", rng.uniform(400, 1300), "income")
        add(month, 28, self.savings, "Odsetki od oszczędności", rng.uniform(18, 45), "income")

        add(month, 5, main, "Czynsz najmu mieszkania", 2150 * (1 + 0.05 * (index // 12)))
        add(month, 9, main, "Energia elektryczna", (120 + 70 * winter) * prices * rng.uniform(0.93, 1.07))
        add(month, 11, main, "Gaz i ogrzewanie", (60 + 310 * winter) * prices * rng.uniform(0.93, 1.07))
        add(month, 12, main, "Internet domowy", 69)
        add(month, 14, main, "Telefon komórkowy", 45)
        add(month, 7, main, "Netflix subskrypcja", 43 if index < 24 else 49)
        add(month, 16, main, "Spotify Premium", 23.99)

        shops = ["Biedronka", "Lidl", "Auchan", "Żabka", "Biedronka", "Lidl"]
        for _ in range(rng.randint(11, 14)):
            add(month, rng.randint(1, 31), main, f"{rng.choice(shops)} zakupy {rng.randint(100, 999)}",
                rng.lognormvariate(4.45, 0.45) * prices * (1.25 if m == 12 else 1))
        for _ in range(rng.randint(3, 5)):
            add(month, rng.randint(1, 31), self.cash, rng.choice(["Piekarnia", "Targ warzywny", "Bistro obiad"]),
                rng.uniform(12, 48) * prices)
        for _ in range(rng.randint(2, 4)):
            add(month, rng.randint(1, 31), main, f"{rng.choice(['Orlen', 'Shell', 'Circle K'])} paliwo",
                rng.uniform(110, 260) * prices)
        add(month, 2, main, "MPK bilet miesięczny", 110)
        for _ in range(rng.randint(1, 3) + (3 if m in (11, 12) else 0)):
            add(month, rng.randint(1, 31), main, rng.choice(["Allegro zamówienie", "Odzież sklep internetowy"]),
                rng.lognormvariate(4.8, 0.5) * prices)
        for _ in range(rng.randint(1, 3)):
            add(month, rng.randint(1, 31), main, rng.choice(["Kino bilety", "Teatr bilety", "Koncert bilety"]),
                rng.uniform(45, 150))
        if m in (7, 8):
            add(month, 10, main, "Noclegi wakacyjne", rng.uniform(1100, 1500) * prices)
        for _ in range(rng.randint(0, 2)):
            add(month, rng.randint(1, 31), main, "Apteka", rng.uniform(25, 120))
        if m in (9, 10):
            add(month, 6, main, "Kurs językowy", rng.uniform(480, 560) * prices)
        if rng.random() < 0.4:
            add(month, rng.randint(1, 31), main, "Księgarnia", rng.uniform(35, 110))
        if rng.random() < 0.5:
            add(month, rng.randint(1, 31), main, f"Płatność kartą punkt {rng.randint(10, 99)}", rng.uniform(15, 90))

        # Dwa ostatnie miesiące mają niepowiązane przelewy, żeby pokazać propozycje transferów.
        linked = index < months - 2
        self.transfer(month, 3, self.savings, rng.choice([500, 700, 900]), linked)
        self.transfer(month, 4, self.cash, 200, linked)

        # Nietypowe wydatki i powtórzony rekord do sprawdzenia w aplikacji.
        for ago, day, text, amount in ((13, 17, "Dentysta leczenie kanałowe", 2650), (9, 23, "Allegro laptop", 4299),
                                       (5, 14, "Lidl zakupy grillowe", 912.4), (2, 20, "Shell naprawa i paliwo", 1480)):
            if index == months - 1 - ago:
                add(month, day, main, text, amount)
        if index == months - 2:
            add(month, 21, main, "Kino bilety", 64)
            add(month, 21, main, "Kino bilety", 64)

    def save(self, categories):
        categorizer, groups, objects = Categorizer(self.user), {}, []
        keys = {r[5]["key"] for r in self.rows if r[4] == "internal_transfer"}
        for key, group in zip(sorted(keys), TransferGroup.objects.bulk_create(
                TransferGroup(description="Przelew własny") for _ in keys)):
            groups[key] = group
        for day, account, description, amount, kind, extra in self.rows:
            is_transfer = kind == "internal_transfer"
            flow = extra["direction"] if is_transfer else ("in" if kind == "income" else "out")
            category = None if is_transfer else categorizer.match(description, kind)
            source = "" if is_transfer else "auto"
            if category and category.is_system and kind == "expense" and self.rng.random() < 0.4:
                category, source = categories["Inne"], "manual"
            objects.append(Transaction(
                account=account, date=day, amount=amount, description=description, transaction_type=kind,
                transfer_direction=flow if is_transfer else "", category=category, category_source=source,
                transfer_group=groups[extra["key"]] if is_transfer else None,
                fingerprint=build_fingerprint(day, amount, flow, description, account.pk)))
        Transaction.objects.bulk_create(objects)

    def budgets(self, categories, months):
        limits = {"Jedzenie": 1600, "Transport": 800, "Rozrywka": 300, "Zakupy": 500, "Rachunki": 750,
                  "Subskrypcje": 80}
        Budget.objects.bulk_create(
            Budget(user=self.user, category=categories[name], month=add_months(self.today, -ago), limit_amount=limit)
            for ago in range(min(months, 6)) for name, limit in limits.items())
