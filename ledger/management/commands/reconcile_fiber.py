"""Recheck unsettled operator-issued sale invoices with the operator Fiber node.

Run as a scheduled job (e.g. every minute). This never sends payments.
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from ledger.models import Record
from ledger.fiber_service import FiberGateway, FiberUnavailable
from ledger.views import allocate_repayments, now, public_sale, save
from ledger.accounting import receive_sale
from ledger.fiber_outbox import lock_finance, check_bound_receive


class Command(BaseCommand):
    help = 'Verify pending Fiber sale invoices and book ledger proceeds (testnet only)'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=100)

    def handle(self, *args, **options):
        ids = [r.pk for r in Record.objects.filter(kind='sale').order_by('pk')
               if r.data.get('method') == 'fiber' and
               r.data.get('payment_verification') == 'receiver_rpc' and
               r.data.get('payment_hash') and not r.data.get('paid')]
        gateway = FiberGateway()
        checked = settled = failed = 0
        for pk in ids[:max(0, options['limit'])]:
            try:
                # Verify RPC outside the DB transaction to avoid holding DB locks across network calls.
                row = Record.objects.get(pk=pk, kind='sale')
                item = row.data
                check_bound_receive(gateway,item.get('receiver_pubkey'))
                result = gateway.verify_invoice(item['payment_hash'], item['amount'], item['invoice'])
                checked += 1
                with transaction.atomic():
                    lock_finance()
                    locked = Record.objects.select_for_update().get(pk=pk, kind='sale')
                    sale = locked.data
                    if sale.get('paid'):
                        continue
                    if sale.get('payment_hash') != item['payment_hash'] or sale.get('invoice') != item['invoice']:
                        continue
                    sale['payment_status'] = result['status']
                    if result['paid']:
                        sale.update(paid=True, settled_at=now())
                        receive_sale(sale)
                        allocate_repayments(sale)
                        settled += 1
                    save('sale', sale)
            except (FiberUnavailable, ValueError, Record.DoesNotExist) as exc:
                failed += 1
                self.stderr.write(f'Invoice {pk}: {exc}')
        self.stdout.write(f'checked={checked} settled={settled} errors={failed}')
