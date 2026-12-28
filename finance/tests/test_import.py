from decimal import Decimal
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from finance.models import ImportProfile, ImportSession, Transaction
from finance.services import csv_import as ci

from .base import FinanceTestCase

SAMPLES = Path(__file__).resolve().parents[2] / "sample_data"


class ParsingTests(SimpleTestCase):
    def test_amounts(self):
        for text, separator, expected in (
            ("1 234,56", ",", "1234.56"), ("1.234,56", ",", "1234.56"), ("-1,234.56", ".", "-1234.56"),
            ("−12,5 zł", ",", "-12.5"), ("1\u00a0000,00 PLN", ",", "1000"), ("1.234", ",", "1234")):
            self.assertEqual(ci.parse_amount(text, separator), Decimal(expected), text)
        for text, separator in (("12.50", ","), ("abc", ","), ("1,2,3", ","), ("", ","), ("1,234", ","), ("NaN", ".")):
            with self.assertRaises(ValueError, msg=text):
                ci.parse_amount(text, separator)

    def test_unsupported_files(self):
        for name, content in (("a.xlsx", b"x"), ("a.csv", b""), ("a.csv", b"\xff\xfea\x00"), ("a.csv", b"a\x00b")):
            with self.assertRaises(ci.CsvError):
                ci.check_upload(SimpleUploadedFile(name, content))
        with self.assertRaises(ci.CsvError):
            ci.detect("ąę".encode() + b"\x81\x83;1\n2;3")
        with self.assertRaises(ci.CsvError):
            ci.detect(b'Data;Opis;Kwota\n2026-01-01;"niedomkniety;1,00\n')


