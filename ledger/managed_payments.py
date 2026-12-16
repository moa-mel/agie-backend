"""Phase 5: funded demo spending from a separate private Fiber payer.

No arbitrary payment destinations, public balance minting, fake settlement or
automatic retransmission after ambiguity. All state changes share Phase 4's
financial mutex. The operator receiving ledger remains separate.
"""
import os
import re
import uuid
from datetime import timedelta
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from .models import Record, FinancialMutex, ManagedPayer, ManagedCreditGrant, ManagedPayment, SavedPurchase, FiberTransfer, LedgerPosting
from .accounting import account_for, balance, transfer
from .fiber_service import FiberGateway, FiberUnavailable
from . import fiber_outbox as outbox

FINAL=outbox.FINAL
UNRESOLVED=outbox.UNRESOLVED
MANAGED_ROLES=('customer','lender')

def enabled():
    return os.getenv('AGIE_MANAGED_PAYMENTS_ENABLED')=='1'

def payer_gateway():
    url=os.getenv('AGIE_MANAGED_PAYER_RPC','').strip()
    if not url:
        raise FiberUnavailable('Managed testnet payer is not configured')
    return FiberGateway(url=url,token=os.getenv('AGIE_MANAGED_PAYER_AUTH',''))

def payer_pin(gateway,operator):
    configured=outbox.normalize_pubkey(os.getenv('AGIE_MANAGED_PAYER_PUBKEY',''))
    bound=ManagedPayer.objects.filter(pk='payer').first()
    if not bound or bound.pubkey!=configured:
        raise FiberUnavailable('Bind the dedicated managed payer first')
    if configured==operator or outbox.normalize_pubkey(gateway.pubkey())!=configured:
        raise FiberUnavailable('Managed payer node is wrong or identical to operator')
    return configured

def check_enabled():
    if not enabled():
        raise ValueError('Managed payments are disabled')
    outbox.check_enabled()
    outbox.require_no_legacy()

def source(user):
    if user['role'] not in MANAGED_ROLES:
        raise ValueError('Only customer and lender spending accounts are supported')
    return account_for(user['role'],user['id'],'managed_available')

def clearing():
    return account_for('operator','managed-payer-clearing','clearing')

def available_capacity(gateway,operator):
    """Conservative: only direct native CKB ready channels to the pinned operator."""
    result=gateway.call('list_channels',[{'pubkey':operator,'include_closed':False,'only_pending':False}])
    if not isinstance(result,dict) or not isinstance(result.get('channels'),list):
        raise FiberUnavailable('Malformed channel response')
    total=0
    for ch in result['channels']:
        if not isinstance(ch,dict) or not ch.get('enabled') or ch.get('funding_udt_type_script') is not None:
            continue
        if outbox.normalize_pubkey(ch.get('pubkey'))!=operator or ch.get('state',{}).get('state_name')!='ChannelReady':
            continue
        value=gateway.normalized_amount(ch.get('local_balance'))
        if not 0<=value<=10**17:
            raise FiberUnavailable('Malformed channel balance')
        total+=value
    return total

