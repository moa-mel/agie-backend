"""Testnet-only, fail-closed Fiber payment orchestration.

All money writes take the singleton PostgreSQL row lock first. The external
send happens AFTER the durable claim commits, once per invoice hash. Unclear
outcomes never trigger another send or an automatic refund.
"""
import os
import re
import uuid
from datetime import datetime, timedelta, timezone as dt_timezone
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from .models import Record, FinancialMutex, FiberTransfer, LoanDeposit
from .accounting import account_for, balance, transfer
from .fiber_service import FiberGateway, FiberUnavailable, FiberRPCError

UNRESOLVED=('dispatching','pending','unknown')
FINAL=('settled','failed','cancelled')
HASH=re.compile(r'0x[0-9a-f]{64}')
PUBKEY=re.compile(r'(?:02|03)[0-9a-f]{64}')

def lock_finance():
    # Migration seeds this row. No fallback to an unlocked write.
    FinancialMutex.objects.select_for_update().get(pk='fiber')

def enabled():
    return os.getenv('AGIE_FIBER_TRANSFERS_ENABLED')=='1'

def parse_amount(value):
    if isinstance(value,bool) or not isinstance(value,(str,int)) or not re.fullmatch(r'[0-9]{1,16}',str(value)):
        raise ValueError('Enter an integer amount in shannons')
    n=int(value)
    if not 0<n<=10**15:
        raise ValueError('Amount out of testnet range')
    return n

def normalize_hash(value):
    if not isinstance(value,str) or not HASH.fullmatch(value.lower()):
        raise ValueError('Invalid payment hash')
    return value.lower()

def normalize_pubkey(value):
    if not isinstance(value,str):
        raise ValueError('Invalid node public key')
    value=value.lower().removeprefix('0x')
    if not PUBKEY.fullmatch(value):
        raise ValueError('Invalid node public key')
    return value

def pinned_node(gateway):
    expected=normalize_pubkey(os.getenv('AGIE_FIBER_OPERATOR_PUBKEY',''))
    binding=FinancialMutex.objects.get(pk='fiber').node_pubkey
    if not binding or binding!=expected:
        raise FiberUnavailable('Bind the dedicated operator node before enabling transfers')
    if normalize_pubkey(gateway.pubkey())!=expected:
        raise FiberUnavailable('Operator node identity changed; sending blocked')
    return expected

def check_bound_receive(gateway, receiver=None):
    binding=FinancialMutex.objects.get(pk='fiber').node_pubkey
    if binding:
        node=pinned_node(gateway)
        if receiver and normalize_pubkey(receiver)!=node:
            raise FiberUnavailable('Invoice belongs to a different operator node')

def check_enabled():
    if not enabled():
        raise ValueError('Testnet transfers are disabled by the operator')

