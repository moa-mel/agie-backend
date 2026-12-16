from django.core.management.base import BaseCommand
from django.db.models import Sum
from ledger import managed_payments as pay,fiber_outbox as outbox
from ledger.models import ManagedPayment,LedgerPosting
from ledger.fiber_service import FiberGateway,FiberUnavailable

class Command(BaseCommand):
    help='Read-only managed spending balance and channel capacity report.'
    def handle(self,*args,**kwargs):
        for kind in ('managed_available','managed_reserved'):
            n=LedgerPosting.objects.filter(account__kind=kind).aggregate(total=Sum('delta'))['total'] or 0
            self.stdout.write(f'{kind}_shannons={n}')
        for j in ManagedPayment.objects.exclude(state__in=pay.FINAL):
            self.stdout.write(f'{j.pk} {j.state} {j.amount} {j.payment_hash}')
        try:
            op=outbox.pinned_node(FiberGateway())
            payer=pay.payer_gateway();pay.payer_pin(payer,op)
            self.stdout.write(f'direct_channel_local_shannons={pay.available_capacity(payer,op)}')
        except (ValueError,FiberUnavailable,TypeError,KeyError):
            self.stderr.write('Could not verify bound payer liquidity')
