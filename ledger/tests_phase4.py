"""Mocked FNN RPCs only; no test sends funds to a live network."""
from datetime import timedelta
from unittest.mock import patch
from django.test import TestCase, override_settings
from django.utils import timezone
from django.db import transaction
from django.db.models import Sum
from rest_framework.test import APIClient
from .models import Record, FiberTransfer, FinancialMutex, LoanDeposit, LedgerPosting
from .accounting import account_for, receive_sale, balance, transfer
from . import fiber_outbox as outbox
from .fiber_service import FiberGateway, FiberRPCError, FiberUnavailable

NODE='02'+'a'*64
PAYEE='03'+'b'*64
HASH='0x'+'c'*64
DEPOSIT='0x'+'d'*64
INVOICE='fibt1000000001abc'
AMOUNT=100000000

class FakeFiber(FiberGateway):
    def __init__(self):
        self.node=NODE;self.payee=PAYEE;self.amount=AMOUNT;self.hash=HASH
        self.currency='Fibt';self.udt=False;self.expired=False
        self.session=None;self.sent=0;self.timeout=False;self.last=None
        self.deposit_paid=True;self.dry_run_failure=False
    def pubkey(self): return self.node
    def verify_invoice(self,payment_hash,expected_amount,expected_address):
        assert payment_hash==DEPOSIT
        return {'paid':self.deposit_paid,'status':'Paid' if self.deposit_paid else 'Open'}
    def call(self,method,params):
        if method=='parse_invoice':
            assert params==[{'invoice':params[0]['invoice']}]
            attrs=[{'payee_public_key':self.payee},{'expiry_time':'0xe10'}]
            if self.udt: attrs.append({'udt_script':{}})
            return {'invoice':{'amount':hex(self.amount),'currency':self.currency,'signature':'signed',
                'data':{'timestamp':hex(int((timezone.now()-timedelta(hours=2) if self.expired else timezone.now()).timestamp()*1000)),
                        'payment_hash':self.hash,'attrs':attrs}}}
        if method=='get_payment':
            assert params==[{'payment_hash':self.hash}]
            if self.session is None:
                raise FiberRPCError(method,{'code':-32000,'message':'Invalid parameter: Payment session not found: '+self.hash})
            return self.session
        if method=='send_payment':
            if params[0].get('dry_run'):
                if self.dry_run_failure:raise FiberRPCError(method,{'code':-32000,'message':'No route'})
                return {'payment_hash':self.hash,'fee':'0x1','status':'Created'}
            self.sent+=1;self.last=params[0]
            self.session={'payment_hash':self.hash,'status':'Inflight',
                          'created_at':hex(int(timezone.now().timestamp()*1000)),'fee':'0x1'}
            if self.timeout: raise FiberUnavailable('simulated ambiguous timeout')
            return self.session
        raise AssertionError(method)

