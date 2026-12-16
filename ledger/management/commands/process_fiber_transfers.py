from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from ledger.models import FiberTransfer
from ledger.fiber_service import FiberGateway, FiberUnavailable
from ledger.fiber_outbox import UNRESOLVED, reconcile_one, dispatch_one, enabled

class Command(BaseCommand):
    help='Reconcile outgoing Fiber sessions; claim and send at most one queued transfer.'
    def handle(self,*args,**kwargs):
        # Never enable real external sends on a database without row locking.
        # Tests mock the gateway and call functions directly on SQLite.
        if connection.vendor!='postgresql':
            raise CommandError('Fiber transfer worker requires PostgreSQL')
        gateway=FiberGateway()
        for pk in FiberTransfer.objects.filter(state__in=UNRESOLVED).values_list('pk',flat=True):
            try:
                reconcile_one(pk,gateway)
            except (FiberUnavailable,ValueError,TypeError,KeyError):
                self.stderr.write('Transfer awaits reconciliation: '+pk)
        if enabled():
            try:
                dispatch_one(gateway)
            except (FiberUnavailable,ValueError,TypeError,KeyError) as exc:
                self.stderr.write('Send blocked: '+str(exc))
