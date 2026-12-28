"""Model danych aplikacji.

Zasada zapisu kwot: `amount` jest zawsze dodatnie, a znaczenie operacji określa wyłącznie
`transaction_type`. Transfer wewnętrzny ma dodatkowo `transfer_direction`, bo bez niego nie
dałoby się odróżnić strony wychodzącej od przychodzącej.
"""
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower

UNASSIGNED = "Nieprzypisane"
POSITIVE = MinValueValidator(Decimal("0.01"), message="Kwota musi być większa od zera.")


class Currency(models.TextChoices):
    PLN = "PLN", "PLN – złoty"
    EUR = "EUR", "EUR – euro"
    USD = "USD", "USD – dolar amerykański"
    GBP = "GBP", "GBP – funt szterling"
    CHF = "CHF", "CHF – frank szwajcarski"


class UserSettings(models.Model):
    """Waluta podstawowa: w niej liczone są pulpit, budżety i zbiorcze analizy."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="finance_settings"
    )
    base_currency = models.CharField(
        "waluta podstawowa", max_length=3, choices=Currency, default=Currency.PLN
    )


class Account(models.Model):
    class AccountType(models.TextChoices):
        CHECKING = "checking", "Konto osobiste"
        SAVINGS = "savings", "Konto oszczędnościowe"
        CREDIT = "credit", "Karta kredytowa"
        CASH = "cash", "Gotówka"
        OTHER = "other", "Inny"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="accounts"
    )
    name = models.CharField("nazwa", max_length=100)
    account_type = models.CharField(
        "rodzaj", max_length=20, choices=AccountType, default=AccountType.CHECKING
    )
    currency = models.CharField("waluta", max_length=3, choices=Currency, default=Currency.PLN)
    number = models.CharField(
        "numer rachunku", max_length=34, blank=True,
        validators=[RegexValidator(r"^[A-Za-z0-9 ]*$", "Użyj wyłącznie liter, cyfr i spacji.")],
        help_text="Opcjonalnie. Pomaga rozpoznawać transfery między Twoimi rachunkami.",
    )
    opening_balance = models.DecimalField(
        "saldo początkowe", max_digits=14, decimal_places=2, default=Decimal("0.00"),
        help_text="Stan rachunku przed pierwszą zapisaną transakcją.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint("user", Lower("name"), name="account_unique_name_per_user",
                                    violation_error_message="Masz już rachunek o tej nazwie."),
        ]

    def __str__(self):
        return self.name


class Category(models.Model):
    class CategoryType(models.TextChoices):
        INCOME = "income", "Przychód"
        EXPENSE = "expense", "Wydatek"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="categories"
    )
    name = models.CharField("nazwa", max_length=60)
    category_type = models.CharField("rodzaj", max_length=10, choices=CategoryType)
    is_system = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ["category_type", "is_system", "name"]
        constraints = [
            models.UniqueConstraint(
                "user", "category_type", Lower("name"), name="category_unique_name_per_user_type",
                violation_error_message="Masz już kategorię o tej nazwie.",
            ),
        ]

    def __str__(self):
        return self.name


class CategoryRule(models.Model):
    category = models.ForeignKey(Category, on_delete=models.CASCADE, related_name="rules")
    keyword = models.CharField("słowo kluczowe", max_length=100)
    priority = models.PositiveSmallIntegerField(
        "priorytet", default=100, help_text="Wyższa liczba oznacza ważniejszą regułę."
    )
    is_active = models.BooleanField("aktywna", default=True)

    class Meta:
        ordering = ["-priority", "keyword", "id"]
        constraints = [
            models.UniqueConstraint("category", Lower("keyword"), name="rule_unique_keyword",
                                    violation_error_message="Ta kategoria ma już taką regułę."),
        ]
        indexes = [models.Index(fields=["category", "is_active", "-priority"])]

    def __str__(self):
        return f"{self.keyword} → {self.category}"


class TransferGroup(models.Model):
    """Łączy dwie strony jednego transferu wewnętrznego."""

    created_at = models.DateTimeField(auto_now_add=True)
    description = models.CharField("opis", max_length=255, blank=True)


class Transaction(models.Model):
    class Type(models.TextChoices):
        INCOME = "income", "Przychód"
        EXPENSE = "expense", "Wydatek"
        TRANSFER = "internal_transfer", "Transfer wewnętrzny"

    class Direction(models.TextChoices):
        OUT = "out", "Wychodzący"
        IN = "in", "Przychodzący"

    class CategorySource(models.TextChoices):
        NONE = "", "Nie dotyczy"
        AUTO = "auto", "Automatycznie"
        MANUAL = "manual", "Ręcznie"

    account = models.ForeignKey(
        Account, on_delete=models.CASCADE, related_name="transactions", verbose_name="rachunek"
    )
    # RESTRICT blokuje usunięcie używanej kategorii, ale pozwala usunąć całe konto użytkownika.
    category = models.ForeignKey(
        Category, on_delete=models.RESTRICT, null=True, blank=True,
        related_name="transactions", verbose_name="kategoria",
    )
    transfer_group = models.ForeignKey(
        TransferGroup, on_delete=models.SET_NULL, null=True, blank=True, related_name="transactions"
    )
    date = models.DateField("data")
    amount = models.DecimalField("kwota", max_digits=14, decimal_places=2, validators=[POSITIVE])
    transaction_type = models.CharField("typ", max_length=20, choices=Type)
    transfer_direction = models.CharField(
        max_length=3, choices=Direction, blank=True, default="", editable=False
    )
    category_source = models.CharField(
        max_length=10, choices=CategorySource, blank=True, default=CategorySource.AUTO
    )
    description = models.CharField("opis", max_length=500)
    # Numer rachunku odczytany z pliku źródłowego; składnik fingerprintu.
    source_account_number = models.CharField(max_length=40, blank=True, default="")
    fingerprint = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="transaction_amount_positive"),
            models.CheckConstraint(
                condition=(
                    Q(transaction_type="internal_transfer", transfer_direction__in=["in", "out"],
                      category__isnull=True)
                    | Q(transaction_type__in=["income", "expense"], transfer_direction="",
                        transfer_group__isnull=True)
                ),
                name="transaction_type_consistent",
            ),
            # Grupa ma najwyżej jedną stronę wychodzącą i jedną przychodzącą.
            models.UniqueConstraint(
                fields=["transfer_group", "transfer_direction"],
                condition=Q(transfer_group__isnull=False), name="transfer_group_one_per_direction",
            ),
        ]
        indexes = [
            models.Index(fields=["account", "-date"]),
            models.Index(fields=["account", "transaction_type", "date"]),
            models.Index(fields=["category", "date"]),
            # Celowo bez unikalności: dwie identyczne transakcje mogą być prawdziwe.
            models.Index(fields=["fingerprint"]),
        ]

    def __str__(self):
        return f"{self.date} {self.description} {self.amount}"

    @property
    def flow(self):
        """Kierunek przepływu pieniędzy niezależny od tego, czy operacja jest transferem."""
        if self.transaction_type == self.Type.TRANSFER:
            return self.transfer_direction
        return "in" if self.transaction_type == self.Type.INCOME else "out"

    @property
    def is_transfer(self):
        return self.transaction_type == self.Type.TRANSFER

    @property
    def signed_amount(self):
        return self.amount if self.flow == "in" else -self.amount

    @property
    def counterpart(self):
        if not self.transfer_group_id:
            return None
        return (Transaction.objects.filter(transfer_group_id=self.transfer_group_id)
                .exclude(pk=self.pk).select_related("account").first())

    def clean(self):
        super().clean()
        if self.category_id and self.account_id:
            if self.category.user_id != self.account.user_id:
                raise ValidationError({"category": "Kategoria należy do innego użytkownika."})
            if self.category.category_type != self.transaction_type:
                raise ValidationError({"category": "Rodzaj kategorii nie pasuje do typu transakcji."})

    def save(self, *args, **kwargs):
        from .services.fingerprint import build_fingerprint

        self.fingerprint = build_fingerprint(
            self.date, self.amount, self.flow, self.description,
            self.account_id, self.source_account_number,
        )
        if (fields := kwargs.get("update_fields")) is not None:
            kwargs["update_fields"] = {*fields, "fingerprint", "updated_at"}
        super().save(*args, **kwargs)


class DismissedTransfer(models.Model):
    """Para, o której użytkownik powiedział „to nie transfer” – nie proponujemy jej ponownie."""

    outgoing = models.ForeignKey(Transaction, on_delete=models.CASCADE, related_name="+")
    incoming = models.ForeignKey(Transaction, on_delete=models.CASCADE, related_name="+")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["outgoing", "incoming"], name="dismissed_unique_pair")
        ]


class ImportProfile(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="import_profiles"
    )
    name = models.CharField("nazwa profilu", max_length=80)
    delimiter = models.CharField("separator", max_length=1)
    encoding = models.CharField("kodowanie", max_length=20)
    decimal_separator = models.CharField("separator dziesiętny", max_length=1)
    date_format = models.CharField("format daty", max_length=20)
    header_row = models.PositiveSmallIntegerField("wiersz nagłówka", default=1)
    # {"date": "Data operacji", "amount": "Kwota", ...}; klucze: services.csv_import.FIELDS
    column_mapping = models.JSONField(default=dict)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["user", "name"], name="profile_unique_name_per_user")
        ]

    def __str__(self):
        return self.name


class ImportSession(models.Model):
    """Import w toku. Plik czeka tu na zatwierdzenie, po czym jego treść jest kasowana."""

    class Status(models.TextChoices):
        DRAFT = "draft", "W przygotowaniu"
        DONE = "done", "Zakończony"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="import_sessions"
    )
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="+")
    filename = models.CharField(max_length=255)
    content = models.BinaryField(default=b"")
    config = models.JSONField(default=dict)
    summary = models.JSONField(default=dict)
    status = models.CharField(max_length=10, choices=Status, default=Status.DRAFT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "status", "-created_at"])]


class Budget(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="budgets"
    )
    category = models.ForeignKey(
        Category, on_delete=models.CASCADE, related_name="budgets", verbose_name="kategoria"
    )
    month = models.DateField("miesiąc", help_text="Zawsze pierwszy dzień miesiąca.")
    limit_amount = models.DecimalField("limit", max_digits=14, decimal_places=2, validators=[POSITIVE])

    class Meta:
        ordering = ["-month", "category__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "category", "month"], name="budget_unique_per_month",
                violation_error_message="Budżet tej kategorii na ten miesiąc już istnieje.",
            ),
            models.CheckConstraint(condition=Q(limit_amount__gt=0), name="budget_limit_positive"),
            models.CheckConstraint(condition=Q(month__day=1), name="budget_month_first_day"),
        ]
        indexes = [models.Index(fields=["user", "month"])]


class ForecastRun(models.Model):
    """Jedno uruchomienie prognozy: wspólna konfiguracja, historia i porównanie metod."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="forecast_runs"
    )
    account = models.ForeignKey(Account, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    category = models.ForeignKey(Category, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    currency = models.CharField(max_length=3)
    horizon = models.PositiveSmallIntegerField()
    history = models.JSONField(default=list)      # [["2025-01", 1234.56], ...]
    comparison = models.JSONField(default=dict)
    messages = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["user", "-created_at"])]


