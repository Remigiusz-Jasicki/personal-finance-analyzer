from decimal import Decimal

from django import template
from django.utils.html import format_html

register = template.Library()
SYMBOLS = {"PLN": "zł", "EUR": "€", "USD": "$", "GBP": "£", "CHF": "CHF"}
ICONS = {
    "home": "M3 11l9-8 9 8M5 9.5V21h5v-6h4v6h5V9.5",
    "list": "M4 6h16M4 12h16M4 18h10",
    "wallet": "M3 7h16a2 2 0 012 2v9a2 2 0 01-2 2H5a2 2 0 01-2-2V7zm0 0l12-4v4M16.5 13.5h.01",
    "tag": "M3 3h8l10 10-8 8L3 11V3zM7.5 7.5h.01",
    "target": "M12 3a9 9 0 100 18 9 9 0 000-18zM12 8a4 4 0 100 8 4 4 0 000-8z",
    "chart": "M4 20V4M4 20h17M8 16v-5M13 16V7M18 16v-7",
    "trend": "M3 17l6-6 4 4 8-9M15 6h6v6",
    "alert": "M12 3l10 18H2L12 3zM12 10v5M12 18h.01",
    "upload": "M12 16V4M7 9l5-5 5 5M4 16v4h16v-4",
    "user": "M12 4a4 4 0 100 8 4 4 0 000-8zM4 21c0-4 3.6-6 8-6s8 2 8 6",
    "swap": "M4 8h15M15 4l4 4-4 4M20 16H5M9 12l-4 4 4 4",
}


@register.simple_tag
def icon(name):
    return format_html(
        '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="{}"/></svg>',
        ICONS[name])


@register.filter
def money(value, currency="PLN"):
    """1234.5 → „1 234,50 zł” z twardymi spacjami."""
    if value is None or value == "":
        return "–"
    value = Decimal(str(value)).quantize(Decimal("0.01"))
    text = f"{abs(value):,.2f}".replace(",", "\u00a0").replace(".", ",")
    return f"{'−' if value < 0 else ''}{text}\u00a0{SYMBOLS.get(currency, currency)}"


@register.filter
def signed(value, currency="PLN"):
    return ("+" if value is not None and value > 0 else "") + money(value, currency)


@register.filter
def percent(value):
    return "–" if value is None else f"{value:.1f}".replace(".", ",").replace("-", "−") + "%"


@register.filter
def number(value, digits=2):
    if value is None:
        return "–"
    return f"{value:,.{digits}f}".replace(",", "\u00a0").replace(".", ",")


@register.filter
def plural(count, forms):
    """{{ n|plural:"transakcja,transakcje,transakcji" }}"""
    one, few, many = forms.split(",")
    count = abs(int(count))
    if count == 1:
        return one
    return few if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14) else many


@register.simple_tag(takes_context=True)
def query(context, **changes):
    """Bieżące parametry adresu z podmienionymi wartościami."""
    params = context["request"].GET.copy()
    for key, value in changes.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    return "?" + params.urlencode()


@register.inclusion_tag("finance/_field.html")
def field(bound_field, css=""):
    return {"field": bound_field, "css": css}
