"""Generator syntetycznych historii finansowych.

Moduł nie korzysta z logiki aplikacji (services). Zwraca zwykłe rekordy, więc można z nich niezależnie
policzyć wartości referencyjne. Etykiety anomalii i duplikatów istnieją tylko w tych rekordach i w plikach
referencyjnych – do bazy nigdy nie trafiają.
"""
import calendar
import random
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

CATEGORIES = {  # 12 kategorii używanych w danych
    "expense": ["Jedzenie", "Transport", "Mieszkanie", "Rachunki", "Zdrowie", "Rozrywka", "Zakupy", "Edukacja",
                "Subskrypcje"],
    "income": ["Wynagrodzenie", "Premie", "Inne przychody"],
}
RULES = {
    "Jedzenie": ["Żabka", "Piekarnia", "Restauracja"], "Transport": ["MPK", "PKP"], "Mieszkanie": ["Czynsz"],
    "Rachunki": ["Energia", "Ogrzewanie", "Internet domowy", "Telefon"], "Zdrowie": ["Apteka", "Dentysta"],
    "Rozrywka": ["Kino", "Koncert", "Noclegi"], "Zakupy": ["Odzież", "Drogeria", "Meble", "Elektronika"],
    "Edukacja": ["Kurs", "Księgarnia"], "Wynagrodzenie": ["Wynagrodzenie"], "Premie": ["Premia"],
    "Inne przychody": ["Odsetki", "Zwrot"],
}
PROFILES = [  # pensja, czynsz, mnożnik wydatków, liczba rachunków
    (6200, 1900, 0.85, 2), (7800, 2300, 1.0, 3), (9400, 2800, 1.2, 3), (5400, 1600, 0.75, 2), (11800, 3400, 1.4, 3),
]
ACCOUNTS = [("Konto osobiste", "checking"), ("Oszczędności", "savings"), ("Gotówka", "cash")]
ONE_OFF_PAYEES = ["Komis zegarków", "Galeria sztuki", "Sklep jubilerski", "Aukcja kolekcjonerska", "Salon foto"]
ANOMALIES = {"kwota": 14, "kwota_subtelna": 6, "nowy_odbiorca": 5, "nietypowy_termin": 5}
DUPLICATES = 8


@dataclass
class Record:
    day: date
    account: int
    description: str
    amount: Decimal
    kind: str               # income | expense | internal_transfer
    category: str = ""
    direction: str = ""     # tylko dla transferów
    group: str = ""
    anomaly: str = ""       # etykieta referencyjna
    duplicate: str = ""     # identyfikator pary


def money(value):
    return Decimal(str(round(max(value, 1), 2))).quantize(Decimal("0.01"))


