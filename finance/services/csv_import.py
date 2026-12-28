"""Import transakcji z plików CSV o różnych układach.

Analiza (`detect`) proponuje ustawienia, `read_rows` odczytuje plik według ustawień,
`validate` sprawdza rekordy, a `commit` zapisuje wyłącznie poprawne i zatwierdzone.
"""
import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from django.conf import settings
from django.db import transaction as db
from django.utils import timezone

from ..models import Transaction
from .categorize import Categorizer
from .fingerprint import build_fingerprint, normalize_text, record_key

ENCODINGS = [("utf-8", "UTF-8"), ("cp1250", "Windows-1250")]
DELIMITERS = [(",", "Przecinek ,"), (";", "Średnik ;"), ("\t", "Tabulator")]
DECIMALS = [(",", "Przecinek 1234,56"), (".", "Kropka 1234.56")]
DATE_FORMATS = [
    ("%Y-%m-%d", "RRRR-MM-DD"), ("%d.%m.%Y", "DD.MM.RRRR"), ("%d-%m-%Y", "DD-MM-RRRR"),
    ("%d/%m/%Y", "DD/MM/RRRR"), ("%m/%d/%Y", "MM/DD/RRRR"), ("%Y/%m/%d", "RRRR/MM/DD"),
    ("%Y.%m.%d", "RRRR.MM.DD"), ("%Y%m%d", "RRRRMMDD"), ("%d.%m.%y", "DD.MM.RR"),
]
# klucz pola: (etykieta, podpowiadane nazwy kolumn w kolejności trafności)
FIELDS = {
    "date": ("Data", ["data operacji", "data transakcji", "data ksiegowania", "data", "transaction date",
                      "date", "booking date", "dzien"]),
    "description": ("Opis", ["opis operacji", "opis transakcji", "opis", "tytul", "tytulem", "szczegoly",
                             "description", "details", "title", "memo"]),
    "counterparty": ("Odbiorca lub nadawca", ["kontrahent", "odbiorca nadawca", "nadawca odbiorca", "odbiorca",
                                             "nazwa odbiorcy", "counterparty", "payee"]),
    "amount": ("Kwota (jedna kolumna)", ["kwota operacji", "kwota transakcji", "kwota", "wartosc", "amount",
                                         "value"]),
    "income": ("Kwota przychodu", ["wplywy", "wplyw", "uznania", "uznanie", "przychod", "przychody", "credit",
                                   "money in"]),
    "expense": ("Kwota wydatku", ["wydatki", "wydatek", "obciazenia", "obciazenie", "rozchod", "debit",
                                  "money out"]),
    "type": ("Typ operacji", ["typ operacji", "typ transakcji", "typ", "rodzaj operacji", "rodzaj", "type"]),
    "account_number": ("Numer rachunku", ["numer rachunku", "nr rachunku", "rachunek", "numer konta", "account number",
                                         "iban"]),
}
INCOME_WORDS = {"przychod", "wplyw", "uznanie", "wplywy", "credit", "income", "cr", "in", "ma"}
EXPENSE_WORDS = {"wydatek", "obciazenie", "rozchod", "debit", "expense", "dr", "out", "wn", "wydatki"}
MAX_AMOUNT = Decimal("999999999999.99")


class CsvError(ValueError):
    """Błąd uniemożliwiający odczyt całego pliku; treść trafia do użytkownika."""


@dataclass
class Row:
    line: int
    raw: list
    date: object = None
    amount: Decimal = None
    transaction_type: str = ""
    description: str = ""
    account_number: str = ""
    category: object = None
    errors: list = field(default_factory=list)
    duplicate: str = ""

    @property
    def flow(self):
        return "in" if self.transaction_type == "income" else "out"

    @property
    def raw_text(self):
        return " | ".join(self.raw)[:200]


# --- Odczyt pliku ---------------------------------------------------------------------------

