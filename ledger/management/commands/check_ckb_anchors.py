"""Verify committed inclusion directly against CKB RPC, never relayer assertion."""
from django.core.management.base import BaseCommand
from django.db import transaction
from ledger.models import Record
from ledger.ckb_service import receipt_commitment, rpc, CKBError
from ledger.receipt_anchors import eligible

class Command(BaseCommand):
    help = 'Verify pending CKB receipts'
    def handle(self, *args, **kwargs):
        confirmed = 0
        for row in Record.objects.filter(kind='sale').iterator():
            sale = row.data
            tx_hash = sale.get('anchor_pending')
            if not tx_hash or sale.get('anchor') or not eligible(sale):
                continue
            try:
                commitment = receipt_commitment(sale)
                result = rpc('get_transaction', [tx_hash]) or {}
                status = result.get('tx_status', {}).get('status')
                error = None
                if status == 'rejected':
                    error = 'transaction_rejected'
                elif status != 'committed':
                    continue
                elif commitment not in (result.get('transaction') or {}).get('outputs_data', []):
                    error = 'commitment_mismatch'
                with transaction.atomic():
                    locked = Record.objects.select_for_update().get(pk=row.pk, kind='sale')
                    current = locked.data
                    if (not eligible(current) or current.get('anchor') or
                        current.get('anchor_pending') != tx_hash or receipt_commitment(current) != commitment):
                        continue
                    if error:
                        current['anchor_error'] = error
                    else:
                        current['anchor'] = tx_hash
                        current.pop('anchor_pending', None)
                        current.pop('anchor_error', None)
                        confirmed += 1
                    locked.data = current
                    locked.save(update_fields=['data'])
            except (CKBError, OSError, KeyError, ValueError, Record.DoesNotExist):
                self.stderr.write(f'Anchor {row.pk}: verification temporarily unavailable')
        self.stdout.write(f'confirmed={confirmed}')
