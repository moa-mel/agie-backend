"""Agie API. Fiber invoices/settlement are receiver-verified when an operator node is configured.
Cash attestations are NEVER counted as settled funds. Money handling is TESTNET only.
"""
import base64
import hashlib
import json
import os
import secrets
import uuid
from datetime import datetime, timezone

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ec, utils
from django.db import transaction
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Record, FiberTransfer, LoanDeposit, ManagedPayment, SavedPurchase
from .accounting import receive_sale, retain_repayment, balance as account_balance
from .fiber_service import FiberGateway, FiberUnavailable
from .ckb_service import CKBError
from .receipt_anchors import anchor_details, eligible
from . import fiber_outbox as outbox
from . import security, managed_payments as managed
from . import demo_credit


def uid(): return str(uuid.uuid4())
def now(): return datetime.now(timezone.utc).isoformat()
def digest(data): return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
def require(condition, message):
    if not condition: raise ValueError(message)
def positive(value):
    value = int(value)
    require(value > 0 and value < 10**17, 'Amount must be a positive integer (shannons)')
    return value

def allof(kind): return [r.data for r in Record.objects.filter(kind=kind)]
def get(pk, kind): return Record.objects.select_for_update().get(pk=pk, kind=kind).data
def save(kind, data):
    Record.objects.update_or_create(pk=data['id'],defaults={'kind':kind,'data':data})
    return data

def public_sale(s):
    return {**{key:value for key,value in s.items() if key not in ('key','token')}, **anchor_details(s)}

def settled_sales(merchant):
    return [s for s in allof('sale') if s['merchant']==merchant and s['method']=='fiber' and s.get('paid')]

