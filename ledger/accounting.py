"""Testnet-only auditable internal balance transfers.

Every transfer has two opposite signed postings and a unique event key.
Positive balances in merchant/lender accounts are operator liabilities, NOT
proof of independent custody or an on-chain payment. External payouts are reconciled separately by the Phase 4 outbox.
"""
from django.db import IntegrityError, transaction
from django.db.models import Sum
from .models import LedgerAccount, LedgerPosting, LedgerEvent


def account_for(owner_type: str, owner_id: str, kind: str):
    if owner_type not in {'operator', 'merchant', 'lender', 'customer'}:
        raise ValueError('Unsupported account owner')
    if kind not in {'clearing', 'available', 'repayments', 'deposits', 'reserved', 'managed_available', 'managed_reserved'}:
        raise ValueError('Unsupported account type')
    account, _ = LedgerAccount.objects.get_or_create(
        owner_type=owner_type, owner_id=owner_id, kind=kind)
    return account


@transaction.atomic
def transfer(event_key: str, source: LedgerAccount, destination: LedgerAccount,
             amount: int, description: str = '') -> bool:
    """Post once, returning False for a previously posted event.

    Caller must separately reconcile actual Fiber settlement. We deliberately
    don't allow balances to be used as evidence of a network payment.
    """
    if not event_key or len(event_key) > 180:
        raise ValueError('Invalid event key')
    if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
        raise ValueError('Transfer amount must be a positive integer')
    if source.pk == destination.pk:
        raise ValueError('Source and destination must differ')
    # Lock accounts in stable order to serialize concurrent debits.
    ids = sorted([source.pk, destination.pk])
    locked = list(LedgerAccount.objects.select_for_update().filter(pk__in=ids).order_by('pk'))
    if len(locked) != 2:
        raise ValueError('Unknown account')
    if LedgerEvent.objects.filter(key=event_key).exists():
        return False
    # Except for the operator's clearing account (the opposing leg), disallow overdrafts.
    if source.owner_type != 'operator':
        balance = LedgerPosting.objects.filter(account_id=source.pk).aggregate(total=Sum('delta'))['total'] or 0
        if balance < amount:
            raise ValueError('Insufficient verified internal balance')
    event = LedgerEvent.objects.create(key=event_key, description=description[:240])
    LedgerPosting.objects.bulk_create([
        LedgerPosting(event=event, account=source, delta=-amount),
        LedgerPosting(event=event, account=destination, delta=amount),
    ])
    return True


def balance(owner_type: str, owner_id: str, kind: str = 'available') -> int:
    account = account_for(owner_type, owner_id, kind)
    return LedgerPosting.objects.filter(account=account).aggregate(total=Sum('delta'))['total'] or 0


def receive_sale(sale: dict):
    """Book receiver-verified Fiber proceeds once; no cash sales are credited."""
    if sale.get('method') != 'fiber' or not sale.get('paid') or sale.get('payment_verification') != 'receiver_rpc':
        raise ValueError('Sale is not independently verified as paid')
    return transfer(f"fiber-sale:{sale['id']}",
                    account_for('operator', 'fiber-clearing', 'clearing'),
                    account_for('merchant', sale['merchant'], 'available'),
                    sale['amount'], 'Verified Fiber sale proceeds')


def retain_repayment(loan: dict, sale: dict, amount: int):
    if loan.get('status') != 'active' or not loan.get('mandate') or not loan.get('lender'):
        raise ValueError('Loan is not authorized and active')
    if sale.get('merchant') != loan.get('merchant') or not sale.get('paid'):
        raise ValueError('Sale does not belong to loan borrower or is unpaid')
    return transfer(f"loan-repayment:{loan['id']}:{sale['id']}",
                    account_for('merchant', loan['merchant'], 'available'),
                    account_for('lender', loan['lender'], 'repayments'),
                    amount, 'Agreed loan repayment retained from verified sale')