def check_upload(upload):
    """Sprawdza rozszerzenie, rozmiar i to, czy plik jest tekstem. Zwraca jego treść."""
    if not upload.name.lower().endswith((".csv", ".txt")):
        raise CsvError("Wybierz plik z rozszerzeniem .csv lub .txt.")
    limit = settings.IMPORT_MAX_BYTES
    if upload.size > limit:
        raise CsvError(f"Plik jest za duży. Maksymalny rozmiar to {limit // 1024 // 1024} MB.")
    content = upload.read()
    if not content.strip():
        raise CsvError("Plik jest pusty.")
    if content[:2] in (b"\xff\xfe", b"\xfe\xff"):
        raise CsvError("Kodowanie UTF-16 nie jest obsługiwane. Zapisz plik jako UTF-8 lub Windows-1250.")
    if b"\x00" in content:
        raise CsvError("To nie jest plik tekstowy CSV.")
    return content


def decode(content, encoding):
    if encoding not in dict(ENCODINGS):
        raise CsvError("Nieobsługiwane kodowanie.")
    try:
        return content.decode("utf-8-sig" if encoding == "utf-8" else encoding)
    except UnicodeDecodeError as error:
        raise CsvError(f"Pliku nie można odczytać jako {dict(ENCODINGS)[encoding]}. "
                       "Wybierz inne kodowanie.") from error


def parse_lines(text, delimiter):
    """Zwraca listę (numer wiersza w pliku, komórki) bez pustych wierszy."""
    if delimiter not in dict(DELIMITERS):
        raise CsvError("Nieobsługiwany separator.")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    result, line = [], 1
    try:
        for cells in reader:
            cells = [c.strip() for c in cells]
            if any(cells):
                result.append((line, cells))
            line = reader.line_num + 1
    except csv.Error as error:
        raise CsvError(f"Nieprawidłowa struktura CSV w okolicy wiersza {reader.line_num}: "
                       "sprawdź cudzysłowy i separator.") from error
    if len(result) > settings.IMPORT_MAX_ROWS + 50:
        raise CsvError(f"Plik ma zbyt wiele wierszy. Limit to {settings.IMPORT_MAX_ROWS}; podziel go na części.")
    return result


def parse_date(text, date_format):
    text = text.strip()
    if date_format != "%Y%m%d":
        text = re.sub(r"[ T]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?$", "", text)  # ignorujemy godzinę
    parsed = datetime.strptime(text, date_format).date()
    if not 1970 <= parsed.year <= 2100:
        raise ValueError("rok poza zakresem")
    return parsed


def parse_amount(text, decimal_separator):
    """Zwraca kwotę ze znakiem. Podnosi ValueError, gdy zapis nie pasuje do separatora."""
    cleaned = text.strip().replace("−", "-").replace("–", "-")
    cleaned = re.sub(r"(?i)(pln|zł|eur|€|usd|\$|gbp|£|chf)", "", cleaned)
    cleaned = re.sub(r"[\s\u00a0\u202f']", "", cleaned)
    thousands = "." if decimal_separator == "," else ","
    dec, sep = re.escape(decimal_separator), re.escape(thousands)
    if not re.fullmatch(rf"[+-]?(\d+|\d{{1,3}}({sep}\d{{3}})+)({dec}\d{{1,2}})?", cleaned, re.ASCII):
        raise ValueError("zły format kwoty")
    value = Decimal(cleaned.replace(thousands, "").replace(decimal_separator, "."))
    if abs(value) > MAX_AMOUNT:
        raise ValueError("kwota zbyt duża")
    return value


# --- Rozpoznawanie ustawień -----------------------------------------------------------------

def _works(function, *args):
    try:
        function(*args)
        return True
    except ValueError:
        return False


def _is_date(text):
    return any(_works(parse_date, text, f) for f, _ in DATE_FORMATS)


def _looks_like_data(cells):
    """Wiersz danych ma datę oraz komórkę wyglądającą na kwotę, która sama nie jest datą."""
    has_amount = any(re.fullmatch(r"[+\-−]?[\d\s\u00a0.,']{0,16}\d([.,]\d{1,2})?(\s?[A-Za-zł]{2,3})?", c)
                     and not _is_date(c) for c in cells if c)
    return has_amount and any(_is_date(c) for c in cells if c)


