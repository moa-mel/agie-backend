import os
from django.core.management.base import BaseCommand,CommandError
from django.db import transaction,connection
from ledger.models import ManagedPayer
from ledger.fiber_service import FiberGateway,FiberUnavailable
from ledger import managed_payments as pay,fiber_outbox as outbox

class Command(BaseCommand):
    help='Bind a distinct dedicated testnet spending node. No funds sent.'
    def handle(self,*args,**kwargs):
        if connection.vendor!='postgresql':raise CommandError('Requires PostgreSQL')
        if pay.enabled():raise CommandError('Disable managed payments before binding')
        try:
            operator=outbox.pinned_node(FiberGateway())
            configured=outbox.normalize_pubkey(os.getenv('AGIE_MANAGED_PAYER_PUBKEY',''))
            if configured==operator or outbox.normalize_pubkey(pay.payer_gateway().pubkey())!=configured:
                raise ValueError('Managed payer must be a different, correctly configured node')
            with transaction.atomic():
                outbox.lock_finance()
                binding,created=ManagedPayer.objects.get_or_create(pk='payer',defaults={'pubkey':configured})
                if binding.pubkey!=configured:raise ValueError('Existing binding cannot be replaced')
            self.stdout.write('Managed payer bound: '+configured)
        except (ValueError,FiberUnavailable) as e:raise CommandError(str(e))
