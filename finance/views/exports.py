"""Eksport danych do CSV: UTF-8 z BOM, średnik i przecinek dziesiętny (otwiera się wprost w Excelu)."""
import csv

from django.http import HttpResponse

from ..services.analytics import analyze
from .reports import filters_from
from .transactions import filtered


def safe(text):
    """Chroni przed uruchomieniem opisu jako formuły po otwarciu pliku w arkuszu."""
    text = str(text)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def decimal(value):
    return "" if value is None else f"{value:.2f}".replace(".", ",")


def _response(filename, header, rows):
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    response.write("\ufeff")
    writer = csv.writer(response, delimiter=";")
    writer.writerow(header)
    writer.writerows(rows)
    return response


def transactions(request):
    """Eksportuje dokładnie to, co pokazuje lista po zastosowaniu filtrów, ze wszystkich stron."""
    _, queryset, *_ = filtered(request)
    return _response("transakcje.csv",
                     ["Data", "Opis", "Kwota", "Waluta", "Typ", "Kategoria", "Kategoryzacja", "Rachunek"],
                     ([t.date.isoformat(), safe(t.description), decimal(t.signed_amount), t.account.currency,
                       t.get_transaction_type_display(), safe(t.category or ""), t.get_category_source_display(),
                       safe(t.account.name)] for t in queryset))


def analysis(request):
    period, account = filters_from(request)
    data = analyze(request.user, period, account)
    rows = [["Miesiąc", m["label"], decimal(m["income"]), decimal(m["expense"]), decimal(m["balance"]), ""]
            for m in data["months"]]
    rows += [["Kategoria wydatków", safe(c["name"]), "", decimal(c["amount"]), "", decimal(c["share"])]
             for c in data["categories"]]
    rows.append(["Razem", f"{period.start} – {period.end}", decimal(data["income"]), decimal(data["expense"]),
                 decimal(data["balance"]), ""])
    return _response("analiza.csv", ["Zestawienie", "Pozycja", f"Przychody ({data['currency']})",
                                     f"Wydatki ({data['currency']})", f"Saldo ({data['currency']})", "Udział %"], rows)