@patch.dict('os.environ',{'AGIE_FIBER_TRANSFERS_ENABLED':'1','AGIE_FIBER_OPERATOR_PUBKEY':NODE})
class TransferTests(TestCase):
    def setUp(self):
        FinancialMutex.objects.filter(pk='fiber').update(node_pubkey=NODE)
        self.g=FakeFiber()
        self.m={'id':'merchant','role':'merchant','name':'Shop','token':'merchant-token'}
        self.l={'id':'lender','role':'lender','name':'Lend','token':'lender-token'}
        for u in (self.m,self.l):
            Record.objects.create(pk=u['id'],kind='user',data=u)
        receive_sale({'id':'sale1','merchant':'merchant','method':'fiber','paid':True,'payment_verification':'receiver_rpc','amount':AMOUNT*2})
        self.client=APIClient()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer merchant-token')
    def reserve(self,actor=None):
        with transaction.atomic():
            outbox.lock_finance()
            return outbox.request_withdrawal(actor or self.m,{'amount':str(AMOUNT),'invoice':INVOICE},self.g)
    def state(self,job):
        job.refresh_from_db();return job.state
    def assert_balanced(self):
        self.assertEqual(LedgerPosting.objects.aggregate(n=Sum('delta'))['n'],0)
    def loan(self,mandate=True):
        data={'id':'loan1','merchant':'merchant','lender':'lender','amount':AMOUNT,'status':'deposit_pending',
              'mandate':mandate,'rate':10,'allocations':[],'repaid':0,'deposit_payment_hash':DEPOSIT,
              'deposit_invoice':'fibt1000000001deposit','deposit_node':NODE}
        Record.objects.create(pk='loan1',kind='loan',data=data)
        with transaction.atomic():
            outbox.lock_finance()
            outbox.record_deposit(outbox.loan_row('loan1'),self.g,{'paid':True},NODE)
        return data
    def test_withdraw_reserves_once_and_api_never_sends(self):
        with patch('ledger.views.FiberGateway',return_value=self.g):
            a=self.client.post('/api/withdraw/',{'amount':str(AMOUNT),'invoice':INVOICE},format='json')
            b=self.client.post('/api/withdraw/',{'amount':str(AMOUNT),'invoice':INVOICE},format='json')
        self.assertEqual(a.status_code,200,a.data)
        self.assertEqual(a.data['id'],b.data['id'])
        self.assertEqual(balance('merchant','merchant'),AMOUNT)
        self.assertEqual(FiberTransfer.objects.count(),1)
        self.assertEqual(self.g.sent,0)
        self.assert_balanced()
    def test_duplicate_invoice_other_owner_rejected(self):
        self.reserve()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer lender-token')
        with patch('ledger.views.FiberGateway',return_value=self.g):
            r=self.client.post('/api/withdraw/',{'amount':str(AMOUNT),'invoice':INVOICE},format='json')
        self.assertEqual(r.status_code,400)
        self.assertEqual(FiberTransfer.objects.count(),1)
    def test_overdraft_and_bad_amount(self):
        self.g.amount=AMOUNT*3
        with self.assertRaises(ValueError):
            with transaction.atomic():
                outbox.lock_finance();outbox.request_withdrawal(self.m,{'amount':str(AMOUNT*3),'invoice':INVOICE},self.g)
        for v in (True,1.1,'1e8','-1','0'):
            with self.assertRaises(ValueError): outbox.parse_amount(v)
        self.assertEqual(balance('merchant','merchant'),AMOUNT*2)
        self.assertEqual(FiberTransfer.objects.count(),0)
    def test_invoice_rejections(self):
        for attr,value in [('amount',1),('payee',NODE),('currency','Fibb'),('udt',True),('expired',True),('node','03'+'9'*64)]:
            g=FakeFiber();setattr(g,attr,value)
            with self.assertRaises((ValueError,FiberUnavailable)):
                with transaction.atomic():
                    outbox.lock_finance();outbox.request_withdrawal(self.m,{'amount':AMOUNT,'invoice':INVOICE},g)
        self.assertEqual(FiberTransfer.objects.count(),0)
        self.assertEqual(balance('merchant','merchant'),AMOUNT*2)
    def test_dispatch_and_independent_success(self):
        j=self.reserve()
        outbox.dispatch_one(self.g)
        self.assertEqual(self.state(j),'pending')
        self.assertEqual(self.g.sent,1)
        self.assertEqual(self.g.last['amount'],hex(AMOUNT))
        self.assertEqual(self.g.last['payment_hash'],HASH)
        self.assertEqual(self.g.last['max_fee_amount'],hex(j.max_fee))
        self.assertFalse(self.g.last['allow_self_payment'])
        outbox.reconcile_one(j.pk,self.g)
        self.assertEqual(self.state(j),'pending')
        outbox.dispatch_one(self.g)
        self.assertEqual(self.g.sent,1)
        self.g.session['status']='Success'
        outbox.reconcile_one(j.pk,self.g);outbox.reconcile_one(j.pk,self.g)
        self.assertEqual(self.state(j),'settled')
        self.assertEqual(balance('merchant','merchant'),AMOUNT)
        self.assertEqual(balance('merchant',j.pk,'reserved'),0)
        self.assert_balanced()
    def test_ambiguous_timeout_never_resends_or_releases(self):
        j=self.reserve();self.g.timeout=True
        outbox.dispatch_one(self.g)
        self.assertEqual(self.state(j),'unknown')
        self.g.session=None
        outbox.reconcile_one(j.pk,self.g)
        outbox.dispatch_one(self.g)
        self.assertEqual(self.g.sent,1)
        self.assertEqual(balance('merchant',j.pk,'reserved'),AMOUNT)
        self.assertEqual(self.state(j),'unknown')
        self.g.session={'payment_hash':HASH,'created_at':hex(int(timezone.now().timestamp()*1000)),'fee':'0x2','status':'Success'}
        outbox.reconcile_one(j.pk,self.g)
        self.assertEqual(self.state(j),'settled')
    def test_failed_releases_once(self):
        j=self.reserve();outbox.dispatch_one(self.g)
        self.g.session['status']='Failed'
        outbox.reconcile_one(j.pk,self.g);outbox.reconcile_one(j.pk,self.g)
        self.assertEqual(self.state(j),'failed')
        self.assertEqual(balance('merchant','merchant'),AMOUNT*2)
        self.assertEqual(self.reserve().pk,j.pk)  # same invoice never sends again
        self.assert_balanced()
    def test_existing_node_session_cancels_without_send(self):
        j=self.reserve()
        self.g.session={'payment_hash':HASH,'status':'Success'}
        outbox.dispatch_one(self.g)
        self.assertEqual(self.state(j),'cancelled')
        self.assertEqual(self.g.sent,0)
        self.assertEqual(balance('merchant','merchant'),AMOUNT*2)
    def test_failed_route_preview_leaves_queued_and_cancellable(self):
        j=self.reserve();self.g.dry_run_failure=True
        with self.assertRaises(FiberRPCError):outbox.dispatch_one(self.g)
        self.assertEqual(self.state(j),'queued')
        self.assertEqual(self.g.sent,0)

    def test_no_generic_rpc_error_as_absent_session(self):
        j=self.reserve()
        with patch.object(self.g,'call',side_effect=FiberRPCError('get_payment',{'code':-32000,'message':'different error'})):
            with self.assertRaises(FiberRPCError): outbox.dispatch_one(self.g)
        self.assertEqual(self.state(j),'queued')
        self.assertEqual(self.g.sent,0)
    def test_cancel_only_owner_and_queued(self):
        j=self.reserve()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer lender-token')
        self.assertEqual(self.client.post('/api/cancel_transfer/',{'id':j.pk},format='json').status_code,400)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer merchant-token')
        self.assertEqual(self.client.post('/api/cancel_transfer/',{'id':j.pk},format='json').status_code,200)
        self.assertEqual(self.state(j),'cancelled')
        self.assertEqual(balance('merchant','merchant'),AMOUNT*2)
    def test_legacy_marker_blocks_new_transfers(self):
        Record.objects.create(pk='old',kind='sale',data={'id':'old','payout_hash':'0x'+'f'*64})
        with self.assertRaises(ValueError): self.reserve()
    def test_kill_switch_blocks_send(self):
        j=self.reserve()
        with patch.dict('os.environ',{'AGIE_FIBER_TRANSFERS_ENABLED':'0'}):
            with self.assertRaises(ValueError): outbox.dispatch_one(self.g)
        self.assertEqual(self.state(j),'queued')
        self.assertEqual(self.g.sent,0)
    def test_walletless_credit_and_repayment_withdrawal(self):
        self.loan()
        with patch('ledger.views.FiberGateway',return_value=self.g):
            a=self.client.post('/api/loan_credit/',{'id':'loan1'},format='json')
            b=self.client.post('/api/loan_credit/',{'id':'loan1'},format='json')
        self.assertEqual(a.status_code,200,a.data)
        self.assertEqual(b.data['status'],'active')
        self.assertEqual(a.data['disbursement_mode'],'internal')
        self.assertEqual(balance('merchant','merchant'),AMOUNT*3)
        self.assertEqual(self.g.sent,0)
        # Existing Phase2 retention is still a ledger allocation, not a payout.
        from .views import allocate_repayments
        sale={'id':'future','merchant':'merchant','method':'fiber','paid':True,'payment_verification':'receiver_rpc','amount':AMOUNT}
        with transaction.atomic():
            outbox.lock_finance();receive_sale(sale);allocate_repayments(sale)
        self.assertEqual(balance('lender','lender','repayments'),AMOUNT//10)
        self.g.amount=AMOUNT//10
        with transaction.atomic():
            outbox.lock_finance();j=outbox.request_withdrawal(self.l,{'amount':str(AMOUNT//10),'invoice':INVOICE},self.g)
        self.assertEqual(j.kind,'lender_repayment')
        outbox.dispatch_one(self.g);self.g.session['status']='Success';outbox.reconcile_one(j.pk,self.g)
        self.assertEqual(self.state(j),'settled')
        self.assertEqual(balance('lender','lender','repayments'),0)
        self.assert_balanced()
    def test_deposit_disbursement_only_activates_after_success(self):
        self.loan()
        with patch('ledger.views.FiberGateway',return_value=self.g):
            resp=self.client.post('/api/borrower_invoice/',{'id':'loan1','invoice':INVOICE},format='json')
        self.assertEqual(resp.status_code,200,resp.data)
        job=FiberTransfer.objects.get(pk=resp.data['id'])
        self.assertEqual(Record.objects.get(pk='loan1').data['status'],'disbursement_queued')
        self.assertEqual(self.g.sent,0)
        outbox.dispatch_one(self.g);self.g.session['status']='Success';outbox.reconcile_one(job.pk,self.g)
        self.assertEqual(Record.objects.get(pk='loan1').data['status'],'active')
        self.assertEqual(balance('lender','loan1','deposits'),0)
        self.assert_balanced()
    def test_unused_deposit_refund_is_not_loan_activation(self):
        self.loan()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer lender-token')
        with patch('ledger.views.FiberGateway',return_value=self.g):
            resp=self.client.post('/api/loan_refund/',{'id':'loan1','invoice':INVOICE},format='json')
        self.assertEqual(resp.status_code,200,resp.data)
        j=FiberTransfer.objects.get(pk=resp.data['id'])
        outbox.dispatch_one(self.g);self.g.session['status']='Success';outbox.reconcile_one(j.pk,self.g)
        self.assertEqual(Record.objects.get(pk='loan1').data['status'],'cancelled')
        self.assertEqual(self.state(j),'settled')
    def test_deposit_idempotence(self):
        self.loan()
        with transaction.atomic():
            outbox.lock_finance()
            self.assertTrue(outbox.record_deposit(outbox.loan_row('loan1'),self.g,{'paid':True},NODE))
        self.assertEqual(LoanDeposit.objects.count(),1)
        self.assertEqual(balance('lender','loan1','deposits'),AMOUNT)
    def test_wrong_node_cannot_send(self):
        j=self.reserve();self.g.node='03'+'9'*64
        with self.assertRaises(FiberUnavailable):outbox.dispatch_one(self.g)
        self.assertEqual(self.state(j),'queued')
        self.assertEqual(self.g.sent,0)

class RecoveryTests(TestCase):
    def test_new_workspace_and_recovery_rotates_both_secrets(self):
        c=APIClient()
        a=c.post('/api/register/',{'name':'Agie Shop','role':'merchant'},format='json')
        self.assertEqual(a.status_code,200,a.data)
        original=a.data
        row=Record.objects.get(pk=original['id'])
        self.assertNotIn('token',row.data)
        self.assertNotIn('recovery_code',row.data)
        self.assertNotEqual(row.data['recovery_hash'],original['recovery_code'])
        b=c.post('/api/recover/',{'id':original['id'],'recovery_code':original['recovery_code']},format='json')
        self.assertEqual(b.status_code,200,b.data)
        self.assertNotEqual(b.data['token'],original['token'])
        self.assertNotEqual(b.data['recovery_code'],original['recovery_code'])
        self.assertEqual(c.post('/api/recover/',{'id':original['id'],'recovery_code':original['recovery_code']},format='json').status_code,400)
        c.credentials(HTTP_AUTHORIZATION='Bearer '+original['token'])
        self.assertEqual(c.post('/api/dashboard/',{},format='json').status_code,400)
        c.credentials(HTTP_AUTHORIZATION='Bearer '+b.data['token'])
        self.assertEqual(c.post('/api/dashboard/',{},format='json').status_code,200)
    def test_legacy_user_can_setup_recovery(self):
        c=APIClient();Record.objects.create(pk='old',kind='user',data={'id':'old','name':'Old','role':'merchant','token':'old-token'})
        c.credentials(HTTP_AUTHORIZATION='Bearer old-token')
        a=c.post('/api/recovery_setup/',{},format='json')
        self.assertEqual(a.status_code,200,a.data)
        self.assertEqual(a.data['id'],'old')
        b=c.post('/api/recover/',{'id':'old','recovery_code':a.data['recovery_code']},format='json')
        self.assertEqual(b.status_code,200,b.data)
        self.assertNotIn('token',Record.objects.get(pk='old').data)

# Real row-lock regression test: runs on the user's PostgreSQL test DB only.
from django.test import TransactionTestCase
from django.db import connection, connections, close_old_connections
from unittest import skipUnless
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

@skipUnless(connection.vendor=='postgresql','PostgreSQL row-lock test')
@patch.dict('os.environ',{'AGIE_FIBER_TRANSFERS_ENABLED':'1','AGIE_FIBER_OPERATOR_PUBKEY':NODE})
class PostgreSQLConcurrencyTests(TransactionTestCase):
    def _post_teardown(self):
        super()._post_teardown()
        # Django flush deletes migration seed data; restore it for --keepdb.
        FinancialMutex.objects.get_or_create(pk='fiber')

    def setUp(self):
        FinancialMutex.objects.update_or_create(pk='fiber',defaults={'node_pubkey':NODE})
        receive_sale({'id':'concurrency','merchant':'merchant','method':'fiber','paid':True,'payment_verification':'receiver_rpc','amount':AMOUNT})
    def test_two_concurrent_withdrawals_cannot_overdraw(self):
        barrier=Barrier(2)
        def submit(i):
            close_old_connections()
            try:
                g=FakeFiber();g.hash='0x'+str(i)*64
                barrier.wait(timeout=10)
                with transaction.atomic():
                    outbox.lock_finance()
                    outbox.request_withdrawal({'id':'merchant','role':'merchant'},
                        {'amount':AMOUNT,'invoice':INVOICE+str(i)},g)
                return True
            except ValueError:return False
            finally:connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(submit,[1,2]))
        self.assertEqual(sorted(results),[False,True])
        self.assertEqual(balance('merchant','merchant'),0)
        self.assertEqual(FiberTransfer.objects.count(),1)