class ImportTests(FinanceTestCase):
    def upload(self, name, content=None, **data):
        content = content if content is not None else (SAMPLES / name).read_bytes()
        return self.client.post(reverse("import"), {
            "account": self.account.pk, "file": SimpleUploadedFile(name, content), **data})

    def test_all_layouts_give_the_same_transactions(self):
        expected = None
        for path in sorted(SAMPLES.glob("0[1-5]*.csv")):
            content = path.read_bytes()
            _, rows = ci.validate(content, ci.detect(content), self.account)
            self.assertFalse([r.errors for r in rows if r.errors], path.name)
            result = [(r.date, r.amount, r.transaction_type) for r in rows]
            expected = expected or result
            self.assertEqual(result, expected, path.name)
            self.assertTrue(rows[-1].description.endswith("Księgarnia źródło"), path.name)
        self.assertEqual(len(expected), 12)

    def test_full_flow_saves_only_after_confirmation(self):
        response = self.upload("02_srednik_windows1250.csv")
        session = ImportSession.objects.get()
        self.assertRedirects(response, reverse("import_configure", args=[session.pk]))
        self.assertContains(self.client.get(response.url), "Żabka")
        config = session.config
        data = {"delimiter": ";", "encoding": "cp1250", "decimal_separator": ",", "date_format": "%d.%m.%Y",
                "header_row": 1, **{f"map_{k}": v for k, v in config["column_mapping"].items()},
                "profile_name": "Mój układ", "action": "validate"}
        review = reverse("import_review", args=[session.pk])
        self.assertRedirects(self.client.post(response.url, data), review)
        self.assertEqual(Transaction.objects.count(), 0)
        self.client.post(review)
        self.assertEqual(Transaction.objects.count(), 12)
        self.assertEqual(Transaction.objects.get(description="Biedronka zakupy").category.name, "Jedzenie")
        session.refresh_from_db()
        self.assertEqual((session.status, bytes(session.content), session.summary["saved"]), ("done", b"", 12))
        self.assertEqual(self.client.post(review).status_code, 404)  # ponowne wysłanie nic nie zapisze

        profile = ImportProfile.objects.get(user=self.user)
        self.upload("02_srednik_windows1250.csv", profile=profile.pk)
        second = ImportSession.objects.get(status="draft")
        self.assertEqual(second.config["column_mapping"], profile.column_mapping)
        page = self.client.get(reverse("import_review", args=[second.pk]))
        self.assertEqual((len(page.context["duplicates"]), len(page.context["valid"])), (12, 0))
        chosen = page.context["duplicates"][0].line
        self.client.post(reverse("import_review", args=[second.pk]), {"duplicate": [chosen]})
        self.assertEqual(Transaction.objects.count(), 13)

    def test_errors_have_reasons_and_are_not_saved(self):
        self.upload("06_bledy_i_duplikaty.csv")
        session = ImportSession.objects.get()
        url = reverse("import_review", args=[session.pk])
        response = self.client.get(url)
        reasons = " ".join(e for r in response.context["errors"] for e in r.errors)
        for text in ("Niepoprawna data", "Nieprawidłowa kwota", "Pusty opis", "Niekompletny wiersz",
                     "Kwota równa zero", "Zbyt wiele kolumn"):
            self.assertIn(text, reasons)
        self.assertEqual(len(response.context["duplicates"]), 1)
        self.client.post(url)
        self.assertEqual(Transaction.objects.count(), 2)

    def test_missing_column_blocks_validation(self):
        self.upload("07_brak_kolumny_kwoty.csv")
        session = ImportSession.objects.get()
        response = self.client.post(reverse("import_configure", args=[session.pk]), {
            "delimiter": ";", "encoding": "utf-8", "decimal_separator": ",", "date_format": "%Y-%m-%d",
            "header_row": 1, "map_date": "Data", "map_description": "Opis", "map_amount": "Kwota", "action": "validate"})
        self.assertContains(response, "W pliku brakuje kolumn: Kwota")

    def test_wrong_encoding_is_reported(self):
        self.upload("02_srednik_windows1250.csv")
        session = ImportSession.objects.get()
        response = self.client.post(reverse("import_configure", args=[session.pk]), {
            "delimiter": ";", "encoding": "utf-8", "decimal_separator": ",", "date_format": "%d.%m.%Y",
            "header_row": 1, "action": "preview"})
        self.assertContains(response, "nie można odczytać jako UTF-8")

    def test_type_conflicts_and_future_dates(self):
        content = ("Data;Opis;Kwota;Typ\n2026-01-01;A;-5,00;Uznanie\n2026-01-01;B;5,00;Dziwny\n"
                   "2099-01-01;C;5,00;Uznanie\n2026-01-02;D;5,00;Obciążenie;\n").encode()
        _, rows = ci.validate(content, ci.detect(content), self.account)
        self.assertEqual([bool(r.errors) for r in rows], [True, True, True, False])
        self.assertEqual(rows[3].transaction_type, "expense")

    def test_duplicate_on_other_account_is_flagged(self):
        content = b"Data;Opis;Kwota\n2026-03-10;Lidl;-10,00\n"
        self.tx(10, text="Lidl", account=self.savings)
        self.tx(10, text="Lidl", account=self.foreign)
        _, rows = ci.validate(content, ci.detect(content), self.account)
        self.assertIn("Oszczędności", rows[0].duplicate)

    def test_similar_description_is_flagged(self):
        self.tx(10, text="Lidl, zakupy spożywcze")
        _, rows = ci.validate(b"Data;Opis;Kwota\n2026-03-10;Lidl;-10,00\n2026-03-10;Orlen;-10,00\n",
                              ci.detect(b"Data;Opis;Kwota\n2026-03-10;Lidl;-10,00\n"), self.account)
        self.assertEqual([bool(r.duplicate) for r in rows], [True, False])

    @override_settings(IMPORT_MAX_BYTES=10)
    def test_size_limit(self):
        self.assertIn("file", self.upload("a.csv", b"Data;Opis;Kwota\n").context["form"].errors)

    def test_cancel(self):
        self.upload("01_przecinek_utf8.csv")
        self.client.post(reverse("import_cancel", args=[ImportSession.objects.get().pk]))
        self.assertFalse(ImportSession.objects.exists() or Transaction.objects.exists())