def month_range(end, months):
    index = end.year * 12 + end.month - 1
    return [date(i // 12, i % 12 + 1, 1) for i in range(index - months + 1, index + 1)]


def generate_user(number, end, months=48, seed=20261):
    """Zwraca listę rekordów użytkownika o numerze 0–4. Ten sam seed daje zawsze te same dane."""
    rng = random.Random(seed * 100 + number)
    salary, rent, scale, account_count = PROFILES[number % len(PROFILES)]
    rows = []

    def add(month, day, description, amount, category, kind="expense", account=0):
        last = calendar.monthrange(month.year, month.month)[1]
        rows.append(Record(month.replace(day=min(day, last)), account, description, money(amount), kind, category))

    for index, month in enumerate(month_range(end, months)):
        m, prices = month.month, 1 + 0.04 * index / 12
        winter = {10: .3, 11: .7, 12: .9, 1: 1, 2: .9, 3: .6, 4: .2}.get(m, 0)

        # Regularne przychody
        add(month, rng.choice([1, 1, 2]), "Wynagrodzenie za pracę", salary * (1 + .05 * (index // 12)), "Wynagrodzenie", "income")
        if m in (3, 12):
            add(month, 18, "Premia okresowa", salary * rng.uniform(.2, .35), "Premie", "income")
        add(month, 28, "Odsetki od oszczędności", rng.uniform(12, 60), "Inne przychody", "income", 1)
        if rng.random() < .15:
            add(month, rng.randint(5, 27), "Zwrot za zamówienie", rng.uniform(40, 220), "Inne przychody", "income")

        # Stałe wydatki i subskrypcje
        add(month, 5, "Czynsz najmu mieszkania", rent * (1 + .04 * (index // 12)), "Mieszkanie")
        add(month, 9, "Energia elektryczna", (110 + 60 * winter) * scale * prices * rng.uniform(.93, 1.07), "Rachunki")
        add(month, 11, "Ogrzewanie", (60 + 260 * winter) * scale * prices * rng.uniform(.93, 1.07), "Rachunki")
        add(month, 12, "Internet domowy", 69, "Rachunki")
        add(month, 14, "Telefon komórkowy", 45, "Rachunki")
        add(month, 7, "Netflix subskrypcja", 43 if index < 26 else 49, "Subskrypcje")
        add(month, 16, "Spotify Premium", 23.99, "Subskrypcje")
        add(month, 2, "MPK bilet miesięczny", 110, "Transport")

        # Zmienne wydatki
        for _ in range(rng.randint(14, 19)):
            add(month, rng.randint(1, 31), rng.choice(["Biedronka", "Lidl", "Auchan", "Żabka", "Piekarnia"]) + " zakupy",
                rng.lognormvariate(4.2, .5) * scale * prices * (1.2 if m == 12 else 1), "Jedzenie")
        for _ in range(rng.randint(1, 3)):
            add(month, rng.randint(1, 31), "Restauracja obiad", rng.uniform(40, 130) * scale, "Jedzenie",
                account=rng.randrange(account_count) if account_count == 3 and rng.random() < .5 else 0)
        for _ in range(rng.randint(2, 4)):
            add(month, rng.randint(1, 31), rng.choice(["Orlen", "Shell", "Circle K"]) + " paliwo",
                rng.uniform(110, 260) * scale * prices, "Transport")
        for _ in range(rng.randint(1, 3) + (2 if m in (11, 12) else 0)):
            add(month, rng.randint(1, 31), rng.choice(["Allegro zamówienie", "Odzież sklep", "Drogeria"]),
                rng.lognormvariate(4.6, .6) * scale * prices, "Zakupy")
        for _ in range(rng.randint(1, 3)):
            add(month, rng.randint(1, 31), rng.choice(["Kino bilety", "Koncert bilety"]), rng.uniform(40, 160) * scale, "Rozrywka")
        for _ in range(rng.randint(0, 2)):
            add(month, rng.randint(1, 31), "Apteka", rng.uniform(20, 130), "Zdrowie")
        if rng.random() < .5:
            add(month, rng.randint(1, 31), "Księgarnia", rng.uniform(30, 120), "Edukacja")

        # Wydatki sezonowe
        if m in (7, 8):
            add(month, 10, "Noclegi wakacyjne", rng.uniform(900, 1500) * scale * prices, "Rozrywka")
        if m in (9, 10):
            add(month, 6, "Kurs językowy", rng.uniform(430, 560) * prices, "Edukacja")

        # Sporadyczne większe wydatki: prawdziwe życie, a nie anomalie, dlatego bez etykiety
        if rng.random() < .1:
            text, category = rng.choice([("Meble do mieszkania", "Zakupy"), ("Elektronika sprzęt", "Zakupy"),
                                         ("Dentysta leczenie", "Zdrowie")])
            add(month, rng.randint(3, 27), text, rng.uniform(700, 2600) * scale, category)

        # Transfery między własnymi rachunkami
        targets = [(1, 3, rng.choice([300, 500, 800]), "Przelew własny na oszczędności")]
        if account_count == 3:
            targets.append((2, 4, rng.choice([200, 300]), "Wypłata z bankomatu"))
        for target, day, amount, text in targets:
            for account, direction in ((0, "out"), (target, "in")):
                rows.append(Record(month.replace(day=day), account, text, money(amount), "internal_transfer",
                                   direction=direction, group=f"{month}-{target}"))

    _inject_anomalies(rows, rng, scale)
    _inject_duplicates(rows, rng, number)
    rows.sort(key=lambda r: (r.day, r.account, r.description, r.amount))
    return rows


def _inject_anomalies(rows, rng, scale):
    variable = [r for r in rows if r.category in ("Jedzenie", "Transport", "Zakupy", "Rozrywka", "Zdrowie")
                and r.amount < 400]
    fixed = [r for r in rows if r.category in ("Rachunki", "Subskrypcje", "Mieszkanie")]
    chosen = rng.sample(variable, ANOMALIES["kwota"] + ANOMALIES["kwota_subtelna"])
    for position, row in enumerate(chosen):
        strong = position < ANOMALIES["kwota"]
        row.amount = money(float(row.amount) * (rng.uniform(4, 9) if strong else rng.uniform(2, 2.8)))
        row.anomaly = "kwota" if strong else "kwota_subtelna"
    for row in rng.sample(fixed, ANOMALIES["nietypowy_termin"]):
        row.day = row.day.replace(day=rng.randint(20, 28))  # kwota zwykła, zmienia się tylko dzień
        row.anomaly = "nietypowy_termin"
    for payee in rng.sample(ONE_OFF_PAYEES, ANOMALIES["nowy_odbiorca"]):
        month = rng.choice(rows).day
        rows.append(Record(month.replace(day=rng.randint(1, 28)), 0, payee, money(rng.uniform(600, 2500) * scale),
                           "expense", "Zakupy", anomaly="nowy_odbiorca"))


def _inject_duplicates(rows, rng, number):
    normal = [r for r in rows if r.kind == "expense" and not r.anomaly]
    for position, row in enumerate(rng.sample(normal, DUPLICATES)):
        row.duplicate = f"u{number + 1}-d{position + 1}"
        rows.append(replace(row))
