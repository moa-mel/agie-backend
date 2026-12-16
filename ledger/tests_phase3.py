from unittest.mock import patch
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient
from .views import save, credit
from .models import Record
from .receipt_anchors import anchor_status
from .ckb_service import receipt_commitment

HASH='0x'+'a'*64

def sale(id='sale-1', **kw):
    return {'id':id,'merchant':'merchant','amount':100000000,'description':'Goods',
            'method':'cash','created':'2026-01-01','commitment':'sale-digest',
            'key':'customer','signature':'signature',**kw}

class AutomaticAnchorsTests(TestCase):
    def setUp(self):
        save('user',{'id':'merchant','name':'Merchant','role':'merchant','token':'merchant-token'})
        self.client=APIClient()
        self.client.credentials(HTTP_AUTHORIZATION='Bearer merchant-token')

    def state(self,id='sale-1'):
        return Record.objects.get(pk=id).data

    @patch('ledger.management.commands.submit_ckb_anchors.submit_receipt_anchor',return_value=HASH)
    def test_only_eligible_receipts_submit_and_retries_skip_pending(self,mock):
        s=sale();save('sale',s)
        save('sale',sale('unsigned',signature=''))
        save('sale',sale('unpaid',method='fiber',paid=False,payment_verification='receiver_rpc'))
        save('sale',sale('browser',method='fiber',paid=True,payment_verification='browser_only'))
        call_command('submit_ckb_anchors')
        call_command('submit_ckb_anchors')
        mock.assert_called_once_with(s['id'],receipt_commitment(s))
        self.assertEqual(self.state()['anchor_pending'],HASH)
        self.assertEqual(credit('merchant')['count'],0)

    @patch('ledger.management.commands.check_ckb_anchors.rpc')
    def test_committed_exact_data_only_counts(self,rpc):
        s=sale(anchor_pending=HASH);save('sale',s)
        rpc.return_value={'tx_status':{'status':'pending'}}
        call_command('check_ckb_anchors')
        self.assertNotIn('anchor',self.state())
        rpc.return_value={'tx_status':{'status':'committed'},'transaction':{'outputs_data':['0x00']}}
        call_command('check_ckb_anchors')
        self.assertEqual(anchor_status(self.state()),'needs_attention')
        self.assertEqual(credit('merchant')['count'],0)
        rpc.return_value={'tx_status':{'status':'committed'},'transaction':{'outputs_data':[receipt_commitment(s)]}}
        call_command('check_ckb_anchors')
        self.assertEqual(self.state()['anchor'],HASH)
        self.assertNotIn('anchor_pending',self.state())
        self.assertEqual(credit('merchant')['count'],1)

    def test_public_and_owner_status_and_no_manual_broadcast(self):
        save('sale',sale(anchor_pending=HASH))
        r=self.client.post('/api/receipt/',{'id':'sale-1'},format='json')
        self.assertEqual(r.data['anchor_status'],'pending')
        self.assertEqual(r.data['anchor_tx'],HASH)
        self.assertNotIn('key',r.data)
        r=self.client.post('/api/anchor/',{'id':'sale-1'},format='json')
        self.assertEqual(r.data['anchor_status'],'pending')
        r=self.client.post('/api/anchor/',{'id':'sale-1','signed_transaction':{'witnesses':['0x']}},format='json')
        self.assertEqual(r.status_code,400)

    @patch('ledger.management.commands.check_ckb_anchors.rpc')
    def test_rejected_not_counted(self,rpc):
        save('sale',sale(anchor_pending=HASH))
        rpc.return_value={'tx_status':{'status':'rejected'}}
        call_command('check_ckb_anchors')
        self.assertEqual(anchor_status(self.state()),'needs_attention')
        self.assertEqual(self.state()['anchor_pending'],HASH)

    @patch('ledger.management.commands.submit_ckb_anchors.submit_receipt_anchor',return_value=HASH)
    @patch('ledger.management.commands.check_ckb_anchors.rpc')
    def test_real_customer_signature_then_anchor(self,rpc,submit):
        import base64
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec, utils
        r=self.client.post('/api/sale/',{'amount':100000000,'description':'Goods','method':'cash'},format='json')
        self.assertEqual(r.status_code,200)
        s=r.data
        self.assertEqual(s.get('anchor_status','awaiting_signature'),'awaiting_signature')
        key=ec.generate_private_key(ec.SECP256R1())
        der=key.sign(s['commitment'].encode(),ec.ECDSA(hashes.SHA256()))
        a,b=utils.decode_dss_signature(der)
        signature=base64.b64encode(a.to_bytes(32,'big')+b.to_bytes(32,'big')).decode()
        pub=base64.b64encode(key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
        r=self.client.post('/api/confirm/',{'id':s['id'],'key':pub,'signature':signature},format='json')
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.data['anchor_status'],'queued')
        call_command('submit_ckb_anchors')
        commitment=receipt_commitment(self.state(s['id']))
        submit.assert_called_once_with(s['id'],commitment)
        rpc.return_value={'tx_status':{'status':'committed'},'transaction':{'outputs_data':[commitment]}}
        call_command('check_ckb_anchors')
        r=self.client.post('/api/receipt/',{'id':s['id']},format='json')
        self.assertEqual(r.data['anchor_status'],'committed')
        self.assertEqual(r.data['anchor_tx'],HASH)
        self.assertEqual(r.data['anchor_commitment'],commitment)
