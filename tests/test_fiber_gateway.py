"""Tests that run without Django, funds, or network access."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ledger.fiber_service import FiberGateway, FiberUnavailable

class FakeFiber(FiberGateway):
    def __init__(self):
        super().__init__(url='http://127.0.0.1:8227')
        self.status='Open'
        self.actual='0x5f5e100'
    def call(self, method, params):
        if method=='new_invoice':
            return {'invoice_address':'fibt1test-invoice','invoice':{'amount':params[0]['amount'], 'data':{'payment_hash':'0x'+'a'*64}}}
        if method=='node_info': return {'pubkey':'02'+'a'*64}
        if method=='get_invoice':
            return {'invoice_address':'fibt1test-invoice', 'invoice':{'amount':self.actual,'data':{'payment_hash':'0x'+'a'*64}},'status':self.status}
        if method=='send_payment': return {'payment_hash':'0x'+'b'*64,'status':'Inflight'}
        if method=='get_payment': return {'payment_hash':params[0]['payment_hash'],'status':self.status}
        raise AssertionError(f'Unexpected method: {method}')

class FiberSettlementTests(unittest.TestCase):
    def setUp(self): self.fiber=FakeFiber()
    def test_create_invoice_binds_amount_and_hash(self):
        inv=self.fiber.create_invoice(100000000,'Shop goods')
        self.assertEqual(inv['payment_hash'],'0x'+'a'*64)
        self.assertEqual(inv['invoice'],'fibt1test-invoice')
    def test_invoice_open_is_not_verified(self):
        result=self.fiber.verify_invoice('0x'+'a'*64,100000000,'fibt1test-invoice')
        self.assertFalse(result['paid'])
    def test_invoice_paid_is_verified(self):
        self.fiber.status='Paid'
        self.assertTrue(self.fiber.verify_invoice('0x'+'a'*64,100000000,'fibt1test-invoice')['paid'])
    def test_invoice_amount_mismatch_rejected(self):
        self.fiber.actual='0x1'
        with self.assertRaises(FiberUnavailable):
            self.fiber.verify_invoice('0x'+'a'*64,100000000,'fibt1test-invoice')
    def test_invoice_address_mismatch_rejected(self):
        with self.assertRaises(FiberUnavailable):
            self.fiber.verify_invoice('0x'+'a'*64,100000000,'fibt1different')
    def test_wrong_hash_rejected(self):
        with self.assertRaises(FiberUnavailable):
            self.fiber.verify_invoice('0x'+'b'*64,100000000,'fibt1test-invoice')
    def test_outgoing_requires_success_status(self):
        self.fiber.status='Inflight'
        self.assertFalse(self.fiber.verify_outgoing('0x'+'b'*64)['settled'])
        self.fiber.status='Success'
        self.assertTrue(self.fiber.verify_outgoing('0x'+'b'*64)['settled'])

if __name__=='__main__': unittest.main()
