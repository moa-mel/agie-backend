from django.core.management.base import BaseCommand
from django.db import transaction
from ledger.models import Record, LoanDeposit
from ledger.fiber_service import FiberGateway, FiberUnavailable
from ledger.fiber_outbox import lock_finance, pinned_node, record_deposit, enabled

class Command(BaseCommand):
    help='Independently verify and book lender deposits, without sending funds.'
    def handle(self,*args,**kwargs):
        if not enabled():
            return
        gateway=FiberGateway()
        operator=pinned_node(gateway)
        booked=0
        for row in Record.objects.filter(kind='loan').order_by('pk').iterator():
            l=row.data
            if (l.get('status') not in ('deposit_pending','deposit_verified') or not l.get('deposit_payment_hash')
                or not l.get('deposit_invoice') or l.get('disbursement_hash') or LoanDeposit.objects.filter(loan_id=row.pk).exists()):
                continue
            try:
                check=gateway.verify_invoice(l['deposit_payment_hash'],l['amount'],l['deposit_invoice'])
                if not check.get('paid'):
                    continue
                with transaction.atomic():
                    lock_finance()
                    locked=Record.objects.select_for_update().get(pk=row.pk,kind='loan')
                    if any(locked.data.get(k)!=l.get(k) for k in ('deposit_payment_hash','deposit_invoice','amount')):
                        continue
                    booked+=int(record_deposit(locked,gateway,check,operator))
            except (ValueError,FiberUnavailable,KeyError,TypeError,Record.DoesNotExist):
                self.stderr.write('Deposit could not be verified: '+row.pk)
        self.stdout.write(f'loan_deposits_verified={booked}')
