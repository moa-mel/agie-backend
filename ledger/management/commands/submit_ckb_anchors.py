"""Queue signed customer receipts with a private operator-run CKB relayer.

The relayer service is an independently required deployment. Never interpret
anchor_pending as final proof; check_ckb_anchors verifies committed inclusion.
"""
from django.core.management.base import BaseCommand
from django.db import transaction
from ledger.models import Record
from ledger.ckb_service import receipt_commitment
from ledger.relayer_client import submit_receipt_anchor, RelayerUnavailable
from ledger.views import save

class Command(BaseCommand):
    help = 'Submit customer-signed receipts to configured private CKB signing relayer'

    def add_arguments(self, parser):
        parser.add_argument('--limit',type=int,default=25)

    def handle(self, *args, **options):
        ids = list(Record.objects.filter(kind='sale').order_by('pk').values_list('pk',flat=True))
        submitted = 0
        for pk in ids:
            if submitted >= options['limit']:
                break
            sale = Record.objects.get(pk=pk).data
            if not sale.get('signature') or sale.get('anchor') or sale.get('anchor_pending'):
                continue
            if sale.get('method') == 'fiber' and not sale.get('paid'):
                continue
            commitment = receipt_commitment(sale)
            try:
                tx_hash = submit_receipt_anchor(sale['id'], commitment)
                with transaction.atomic():
                    locked = Record.objects.select_for_update().get(pk=pk)
                    current = locked.data
                    if current.get('signature') == sale['signature'] and not current.get('anchor_pending') and not current.get('anchor'):
                        current['anchor_pending'] = tx_hash
                        save('sale',current)
                        submitted += 1
            except (RelayerUnavailable, ValueError, OSError) as exc:
                self.stderr.write(f'Receipt {pk}: {exc}')
        self.stdout.write(f'submitted={submitted}')