def detect_encoding(content):
    for encoding, _ in ENCODINGS:
        if _works(decode, content, encoding):
            return encoding
    raise CsvError("Nieobsługiwane kodowanie pliku. Zapisz go jako UTF-8 lub Windows-1250.")


def detect_delimiter(text):
    best, best_score = None, 0
    last_error = None
    for delimiter, _ in DELIMITERS:
        try:
            lines = parse_lines(text, delimiter)
        except CsvError as error:
            last_error = error
            continue
        widths = Counter(len(cells) for _, cells in lines if len(cells) > 1)
        if widths:
            width, count = widths.most_common(1)[0]
            data_rows = sum(_looks_like_data(cells) for _, cells in lines[:60])
            score = data_rows * 100 + count + width / 100
            if score > best_score:
                best, best_score = delimiter, score
    # Uszkodzone cudzysłowy: nie zgadujemy innego separatora, jeśli nie daje on żadnych danych.
    if best is None or (last_error and best_score < 100):
        raise last_error or CsvError("Nie znaleziono kolumn. Plik powinien używać przecinka, średnika lub tabulatora.")
    return best


def detect_header(lines):
    """Numer (od 1, wśród niepustych wierszy) wiersza z nazwami kolumn.

    Najpierw szukamy wiersza ze znanymi nazwami kolumn, a gdy go nie ma – ostatniego przed danymi.
    """
    for index, (_, cells) in enumerate(lines[:50]):
        if len(guess_mapping(unique_headers(cells))) >= 2 and not _looks_like_data(cells):
            return index + 1
    for index, (_, cells) in enumerate(lines[:50]):
        if _looks_like_data(cells):
            return max(index, 1)
    return 1


def guess_mapping(headers):
    normalized = [normalize_text(h) for h in headers]
    mapping = {}
    for key, (_, names) in FIELDS.items():
        for test in (lambda h, n: h == n, lambda h, n: h.startswith(n + " ")):
            for name in names:
                index = next((i for i, h in enumerate(normalized)
                              if test(h, name) and headers[i] not in mapping.values()), None)
                if index is not None:
                    mapping[key] = headers[index]
                    break
            if key in mapping:
                break
    if "income" in mapping and "expense" in mapping:
        mapping.pop("amount", None)
    else:
        mapping.pop("income", None)
        mapping.pop("expense", None)
    return mapping


def unique_headers(cells):
    """Nadaje nazwy pustym i powtórzonym kolumnom, żeby każdą dało się wskazać."""
    result, seen = [], Counter()
    for index, cell in enumerate(cells, 1):
        name = cell or f"Kolumna {index}"
        seen[name] += 1
        result.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
    return result


def detect_formats(rows, headers, mapping):
    def column(key):
        name = mapping.get(key)
        if name not in headers:
            return []
        index = headers.index(name)
        return [r[index] for _, r in rows[:300] if len(r) > index and r[index]]

    dates = column("date")
    date_format = max((f for f, _ in DATE_FORMATS),
                      key=lambda f: sum(_works(parse_date, d, f) for d in dates)) if dates else "%Y-%m-%d"
    amounts = column("amount") + column("income") + column("expense")
    score = {s: sum(_works(parse_amount, a, s) for a in amounts) for s in (",", ".")}
    return date_format, "." if score["."] > score[","] else ","


def detect(content):
    encoding = detect_encoding(content)
    text = decode(content, encoding)
    delimiter = detect_delimiter(text)
    lines = parse_lines(text, delimiter)
    header_row = detect_header(lines)
    headers = unique_headers(lines[header_row - 1][1])
    mapping = guess_mapping(headers)
    date_format, decimal = detect_formats(lines[header_row:], headers, mapping)
    return {"encoding": encoding, "delimiter": delimiter, "header_row": header_row,
            "decimal_separator": decimal, "date_format": date_format, "column_mapping": mapping}


