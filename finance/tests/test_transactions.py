from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse

from finance.models import Account, Budget, Category, CategoryRule, Transaction, TransferGroup
from finance.services import transfers
from finance.services.categorize import Categorizer, reapply_rules

from .base import FinanceTestCase


class TransactionTests(FinanceTestCase):
    def data(self, **changes):
        return {"transaction_type": "expense", "account": self.account.pk, "date": "2026-03-10",
                "amount": "1 250,50", "description": "Lidl zakupy", "category": "", **changes}

    def test_create_assigns_category_automatically(self):
        self.client.post(reverse("transaction_new"), self.data())
        tx = Transaction.objects.get()
        self.assertEqual((tx.amount, tx.category.name, tx.category_source), (Decimal("1250.50"), "Jedzenie", "auto"))
        self.assertEqual(len(tx.fingerprint), 64)

    def test_manual_category_survives_edit_and_rules(self):
        self.client.post(reverse("transaction_new"), self.data(category=self.category("Zdrowie").pk))
        tx = Transaction.objects.get()
        self.assertEqual(tx.category_source, "manual")
        self.client.post(reverse("transaction_edit", args=[tx.pk]),
                         self.data(category=tx.category_id, description="Biedronka zakupy"))
        reapply_rules(self.user)
        tx.refresh_from_db()
        self.assertEqual((tx.category.name, tx.category_source, tx.description), ("Zdrowie", "manual", "Biedronka zakupy"))

    def test_edit_reruns_rules_only_for_automatic_category(self):
        tx = self.tx("1250.50", text="Lidl zakupy")
        self.client.post(reverse("transaction_edit", args=[tx.pk]), self.data(category=tx.category_id, description="Orlen"))
        tx.refresh_from_db()
        self.assertEqual((tx.category.name, tx.category_source), ("Transport", "auto"))

    def test_type_change_replaces_category(self):
        tx = self.tx("1250.50", text="Lidl zakupy")
        self.client.post(reverse("transaction_edit", args=[tx.pk]),
                         self.data(category=tx.category_id, transaction_type="income"))
        tx.refresh_from_db()
        self.assertEqual((tx.transaction_type, tx.category.category_type), ("income", "income"))

    def test_invalid_amounts_are_rejected(self):
        for amount in ("0", "-5", "abc", "1,234", ""):
            response = self.client.post(reverse("transaction_new"), self.data(amount=amount))
            self.assertIn("amount", response.context["form"].errors, amount)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Transaction.objects.create(account=self.account, date=date(2026, 1, 1), amount=-5,
                                       transaction_type="expense", description="x")

    def test_duplicate_requires_confirmation(self):
        self.client.post(reverse("transaction_new"), self.data())
        response = self.client.post(reverse("transaction_new"), self.data(description="LIDL  zakupy"))
        self.assertIsNotNone(response.context["form"].duplicate)
        self.assertEqual(Transaction.objects.count(), 1)
        self.client.post(reverse("transaction_new"), self.data(allow_duplicate="on"))
        self.assertEqual(Transaction.objects.count(), 2)
        response = self.client.get(reverse("transactions"), {"duplicates": "on"})
        self.assertEqual(response.context["page"].paginator.count, 2)

    def test_filters_and_sorting(self):
        self.tx(10, text="Lidl", day=date(2026, 1, 5))
        self.tx(30, text="Orlen", day=date(2026, 2, 5))
        self.tx(20, text="Pensja", day=date(2026, 3, 5), kind="income", account=self.savings)

        def found(**params):
            return [t.description for t in self.client.get(reverse("transactions"), params).context["page"]]

        self.assertEqual(found(), ["Pensja", "Orlen", "Lidl"])
        self.assertEqual(found(sort="amount"), ["Lidl", "Pensja", "Orlen"])
        self.assertEqual(found(q="orl"), ["Orlen"])
        self.assertEqual(found(type="income"), ["Pensja"])
        self.assertEqual(found(account=self.account.pk), ["Orlen", "Lidl"])
        self.assertEqual(found(category=self.category("Jedzenie").pk), ["Lidl"])
        self.assertEqual(found(date_from="2026-02-01", date_to="2026-02-28"), ["Orlen"])

    def test_inline_category_change(self):
        tx = self.tx(10, text="Lidl")
        url = reverse("transaction_category", args=[tx.pk])
        self.assertEqual(self.client.post(url, {"category": self.category("Zakupy").pk}).json()["source"], "Ręcznie")
        self.assertEqual(self.client.post(url, {"category": self.category("Premie").pk}).status_code, 400)
        self.assertEqual(self.client.post(url, {"category": ""}).json()["category"], self.category("Jedzenie").pk)

    def test_delete(self):
        tx = self.tx(10)
        self.client.get(reverse("transaction_delete", args=[tx.pk]))
        self.assertTrue(Transaction.objects.exists())
        response = self.client.post(reverse("transaction_delete", args=[tx.pk]), {"next": "https://zly.example/"})
        self.assertRedirects(response, reverse("transactions"))
        self.assertFalse(Transaction.objects.exists())