def fee_cap(amount):
    # Operator absorbs routing fees; cap both proportional and absolute fees.
    ceiling=int(os.getenv('AGIE_FIBER_MAX_FEE_SHANNONS','1000000'))
    if not 0<=ceiling<=10000000:
        raise ValueError('Invalid operator fee cap')
    return min(ceiling, max(1, amount//100))

def inspect_invoice(gateway, invoice, amount, operator):
    if not isinstance(invoice,str) or len(invoice)>8192 or not re.fullmatch(r'fibt[0-9]+1[0-9a-z]+',invoice):
        raise ValueError('Provide a fresh exact-amount Fiber testnet invoice')
    # Current official RPC uses the named object parameter, not a bare string.
    result=gateway.call('parse_invoice',[{'invoice':invoice}])
    parsed=result.get('invoice') if isinstance(result,dict) else None
    if not isinstance(parsed,dict) or parsed.get('currency')!='Fibt':
        raise ValueError('Only native CKB testnet invoices are accepted')
    if gateway.normalized_amount(parsed.get('amount',0))!=amount or not parsed.get('signature'):
        raise ValueError('Invoice must be signed and match the exact amount')
    data=parsed.get('data')
    if not isinstance(data,dict) or not isinstance(data.get('attrs'),list):
        raise ValueError('Malformed invoice')
    attrs={}
    for item in data['attrs']:
        if not isinstance(item,dict) or len(item)!=1:
            raise ValueError('Malformed invoice attribute')
        for key,value in item.items():
            if key in attrs:
                raise ValueError('Duplicate invoice attribute')
            attrs[key]=value
    if any(k in attrs for k in ('udt_script','udt_type_script')) or parsed.get('udt_type_script'):
        raise ValueError('UDT invoices are not supported')
    payee=normalize_pubkey(attrs.get('payee_public_key'))
    if payee==operator:
        raise ValueError('Self-payment is not allowed')
    h=normalize_hash(data.get('payment_hash'))
    ts=gateway.normalized_amount(data['timestamp'])
    ttl=gateway.normalized_amount(attrs.get('expiry_time',attrs.get('expiry',0)))
    if not 0<ttl<=604800:
        raise ValueError('Use a signed invoice with an explicit expiry of at most seven days')
    if not 0<ts<=int((timezone.now()+timedelta(minutes=5)).timestamp()*1000):
        raise ValueError('Invoice timestamp is invalid')
    expiry=datetime.fromtimestamp(ts/1000,dt_timezone.utc)+timedelta(seconds=ttl)
    if expiry<=timezone.now()+timedelta(seconds=30):
        raise ValueError('Invoice expired or will expire too soon')
    return h,payee,expiry

def legacy_blockers():
    blockers=[]
    for row in Record.objects.filter(kind__in=['sale','loan']).iterator():
        data=row.data
        if row.kind=='sale' and data.get('payout_hash'):
            # Phase 1 legacy sends were not debited from the Phase 2 ledger.
            blockers.append('legacy sale payout '+row.pk)
        if row.kind=='loan' and data.get('status')=='disbursement_pending' and not FiberTransfer.objects.filter(loan_id=row.pk,kind='loan_disbursement').exists():
            blockers.append('legacy incomplete loan disbursement '+row.pk)
    return blockers

def require_no_legacy():
    if legacy_blockers():
        raise ValueError('Legacy payments require operator reconciliation before new transfers')

def check_hash_unused(h, except_loan=None):
    for row in Record.objects.filter(kind__in=['sale','loan']).iterator():
        data=row.data
        for key in ('payment_hash','deposit_payment_hash','payout_hash','disbursement_hash'):
            value=data.get(key)
            if isinstance(value,str) and value.lower()==h:
                if row.pk==except_loan and key=='deposit_payment_hash':
                    continue
                raise ValueError('Payment hash already belongs to another payment')
    if FiberTransfer.objects.filter(payment_hash=h).exists() or LoanDeposit.objects.filter(payment_hash=h).exclude(loan_id=except_loan).exists():
        raise ValueError('Payment hash already used')

def job_data(job):
    return {'id':job.pk,'kind':job.kind,'loan_id':job.loan_id or None,'amount_shannons':str(job.amount),
            'state':job.state,'payment_hash':job.payment_hash,'payee':job.payee,'note':job.note,
            'max_fee_shannons':str(job.max_fee),'fee_shannons':str(job.actual_fee) if job.actual_fee is not None else None,
            'created_at':job.created_at.isoformat()}

def clearing():
    return account_for('operator','fiber-clearing','clearing')

def loan_row(loan_id):
    return Record.objects.select_for_update().get(pk=loan_id,kind='loan')

def save_loan(row, data):
    row.data=data;row.save(update_fields=['data'])

def record_deposit(row, gateway, checked, operator):
    """Run with finance lock. Caller independently checked amount/hash/address."""
    loan=row.data
    if not checked.get('paid'):
        return False
    if loan.get('status') not in ('deposit_pending','deposit_verified') or loan.get('disbursement_hash'):
        return False
    if loan.get('deposit_node') and normalize_pubkey(loan['deposit_node'])!=operator:
        raise ValueError('Deposit belongs to another operator node')
    h=normalize_hash(loan['deposit_payment_hash'])
    existing=LoanDeposit.objects.filter(loan_id=row.pk).first()
    if existing:
        if existing.payment_hash!=h or existing.amount!=loan['amount'] or existing.node_pubkey!=operator:
            raise ValueError('Deposit record mismatch')
        return True
    check_hash_unused(h,except_loan=row.pk)
    account=account_for('lender',row.pk,'deposits')
    LoanDeposit.objects.create(loan_id=row.pk,payment_hash=h,account=account,amount=loan['amount'],node_pubkey=operator)
    transfer('fiber-loan-deposit:'+row.pk,clearing(),account,loan['amount'],'Verified lender deposit')
    loan.update(status='deposit_verified',deposit_node=operator,deposit_verified_at=timezone.now().isoformat())
    save_loan(row,loan)
    return True

def queue(actor,kind,invoice,amount,source,gateway,loan=None):
    amount=parse_amount(amount)
    # Idempotent retrieval even after expiry, settlement, or disabling sends.
    existing=FiberTransfer.objects.filter(invoice=invoice,owner_id=actor,kind=kind).first()
    if existing:
        if existing.amount==amount and existing.loan_id==(loan.pk if loan else ''):
            return existing
        raise ValueError('Invoice already used for a different request')
    check_enabled();require_no_legacy()
    operator=pinned_node(gateway)
    h,payee,expiry=inspect_invoice(gateway,invoice,amount,operator)
    existing=FiberTransfer.objects.filter(payment_hash=h).first()
    if existing:
        if (existing.owner_id==actor and existing.kind==kind and existing.amount==amount
            and existing.loan_id==(loan.pk if loan else '') and existing.invoice==invoice):
            return existing
        raise ValueError('Payment hash already used')
    check_hash_unused(h)
    if loan and FiberTransfer.objects.filter(loan_id=loan.pk,kind__in=['loan_disbursement','loan_refund']).exclude(state__in=['failed','cancelled']).exists():
        raise ValueError('Loan already has a pending or completed transfer')
    jobid=str(uuid.uuid4())
    reserve=account_for(source.owner_type,jobid,'reserved')
    transfer('fiber-reserve:'+jobid,source,reserve,amount,'Reserve verified Fiber liability')
    job=FiberTransfer.objects.create(id=jobid,kind=kind,owner_id=actor,source=source,reserve=reserve,
            loan_id=loan.pk if loan else '',invoice=invoice,payment_hash=h,payee=payee,node_pubkey=operator,
            amount=amount,max_fee=fee_cap(amount),expires_at=expiry)
    if loan:
        d=loan.data
        d.update(status='disbursement_queued' if kind=='loan_disbursement' else 'refund_queued',transfer_id=jobid)
        if kind=='loan_disbursement':
            d.update(borrower_invoice=invoice,disbursement_mode='fiber')
        save_loan(loan,d)
    return job

def request_withdrawal(user,body,gateway):
    role=user['role']
    kind='merchant_withdrawal' if role=='merchant' else 'lender_repayment'
    account=account_for(role,user['id'],'available' if role=='merchant' else 'repayments')
    return queue(user['id'],kind,str(body.get('invoice','')).strip(),body.get('amount'),account,gateway)

def request_loan_transfer(user,body,gateway,refund=False):
    row=loan_row(body['id']); loan=row.data
    actor=user['id']; kind='loan_refund' if refund else 'loan_disbursement'
    if (refund and (user['role']!='lender' or loan.get('lender')!=actor)) or (not refund and (user['role']!='merchant' or loan['merchant']!=actor)):
        raise ValueError('Not your loan')
    invoice=str(body.get('invoice','')).strip()
    existing=FiberTransfer.objects.filter(loan_id=row.pk,owner_id=actor,kind=kind,invoice=invoice).first()
    if existing:
        return existing
    if loan.get('status')!='deposit_verified' or (not refund and not loan.get('mandate')):
        raise ValueError('Verified deposit and, for disbursement, repayment mandate required')
    deposit=LoanDeposit.objects.filter(loan_id=row.pk).first()
    if not deposit or deposit.node_pubkey!=pinned_node(gateway):
        raise ValueError('Reconcile lender deposit first')
    return queue(actor,kind,invoice,loan['amount'],deposit.account,gateway,row)

def credit_loan(user,body,gateway):
    """Walletless internal disbursement, explicitly not a network payment."""
    check_enabled();require_no_legacy()
    row=loan_row(body['id']);loan=row.data
    if user['role']!='merchant' or loan['merchant']!=user['id']:
        raise ValueError('Not your loan')
    if loan.get('disbursement_mode')=='internal' and loan.get('status') in ('active','repaid'):
        return loan
    if loan.get('status')!='deposit_verified' or not loan.get('mandate'):
        raise ValueError('Verified deposit and repayment mandate required')
    deposit=LoanDeposit.objects.filter(loan_id=row.pk).first()
    if not deposit or deposit.node_pubkey!=pinned_node(gateway):
        raise ValueError('Reconcile lender deposit first')
    if FiberTransfer.objects.filter(loan_id=row.pk).exclude(state__in=('failed','cancelled')).exists():
        raise ValueError('Loan has another transfer')
    transfer('fiber-loan-credit:'+row.pk,deposit.account,account_for('merchant',user['id'],'available'),
             loan['amount'],'Walletless internal loan disbursement')
    loan.update(status='active',disbursement_mode='internal',fundedAt=timezone.now().isoformat())
    save_loan(row,loan)
    return loan

def finish(job,state,note='',fee=None):
    """Only while finance lock is held, and job row locked."""
    if job.state in FINAL:
        return
    if state=='settled':
        transfer('fiber-settle:'+job.pk,job.reserve,clearing(),job.amount,'Verified outgoing Fiber payment')
    elif state in ('failed','cancelled'):
        transfer('fiber-release:'+job.pk,job.reserve,job.source,job.amount,'Release failed/unsent reserve')
    else:
        raise ValueError('Invalid final state')
    job.state=state;job.note=note[:160];job.actual_fee=fee
    job.save(update_fields=['state','note','actual_fee','updated_at'])
    if job.loan_id:
        row=loan_row(job.loan_id);loan=row.data
        if loan.get('transfer_id')!=job.pk:
            raise ValueError('Loan transfer relationship changed')
        if state=='settled':
            if job.kind=='loan_disbursement':
                loan.update(status='active',disbursement_hash=job.payment_hash,fundedAt=timezone.now().isoformat())
            else:
                loan.update(status='cancelled',refund_hash=job.payment_hash)
        else:
            loan['status']='deposit_verified'
            loan.pop('borrower_invoice',None)
            loan.pop('transfer_id',None)
        save_loan(row,loan)

def cancel_queued(actor,jobid):
    job=FiberTransfer.objects.select_for_update().get(pk=jobid,owner_id=actor)
    if job.state=='cancelled':
        return job
    if job.state!='queued':
        raise ValueError('Only unsent queued payments can be cancelled')
    finish(job,'cancelled','Cancelled before send')
    return job

def payment_status(gateway,h):
    result=gateway.call('get_payment',[{'payment_hash':h}])
    if not isinstance(result,dict) or normalize_hash(result.get('payment_hash'))!=h:
        raise FiberUnavailable('Payment response hash mismatch')
    return result

def no_existing_session(gateway,h):
    try:
        payment_status(gateway,h)
        return False
    except FiberRPCError as exc:
        # Official FNN source uses this error for an absent payment session.
        # Unknown RPC errors are NOT treated as an absent session.
        if exc.error.get('code')==-32000 and 'Payment session not found:' in str(exc.error.get('message','')):
            return True
        raise

def transition(jobid,state,note=''):
    with transaction.atomic():
        lock_finance()
        job=FiberTransfer.objects.select_for_update().get(pk=jobid)
        if job.state in UNRESOLVED:
            job.state=state;job.note=note[:160]
            job.save(update_fields=['state','note','updated_at'])

def reconcile_one(jobid,gateway):
    job=FiberTransfer.objects.get(pk=jobid)
    if job.state not in UNRESOLVED:
        return
    if pinned_node(gateway)!=job.node_pubkey:
        raise FiberUnavailable('Payment belongs to another node')
    try:
        result=payment_status(gateway,job.payment_hash)
    except (FiberUnavailable,ValueError,KeyError,TypeError):
        transition(jobid,'unknown','Awaiting authoritative payment lookup; do not resend')
        return
    status=str(result.get('status','')).lower()
    if status not in ('success','failed','created','inflight'):
        transition(jobid,'unknown','Unrecognized RPC payment state')
        return
    # A session known to predate our durable claim must never settle this job.
    created=gateway.normalized_amount(result['created_at'])
    if not job.dispatched_at or created < int(job.dispatched_at.timestamp()*1000)-30000:
        transition(jobid,'unknown','Payment session predates dispatch; operator review required')
        return
    if status in ('created','inflight'):
        transition(jobid,'pending','Fiber session pending')
        return
    fee=gateway.normalized_amount(result.get('fee',0))
    if fee<0 or fee>10**15:
        raise FiberUnavailable('Malformed fee response')
    with transaction.atomic():
        lock_finance()
        locked=FiberTransfer.objects.select_for_update().get(pk=jobid)
        if locked.state not in UNRESOLVED:
            return
        if status=='success':
            finish(locked,'settled','Network payment verified' if fee<=locked.max_fee else 'Verified; operator fee cap exceeded',fee)
        else:
            finish(locked,'failed','Node reported terminal Failed; reserve released',fee)

def dispatch_one(gateway):
    """Send at most one payment, and never call send_payment twice for a job."""
    check_enabled();require_no_legacy()
    if FiberTransfer.objects.filter(state__in=UNRESOLVED).exists():
        return
    job=FiberTransfer.objects.filter(state='queued').order_by('created_at','pk').first()
    if not job:
        return
    operator=pinned_node(gateway)
    if operator!=job.node_pubkey:
        raise FiberUnavailable('Payment belongs to another node')
    # This read-only lookup must succeed with the specific absent-session error.
    fresh=no_existing_session(gateway,job.payment_hash)
    params={'invoice':job.invoice,'amount':hex(job.amount),'payment_hash':job.payment_hash,
            'max_fee_amount':hex(job.max_fee),'allow_self_payment':False}
    if fresh and job.expires_at>timezone.now()+timedelta(seconds=30):
        # A rejected route estimate leaves the job queued and cancellable.
        preview=gateway.call('send_payment',[{**params,'dry_run':True}])
        if normalize_hash(preview.get('payment_hash'))!=job.payment_hash:
            raise FiberUnavailable('Dry-run hash mismatch')
        fresh=no_existing_session(gateway,job.payment_hash)
    with transaction.atomic(durable=True):
        lock_finance()
        require_no_legacy()
        job=FiberTransfer.objects.select_for_update().get(pk=job.pk)
        if job.state!='queued' or FiberTransfer.objects.filter(state__in=UNRESOLVED).exists():
            return
        if not fresh or job.expires_at<=timezone.now()+timedelta(seconds=30):
            finish(job,'cancelled','Existing node session or expired invoice; never sent')
            return
        job.state='dispatching';job.dispatched_at=timezone.now()
        job.save(update_fields=['state','dispatched_at','updated_at'])
    # The transaction above has committed before an external side effect.
    try:
        result=gateway.call('send_payment',[params])
        if normalize_hash(result.get('payment_hash'))!=job.payment_hash:
            raise FiberUnavailable('Payment hash mismatch')
        transition(job.pk,'pending','Submitted; waiting for independent status')
    except (FiberUnavailable,ValueError,KeyError,TypeError):
        transition(job.pk,'unknown','Send outcome uncertain; never automatically resend')