def credit(merchant):
    signed = [s for s in allof('sale') if s['merchant']==merchant and s.get('signature')]
    anchored = [s for s in signed if s.get('anchor')]
    cash = [s for s in anchored if s['method']=='cash']
    fiber = [s for s in anchored if s['method']=='fiber' and s.get('paid')]
    unique_customers = len({s.get('key') for s in anchored})
    active_days = len({s['created'][:10] for s in anchored})
    # Cash is low-weight and capped; *never* increases borrowing eligibility.
    score = min(850, 300 + min(len(cash), 12)*3 + min(len(fiber), 25)*13 +
                min(unique_customers, 25)*4 + min(active_days, 25)*3)
    settled_volume = sum(s['amount'] for s in settled_sales(merchant))
    return {'score':score,'count':len(anchored),'volume':sum(s['amount'] for s in anchored),
            'confirmed_cash':len(cash),'verified_fiber':len(fiber),
            'settled_fiber_volume':settled_volume,
            'borrowing_limit':min(settled_volume//3, 1000000000),
            'explanation':'Transparent activity score, not a regulated credit rating. Only settled Fiber payments increase the borrowing limit.'}

def auth_user(req):
    return security.authenticate(req)

def invoice_for(gateway, amount, description, kind, subject_id):
    r=gateway.create_invoice(amount, f'Agie {kind} {subject_id}: {description}')
    return r

def parse_status(gateway, item):
    verification = gateway.verify_invoice(item['payment_hash'], item['amount'], item['invoice'])
    return verification

def default_loan(amount, purpose, merchant):
    return {'id':uid(),'merchant':merchant,'amount':amount,'purpose':purpose[:160],
            'rate':10,'status':'requested','repaid':0,'allocations':[],
            'created':now(),'mandate':False}

@api_view(['POST'])
def endpoint(request, action):
    # Transaction is kept for data consistency, but RPCs have their own settlement lifecycle.
    try:
        with transaction.atomic():
            # All API money writes and credential rotations use the same lock
            # order as workers. Existing Phase 3 anchor writes do not touch money.
            if action not in ('receipt','profile','dashboard','statement','balance','transfers','anchor'):
                outbox.lock_finance()
            result=run(request,action,request.data)
        return Response(result)
    except (ValueError, KeyError, TypeError, InvalidSignature, FiberUnavailable, CKBError, Record.DoesNotExist, FiberTransfer.DoesNotExist, ManagedPayment.DoesNotExist) as exc:
        return Response({'error':str(exc) if isinstance(exc,(ValueError,FiberUnavailable,CKBError)) else 'Invalid request'},status=400)
    except Exception:
        return Response({'error':'The service could not complete the request.'},status=503)

def run(req, action, body):
    if action=='register':
        require(body.get('role') in ('merchant','lender','customer') and str(body.get('name','')).strip(), 'Name and role required')
        return security.initialize({'id':uid(),'role':body['role'],'name':str(body['name']).strip()[:120],'created':now()})
    if action=='recover':
        return security.recover(body)
    if action=='profile':
        m=next((u for u in allof('user') if u['id']==body.get('id') and u['role']=='merchant'),None)
        require(m is not None,'Merchant not found')
        sales=[public_sale(s) for s in allof('sale') if s['merchant']==m['id']]
        return {'id':m['id'],'name':m['name'],**credit(m['id']),'sales':sales,
                'cash_count':sum(s['method']=='cash' for s in sales),
                'fiber_verified_count':sum(s['method']=='fiber' and bool(s.get('paid')) for s in sales)}
    if action in ('receipt','confirm'):
        sale=get(body['id'],'sale')
        if action=='receipt': return public_sale(sale)
        require(not sale.get('signature'),'Receipt already confirmed')
        # Managed purchase signatures are restricted to the paying workspace.
        # Existing public cash and externally paid receipt confirmation remains supported.
        job=ManagedPayment.objects.filter(kind='purchase',target_id=sale['id']).exclude(state__in=('failed','cancelled')).first()
        if job:
            customer=auth_user(req)
            require(customer['role']=='customer' and customer['id']==job.owner_id,'Only the managed paying customer may confirm this receipt')
            require(job.state=='settled','Managed payment is not fully verified')
        require(sale['method']=='cash' or sale.get('paid'),'Fiber settlement not verified')
        key_raw=base64.b64decode(body['key'],validate=True)
        sig=base64.b64decode(body['signature'],validate=True)
        require(len(sig)==64, 'Expected a 64-byte P-256 signature')
        public_key=serialization.load_der_public_key(key_raw)
        require(isinstance(public_key,ec.EllipticCurvePublicKey) and public_key.curve.name=='secp256r1','P-256 signature required')
        der_sig=utils.encode_dss_signature(int.from_bytes(sig[:32],'big'),int.from_bytes(sig[32:],'big'))
        public_key.verify(der_sig,sale['commitment'].encode(),ec.ECDSA(hashes.SHA256()))
        sale.update(key=body['key'],signature=body['signature'],confirmed_at=now())
        save('sale',sale)
        return public_sale(sale)

    user=auth_user(req)
    actor=user['id']
    if action == "demo_credit_status":
        return demo_credit.status(user)

    if action == "claim_demo_credit":
        return demo_credit.claim(
            user,
            body.get("code", ""),
        )
    
    if action=='recovery_setup':
        return security.rotate_recovery(actor)
    if action=='managed_balance':
        return managed.snapshot(user)
    if action=='customer_dashboard':
        require(user['role']=='customer','Customer workspace required')
        purchases=[]
        for saved in SavedPurchase.objects.filter(customer_id=actor).order_by('-created_at')[:100]:
            row=Record.objects.filter(pk=saved.sale_id,kind='sale').first()
            if row:
                purchases.append(public_sale(row.data))
        return {'user':{'id':actor,'name':user['name'],'role':'customer'},'purchases':purchases,**managed.snapshot(user)}
    if action=='save_purchase':
        return public_sale(managed.save_purchase(user,body['id']))
    if action=='managed_pay':
        job=managed.queue(user,'purchase',body['id'],body['amount'],body['payment_hash'],managed.payer_gateway(),FiberGateway())
        return managed.status_data(job)
    if action=='managed_fund':
        job=managed.queue(user,'loan_deposit',body['id'],body['amount'],body['payment_hash'],managed.payer_gateway(),FiberGateway())
        return managed.status_data(job)
    if action=='cancel_managed':
        return managed.status_data(managed.cancel(user,body['id']))
    if user['role']=='customer' and action!='dashboard':
        raise ValueError('Use the customer dashboard for this workspace')
    if action in ('balance','transfers'):
        from django.db.models import Sum
        role=user['role']
        key='available' if role=='merchant' else 'repayments'
        available=account_balance(role,actor,key)
        jobs=FiberTransfer.objects.filter(owner_id=actor)
        held=jobs.exclude(state__in=outbox.FINAL).aggregate(total=Sum('amount'))['total'] or 0
        sent=jobs.filter(state='settled').aggregate(total=Sum('amount'))['total'] or 0
        data={'available_shannons':str(available),'reserved_shannons':str(held),
              'sent_shannons':str(sent),'role':role,'enabled':outbox.enabled() and bool(outbox.FinancialMutex.objects.get(pk='fiber').node_pubkey) and not outbox.legacy_blockers(),
              'notice':'Verified internal testnet liabilities; network payouts require a fresh receiver invoice'}
        if role=='lender':
            data['retained_repayments_shannons']=str(available)
        if action=='balance':
            # Preserve pre-Phase4 numeric response; new funds UI uses exact strings.
            data['available_shannons']=available
            if role=='lender': data['retained_repayments_shannons']=available
        if action=='transfers':
            data['transfers']=[outbox.job_data(j) for j in jobs.order_by('-created_at')[:100]]
        return data
    if action=='withdraw':
        require(user['role'] in ('merchant','lender'),'Merchant or lender required')
        return outbox.job_data(outbox.request_withdrawal(user,body,FiberGateway()))
    if action=='cancel_transfer':
        return outbox.job_data(outbox.cancel_queued(actor,body['id']))
    if action=='loan_credit':
        return outbox.credit_loan(user,body,FiberGateway())
    if action=='loan_refund':
        return outbox.job_data(outbox.request_loan_transfer(user,body,FiberGateway(),refund=True))
    if action=='dashboard':
        own_sales=[public_sale(s) for s in allof('sale') if s['merchant']==actor]
        loans=[l for l in allof('loan') if l['merchant']==actor or l.get('lender')==actor or
               (user['role']=='lender' and l['status']=='requested')]
        merchants=[{'id':u['id'],'name':u['name'],**credit(u['id'])} for u in allof('user') if u['role']=='merchant']
        return {'user':{'id':actor,'name':user['name'],'role':user['role']},
                'sales':own_sales,'loans':loans,'merchants':merchants if user['role']=='lender' else [],
                'credit':credit(actor)}
    if action=='sale':
        require(user['role']=='merchant','Merchant required')
        require(body.get('method') in ('cash','fiber'),'Unknown payment method')
        description=str(body.get('description','')).strip()
        require(bool(description),'Description required')
        s={'id':uid(),'merchant':actor,'amount':positive(body['amount']),
           'description':description[:180],'method':body['method'],'created':now(),
           'payment_status':'not_applicable' if body['method']=='cash' else 'pending',
           'paid':False}
        s['commitment']=digest(s)
        return save('sale',s)
    if action=='checkout':
        # Trusted operator issues the invoice. The client's invoice is never payment evidence.
        require(user['role']=='merchant','Merchant required')
        s=get(body['id'],'sale')
        require(s['merchant']==actor and s['method']=='fiber', 'Fiber sale not owned by merchant')
        if s.get('invoice'): return public_sale(s)
        gateway=FiberGateway()
        outbox.check_bound_receive(gateway)
        detail=invoice_for(gateway, s['amount'], s['description'], 'sale', s['id'])
        outbox.check_bound_receive(gateway,detail['receiver_pubkey'])
        outbox.check_hash_unused(outbox.normalize_hash(detail['payment_hash']))
        s.update(**detail,payment_status='awaiting_settlement',payment_verification='receiver_rpc')
        return save('sale',s)
    if action=='invoice':
        # For merchants using their own browser node. It CANNOT be independently verified by
        # Agie's operator node, and must not be promoted to settled state on client assertion.
        require(user['role']=='merchant','Merchant required')
        s=get(body['id'],'sale')
        require(s['merchant']==actor and s['method']=='fiber' and not s.get('invoice'),'Invoice already attached or invalid sale')
        invoice=str(body.get('invoice','')).strip()
        require(invoice.startswith('fibt1') and len(invoice)>=30,'Expected a Fiber testnet invoice')
        require(not any(x.get('invoice')==invoice for x in allof('sale')),'Invoice already attached')
        s.update(invoice=invoice,receiver_pubkey=str(body.get('pubkey',''))[:130],
                 payment_status='unverified',payment_verification='browser_only')
        return save('sale',s)
    if action=='payment':
        s=get(body['id'],'sale')
        require(s['merchant']==actor,'Merchant required')
        if s['method']!='fiber': return {'verified':False,'message':'Cash sale; customer attestation only'}
        if s.get('paid'): return {'verified':True,'status':'Paid'}
        require(s.get('payment_verification')=='receiver_rpc',
                'Merchant browser invoice is not verifiable by Agie operator; use trusted checkout instead')
        gateway=FiberGateway()
        outbox.check_bound_receive(gateway,s.get('receiver_pubkey'))
        status=parse_status(gateway,s)
        s['payment_status']=status['status']
        if status['paid']:
            s.update(paid=True,settled_at=now())
            receive_sale(s)
            allocate_repayments(s)
        save('sale',s)
        return {'verified':bool(s.get('paid')),'status':s['payment_status'], 'sale':public_sale(s)}
    if action=='anchor':
        s=get(body['id'],'sale')
        require(s['merchant']==actor,'Merchant required')
        # Status only: never accept a browser-signed or externally supplied transaction.
        require(not body.get('signed_transaction') and not body.get('tx'),
                'Anchors are submitted and verified automatically by the private relayer')
        return anchor_details(s)
    if action=='loan':
        require(user['role']=='merchant','Merchant required')
        loan_amount=outbox.parse_amount(body['amount'])
        limit=credit(actor)['borrowing_limit']
        exposure=sum(max(0,l['amount']-l.get('repaid',0)) for l in allof('loan')
                     if l['merchant']==actor and l['status'] not in ('repaid','cancelled','rejected'))
        require(loan_amount+exposure<=limit and limit>0,'Loan above remaining verified Fiber sales eligibility limit')
        return save('loan',default_loan(loan_amount,str(body.get('purpose','')),actor))
    if action=='mandate':
        loan=get(body['id'],'loan')
        require(user['role']=='merchant' and loan['merchant']==actor,'Only borrower can authorize repayment')
        require(loan['status'] in ('approved','deposit_pending','deposit_verified'),'Loan must be approved and not disbursed')
        rate=int(body.get('rate',10))
        require(1<=rate<=30,'Repayment rate must be 1-30%')
        require(not loan.get('mandate') or loan.get('rate')==rate,'Repayment mandate cannot be changed once authorized')
        loan.update(mandate=True,rate=rate,mandate_at=now())
        return save('loan',loan)
    if action=='approve':
        loan=get(body['id'],'loan')
        require(user['role']=='lender' and loan['status']=='requested','Only a lender may approve requests')
        loan.update(lender=actor,status='approved')
        return save('loan',loan)
    if action=='funding_invoice':
        outbox.check_enabled();outbox.require_no_legacy()
        loan=get(body['id'],'loan')
        require(loan.get('lender')==actor and user['role']=='lender' and loan['status'] in ('approved','deposit_pending'),'Only approving lender can deposit')
        require(loan.get('mandate'),'Borrower must first authorize the repayment mandate')
        if loan.get('deposit_invoice'): return loan
        gateway=FiberGateway();operator=outbox.pinned_node(gateway)
        detail=invoice_for(gateway,loan['amount'],'Lender deposit','loan',loan['id'])
        outbox.check_hash_unused(outbox.normalize_hash(detail['payment_hash']))
        require(outbox.normalize_pubkey(detail['receiver_pubkey'])==operator,'Deposit receiver changed')
        loan.update(deposit_invoice=detail['invoice'],deposit_payment_hash=detail['payment_hash'],
                    deposit_node=operator,status='deposit_pending')
        return save('loan',loan)
    if action=='verify_deposit':
        row=outbox.loan_row(body['id']);loan=row.data
        require(loan.get('lender')==actor and loan['status'] in ('deposit_pending','deposit_verified'),'Deposit not pending for your loan')
        gateway=FiberGateway();operator=outbox.pinned_node(gateway)
        check=gateway.verify_invoice(loan['deposit_payment_hash'],loan['amount'],loan['deposit_invoice'])
        if check['paid']:
            outbox.record_deposit(row,gateway,check,operator)
        return {'paid':check['paid'],'status':check['status'],'loan':row.data}
    if action=='borrower_invoice':
        # Borrower explicitly authorizes recipient. The worker automatically
        # sends after the already verified deposit has been reserved.
        return outbox.job_data(outbox.request_loan_transfer(user,body,FiberGateway()))
    if action=='disburse':
        loan=get(body['id'],'loan')
        require(loan.get('lender')==actor,'Not your loan')
        raise ValueError('Manual sends disabled. Borrower queues a receiver invoice or chooses internal credit.')
    if action=='verify_disbursement':
        loan=get(body['id'],'loan')
        require(loan['merchant']==actor or loan.get('lender')==actor,'Not your loan')
        job=FiberTransfer.objects.filter(pk=loan.get('transfer_id'),kind='loan_disbursement').first()
        if job:
            return {'settled':job.state=='settled','status':job.state,'loan':loan}
        # Legacy pending payment is read-only; do not resend or rebook deposit.
        if loan.get('status')=='disbursement_pending' and loan.get('disbursement_hash'):
            detail=FiberGateway().verify_outgoing(loan['disbursement_hash'])
            if detail['settled']:
                loan.update(status='active',fundedAt=now())
                save('loan',loan)
            return {'settled':detail['settled'],'status':detail['status'],'loan':loan}
        return {'settled':loan.get('status') in ('active','repaid'),'status':loan['status'],'loan':loan}
    if action=='payout':
        raise ValueError('Use the balance-backed withdrawal endpoint, not the legacy per-sale payout.')
    if action=='verify_payout':
        s=get(body['id'],'sale')
        require(s['merchant']==actor and s.get('payout_hash'),'Merchant payout not pending')
        detail=FiberGateway().verify_outgoing(s['payout_hash'])
        if detail['settled']:
            s.update(payout_status='settled',payout_at=now())
            save('sale',s)
        return {'settled':detail['settled'],'status':detail['status'],'sale':public_sale(s)}
    if action=='statement':
        require(user['role']=='merchant','Merchant required')
        return {'sales':[public_sale(s) for s in allof('sale') if s['merchant']==actor],
                'loans':[l for l in allof('loan') if l['merchant']==actor],
                'credit':credit(actor)}
    raise ValueError('Unknown action')

def allocate_repayments(sale):
    """Deterministic, idempotent allocation from operator-collected sale proceeds.

    The operator retains the amount; payout of the remainder is a separate action.
    This is custodial testnet accounting, not an atomic on-chain smart contract split.
    """
    remaining_sale_proceeds = sale['amount']
    for loan in sorted(allof('loan'),key=lambda item:(item.get('fundedAt',''),item['id'])):
        if loan['merchant']!=sale['merchant'] or loan['status']!='active' or not loan.get('mandate'):
            continue
        if any(a['sale']==sale['id'] for a in loan['allocations']):
            continue
        remaining=loan['amount']-loan.get('repaid',0)
        due=min(remaining, sale['amount']*loan['rate']//100, remaining_sale_proceeds)
        if due<=0: continue
        remaining_sale_proceeds -= due
        retain_repayment(loan,sale,due)
        loan['allocations'].append({'sale':sale['id'],'due':due,'status':'retained','at':now()})
        loan['repaid']=loan.get('repaid',0)+due
        if loan['repaid']>=loan['amount']: loan['status']='repaid'
        save('loan',loan)