class CategoryTests(FinanceTestCase):
    def test_priority_activity_and_fallback(self):
        food, shopping = self.category("Jedzenie"), self.category("Zakupy")
        rule = CategoryRule.objects.create(category=shopping, keyword="lidl", priority=200)
        self.assertEqual(Categorizer(self.user).match("Płatność LIDL 12", "expense"), shopping)
        rule.is_active = False
        rule.save()
        self.assertEqual(Categorizer(self.user).match("Płatność LIDL 12", "expense"), food)
        self.assertEqual(Categorizer(self.user).match("Coś innego", "expense").name, "Nieprzypisane")
        self.assertEqual(Categorizer(self.user).match("Lidl zwrot", "income").name, "Nieprzypisane")

    def test_keyword_ignores_diacritics_and_matches_word_start(self):
        CategoryRule.objects.create(category=self.category("Zdrowie"), keyword="Żółw")
        CategoryRule.objects.create(category=self.category("Transport"), keyword="gaz")
        categorizer = Categorizer(self.user)
        self.assertEqual(categorizer.match("ZOLW sklep", "expense").name, "Zdrowie")
        self.assertEqual(categorizer.match("Magazyn", "expense").name, "Nieprzypisane")

    def test_used_category_needs_replacement(self):
        food = self.category("Jedzenie")
        tx = self.tx(10, text="Lidl")
        url = reverse("category_delete", args=[food.pk])
        self.client.post(url)
        self.assertTrue(Category.objects.filter(pk=food.pk).exists())
        self.client.post(url, {"move_to": self.category("Zakupy").pk})
        tx.refresh_from_db()
        self.assertEqual(tx.category.name, "Zakupy")
        self.assertFalse(Category.objects.filter(pk=food.pk).exists())

    def test_system_category_is_protected(self):
        system = Category.objects.filter(user=self.user, is_system=True).first()
        self.assertEqual(self.client.post(reverse("category_delete", args=[system.pk])).status_code, 404)

    def test_duplicate_name_is_form_error(self):
        response = self.client.post(reverse("category_new"), {"name": "jedzenie", "category_type": "expense"})
        self.assertTrue(response.context["form"].errors)


