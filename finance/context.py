from .models import AnomalyResult

NAVIGATION = [
    ("dashboard", "Pulpit główny", "home", ()),
    ("transactions", "Transakcje", "list", ("transaction", "transfer")),
    ("accounts", "Rachunki", "wallet", ("account",)),
    ("categories", "Kategorie", "tag", ("categor", "rule")),
    ("budgets", "Budżety", "target", ("budget",)),
    ("analysis", "Analiza finansowa", "chart", ()),
    ("forecast", "Prognozowanie", "trend", ("forecast",)),
    ("anomalies", "Wykryte anomalie", "alert", ("anomal",)),
    ("import", "Import CSV", "upload", ("import",)),
    ("settings", "Ustawienia konta", "user", ("settings", "password", "profile")),
]


def navigation(request):
    if not getattr(request, "user", None) or not request.user.is_authenticated:
        return {}
    current = request.resolver_match.url_name if request.resolver_match else ""
    pending = (AnomalyResult.objects.filter(transaction__account__user=request.user, review_status="pending")
               .values("transaction_id").distinct().count())
    return {"navigation": [
        {"url": url, "label": label, "icon": icon,
         "active": (current or "") == url or any((current or "").startswith(p) for p in prefixes),
         "count": pending if url == "anomalies" else 0}
        for url, label, icon, prefixes in NAVIGATION
    ]}
