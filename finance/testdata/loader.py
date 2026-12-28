"""Zapis wygenerowanych danych do bazy oraz etykiet do osobnych plików referencyjnych."""
import csv

from django.contrib.auth import get_user_model
from django.db import transaction as db

from ..models import Account, Category, CategoryRule, Transaction, TransferGroup
from ..services.categorize import Categorizer
from ..services.fingerprint import build_fingerprint
from . import generator


@db.atomic
def create_user_with_data(username, password, records):
    """Zwraca (użytkownik, [(id transakcji, rekord)]). Etykiet nie zapisuje w bazie."""
    user = get_user_model().objects.create_user(username, f"{username}@example.com", password)
    categories = {c.name: c for c in Category.objects.filter(user=user, is_system=False)}
    CategoryRule.objects.bulk_create(
        [CategoryRule(category=categories[name], keyword=word) for name, words in generator.RULES.items() for word in words])
    accounts = [Account.objects.create(user=user, name=name, account_type=kind, opening_balance=2000)
                for name, kind in generator.ACCOUNTS[:max(r.account for r in records) + 1]]
    keys = sorted({r.group for r in records if r.group})
    groups = dict(zip(keys, TransferGroup.objects.bulk_create([TransferGroup(description="Przelew własny") for _ in keys])))
    categorizer = Categorizer(user)
    objects = []
    for r in records:
        transfer = r.kind == "internal_transfer"
        category, source = None, ""
        if not transfer:
            category = categorizer.match(r.description, r.kind)
            source = "auto"
            if category.name != r.category:  # brak reguły: tak jak po ręcznym wyborze użytkownika
                category, source = categories[r.category], "manual"
        flow = r.direction or ("in" if r.kind == "income" else "out")
        account = accounts[r.account]
        objects.append(Transaction(
            account=account, date=r.day, amount=r.amount, description=r.description, transaction_type=r.kind,
            transfer_direction=r.direction, transfer_group=groups.get(r.group), category=category, category_source=source,
            fingerprint=build_fingerprint(r.day, r.amount, flow, r.description, account.pk)))
    Transaction.objects.bulk_create(objects, batch_size=1000)
    return user, [(tx.pk, r) for tx, r in zip(objects, records)]


def write_labels(folder, loaded):
    """loaded: {nazwa użytkownika: [(id, rekord)]}. Zwraca liczbę (anomalii, duplikatów)."""
    folder.mkdir(parents=True, exist_ok=True)
    counts = []
    for filename, attribute in (("anomaly_labels.csv", "anomaly"), ("duplicate_labels.csv", "duplicate")):
        rows = [(username, pk, r.day, r.amount, r.description, getattr(r, attribute))
                for username, pairs in loaded.items() for pk, r in pairs if getattr(r, attribute)]
        with open(folder / filename, "w", newline="", encoding="utf-8") as file:
            writer = csv.writer(file)
            writer.writerow(["username", "transaction_id", "date", "amount", "description", "label"])
            writer.writerows(rows)
        counts.append(len(rows))
    return counts
