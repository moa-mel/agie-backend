from django.core.management.base import BaseCommand,CommandError
from django.db import transaction,connection
from ledger.models import Record
from ledger.fiber_service import FiberGateway,FiberUnavailable
from ledger import managed_payments as pay,fiber_outbox as outbox

class Command(BaseCommand):
    help='Operator-only: provision a backed testnet spending allotment (not real money).'
    def add_arguments(self,p):
        p.add_argument('workspace_id');p.add_argument('amount_shannons');p.add_argument('--reference',required=True)
    def handle(self,*args,**o):
        if connection.vendor!='postgresql':raise CommandError('Requires PostgreSQL')
        try:
            with transaction.atomic():
                outbox.lock_finance()
                grant=pay.grant(o['workspace_id'],o['amount_shannons'],o['reference'],pay.payer_gateway(),FiberGateway())
            self.stdout.write(f'Grant {grant.reference}: {grant.amount} shannons for {grant.owner_id}')
        except (ValueError,FiberUnavailable,Record.DoesNotExist) as e:raise CommandError(str(e))
