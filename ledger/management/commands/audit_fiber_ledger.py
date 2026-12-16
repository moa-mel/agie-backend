from django.core.management.base import BaseCommand
from django.db.models import Sum
from ledger.models import LedgerPosting, FiberTransfer
from ledger.fiber_outbox import legacy_blockers, UNRESOLVED

class Command(BaseCommand):
    help='Read-only ledger/outbox audit before activating testnet sends.'
    def handle(self,*args,**kwargs):
        blockers=legacy_blockers()
        imbalance=LedgerPosting.objects.aggregate(total=Sum('delta'))['total'] or 0
        self.stdout.write(f'ledger_net={imbalance} legacy_blockers={len(blockers)}')
        for item in blockers:
            self.stdout.write(item)
        for j in FiberTransfer.objects.filter(state__in=['queued',*UNRESOLVED]):
            total=LedgerPosting.objects.filter(account=j.reserve).aggregate(total=Sum('delta'))['total'] or 0
            self.stdout.write(f'{j.pk} {j.kind} {j.state} reserve={total} expected={j.amount} hash={j.payment_hash}')
        self.stdout.write('Ledger postings are liabilities, not proof of channel liquidity; inspect operator node separately.')