class ForecastResult(models.Model):
    class Method(models.TextChoices):
        NAIVE = "naive", "Naiwna"
        SEASONAL_NAIVE = "seasonal_naive", "Sezonowa naiwna"
        HOLT_WINTERS = "holt_winters", "Holt-Winters"

    run = models.ForeignKey(ForecastRun, on_delete=models.CASCADE, related_name="results")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="forecasts"
    )
    category = models.ForeignKey(Category, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    method = models.CharField(max_length=20, choices=Method)
    horizon = models.PositiveSmallIntegerField()
    forecast_month = models.DateField()
    predicted_amount = models.DecimalField(max_digits=14, decimal_places=2)
    parameters = models.JSONField(default=dict)
    training_period = models.CharField(max_length=30)

    class Meta:
        ordering = ["forecast_month", "method"]
        constraints = [
            models.UniqueConstraint(fields=["run", "method", "forecast_month"], name="forecast_unique_in_run"),
            models.CheckConstraint(condition=Q(horizon__in=[1, 3, 6]), name="forecast_horizon_allowed"),
        ]
        indexes = [models.Index(fields=["user", "category", "forecast_month"])]


class AnomalyResult(models.Model):
    class Method(models.TextChoices):
        IQR = "iqr", "IQR"
        ISOLATION_FOREST = "isolation_forest", "Isolation Forest"

    class ReviewStatus(models.TextChoices):
        PENDING = "pending", "Do sprawdzenia"
        CONFIRMED = "confirmed", "Potwierdzona"
        REJECTED = "rejected", "Odrzucona"

    transaction = models.ForeignKey(Transaction, on_delete=models.CASCADE, related_name="anomalies")
    method = models.CharField(max_length=20, choices=Method)
    score = models.FloatField()
    reason = models.CharField(max_length=300, blank=True)
    review_status = models.CharField(max_length=10, choices=ReviewStatus, default=ReviewStatus.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-transaction__date", "-score"]
        constraints = [
            models.UniqueConstraint(fields=["transaction", "method"], name="anomaly_unique_per_method")
        ]
        indexes = [models.Index(fields=["review_status"])]
