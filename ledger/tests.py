from unittest.mock import patch
from django.test import TestCase
from rest_framework.test import APIClient
from .views import save, credit
from .fiber_service import FiberGateway

class TrustAndPermissionsTests(TestCase):
    def setUp(self):
        self.client=APIClient()
        save('user',{'id':'merchant','name':'Ada','role':'merchant','token':'merchant-token'})
        save('user',{'id':'lender','name':'Lender','role':'lender','token':'lender-token'})
        self.client.credentials(HTTP_AUTHORIZATION='Bearer merchant-token')

    def test_unconfirmed_cash_receipt_cannot_increase_borrowing_limit(self):
        r=self.client.post('/api/sale/',{'amount':100000000,'description':'Groceries','method':'cash'},format='json')
        self.assertEqual(r.status_code,200)
        self.assertEqual(credit('merchant')['borrowing_limit'],0)

    def test_merchant_cannot_approve_loan(self):
        save('loan',{'id':'loan','merchant':'merchant','amount':100000000,'purpose':'Restock',
                     'rate':10,'status':'requested','repaid':0,'allocations':[]})
        r=self.client.post('/api/approve/',{'id':'loan'},format='json')
        self.assertEqual(r.status_code,400)

    @patch.object(FiberGateway,'create_invoice')
    def test_operator_checkout_invoice_not_initially_paid(self,mock_invoice):
        mock_invoice.return_value={'invoice':'fibt1fake','payment_hash':'0x'+'a'*64,'receiver_pubkey':'02'+'f'*64}
        s=self.client.post('/api/sale/',{'amount':100000000,'description':'Goods','method':'fiber'},format='json').data
        r=self.client.post('/api/checkout/',{'id':s['id']},format='json')
        self.assertEqual(r.status_code,200)
        self.assertFalse(r.data['paid'])

    @patch.object(FiberGateway,'verify_invoice')
    @patch.object(FiberGateway,'create_invoice')
    def test_receiver_paid_sale_changes_eligibility(self,mock_create,mock_verify):
        mock_create.return_value={'invoice':'fibt1fake','payment_hash':'0x'+'a'*64,'receiver_pubkey':'02'+'f'*64}
        mock_verify.return_value={'paid':True,'status':'Paid'}
        s=self.client.post('/api/sale/',{'amount':300000000,'description':'Goods','method':'fiber'},format='json').data
        self.client.post('/api/checkout/',{'id':s['id']},format='json')
        r=self.client.post('/api/payment/',{'id':s['id']},format='json')
        self.assertTrue(r.data['verified'])
        self.assertEqual(credit('merchant')['borrowing_limit'],100000000)

    def test_browser_payment_cannot_be_self_certified(self):
        s=self.client.post('/api/sale/',{'amount':100000000,'description':'Goods','method':'fiber'},format='json').data
        self.client.post('/api/invoice/',{'id':s['id'],'invoice':'fibt1'+'x'*35},format='json')
        r=self.client.post('/api/payment/',{'id':s['id']},format='json')
        self.assertEqual(r.status_code,400)
