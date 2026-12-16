"""Prepare eligible receipts via private relayer; do not claim chain inclusion."""
from django.core.management.base import BaseCommand
from django.db import transaction
from ledger.models import Record
from ledger.ckb_service import receipt_commitment
from ledger.receipt_anchors import eligible
from ledger.relayer_client import submit_receipt_anchor, RelayerUnavailable

class Command(BaseCommand):
    help = 'Queue eligible receipts on the private testnet relayer'

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=25)

    def handle(self, *args, **options):
        submitted = attempted = 0
        for row in Record.objects.filter(kind='sale').order_by('pk').iterator():
            sale = row.data
            if not eligible(sale) or sale.get('anchor') or sale.get('anchor_pending'):
                continue
            if attempted >= max(0, options['limit']):
                break
            attempted += 1
            try:
                commitment = receipt_commitment(sale)
                tx_hash = submit_receipt_anchor(sale['id'], commitment)
                with transaction.atomic():
                    locked = Record.objects.select_for_update().get(pk=row.pk, kind='sale')
                    current = locked.data
                    if (eligible(current) and receipt_commitment(current) == commitment
                        and not current.get('anchor_pending') and not current.get('anchor')):
                        current['anchor_pending'] = tx_hash
                        current.pop('anchor_error', None)
                        locked.data = current
                        locked.save(update_fields=['data'])
                        submitted += 1
            except RelayerUnavailable:
                self.stderr.write('Relayer unavailable or busy; retry next cycle')
                break
            except (ValueError, KeyError, OSError, Record.DoesNotExist):
                self.stderr.write(f'Receipt {row.pk}: could not queue')
        self.stdout.write(f'submitted={submitted}')
