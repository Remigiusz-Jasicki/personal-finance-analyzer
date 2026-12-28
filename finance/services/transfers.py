"""Transfery między własnymi rachunkami: tworzenie, łączenie, rozłączanie i podpowiedzi."""
from collections import defaultdict
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction as db
from django.db.models import Q

from ..models import DismissedTransfer, Transaction, TransferGroup
from .categorize import assign_auto_category
from .fingerprint import normalize_number, normalize_text

MAX_DAYS_APART = 3
KEYWORDS = ("przelew wlasny", "przelew wewnetrzny", "transfer", "miedzy rachunkami",
            "miedzy kontami", "na wlasne konto", "oszczednosci", "oszczednosciow", "zasilenie",
            "wyplata z bankomatu", "wplata wlasna")


def _to_transfer(tx, direction, group):
    tx.transaction_type = Transaction.Type.TRANSFER
    tx.transfer_direction = direction
    tx.transfer_group = group
    tx.category = None
    tx.category_source = ""
    tx.save()
    tx.anomalies.all().delete()


def validate_pair(first, second):
    if first.account.user_id != second.account.user_id:
        raise ValidationError("Transakcje należą do różnych użytkowników.")
    if first.account_id == second.account_id:
        raise ValidationError("Strony transferu muszą być na różnych rachunkach.")
    if first.flow == second.flow:
        raise ValidationError("Jedna strona musi być wychodząca, a druga przychodząca.")
    if first.account.currency == second.account.currency and first.amount != second.amount:
        raise ValidationError("Kwoty obu stron muszą być równe, gdy rachunki mają tę samą walutę.")


@db.atomic
def link(first, second, description=""):
    """Łączy dwie istniejące transakcje w jeden transfer."""
    validate_pair(first, second)
    for tx in (first, second):
        if tx.counterpart:
            raise ValidationError("Jedna z transakcji ma już drugą stronę transferu.")
    out, incoming = (first, second) if first.flow == "out" else (second, first)
    old_groups = {g for g in (first.transfer_group_id, second.transfer_group_id) if g}
    group = TransferGroup.objects.create(
        description=(description or f"{out.account} → {incoming.account}")[:255])
    _to_transfer(out, "out", group)
    _to_transfer(incoming, "in", group)
    TransferGroup.objects.filter(pk__in=old_groups).delete()
    return group


@db.atomic
def mark_single(tx):
    """Oznacza transakcję jako transfer, którego druga strona nie jest (jeszcze) zapisana."""
    if tx.is_transfer:
        raise ValidationError("Ta transakcja jest już transferem.")
    group = TransferGroup.objects.create(description=tx.description[:255])
    _to_transfer(tx, tx.flow, group)
    return group


@db.atomic
def unlink(tx):
    """Przywraca obu stronom zwykły typ i kategorię wynikającą z reguł."""
    group = tx.transfer_group
    members = list(group.transactions.select_related("account")) if group else [tx]
    for member in members:
        member.transaction_type = "income" if member.transfer_direction == "in" else "expense"
        member.transfer_direction = ""
        member.transfer_group = None
        assign_auto_category(member)
        member.save()
    if group:
        group.delete()


@db.atomic
def create_transfer(source, target, date, amount, description, target_amount=None):
    """Tworzy obie strony transferu na podstawie formularza."""
    group = TransferGroup.objects.create(description=f"{source} → {target}"[:255])
    legs = []
    for account, direction, value in ((source, "out", amount), (target, "in", target_amount or amount)):
        legs.append(Transaction.objects.create(
            account=account, date=date, amount=value, description=description,
            transaction_type=Transaction.Type.TRANSFER, transfer_direction=direction,
            transfer_group=group, category_source="",
        ))
    return legs


def _evidence(out, incoming):
    """Punktuje przesłanki z opisów i numerów rachunków. Sama kwota i data nie wystarczą."""
    reasons, score = [], 0
    texts = (normalize_text(out.description), normalize_text(incoming.description))
    if any(k in t for k in KEYWORDS for t in texts):
        score += 2
        reasons.append("opis wskazuje na przelew własny")
    for text, other in ((texts[0], incoming.account), (texts[1], out.account)):
        name = normalize_text(other.name)
        if len(name) >= 4 and name in text:
            score += 2
            reasons.append(f"opis zawiera nazwę rachunku „{other.name}”")
    for tx, other in ((out, incoming.account), (incoming, out.account)):
        number = normalize_number(other.number)
        digits = normalize_number(tx.description)
        if len(number) >= 8 and number in digits:
            score += 3
            reasons.append(f"opis zawiera numer rachunku „{other.name}”")
    if score and texts[0] == texts[1]:
        score += 1
        reasons.append("identyczne opisy")
    return score, reasons


def suggest(user):
    """Proponuje pary do potwierdzenia. Niczego nie zmienia w transakcjach."""
    base = (Transaction.objects.filter(account__user=user).select_related("account"))
    incoming_by_key = defaultdict(list)
    for tx in base.filter(transaction_type="income"):
        incoming_by_key[(tx.amount, tx.account.currency)].append(tx)
    dismissed = set(DismissedTransfer.objects.filter(outgoing__account__user=user)
                    .values_list("outgoing_id", "incoming_id"))
    candidates = []
    for out in base.filter(transaction_type="expense"):
        for inc in incoming_by_key.get((out.amount, out.account.currency), ()):
            gap = abs(inc.date - out.date)
            if (inc.account_id == out.account_id or gap > timedelta(days=MAX_DAYS_APART)
                    or (out.pk, inc.pk) in dismissed):
                continue
            score, reasons = _evidence(out, inc)
            if score:
                candidates.append((score, -gap.days, out, inc, reasons))
    candidates.sort(key=lambda c: (-c[0], -c[1], -c[2].date.toordinal(), c[2].pk))
    used, result = set(), []
    for score, neg_gap, out, inc, reasons in candidates:
        if out.pk in used or inc.pk in used:
            continue
        used |= {out.pk, inc.pk}
        result.append({"out": out, "in": inc, "days": -neg_gap, "reasons": reasons})
    return result


def possible_counterparts(tx, limit=30):
    """Transakcje, które użytkownik może ręcznie wskazać jako drugą stronę."""
    opposite = "income" if tx.flow == "out" else "expense"
    queryset = (Transaction.objects
                .filter(Q(transaction_type=opposite)
                        | Q(transfer_direction="in" if tx.flow == "out" else "out"),
                        account__user=tx.account.user,
                        date__range=(tx.date - timedelta(days=10), tx.date + timedelta(days=10)))
                .exclude(account=tx.account).select_related("account"))
    matches = [c for c in queryset
               if (c.account.currency != tx.account.currency or c.amount == tx.amount)
               and not (c.is_transfer and c.counterpart)]
    return sorted(matches, key=lambda c: abs((c.date - tx.date).days))[:limit]
