"""Wyzwalacze PostgreSQL pilnujące, by kategoria i rachunek/budżet miały tego samego właściciela.

Zwykły klucz obcy tego nie zapewnia, a baza jest ostatnią linią obrony izolacji danych.
"""
from django.db import migrations

FORWARD = """
CREATE FUNCTION finance_check_transaction_owner() RETURNS trigger AS $$
BEGIN
    IF NEW.category_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM finance_category c JOIN finance_account a ON a.user_id = c.user_id
        WHERE c.id = NEW.category_id AND a.id = NEW.account_id
          AND c.category_type = NEW.transaction_type
    ) THEN
        RAISE EXCEPTION 'Kategoria nie pasuje do właściciela rachunku lub typu transakcji'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER transaction_owner BEFORE INSERT OR UPDATE OF account_id, category_id, transaction_type
    ON finance_transaction FOR EACH ROW EXECUTE FUNCTION finance_check_transaction_owner();

CREATE FUNCTION finance_check_budget_owner() RETURNS trigger AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM finance_category
                   WHERE id = NEW.category_id AND user_id = NEW.user_id AND category_type = 'expense') THEN
        RAISE EXCEPTION 'Budżet wymaga własnej kategorii wydatków'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;

CREATE TRIGGER budget_owner BEFORE INSERT OR UPDATE OF user_id, category_id
    ON finance_budget FOR EACH ROW EXECUTE FUNCTION finance_check_budget_owner();
"""
REVERSE = """
DROP TRIGGER transaction_owner ON finance_transaction;
DROP FUNCTION finance_check_transaction_owner();
DROP TRIGGER budget_owner ON finance_budget;
DROP FUNCTION finance_check_budget_owner();
"""


class Migration(migrations.Migration):
    dependencies = [("finance", "0001_initial")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
