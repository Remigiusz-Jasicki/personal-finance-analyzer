"""Tworzy 5 użytkowników z łącznie ok. 10 000 syntetycznych transakcji z 48 miesięcy."""
from datetime import date

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction as db
from django.utils import timezone

from finance.services.periods import add_months
from finance.testdata.generator import generate_user
from finance.testdata.loader import create_user_with_data, write_labels


class Command(BaseCommand):
    help = "Tworzy syntetyczny zbiór testowy i osobne pliki z etykietami referencyjnymi"

    def add_arguments(self, parser):
        parser.add_argument("--password", default="Tester-Finanse-2026")
        parser.add_argument("--seed", type=int, default=20261)
        parser.add_argument("--end", help="Ostatni miesiąc danych, RRRR-MM (domyślnie ostatni zakończony)")
        parser.add_argument("--reset", action="store_true", help="Usuń istniejące konta tester1–tester5")

    @db.atomic
    def handle(self, *args, password, seed, end, reset, **options):
        if not settings.ALLOW_TEST_DATA:
            raise CommandError("Dane testowe można utworzyć tylko przy ALLOW_TEST_DATA=true.")
        try:
            end = date.fromisoformat(f"{end}-01") if end else add_months(timezone.localdate(), -1)
        except ValueError:
            raise CommandError("Podaj miesiąc w formacie RRRR-MM.")
        names = [f"tester{i}" for i in range(1, 6)]
        existing = get_user_model().objects.filter(username__in=names)
        if existing:
            if not reset:
                raise CommandError("Konta tester1–tester5 już istnieją. Dodaj --reset, aby usunąć je razem z danymi.")
            existing.delete()
        loaded = {name: create_user_with_data(name, password, generate_user(i, end, seed=seed))[1]
                  for i, name in enumerate(names)}
        anomalies, duplicates = write_labels(settings.BASE_DIR / "evaluation" / "reference", loaded)
        for name, pairs in loaded.items():
            self.stdout.write(f"{name}: {len(pairs)} transakcji")
        self.stdout.write(self.style.SUCCESS(
            f"Razem: {sum(map(len, loaded.values()))}. Hasło każdego konta: {password}. "
            f"Etykiety (evaluation/reference): anomalie {anomalies}, rekordy w parach duplikatów {duplicates}."))