def grant(actor,amount,reference,payer,receiver):
    """Operator CLI only; no HTTP action exposes this. Idempotency reference."""
    amount=outbox.parse_amount(amount)
    if not isinstance(reference,str) or not re.fullmatch(r'[a-zA-Z0-9._-]{1,90}',reference):
        raise ValueError('Use a unique grant reference (letters/numbers/dot/underscore/hyphen)')
    user=Record.objects.get(pk=actor,kind='user').data
    acc=source(user)
    operator=outbox.pinned_node(receiver)
    node=payer_pin(payer,operator)
    existing=ManagedCreditGrant.objects.filter(pk=reference).first()
    if existing:
        if (existing.owner_id,existing.amount,existing.node_pubkey)!=(actor,amount,node):
            raise ValueError('Grant reference already used for different parameters')
        return existing
    if ManagedPayment.objects.exclude(state__in=FINAL).exists():
        raise ValueError('Finish or cancel all current managed requests before granting credits')
    liabilities=LedgerPosting.objects.filter(account__kind__in=['managed_available','managed_reserved']).aggregate(total=Sum('delta'))['total'] or 0
    cap=outbox.parse_amount(os.getenv('AGIE_MANAGED_MAX_TOTAL_SHANNONS','10000000000'))
    capacity=available_capacity(payer,operator)
    fee_buffer=outbox.parse_amount(os.getenv('AGIE_MANAGED_FEE_BUFFER_SHANNONS','10000000'))
    if liabilities+amount>cap or liabilities+amount+fee_buffer>capacity:
        raise ValueError('Insufficient direct payer channel liquidity or configured managed balance cap')
    g=ManagedCreditGrant.objects.create(reference=reference,owner_id=actor,role=user['role'],amount=amount,node_pubkey=node)
    transfer('managed-grant:'+reference,clearing(),acc,amount,'Operator provisioned testnet spending allotment')
    return g

def status_data(job):
    return {'id':job.pk,'kind':job.kind,'target_id':job.target_id,'state':job.state,
            'amount_shannons':str(job.amount),'payment_hash':job.payment_hash,'note':job.note,
            'created_at':job.created_at.isoformat()}

def snapshot(user):
    a=source(user)
    jobs=ManagedPayment.objects.filter(owner_id=user['id'])
    reserved=jobs.exclude(state__in=FINAL).aggregate(total=Sum('amount'))['total'] or 0
    return {'available_shannons':str(balance(user['role'],user['id'],'managed_available')),
            'reserved_shannons':str(reserved),'enabled':enabled() and outbox.enabled() and ManagedPayer.objects.filter(pk='payer').exists(),
            'payments':[status_data(j) for j in jobs.order_by('-created_at')[:100]]}

def save_purchase(user,sale_id):
    if user['role']!='customer':
        raise ValueError('Customer workspace required')
    row=Record.objects.get(pk=sale_id,kind='sale')
    SavedPurchase.objects.get_or_create(customer_id=user['id'],sale_id=row.pk)
    return row.data

def target_data(row,kind,actor):
    d=row.data
    if kind=='purchase':
        if row.kind!='sale' or d.get('method')!='fiber' or d.get('payment_verification')!='receiver_rpc':
            raise ValueError('Use an operator-issued Fiber sale invoice')
        if d.get('paid'):
            raise ValueError('Sale already paid')
        return d.get('invoice'),d.get('payment_hash'),d.get('receiver_pubkey'),d['amount']
    if row.kind!='loan' or d.get('lender')!=actor or d.get('status')!='deposit_pending' or not d.get('mandate'):
        raise ValueError('Only your approved loan with a pending funding invoice may be paid')
    return d.get('deposit_invoice'),d.get('deposit_payment_hash'),d.get('deposit_node'),d['amount']

