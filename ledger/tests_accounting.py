from django.test import TestCase
from django.db.models import Sum
from .accounting import account_for, balance, receive_sale, retain_repayment, transfer
from .models import LedgerPosting


class LedgerAccountingTests(TestCase):
    def test_receiver_verified_sale_posts_exactly_once(self):
        sale = {'id':'sale1','merchant':'m1','method':'fiber','paid':True,
                'payment_verification':'receiver_rpc','amount':1000}
        self.assertTrue(receive_sale(sale))
        self.assertFalse(receive_sale(sale))
        self.assertEqual(balance('merchant','m1'),1000)
        self.assertEqual(LedgerPosting.objects.aggregate(total=Sum('delta'))['total'], 0)
        self.assertEqual(LedgerPosting.objects.count(), 2)

    def test_cash_sale_never_credited(self):
        with self.assertRaises(ValueError):
            receive_sale({'id':'s','merchant':'m1','method':'cash','paid':True,
                          'payment_verification':'receiver_rpc','amount':1000})
        self.assertEqual(balance('merchant','m1'),0)

    def test_repayment_is_a_transfer_not_lender_payout(self):
        sale = {'id':'sale2','merchant':'m1','method':'fiber','paid':True,
                'payment_verification':'receiver_rpc','amount':1000}
        receive_sale(sale)
        loan = {'id':'loan1','merchant':'m1','lender':'l1','mandate':True,'status':'active'}
        self.assertTrue(retain_repayment(loan,sale,100))
        self.assertFalse(retain_repayment(loan,sale,100))
        self.assertEqual(balance('merchant','m1'),900)
        self.assertEqual(balance('lender','l1','repayments'),100)
        self.assertEqual(LedgerPosting.objects.aggregate(total=Sum('delta'))['total'],0)

    def test_prevents_merchant_overdraft(self):
        merchant = account_for('merchant','m1','available')
        lender = account_for('lender','l1','repayments')
        with self.assertRaises(ValueError):
            transfer('overdraw',merchant,lender,1)
        self.assertEqual(LedgerPosting.objects.count(),0)
