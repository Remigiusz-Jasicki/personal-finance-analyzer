"""Formularze. Każdy, który wskazuje obiekty, dostaje `user` i pokazuje tylko jego dane."""
from decimal import Decimal

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError

from .models import (Account, Budget, Category, CategoryRule, Currency, ForecastResult, ImportProfile,
                     Transaction)
from .services import csv_import
from .services.categorize import assign_auto_category
from .services.fingerprint import record_key
from .services.transfers import create_transfer

User = get_user_model()


class DateInput(forms.DateInput):
    input_type = "date"

    def __init__(self, **kwargs):
        super().__init__(format="%Y-%m-%d", **kwargs)


class MonthField(forms.DateField):
    """Pole miesiąca (<input type="month">) zapisywane jako pierwszy dzień miesiąca."""

    widget = forms.DateInput(attrs={"type": "month"}, format="%Y-%m")

    def __init__(self, **kwargs):
        super().__init__(input_formats=["%Y-%m"], **kwargs)


class MoneyField(forms.DecimalField):
    """Kwota dodatnia. Przyjmuje przecinek lub kropkę oraz spacje między tysiącami."""

    widget = forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"})

    def __init__(self, **kwargs):
        kwargs.setdefault("min_value", Decimal("0.01"))
        super().__init__(max_digits=14, decimal_places=2, localize=False, **kwargs)
        self.error_messages["invalid"] = "Podaj kwotę, na przykład 1250,50."

    def to_python(self, value):
        if isinstance(value, str):
            value = value.replace(" ", "").replace("\u00a0", "").replace(",", ".")
        return super().to_python(value)


class UserUniqueMixin:
    """Ustawia właściciela przed walidacją, żeby zadziałały ograniczenia unikalności modelu."""

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = self.instance.user = user

    def _get_validation_exclusions(self):
        return super()._get_validation_exclusions() - {"user"}


# --- Użytkownik -----------------------------------------------------------------------------

def _unique_email(email, exclude_pk=None):
    if User.objects.filter(email__iexact=email).exclude(pk=exclude_pk).exists():
        raise ValidationError("Konto z tym adresem e-mail już istnieje.")
    return email


class RegisterForm(UserCreationForm):
    email = forms.EmailField(label="Adres e-mail")

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ["username", "email"]

    def clean_email(self):
        return _unique_email(self.cleaned_data["email"])