def queue(user,kind,target_id,expected_amount,expected_hash,payer,receiver):
    """Caller holds mutex. Target, amount and invoice are server-bound; no custom destination."""
    required='customer' if kind=='purchase' else 'lender' if kind=='loan_deposit' else None
    if user['role']!=required:
        raise ValueError('Not permitted for this payment')
    row=Record.objects.select_for_update().get(pk=target_id,kind='sale' if kind=='purchase' else 'loan')
    if kind=='loan_deposit' and row.data.get('lender')!=user['id']:
        raise ValueError('Not your loan')
    # Validate an explicit user-confirmed quote; a stale screen never pays a changed invoice.
    amount=outbox.parse_amount(expected_amount)
    h=outbox.normalize_hash(expected_hash)
    previous=ManagedPayment.objects.filter(payment_hash=h).first()
    if previous:
        if (previous.owner_id,previous.kind,previous.target_id,previous.amount)==(user['id'],kind,target_id,amount):
            return previous
        raise ValueError('This invoice already has a managed payment request')
    check_enabled()
    invoice,stored_hash,stored_node,actual_amount=target_data(row,kind,user['id'])
    if not invoice or not stored_hash or amount!=actual_amount or h!=outbox.normalize_hash(stored_hash):
        raise ValueError('Invoice/amount changed or unavailable; refresh and review')
    if ManagedPayment.objects.filter(kind=kind,target_id=target_id).exists():
        raise ValueError('This purchase or deposit already has a managed request; use a new purchase after final failure')
    if FiberTransfer.objects.filter(payment_hash=h).exists():
        raise ValueError('Payment hash belongs to another transfer')
    operator=outbox.pinned_node(receiver)
    if outbox.normalize_pubkey(stored_node)!=operator:
        raise ValueError('Invoice belongs to a different receiver')
    node=payer_pin(payer,operator)
    parsed_hash,payee,expiry=outbox.inspect_invoice(payer,invoice,amount,node)
    if parsed_hash!=h or payee!=operator:
        raise ValueError('Invoice does not match the pinned Agie receiver')
    check=receiver.verify_invoice(h,amount,invoice)
    if check.get('paid') or str(check.get('status','')).lower()!='open':
        raise ValueError('Invoice is not open for payment')
    acc=source(user)
    jobid=str(uuid.uuid4())
    reserve=account_for(user['role'],jobid,'managed_reserved')
    transfer('managed-reserve:'+jobid,acc,reserve,amount,'Reserve customer/lender spending allotment')
    job=ManagedPayment.objects.create(id=jobid,owner_id=user['id'],kind=kind,target_id=target_id,source=acc,reserve=reserve,
        invoice=invoice,payment_hash=h,payer_pubkey=node,payee_pubkey=operator,amount=amount,max_fee=outbox.fee_cap(amount),expires_at=expiry)
    if kind=='purchase':
        SavedPurchase.objects.get_or_create(customer_id=user['id'],sale_id=target_id)
    return job

def finish(job,state,note,fee=None):
    if job.state in FINAL:return
    if state=='settled':
        transfer('managed-settle:'+job.pk,job.reserve,clearing(),job.amount,'Verified spend on separate managed payer')
    elif state in ('failed','cancelled'):
        transfer('managed-release:'+job.pk,job.reserve,job.source,job.amount,'Release failed or unsent managed reservation')
    else:raise ValueError('Invalid final state')
    job.state=state;job.note=note;job.actual_fee=fee
    job.save(update_fields=['state','note','actual_fee','updated_at'])

def cancel(user,jobid):
    job=ManagedPayment.objects.select_for_update().get(pk=jobid,owner_id=user['id'])
    if job.state=='cancelled':return job
    if job.state!='queued':raise ValueError('Only unsent managed requests can be cancelled')
    finish(job,'cancelled','Cancelled before dispatch')
    return job

def transition(jobid,state,note):
    with transaction.atomic():
        outbox.lock_finance()
        job=ManagedPayment.objects.select_for_update().get(pk=jobid)
        if job.state in UNRESOLVED:
            job.state=state;job.note=note
            job.save(update_fields=['state','note','updated_at'])

