from django.test import SimpleTestCase
from unittest.mock import patch, MagicMock
from .relayer_client import submit_receipt_anchor, RelayerUnavailable

class RelayerClientTests(SimpleTestCase):
    @patch.dict('os.environ', {'AGIE_RELAYER_URL':'http://127.0.0.1:8880', 'AGIE_RELAYER_TOKEN':'secret'})
    @patch('ledger.relayer_client.urllib.request.urlopen')
    def test_relayer_receives_exact_commitment(self, urlopen):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = ('{"tx_hash":"0x' + 'a'*64 + '"}').encode()
        urlopen.return_value = response
        self.assertEqual(submit_receipt_anchor('sale-1', '0x'+'b'*64), '0x'+'a'*64)
        req = urlopen.call_args.args[0]
        self.assertIn(b'"sale_id": "sale-1"', req.data)
        self.assertIn(b'"commitment": "0x', req.data)
        self.assertEqual(req.get_header('Authorization'), 'Bearer secret')

    @patch.dict('os.environ', {'AGIE_RELAYER_URL':'','AGIE_RELAYER_TOKEN':''})
    def test_missing_relayer_fails_closed(self):
        with self.assertRaises(RelayerUnavailable):
            submit_receipt_anchor('sale-1','0x'+'a'*64)
