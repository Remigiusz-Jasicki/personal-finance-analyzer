"""Wykonuje pomiary z rozdziału „Testowanie i ocena” i zapisuje raport z rzeczywistymi wynikami."""
import json
from datetime import date, datetime

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from finance.models import Account
from finance.services.periods import month_end
from finance.testdata import evaluation as ev
from finance.testdata.generator import generate_user
from finance.testdata.loader import create_user_with_data, write_labels

END = date(2026, 11, 1)  # stały koniec danych, żeby wyniki jakościowe były powtarzalne
START = date(2022, 12, 1)
PREFIX = "ocena_"
PASSWORD = "Ocena-Finanse-2026"
IMPORT_LIMIT, PAGE_LIMIT = 5, 2


def pl(value, digits=2):
    return "–" if value is None else f"{value:,.{digits}f}".replace(",", " ").replace(".", ",")


def table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return "\n".join(lines + ["| " + " | ".join(map(str, row)) + " |" for row in rows]) + "\n"


class Command(BaseCommand):
    help = "Mierzy jakość i wydajność aplikacji, a wyniki zapisuje w evaluation/results"

    def handle(self, *args, **options):
        if not settings.ALLOW_TEST_DATA:
            raise CommandError("Pomiary tworzą tymczasowe konta, dlatego działają tylko przy ALLOW_TEST_DATA=true.")
        self.clean()
        try:
            results = self.measure()
        finally:
            self.clean()
        folder = settings.BASE_DIR / "evaluation" / "results"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "wyniki.json").write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        report = self.report(results)
        (folder / "raport.md").write_text(report, encoding="utf-8")
        self.stdout.write(report)
        self.stdout.write(self.style.SUCCESS("Raport zapisany: evaluation/results/raport.md"))

    def clean(self):
        # Dokładne nazwy i adresy, żeby nigdy nie objąć konta założonego przez człowieka.
        names = [f"{PREFIX}{suffix}" for suffix in (1, 2, 3, 4, 5, "import", "wydajnosc")]
        get_user_model().objects.filter(username__in=names, email__in=[f"{n}@example.com" for n in names]).delete()

    def measure(self):
        self.stdout.write("Tworzę dane i wykonuję pomiary, to potrwa około minuty...")
        records = {f"{PREFIX}{i + 1}": generate_user(i, END) for i in range(5)}
        users, loaded = {}, {}
        for name, rows in records.items():
            users[name], loaded[name] = create_user_with_data(name, PASSWORD, rows)
        everyone = list(users.values())

        flagged = ev.detect_anomalies(everyone)  # wykrywanie kończy się, zanim powstaną pliki etykiet
        reference = settings.BASE_DIR / "evaluation" / "reference" / "ocena"
        write_labels(reference, loaded)

        finance = {}
        for name, user in users.items():
            for start, end in ((START, month_end(END)), (date(2026, 1, 1), date(2026, 11, 30)),
                               (date(2025, 3, 10), date(2025, 6, 20))):
                for area, (total, good) in ev.check_finance(user, records[name], start, end).items():
                    entry = finance.setdefault(area, [0, 0])
                    entry[0] += total
                    entry[1] += good

        clean_user = get_user_model().objects.create_user(f"{PREFIX}import", "ocena_import@example.com", PASSWORD)
        account = Account.objects.create(user=clean_user, name="Konto")
        everything = [r for rows in records.values() for r in rows]
        return {
            "date": datetime.now().strftime("%d.%m.%Y %H:%M"), "environment": ev.environment(),
            "data": {"users": 5, "transactions": len(everything),
                     "months": 48, "categories": len({r.category for r in everything if r.category}),
                     "anomalies": sum(bool(r.anomaly) for r in everything),
                     "duplicates": sum(bool(r.duplicate) for r in everything)},
            "import": ev.import_accuracy(account), "finance": finance, "forecast": ev.forecast_quality(everyone),
            "anomalies": ev.score_anomalies(flagged, reference / "anomaly_labels.csv"),
            "performance": ev.performance(f"{PREFIX}wydajnosc", PASSWORD, START),
        }

    def report(self, r):
        data, perf = r["data"], r["performance"]
        total, correct = sum(f["total"] for f in r["import"]), sum(f["correct"] for f in r["import"])
        worst_import = max(i["total"] for i in perf["imports"])
        worst_page = max(p["max"] for p in perf["pages"])
        verdict = lambda ok: "spełnione" if ok else "**niespełnione**"  # noqa: E731
        kinds = list(r["anomalies"][0]["by_kind"])
        parts = [
            f"# Wyniki pomiarów\n\nWykonano: {r['date']}. Środowisko: "
            + ", ".join(f"{k} {v}" for k, v in r["environment"].items()) + ".\n",
            f"Dane syntetyczne: {data['users']} użytkowników, {data['transactions']} transakcji, {data['months']} miesięcy, "
            f"{data['categories']} kategorii, {data['anomalies']} oznaczonych anomalii, {data['duplicates']} rekordów w parach "
            "duplikatów.\n",
            f"## Import CSV\n\nSkuteczność: **{pl(correct / total * 100, 1)}%** ({correct} z {total} rekordów potraktowanych "
            "zgodnie z `sample_data/expected.json`). Błędny rekord liczy się jako poprawnie przetworzony, gdy został odrzucony.\n",
            table(["Plik", "Rekordy", "Zgodne", "Skuteczność"], [
                (f["file"], f["total"], f["correct"], f"{pl(f['correct'] / f['total'] * 100, 1)}%") for f in r["import"]]),
            "## Analiza finansowa\n\nPorównanie z wartościami policzonymi niezależnie, bez kodu aplikacji, w trzech okresach "
            "dla każdego użytkownika.\n",
            table(["Obszar", "Porównania", "Zgodne"], [(k, *v) for k, v in r["finance"].items()]),
            "## Prognozowanie\n\nŚrednia z 5 użytkowników, rolling-origin, "
            f"{r['forecast'][0]['origins']} wspólnych punktów odcięcia dla wszystkich metod i horyzontów.\n",
            table(["Horyzont", "Metoda", "MAE (zł)", "RMSE (zł)", "MASE", "Najlepsza u"], [
                (f"{f['horizon']} mies.", f["method"], pl(f["mae"]), pl(f["rmse"]), pl(f["mase"], 3), f"{f['wins']} z 5")
                for f in r["forecast"]]),
            "## Wykrywanie anomalii\n\nUstawienia domyślne aplikacji. Etykiety użyto dopiero po zakończeniu wykrywania.\n",
            table(["Metoda", "Wskazane", "TP", "FP", "FN", "Precision", "Recall"], [
                (a["method"], a["flagged"], a["tp"], a["fp"], a["fn"], pl(a["precision"], 3), pl(a["recall"], 3))
                for a in r["anomalies"]]),
            "Wykryte według rodzaju anomalii:\n",
            table(["Rodzaj", *(a["method"] for a in r["anomalies"])], [
                (k, *(f"{a['by_kind'][k][0]} z {a['by_kind'][k][1]}" for a in r["anomalies"])) for k in kinds]),
            "## Wydajność\n\nPełne żądania HTTP obsłużone przez aplikację, bez czasu sieci i rysowania w przeglądarce.\n",
            table(["Import 5000 rekordów", *perf["imports"][0]["steps"], "Razem"], [
                (f"próba {i}, zapisano {run['saved']}", *(f"{pl(v)} s" for v in run["steps"].values()), f"**{pl(run['total'])} s**")
                for i, run in enumerate(perf["imports"], 1)]),
            f"Wymaganie poniżej {IMPORT_LIMIT} s: {verdict(worst_import < IMPORT_LIMIT)}.\n",
            table([f"Pulpit, {perf['transactions']} transakcji", "Pierwsze", "Mediana", "Najdłuższe"], [
                (p["period"], *(f"{pl(p[k])} s" for k in ("first", "median", "max"))) for p in perf["pages"]]),
            f"Wymaganie poniżej {PAGE_LIMIT} s (próby na okres: {perf['repeats']}): {verdict(worst_page < PAGE_LIMIT)}.\n",
        ]
        return "\n".join(parts)