class ProfileForm(forms.ModelForm):
    email = forms.EmailField(label="Adres e-mail")
    base_currency = forms.ChoiceField(
        label="Waluta podstawowa", choices=Currency,
        help_text="W tej walucie liczymy pulpit, budżety i analizy obejmujące wszystkie rachunki.")

    class Meta:
        model = User
        fields = ["username", "email", "first_name", "last_name"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["base_currency"].initial = self.instance.finance_settings.base_currency

    def clean_email(self):
        return _unique_email(self.cleaned_data["email"], self.instance.pk)

    def save(self, commit=True):
        user = super().save(commit)
        user.finance_settings.base_currency = self.cleaned_data["base_currency"]
        user.finance_settings.save()
        return user


class DeleteProfileForm(forms.Form):
    password = forms.CharField(label="Obecne hasło",
                               widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_password(self):
        if not self.user.check_password(self.cleaned_data["password"]):
            raise ValidationError("Hasło jest nieprawidłowe.")
        return self.cleaned_data["password"]


# --- Rachunki, kategorie, budżety -----------------------------------------------------------

class AccountForm(UserUniqueMixin, forms.ModelForm):
    class Meta:
        model = Account
        fields = ["name", "account_type", "currency", "number", "opening_balance"]
        widgets = {"opening_balance": forms.NumberInput(attrs={"step": "0.01"})}

    def clean_currency(self):
        currency = self.cleaned_data["currency"]
        if self.instance.pk and currency != self.initial["currency"] and self.instance.transactions.exists():
            raise ValidationError("Nie można zmienić waluty rachunku, na którym są transakcje.")
        return currency


class CategoryForm(UserUniqueMixin, forms.ModelForm):
    class Meta:
        model = Category
        fields = ["name", "category_type"]

    def clean_category_type(self):
        kind = self.cleaned_data["category_type"]
        used = self.instance.pk and (self.instance.transactions.exists() or self.instance.budgets.exists())
        if used and kind != self.initial["category_type"]:
            raise ValidationError("Nie można zmienić rodzaju kategorii, która jest już używana.")
        return kind


class CategoryDeleteForm(forms.Form):
    move_to = forms.ModelChoiceField(label="Przenieś transakcje do kategorii", queryset=None,
                                     empty_label="Wybierz kategorię")

    def __init__(self, *args, category, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["move_to"].queryset = Category.objects.filter(
            user=category.user, category_type=category.category_type).exclude(pk=category.pk)


class RuleForm(forms.ModelForm):
    class Meta:
        model = CategoryRule
        fields = ["keyword", "category", "priority", "is_active"]

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.filter(user=user, is_system=False)
        self.fields["category"].label_from_instance = lambda c: f"{c.name} ({c.get_category_type_display().lower()})"

    def clean_keyword(self):
        from .services.fingerprint import normalize_text

        keyword = self.cleaned_data["keyword"]
        if len(normalize_text(keyword)) < 2:
            raise ValidationError("Słowo kluczowe musi mieć co najmniej 2 litery lub cyfry.")
        return keyword


class BudgetForm(UserUniqueMixin, forms.ModelForm):
    month = MonthField(label="Miesiąc")
    limit_amount = MoneyField(label="Limit")

    class Meta:
        model = Budget
        fields = ["category", "month", "limit_amount"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.filter(user=self.user, category_type="expense")


# --- Transakcje -----------------------------------------------------------------------------

class CategorySelect(forms.Select):
    """Dodaje rodzaj kategorii do opcji, żeby skrypt mógł pokazać tylko pasujące do typu."""

    def create_option(self, name, value, *args, **kwargs):
        option = super().create_option(name, value, *args, **kwargs)
        if instance := getattr(value, "instance", None):
            option["attrs"]["data-type"] = instance.category_type
        return option


class TransactionForm(forms.ModelForm):
    amount = MoneyField(label="Kwota")
    to_account = forms.ModelChoiceField(label="Na rachunek", queryset=None, required=False,
                                        empty_label="Wybierz rachunek")
    to_amount = MoneyField(label="Kwota otrzymana", required=False,
                           help_text="Wypełnij tylko wtedy, gdy rachunki mają różne waluty.")
    allow_duplicate = forms.BooleanField(label="To osobna transakcja, zapisz ją mimo podobieństwa",
                                         required=False)

    class Meta:
        model = Transaction
        fields = ["transaction_type", "account", "date", "amount", "description", "category"]
        widgets = {"date": DateInput(), "category": CategorySelect(), "transaction_type": forms.RadioSelect()}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.duplicate = None
        accounts = Account.objects.filter(user=user)
        self.fields["account"].queryset = self.fields["to_account"].queryset = accounts
        self.fields["account"].empty_label = "Wybierz rachunek"
        for name in ("account", "to_account"):
            self.fields[name].label_from_instance = lambda a: f"{a.name} ({a.currency})"
        self.fields["category"].queryset = Category.objects.filter(user=user)
        self.fields["category"].empty_label = "Dobierz automatycznie według reguł"
        types = list(Transaction.Type.choices)
        self.was_transfer = bool(self.instance.pk) and self.instance.is_transfer
        if self.instance.pk:
            # Zmiana zwykłej transakcji w transfer (i odwrotnie) ma osobną, jawną akcję.
            types = [t for t in types if (t[0] == "internal_transfer") == self.was_transfer]
            del self.fields["to_account"], self.fields["to_amount"]
            if self.was_transfer:
                del self.fields["category"]
        self.fields["transaction_type"].choices = types

    def clean(self):
        data = super().clean()
        kind, account, category = data.get("transaction_type"), data.get("account"), data.get("category")
        if kind == "internal_transfer":
            data["category"] = None
            if not self.instance.pk:
                self._clean_new_transfer(data)
        elif category and category.category_type != kind:
            if self.instance.pk and "category" not in self.changed_data:
                data["category"] = None  # zmienił się typ, więc kategorię dobiorą reguły
            else:
                self.add_error("category", "Rodzaj kategorii nie pasuje do typu transakcji.")
        if self.was_transfer and account and (other := self.instance.counterpart):
            if other.account_id == account.pk:
                self.add_error("account", "Druga strona transferu jest już na tym rachunku.")
            elif other.account.currency != account.currency and "account" in self.changed_data:
                self.add_error("account", "Rachunek ma inną walutę niż druga strona transferu.")
        if not self.errors:
            self._check_duplicate(data)
        return data

    def _clean_new_transfer(self, data):
        source, target = data.get("account"), data.get("to_account")
        if not target:
            self.add_error("to_account", "Wskaż rachunek docelowy.")
        elif source == target:
            self.add_error("to_account", "Rachunek docelowy musi być inny niż źródłowy.")
        elif source and source.currency != target.currency and not data.get("to_amount"):
            self.add_error("to_amount", f"Podaj kwotę otrzymaną w walucie {target.currency}.")
        elif source and source.currency == target.currency:
            data["to_amount"] = None

    def _check_duplicate(self, data):
        if data.get("allow_duplicate"):
            return
        kind = data["transaction_type"]
        flow = self.instance.transfer_direction if self.was_transfer else ("in" if kind == "income" else "out")
        key = record_key(data["date"], data["amount"], flow, data["description"])
        nearby = Transaction.objects.filter(account=data["account"], date=data["date"],
                                            amount=data["amount"]).exclude(pk=self.instance.pk)
        for other in nearby:
            if record_key(other.date, other.amount, other.flow, other.description) == key:
                self.duplicate = other
                self.add_error(None, "Taka sama transakcja jest już zapisana na tym rachunku. "
                                     "Jeśli to osobna operacja, zaznacz pole pod formularzem.")
                return

    def _post_clean(self):
        # Pola kierunku i kategorii muszą być spójne, zanim model sprawdzi swoje ograniczenia.
        if self.cleaned_data.get("transaction_type") == "internal_transfer" and not self.instance.pk:
            self.instance.transfer_direction = "out"
            self.instance.category_source = ""
        super()._post_clean()

    def save(self, commit=True):
        data = self.cleaned_data
        if data["transaction_type"] == "internal_transfer" and not self.instance.pk:
            return create_transfer(data["account"], data["to_account"], data["date"], data["amount"],
                                   data["description"], data.get("to_amount"))[0]
        tx = super().save(commit=False)
        if self.was_transfer:
            tx.save()
            other = tx.counterpart
            if other and other.account.currency == tx.account.currency and other.amount != tx.amount:
                other.amount = tx.amount
                other.save()
        else:
            if not tx.category_id:
                assign_auto_category(tx)
            elif "category" in self.changed_data:
                tx.category_source = "manual"
            elif tx.category_source == "auto" and {"description", "transaction_type"} & set(self.changed_data):
                assign_auto_category(tx)
            tx.save()
        if {"amount", "date", "category", "account", "description"} & set(self.changed_data):
            tx.anomalies.all().delete()  # ocena dotyczyła poprzedniej treści transakcji
        return tx


class TransactionFilterForm(forms.Form):
    q = forms.CharField(label="Szukaj w opisie", required=False)
    date_from = forms.DateField(label="Od", required=False, widget=DateInput())
    date_to = forms.DateField(label="Do", required=False, widget=DateInput())
    category = forms.ModelChoiceField(label="Kategoria", queryset=None, required=False, empty_label="Wszystkie")
    account = forms.ModelChoiceField(label="Rachunek", queryset=None, required=False, empty_label="Wszystkie")
    type = forms.ChoiceField(label="Typ", required=False, choices=[
        ("", "Wszystkie"), ("no_transfers", "Bez transferów"), *Transaction.Type.choices])
    duplicates = forms.BooleanField(label="Tylko możliwe duplikaty", required=False)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = Category.objects.filter(user=user)
        self.fields["category"].label_from_instance = (
            lambda c: f"{c.name} ({c.get_category_type_display().lower()})" if c.is_system else c.name)
        self.fields["account"].queryset = Account.objects.filter(user=user)

    def apply(self, queryset, user):
        if not self.is_valid():
            return queryset
        data = self.cleaned_data
        if data["q"]:
            queryset = queryset.filter(description__icontains=data["q"])
        if data["date_from"]:
            queryset = queryset.filter(date__gte=data["date_from"])
        if data["date_to"]:
            queryset = queryset.filter(date__lte=data["date_to"])
        if data["category"]:
            queryset = queryset.filter(category=data["category"])
        if data["account"]:
            queryset = queryset.filter(account=data["account"])
        if data["type"] == "no_transfers":
            queryset = queryset.exclude(transaction_type="internal_transfer")
        elif data["type"]:
            queryset = queryset.filter(transaction_type=data["type"])
        if data["duplicates"]:
            from django.db.models import Count

            repeated = (Transaction.objects.filter(account__user=user).order_by().values("fingerprint")
                        .annotate(n=Count("id")).filter(n__gt=1).values("fingerprint"))
            queryset = queryset.filter(fingerprint__in=repeated)
        return queryset


# --- Import ---------------------------------------------------------------------------------

class ImportUploadForm(forms.Form):
    account = forms.ModelChoiceField(label="Rachunek", queryset=None, empty_label="Wybierz rachunek")
    file = forms.FileField(label="Plik CSV", widget=forms.FileInput(attrs={"accept": ".csv,.txt,text/csv"}),
                           help_text="Do 5 MB i 10 000 rekordów, kodowanie UTF-8 lub Windows-1250.")
    profile = forms.ModelChoiceField(label="Profil importu", queryset=None, required=False,
                                     empty_label="Rozpoznaj ustawienia automatycznie")

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        accounts = Account.objects.filter(user=user)
        self.fields["account"].queryset = accounts
        if len(accounts) == 1:
            self.fields["account"].initial = accounts[0]
        self.fields["profile"].queryset = ImportProfile.objects.filter(user=user)

    def clean_file(self):
        try:
            self.content = csv_import.check_upload(self.cleaned_data["file"])
        except csv_import.CsvError as error:
            raise ValidationError(str(error)) from error
        return self.cleaned_data["file"]


class ImportConfigForm(forms.Form):
    delimiter = forms.ChoiceField(label="Separator kolumn", choices=[("tab" if k == "\t" else k, v)
                                                                    for k, v in csv_import.DELIMITERS])
    encoding = forms.ChoiceField(label="Kodowanie", choices=csv_import.ENCODINGS)
    decimal_separator = forms.ChoiceField(label="Separator dziesiętny", choices=csv_import.DECIMALS)
    date_format = forms.ChoiceField(label="Format daty", choices=csv_import.DATE_FORMATS)
    header_row = forms.IntegerField(label="Wiersz z nazwami kolumn", min_value=1, max_value=1000,
                                    help_text="Liczony bez pustych wierszy.")
    profile_name = forms.CharField(label="Zapisz jako profil", max_length=80, required=False,
                                   help_text="Podaj nazwę, aby użyć tych ustawień ponownie.")

    def __init__(self, *args, headers=(), config=None, **kwargs):
        if config:
            kwargs["initial"] = {
                **{k: config[k] for k in ("encoding", "decimal_separator", "date_format", "header_row")},
                "delimiter": "tab" if config["delimiter"] == "\t" else config["delimiter"],
                **{f"map_{k}": v for k, v in config["column_mapping"].items()},
            }
        super().__init__(*args, **kwargs)
        for key, (label, _) in csv_import.FIELDS.items():
            # Nagłówki mogą się zmienić razem z separatorem, więc zgodność sprawdza validate().
            self.fields[f"map_{key}"] = forms.CharField(
                label=label, required=False,
                widget=forms.Select(choices=[("", "Nie używaj"), *((h, h) for h in headers)]))

    def mapping_fields(self):
        return [self[f"map_{key}"] for key in csv_import.FIELDS]

    def config(self):
        data = self.cleaned_data
        return {
            **{k: data[k] for k in ("encoding", "decimal_separator", "date_format", "header_row")},
            "delimiter": "\t" if data["delimiter"] == "tab" else data["delimiter"],
            "column_mapping": {k: data[f"map_{k}"] for k in csv_import.FIELDS if data[f"map_{k}"]},
        }


# --- Prognozy i anomalie --------------------------------------------------------------------

class ScopeForm(forms.Form):
    account = forms.ModelChoiceField(label="Rachunek", queryset=None, required=False,
                                     empty_label="Wszystkie rachunki")

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["account"].queryset = Account.objects.filter(user=user)


class AnomalyForm(ScopeForm):
    contamination = forms.TypedChoiceField(
        label="Czułość Isolation Forest", coerce=float, initial="0.02",
        choices=[("0.01", "Niska (ok. 1% transakcji)"), ("0.02", "Średnia (ok. 2%)"), ("0.05", "Wysoka (ok. 5%)")])


class ForecastForm(ScopeForm):
    category = forms.ModelChoiceField(label="Zakres wydatków", queryset=None, required=False,
                                      empty_label="Wszystkie wydatki")
    method = forms.ChoiceField(label="Metoda", initial="all",
                               choices=[("all", "Wszystkie trzy"), *ForecastResult.Method.choices])
    horizon = forms.TypedChoiceField(label="Horyzont", coerce=int, initial=3,
                                     choices=[(1, "1 miesiąc"), (3, "3 miesiące"), (6, "6 miesięcy")])
    history = forms.ChoiceField(label="Okres analizy", initial="all", choices=[
        ("all", "Cała historia"), ("48", "Ostatnie 48 miesięcy"), ("36", "Ostatnie 36 miesięcy"),
        ("24", "Ostatnie 24 miesiące"), ("12", "Ostatnie 12 miesięcy"), ("custom", "Wybrane miesiące")])
    start = MonthField(label="Od miesiąca", required=False)
    end = MonthField(label="Do miesiąca", required=False)
    field_order = ["category", "account", "method", "horizon", "history", "start", "end"]

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, user=user, **kwargs)
        self.fields["category"].queryset = Category.objects.filter(user=user, category_type="expense")

    def clean(self):
        data = super().clean()
        if data.get("history") == "custom":
            start, end = data.get("start"), data.get("end")
            if not start and not end and not self.errors:
                self.add_error("start", "Podaj pierwszy lub ostatni miesiąc.")
            elif start and end and start > end:
                self.add_error("start", "Pierwszy miesiąc nie może być późniejszy niż ostatni.")
        else:
            data["start"] = data["end"] = None
        return data


