"""One-time identity pin. No payments are sent by this command."""
import os
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from ledger.models import Record, FinancialMutex
from ledger.fiber_outbox import normalize_pubkey, lock_finance, legacy_blockers, enabled
from ledger.fiber_service import FiberGateway

class Command(BaseCommand):
    help='Bind the ledger permanently to the dedicated Fiber testnet node public key.'
    def handle(self,*args,**kwargs):
        if enabled():
            raise CommandError('Disable transfers before binding')
        expected=normalize_pubkey(os.getenv('AGIE_FIBER_OPERATOR_PUBKEY',''))
        if normalize_pubkey(FiberGateway().pubkey())!=expected:
            raise CommandError('Configured public key does not match node')
        with transaction.atomic():
            lock_finance()
            state=FinancialMutex.objects.get(pk='fiber')
            if state.node_pubkey and state.node_pubkey!=expected:
                raise CommandError('Ledger already bound to a different node; do not replace it')
            blockers=legacy_blockers()
            for row in Record.objects.filter(kind__in=['sale','loan']).iterator():
                d=row.data
                if row.kind=='sale' and d.get('payment_verification')=='receiver_rpc' and d.get('payment_hash'):
                    if not d.get('receiver_pubkey') or normalize_pubkey(d['receiver_pubkey'])!=expected:
                        blockers.append('different or unknown receiver for sale '+row.pk)
                if row.kind=='loan' and d.get('deposit_node') and normalize_pubkey(d['deposit_node'])!=expected:
                    blockers.append('different receiver for loan '+row.pk)
            if blockers:
                raise CommandError('Reconcile historical records before binding: '+', '.join(blockers[:10]))
            state.node_pubkey=expected
            state.save(update_fields=['node_pubkey'])
        self.stdout.write('Bound ledger to configured node '+expected)
