from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from finance.models import Account, Category, Transaction
from finance.services.categorize import assign_auto_category


class FinanceTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.user = User.objects.create_user("anna", "anna@example.com", "Trudne-Haslo-1")
        cls.other = User.objects.create_user("jan", "jan@example.com", "Trudne-Haslo-2")
        cls.account = Account.objects.create(user=cls.user, name="Konto A")
        cls.savings = Account.objects.create(user=cls.user, name="Oszczędności", account_type="savings")
        cls.foreign = Account.objects.create(user=cls.other, name="Konto Jana")

    def setUp(self):
        self.client.force_login(self.user)

    def category(self, name, user=None):
        return Category.objects.get(user=user or self.user, name=name)

    def tx(self, amount, day=date(2026, 3, 10), kind="expense", text="Zakup", account=None, category=None):
        tx = Transaction(account=account or self.account, date=day, amount=Decimal(str(amount)),
                         transaction_type=kind, description=text)
        if category:
            tx.category, tx.category_source = category, "manual"
        else:
            assign_auto_category(tx)
        tx.save()
        return tx