def read_rows(content, config):
    """Zwraca (nagłówki, [(numer wiersza, komórki)]) według ustawień."""
    lines = parse_lines(decode(content, config["encoding"]), config["delimiter"])
    header_row = int(config["header_row"])
    if not 1 <= header_row <= len(lines):
        raise CsvError(f"Wiersz nagłówka musi mieścić się w zakresie 1–{len(lines)}.")
    rows = lines[header_row:]
    if len(rows) > settings.IMPORT_MAX_ROWS:
        raise CsvError(f"Plik ma {len(rows)} rekordów, a limit to {settings.IMPORT_MAX_ROWS}. Podziel go na części.")
    return unique_headers(lines[header_row - 1][1]), rows


# --- Walidacja ------------------------------------------------------------------------------

def mapping_errors(mapping, headers):
    errors = []
    unknown = [name for name in mapping.values() if name not in headers]
    if unknown:
        errors.append("W pliku brakuje kolumn: " + ", ".join(unknown) + ".")
    if not mapping.get("date"):
        errors.append("Wskaż kolumnę z datą.")
    if not mapping.get("description") and not mapping.get("counterparty"):
        errors.append("Wskaż kolumnę z opisem.")
    split = bool(mapping.get("income")) + bool(mapping.get("expense"))
    if mapping.get("amount") and split:
        errors.append("Wybierz jedną kolumnę kwoty albo osobne kolumny przychodu i wydatku, nie oba warianty.")
    elif not mapping.get("amount") and split != 2:
        errors.append("Wskaż kolumnę kwoty albo obie kolumny: przychodu i wydatku.")
    if len(set(mapping.values())) != len(mapping):
        errors.append("Ta sama kolumna jest przypisana do kilku pól.")
    return errors


def _parse_money(row, get, config):
    """Ustala dodatnią kwotę i typ transakcji. Znak służy tylko do rozpoznania typu."""
    mapping, decimal = config["column_mapping"], config["decimal_separator"]
    if mapping.get("amount"):
        text = get("amount")
        if not text:
            row.errors.append("Brak kwoty")
            return
        try:
            value = parse_amount(text, decimal)
        except ValueError:
            row.errors.append(f"Nieprawidłowa kwota: „{text}”")
            return
        kind = "income" if value > 0 else "expense"
    else:
        values = {}
        for key in ("income", "expense"):
            text = get(key)
            if text:
                try:
                    values[key] = parse_amount(text, decimal)
                except ValueError:
                    row.errors.append(f"Nieprawidłowa kwota: „{text}”")
                    return
        values = {k: v for k, v in values.items() if v != 0}
        if len(values) != 1:
            row.errors.append("Wypełnione są obie kolumny: przychodu i wydatku" if values else "Brak kwoty")
            return
        kind, value = next(iter(values.items()))
        if kind == "income" and value < 0:
            row.errors.append("Ujemna kwota w kolumnie przychodu")
            return
    if value == 0:
        row.errors.append("Kwota równa zero")
        return
    if mapping.get("type"):
        text = get("type")
        words = set(normalize_text(text).split())
        declared = ("income" if words & INCOME_WORDS else None, "expense" if words & EXPENSE_WORDS else None)
        declared = [d for d in declared if d]
        if len(declared) != 1:
            row.errors.append(f"Nierozpoznany typ operacji: „{text}”")
            return
        if declared[0] == "income" and value < 0:
            row.errors.append("Typ „przychód” nie zgadza się z ujemną kwotą")
            return
        kind = declared[0]
    row.transaction_type, row.amount = kind, abs(value).quantize(Decimal("0.01"))


