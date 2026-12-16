from django.core.management.base import BaseCommand,CommandError
from django.db import connection
from ledger.models import ManagedPayment
from ledger.fiber_service import FiberGateway,FiberUnavailable
from ledger import managed_payments as pay

class Command(BaseCommand):
    help='Verify managed payer sessions and safely dispatch one queued payment.'
    def handle(self,*args,**kwargs):
        if connection.vendor!='postgresql':raise CommandError('Requires PostgreSQL')
        unresolved=list(ManagedPayment.objects.filter(state__in=pay.UNRESOLVED).values_list('pk',flat=True))
        if not pay.enabled() and not unresolved:return
        payer=pay.payer_gateway();receiver=FiberGateway()
        for pk in unresolved:
            try:pay.reconcile_one(pk,payer,receiver)
            except (FiberUnavailable,ValueError,TypeError,KeyError):
                self.stderr.write('Managed payment awaits reconciliation: '+pk)
        if pay.enabled():
            try:pay.dispatch_one(payer,receiver)
            except (FiberUnavailable,ValueError,TypeError,KeyError) as exc:
                self.stderr.write('Managed dispatch blocked: '+str(exc))
