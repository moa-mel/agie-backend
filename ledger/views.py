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

from .models import Record
from .accounting import receive_sale, retain_repayment, balance as account_balance
from .fiber_service import FiberGateway, FiberUnavailable
from .ckb_service import CKBError, receipt_commitment, verify_commitment, broadcast_signed_transaction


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
    return {key:value for key,value in s.items() if key not in ('key','token')}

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
    bearer = req.headers.get('Authorization', '')
    token = bearer[7:] if bearer.startswith('Bearer ') else ''
    require(bool(token), 'Authentication required')
    user = next((u for u in allof('user') if secrets.compare_digest(u.get('token',''),token)),None)
    require(user is not None,'Invalid token')
    return user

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
            result=run(request,action,request.data)
        return Response(result)
    except (ValueError, KeyError, TypeError, InvalidSignature, FiberUnavailable, CKBError, Record.DoesNotExist) as exc:
        return Response({'error':str(exc)},status=400)
    except Exception as exc:
        if os.getenv('DEBUG','1')=='1':
            return Response({'error':f'Unsuccessful request: {exc}'},status=503)
        return Response({'error':'The service could not complete the request.'},status=503)

def run(req, action, body):
    if action=='register':
        require(body.get('role') in ('merchant','lender') and str(body.get('name','')).strip(), 'Name and role required')
        return save('user',{'id':uid(),'role':body['role'],'name':str(body['name']).strip()[:120],
                            'token':secrets.token_hex(32),'created':now()})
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
    if action=='balance':
        if user['role']=='merchant':
            return {'available_shannons':account_balance('merchant',actor,'available'),
                    'notice':'Internal testnet liability, not a withdrawable wallet balance'}
        return {'retained_repayments_shannons':account_balance('lender',actor,'repayments'),
                'notice':'Internal retained allocations only; no real payout made'}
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
        detail=invoice_for(FiberGateway(), s['amount'], s['description'], 'sale', s['id'])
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
        status=parse_status(FiberGateway(),s)
        s['payment_status']=status['status']
        if status['paid']:
            s.update(paid=True,settled_at=now())
            receive_sale(s)
            allocate_repayments(s)
        save('sale',s)
        return {'verified':bool(s.get('paid')),'status':s['payment_status'], 'sale':public_sale(s)}
    if action=='anchor':
        s=get(body['id'],'sale')
        require(s['merchant']==actor and s.get('signature'),'Merchant and confirmed receipt required')
        commitment=receipt_commitment(s)
        if body.get('signed_transaction'):
            tx_hash=broadcast_signed_transaction(body['signed_transaction'])
            s['anchor_pending']=tx_hash
            save('sale',s)
            return {'commitment':commitment,'pending_transaction':tx_hash}
        tx_hash=body.get('tx') or s.get('anchor_pending')
        if not tx_hash: return {'commitment':commitment,'message':'Sign a CKB tx with this exact outputs_data in your CKB wallet.'}
        verify_commitment(tx_hash,commitment)
        s['anchor']=tx_hash
        save('sale',s)
        return {'commitment':commitment,'verified':True,'transaction':tx_hash}
    if action=='loan':
        require(user['role']=='merchant','Merchant required')
        loan_amount=positive(body['amount'])
        limit=credit(actor)['borrowing_limit']
        require(loan_amount<=limit and limit>0,'Loan above verified Fiber sales eligibility limit')
        return save('loan',default_loan(loan_amount,str(body.get('purpose','')),actor))
    if action=='mandate':
        loan=get(body['id'],'loan')
        require(user['role']=='merchant' and loan['merchant']==actor,'Only borrower can authorize repayment')
        require(loan['status'] in ('approved','funded','active'),'Loan must be approved first')
        rate=int(body.get('rate',10))
        require(1<=rate<=30,'Repayment rate must be 1-30%')
        loan.update(mandate=True,rate=rate,mandate_at=now())
        return save('loan',loan)
    if action=='approve':
        loan=get(body['id'],'loan')
        require(user['role']=='lender' and loan['status']=='requested','Only a lender may approve requests')
        loan.update(lender=actor,status='approved')
        return save('loan',loan)
    if action=='funding_invoice':
        # Lender pays into testnet clearing wallet; this is custodial testnet functionality.
        loan=get(body['id'],'loan')
        require(loan.get('lender')==actor and loan['status'] in ('approved','deposit_pending'),'Only approving lender can deposit')
        if loan.get('deposit_invoice'): return loan
        detail=invoice_for(FiberGateway(),loan['amount'],'Lender deposit','loan',loan['id'])
        loan.update(deposit_invoice=detail['invoice'],deposit_payment_hash=detail['payment_hash'],
                    status='deposit_pending')
        return save('loan',loan)
    if action=='verify_deposit':
        loan=get(body['id'],'loan')
        require(loan.get('lender')==actor and loan['status']=='deposit_pending','Deposit not pending for your loan')
        check=FiberGateway().verify_invoice(loan['deposit_payment_hash'],loan['amount'],loan['deposit_invoice'])
        if check['paid']:
            loan.update(status='deposit_verified',deposit_verified_at=now())
            save('loan',loan)
        return {'paid':check['paid'],'status':check['status'],'loan':loan}
    if action=='borrower_invoice':
        loan=get(body['id'],'loan')
        require(user['role']=='merchant' and loan['merchant']==actor and loan['status']=='deposit_verified',
                'Only the borrower may register a receiving invoice for a verified deposit')
        require(not loan.get('borrower_invoice'), 'A borrower receiving invoice is already registered')
        invoice=str(body.get('invoice','')).strip()
        require(invoice.startswith('fibt1'), 'Testnet invoice required')
        gateway=FiberGateway()
        parsed=gateway.call('parse_invoice',[invoice])
        parsed=parsed.get('invoice',parsed)
        require(gateway.normalized_amount(parsed['amount'])==loan['amount'], 'Borrower invoice amount mismatch')
        # Payee must not be the operator itself (self-payment is unsupported).
        attrs=parsed.get('data',{}).get('attrs',[])
        payees=[a.get('payee_public_key','') for a in attrs if isinstance(a,dict)]
        require(not any(pk.lstrip('0x')==gateway.pubkey().lstrip('0x') for pk in payees),
                'Borrower must use a different receiving Fiber wallet')
        loan['borrower_invoice']=invoice
        return save('loan',loan)
    if action=='disburse':
        # Lender initiates approved deposit-funded payout to borrower's invoice.
        loan=get(body['id'],'loan')
        require(loan.get('lender')==actor and loan['status']=='deposit_verified', 'Verified deposit required')
        require(loan.get('mandate'),'Borrower must approve repayment mandate before funding')
        invoice=loan.get('borrower_invoice','')
        require(invoice and invoice==str(body.get('invoice','')).strip(),'Must use borrower-registered invoice')
        # Parse invoice at trusted operator node and verify exact amount.
        parsed=FiberGateway().call('parse_invoice',[invoice])
        parsed=parsed.get('invoice',parsed)
        require(FiberGateway.normalized_amount(parsed['amount'])==loan['amount'],'Disbursement amount mismatch')
        result=FiberGateway().send_invoice(invoice)
        loan.update(status='disbursement_pending',disbursement_invoice=invoice,
                    disbursement_hash=result['payment_hash'])
        return save('loan',loan)
    if action=='verify_disbursement':
        loan=get(body['id'],'loan')
        require(loan['merchant']==actor or loan.get('lender')==actor,'Not your loan')
        require(loan['status']=='disbursement_pending','No disbursement pending')
        detail=FiberGateway().verify_outgoing(loan['disbursement_hash'])
        if detail['settled']:
            loan.update(status='active',fundedAt=now())
            save('loan',loan)
        return {'settled':detail['settled'],'status':detail['status'],'loan':loan}
    if action=='payout':
        # Disabled until an idempotent, authorized withdrawal ledger is implemented.
        # Calling send_payment under DB transaction risks duplicate external sends.
        raise ValueError('Legacy invoice-based payouts are disabled in ledger migration mode; withdrawals need a dedicated safe processor')
        # Operator received sales funds. For any mandated active loan, a percentage is
        # retained for repayment; the balance can be paid to the merchant invoice.
        s=get(body['id'],'sale')
        require(s['merchant']==actor and s.get('paid') and s.get('payment_verification')=='receiver_rpc',
                'Only trusted settled operator receipts may be paid out')
        require(not s.get('payout_hash'),'Sale already has an outgoing payout')
        amount=s['amount']-sum(a['due'] for l in allof('loan') for a in l.get('allocations',[]) if a['sale']==s['id'])
        require(amount>0,'No payout remainder')
        invoice=str(body.get('invoice','')).strip()
        require(invoice.startswith('fibt1'),'Provide an invoice from your merchant wallet')
        parsed=FiberGateway().call('parse_invoice',[invoice])
        parsed=parsed.get('invoice',parsed)
        require(FiberGateway.normalized_amount(parsed['amount'])==amount,'Payout invoice must equal net amount')
        result=FiberGateway().send_invoice(invoice)
        s.update(payout_hash=result['payment_hash'],payout_invoice=invoice,payout_status='pending')
        return save('sale',s)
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