def dispatch_one(payer,receiver):
    check_enabled()
    if ManagedPayment.objects.filter(state__in=UNRESOLVED).exists():return
    job=ManagedPayment.objects.filter(state='queued').order_by('created_at','pk').first()
    if not job:return
    operator=outbox.pinned_node(receiver)
    if operator!=job.payee_pubkey or payer_pin(payer,operator)!=job.payer_pubkey:
        raise FiberUnavailable('Managed node identity changed')
    # Never send an invoice already fulfilled by an external payer.
    checked=receiver.verify_invoice(job.payment_hash,job.amount,job.invoice)
    fresh=outbox.no_existing_session(payer,job.payment_hash)
    valid=not checked.get('paid') and str(checked.get('status','')).lower()=='open' and job.expires_at>timezone.now()+timedelta(seconds=30)
    params={'invoice':job.invoice,'amount':hex(job.amount),'payment_hash':job.payment_hash,
            'max_fee_amount':hex(job.max_fee),'allow_self_payment':False}
    if fresh and valid:
        if available_capacity(payer,operator)<job.amount+job.max_fee:
            raise FiberUnavailable('Insufficient direct channel liquidity')
        preview=payer.call('send_payment',[{**params,'dry_run':True}])
        if outbox.normalize_hash(preview.get('payment_hash'))!=job.payment_hash:
            raise FiberUnavailable('Dry-run hash mismatch')
        fresh=outbox.no_existing_session(payer,job.payment_hash)
    with transaction.atomic(durable=True):
        outbox.lock_finance()
        check_enabled()
        job=ManagedPayment.objects.select_for_update().get(pk=job.pk)
        if job.state!='queued' or ManagedPayment.objects.filter(state__in=UNRESOLVED).exists():return
        row=Record.objects.select_for_update().get(pk=job.target_id,kind='sale' if job.kind=='purchase' else 'loan')
        try:
            i,h,n,a=target_data(row,job.kind,job.owner_id)
            valid=valid and (i,outbox.normalize_hash(h),outbox.normalize_pubkey(n),a)==(job.invoice,job.payment_hash,operator,job.amount)
        except (ValueError,KeyError,TypeError):valid=False
        if not fresh or not valid or job.expires_at<=timezone.now()+timedelta(seconds=30):
            finish(job,'cancelled','Invoice unavailable or existing session; no send')
            return
        job.state='dispatching';job.dispatched_at=timezone.now()
        job.save(update_fields=['state','dispatched_at','updated_at'])
    try:
        result=payer.call('send_payment',[params])
        if outbox.normalize_hash(result.get('payment_hash'))!=job.payment_hash:
            raise FiberUnavailable('Hash mismatch')
        transition(job.pk,'pending','Sent to Fiber; awaiting both nodes')
    except (FiberUnavailable,ValueError,KeyError,TypeError):
        transition(job.pk,'unknown','Send outcome uncertain; no automatic retry')

def reconcile_one(jobid,payer,receiver):
    job=ManagedPayment.objects.get(pk=jobid)
    if job.state not in UNRESOLVED:return
    operator=outbox.pinned_node(receiver)
    if operator!=job.payee_pubkey or payer_pin(payer,operator)!=job.payer_pubkey:
        raise FiberUnavailable('Managed node identity changed')
    try:
        result=outbox.payment_status(payer,job.payment_hash)
        created=payer.normalized_amount(result['created_at'])
        if not job.dispatched_at or created<int(job.dispatched_at.timestamp()*1000)-30000:
            raise ValueError('Stale payment session')
        status=str(result.get('status','')).lower()
        if status not in ('success','failed','created','inflight'):
            raise ValueError('Unknown payment state')
        fee=payer.normalized_amount(result.get('fee',0))
        if not 0<=fee<=10**15:raise ValueError('Invalid fee')
        if status in ('created','inflight'):
            transition(jobid,'pending','Fiber payment in progress');return
        if status=='success':
            received=receiver.verify_invoice(job.payment_hash,job.amount,job.invoice)
            if not received.get('paid'):
                transition(jobid,'unknown','Payer reports success; awaiting receiver settlement')
                return
    except (FiberUnavailable,ValueError,KeyError,TypeError):
        transition(jobid,'unknown','Awaiting authoritative reconciliation; no automatic retry')
        return
    with transaction.atomic():
        outbox.lock_finance()
        locked=ManagedPayment.objects.select_for_update().get(pk=jobid)
        if locked.state not in UNRESOLVED:return
        if status=='failed':
            finish(locked,'failed','Terminal payer failure; reservation released',fee);return
        # The existing receiver worker independently credits sales and deposits.
        # Never create available merchant funds from the payer session alone.
        finish(locked,'settled','Both nodes verified payment',fee)
