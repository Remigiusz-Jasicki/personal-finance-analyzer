"""Odcisk transakcji używany do wykrywania potencjalnych duplikatów."""
import hashlib
import re
import unicodedata
from decimal import Decimal

_TRANSLATE = str.maketrans({"ł": "l", "Ł": "l"})


def normalize_text(text):
    """Małe litery, bez znaków diakrytycznych, znaki niealfanumeryczne zamienione na spacje."""
    text = unicodedata.normalize("NFKD", str(text).translate(_TRANSLATE))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    return re.sub(r"[\W_]+", " ", text).strip()


def normalize_number(number):
    return re.sub(r"[^0-9A-Z]", "", str(number or "").upper())


def record_key(date, amount, flow, description):
    """Treść rekordu bez rachunku – wykrywa też ten sam wpis na innym rachunku."""
    return (date.isoformat(), str(Decimal(amount).quantize(Decimal("0.01"))), flow,
            normalize_text(description))


def build_fingerprint(date, amount, flow, description, account_id, source_number=""):
    parts = [*record_key(date, amount, flow, description), str(account_id),
             normalize_number(source_number)]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()