def validate(content, config, account):
    """Sprawdza wszystkie rekordy. Podnosi CsvError, gdy pliku lub mapowania nie da się użyć."""
    headers, rows = read_rows(content, config)
    mapping = {k: v for k, v in config["column_mapping"].items() if v and k in FIELDS}
    if errors := mapping_errors(mapping, headers):
        raise CsvError(" ".join(errors))
    config = {**config, "column_mapping": mapping}
    positions = {key: headers.index(name) for key, name in mapping.items()}
    today = timezone.localdate()
    result = []
    for line, cells in rows:
        # Końcowe puste komórki to typowy skutek separatora na końcu wiersza, a nie błąd.
        while len(cells) > len(headers) and not cells[-1]:
            cells = cells[:-1]
        while len(cells) < len(headers) and headers[len(cells)].startswith("Kolumna "):
            cells = [*cells, ""]
        row = Row(line=line, raw=cells)
        result.append(row)
        if len(cells) != len(headers):
            problem = "Niekompletny wiersz" if len(cells) < len(headers) else "Zbyt wiele kolumn"
            row.errors.append(f"{problem}: {len(cells)} zamiast {len(headers)}")
            continue

        def get(key):
            return cells[positions[key]] if key in positions else ""

        text = get("date")
        try:
            row.date = parse_date(text, config["date_format"])
            if row.date > today:
                row.errors.append(f"Data z przyszłości: „{text}”")
        except ValueError:
            row.errors.append(f"Niepoprawna data: „{text}”" if text else "Brak daty")
        parts = [re.sub(r"\s+", " ", p) for p in (get("counterparty"), get("description")) if p]
        if len(parts) == 2 and normalize_text(parts[0]) in normalize_text(parts[1]):
            parts = parts[1:]  # tytuł zawiera już nazwę odbiorcy
        row.description = ", ".join(parts)[:500]
        if not row.description:
            row.errors.append("Pusty opis")
        row.account_number = get("account_number")[:40]
        _parse_money(row, get, config)
    _mark_duplicates([r for r in result if not r.errors], account)
    categorizer = Categorizer(account.user)
    for row in result:
        if not row.errors:
            row.category = categorizer.match(row.description, row.transaction_type)
    return headers, result


def _mark_duplicates(rows, account):
    """Porównuje rekordy z danymi użytkownika i ze sobą nawzajem. Niczego nie usuwa."""
    if not rows:
        return
    dates = [r.date for r in rows]
    fingerprints, records, similar = {}, {}, {}
    existing = (Transaction.objects.filter(account__user=account.user, date__range=(min(dates), max(dates)))
                .select_related("account"))
    for tx in existing:
        fingerprints[tx.fingerprint] = tx
        records.setdefault(record_key(tx.date, tx.amount, tx.flow, tx.description), []).append(tx)
        if tx.account_id == account.pk:
            similar.setdefault((tx.date, tx.amount, tx.flow), []).append(normalize_text(tx.description))
    seen = {}
    for row in rows:
        key = record_key(row.date, row.amount, row.flow, row.description)
        fingerprint = build_fingerprint(row.date, row.amount, row.flow, row.description,
                                        account.pk, row.account_number)
        same = records.get(key, [])
        if fingerprint in fingerprints or any(t.account_id == account.pk for t in same):
            row.duplicate = "Taka transakcja jest już zapisana na tym rachunku"
        elif same:
            row.duplicate = f"Taka transakcja jest już zapisana na rachunku „{same[0].account}”"
        elif any(text in key[3] or key[3] in text for text in similar.get((row.date, row.amount, row.flow), ())):
            row.duplicate = "Na tym rachunku jest transakcja z tą samą datą i kwotą oraz podobnym opisem"
        elif fingerprint in seen:
            row.duplicate = f"Powtarza rekord z wiersza {seen[fingerprint]}"
        else:
            seen[fingerprint] = row.line


@db.atomic
def commit(content, config, account, accepted_duplicates=frozenset()):
    """Zapisuje poprawne rekordy oraz te duplikaty, które użytkownik wyraźnie zaakceptował."""
    _, rows = validate(content, config, account)
    to_save = [r for r in rows if not r.errors and (not r.duplicate or r.line in accepted_duplicates)]
    Transaction.objects.bulk_create(
        [Transaction(
            account=account, date=r.date, amount=r.amount, transaction_type=r.transaction_type,
            description=r.description, category=r.category, category_source="auto",
            source_account_number=r.account_number,
            fingerprint=build_fingerprint(r.date, r.amount, r.flow, r.description, account.pk, r.account_number),
        ) for r in to_save], batch_size=1000)
    return {
        "saved": len(to_save),
        "duplicates_saved": sum(bool(r.duplicate) for r in to_save),
        "duplicates_skipped": sum(bool(r.duplicate) and r.line not in accepted_duplicates
                                  for r in rows if not r.errors),
        "errors": sum(bool(r.errors) for r in rows),
    }
