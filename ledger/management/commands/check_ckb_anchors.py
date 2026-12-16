"""Verify previously broadcast CKB anchors; no keys or transactions are generated."""
from django.core.management.base import BaseCommand
from django.db import transaction
from ledger.models import Record
from ledger.ckb_service import receipt_commitment, verify_commitment, CKBError
from ledger.views import save

class Command(BaseCommand):
    help = 'Confirm pending CKB receipt anchors from committed transactions'

    def handle(self, *args, **kwargs):
        confirmed = 0
        for pk in Record.objects.filter(kind='sale').values_list('pk', flat=True):
            row = Record.objects.get(pk=pk)
            sale = row.data
            if not sale.get('anchor_pending') or sale.get('anchor') or not sale.get('signature'):
                continue
            try:
                if not verify_commitment(sale['anchor_pending'], receipt_commitment(sale)):
                    continue
                with transaction.atomic():
                    locked = Record.objects.select_for_update().get(pk=pk, kind='sale')
                    updated = locked.data
                    if updated.get('anchor_pending') == sale['anchor_pending'] and not updated.get('anchor'):
                        updated['anchor'] = sale['anchor_pending']
                        save('sale', updated)
                        confirmed += 1
            except (CKBError, OSError, KeyError, ValueError) as exc:
                self.stderr.write(f'Anchor {pk}: {exc}')
        self.stdout.write(f'confirmed={confirmed}')