class TransferTests(FinanceTestCase):
    def pair(self, text="Przelew własny", amount=500, day=date(2026, 3, 11)):
        return (self.tx(500, text=text), self.tx(amount, day=day, kind="income", text=text, account=self.savings))

    def test_form_creates_both_sides(self):
        self.client.post(reverse("transaction_new"), {
            "transaction_type": "internal_transfer", "account": self.account.pk, "to_account": self.savings.pk,
            "date": "2026-03-10", "amount": "500", "description": "Na oszczędności"})
        self.assertEqual(TransferGroup.objects.get().transactions.count(), 2)
        self.assertEqual({t.transfer_direction for t in Transaction.objects.all()}, {"in", "out"})
        self.assertFalse(Transaction.objects.exclude(category=None).exists())

    def test_suggestion_needs_evidence_and_never_changes_data(self):
        self.pair(text="Zakupy")
        self.assertEqual(transfers.suggest(self.user), [])
        out, incoming = self.pair()
        self.assertEqual([(s["out"], s["in"]) for s in transfers.suggest(self.user)], [(out, incoming)])
        out.refresh_from_db()
        self.assertEqual(out.transaction_type, "expense")

    def test_distant_dates_and_same_account_are_not_suggested(self):
        self.pair(day=date(2026, 3, 20))
        self.tx(500, kind="income", text="Przelew własny")
        self.assertEqual(transfers.suggest(self.user), [])

    def test_confirm_reject_and_unlink(self):
        out, incoming = self.pair()
        url, data = reverse("transfer_decision"), {"out": out.pk, "in": incoming.pk}
        self.client.post(url, {**data, "decision": "reject"})
        self.assertEqual(transfers.suggest(self.user), [])
        self.client.post(url, {**data, "decision": "confirm"})
        out.refresh_from_db()
        self.assertTrue(out.is_transfer)
        self.assertEqual(out.counterpart, incoming)
        self.client.post(reverse("transaction_unlink", args=[out.pk]))
        self.assertEqual(sorted(Transaction.objects.values_list("transaction_type", flat=True)), ["expense", "income"])
        self.assertFalse(TransferGroup.objects.exists())

    def test_invalid_pairs(self):
        out, _ = self.pair()
        for bad in (self.tx(500, kind="income"), self.tx(500, account=self.savings),
                    self.tx(400, kind="income", account=self.savings), self.tx(500, kind="income", account=self.foreign)):
            with self.assertRaises(ValidationError):
                transfers.link(out, bad)

    def test_single_side_can_be_completed_later(self):
        out, incoming = self.pair()
        transfers.mark_single(out)
        self.assertIn(out, transfers.possible_counterparts(incoming))
        transfers.link(incoming, out)
        self.assertEqual(TransferGroup.objects.count(), 1)

    def test_amount_edit_updates_both_sides(self):
        out, incoming = self.pair()
        transfers.link(out, incoming)
        self.client.post(reverse("transaction_edit", args=[out.pk]), {
            "transaction_type": "internal_transfer", "account": self.account.pk, "date": "2026-03-10",
            "amount": "650", "description": "Przelew własny"})
        incoming.refresh_from_db()
        self.assertEqual(incoming.amount, 650)

    def test_account_balances_include_transfers(self):
        transfers.link(*self.pair())
        accounts = {a.name: a.balance for a in self.client.get(reverse("accounts")).context["accounts"]}
        self.assertEqual(accounts, {"Konto A": -500, "Oszczędności": 500})


class AccountBudgetTests(FinanceTestCase):
    def test_account_crud(self):
        data = {"name": "Nowe", "account_type": "cash", "currency": "PLN", "opening_balance": "0"}
        self.client.post(reverse("account_new"), data)
        account = Account.objects.get(name="Nowe")
        self.client.post(reverse("account_edit", args=[account.pk]), {**data, "name": "Portfel"})
        account.refresh_from_db()
        self.assertEqual((account.name, account.user), ("Portfel", self.user))
        self.client.post(reverse("account_delete", args=[account.pk]))
        self.assertFalse(Account.objects.filter(pk=account.pk).exists())
        response = self.client.post(reverse("account_new"), {**data, "name": "KONTO a"})
        self.assertTrue(response.context["form"].errors)

    def test_budget_unique_usage_and_warning(self):
        food = self.category("Jedzenie")
        data = {"category": food.pk, "month": "2026-03", "limit_amount": "100"}
        self.client.post(reverse("budget_new"), data)
        response = self.client.post(reverse("budget_new"), data)
        self.assertTrue(response.context["form"].errors)
        self.assertEqual(Budget.objects.count(), 1)
        self.tx(130, text="Lidl")
        self.tx(999, text="Lidl", day=date(2026, 4, 1))
        response = self.client.get(reverse("budgets"), {"month": "2026-03"})
        row = response.context["status"]["rows"][0]
        self.assertEqual((row["spent"], row["left"], row["percent"], row["state"]), (130, -30, 130.0, "over"))
        self.assertContains(response, "limit przekroczony o 30,00")

    def test_copy_does_not_overwrite(self):
        for name, month, limit in (("Jedzenie", 2, 100), ("Transport", 2, 50), ("Jedzenie", 3, 777)):
            Budget.objects.create(user=self.user, category=self.category(name), month=date(2026, month, 1), limit_amount=limit)
        self.client.post(reverse("budget_copy"), {"month": "2026-03"})
        march = dict(Budget.objects.filter(month=date(2026, 3, 1)).values_list("category__name", "limit_amount"))
        self.assertEqual(march, {"Jedzenie": 777, "Transport": 50})
