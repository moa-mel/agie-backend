"""Private operator-side Fiber RPC adapter. Never expose this RPC to a browser.

The node represents a testnet clearing wallet. Customer payments to its invoices
can be independently verified by the same node. Do not mistake sender-reported
hashes or browser claims for settlement.
"""
import json
import os
import urllib.request
from urllib.error import URLError


class FiberUnavailable(RuntimeError):
    pass


class FiberGateway:
    def __init__(self, url=None, token=None):
        self.url = (url or os.getenv('AGIE_OPERATOR_FIBER_RPC', '')).strip()
        self.token = token if token is not None else os.getenv('AGIE_OPERATOR_FIBER_AUTH', '')

    def call(self, method, params):
        if not self.url:
            raise FiberUnavailable('Operator Fiber node not configured. Set AGIE_OPERATOR_FIBER_RPC on the server.')
        # The URL comes from server configuration, never request data.
        headers = {'Content-Type': 'application/json'}
        if self.token:
            headers['Authorization'] = f'Bearer {self.token}'
        payload = json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode()
        req = urllib.request.Request(self.url, data=payload, headers=headers, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=12) as response:
                result = json.load(response)
        except (URLError, TimeoutError, ValueError) as exc:
            raise FiberUnavailable(f'Operator Fiber RPC unavailable: {exc}') from exc
        if result.get('error'):
            raise FiberUnavailable(f'Fiber {method} failed: {result["error"]}')
        if 'result' not in result:
            raise FiberUnavailable('Malformed Fiber RPC response')
        return result['result']

    @staticmethod
    def invoice_hash(response):
        return response.get('invoice', {}).get('data', {}).get('payment_hash', '')

    @staticmethod
    def normalized_amount(value):
        if isinstance(value, int):
            return value
        if isinstance(value, str) and value.startswith('0x'):
            return int(value, 16)
        return int(value)

    def pubkey(self):
        return self.call('node_info', [])["pubkey"]

    def create_invoice(self, amount, description):
        data = self.call('new_invoice', [{'amount': hex(amount), 'currency': 'Fibt',
                                          'description': description[:180], 'expiry': hex(3600)}])
        h = self.invoice_hash(data)
        if not h or not data.get('invoice_address'):
            raise FiberUnavailable('Fiber node did not return a payment hash and invoice')
        if self.normalized_amount(data['invoice']['amount']) != amount:
            raise FiberUnavailable('Fiber node returned the wrong invoice amount')
        return {'invoice': data['invoice_address'], 'payment_hash': h,
                'receiver_pubkey': self.pubkey()}

    def verify_invoice(self, payment_hash, expected_amount, expected_address):
        data = self.call('get_invoice', [{'payment_hash': payment_hash}])
        invoice = data.get('invoice') or {}
        actual_hash = self.invoice_hash(data)
        if actual_hash.lower() != payment_hash.lower():
            raise FiberUnavailable('Payment hash mismatch')
        if self.normalized_amount(invoice.get('amount', 0)) != expected_amount:
            raise FiberUnavailable('Invoice amount mismatch')
        if data.get('invoice_address') != expected_address:
            raise FiberUnavailable('Invoice address mismatch')
        return {'paid': str(data.get('status', '')).lower() == 'paid',
                'status': data.get('status', 'Unknown')}

    def send_invoice(self, invoice):
        # This creates an asynchronous payment; verify with get_payment later.
        data = self.call('send_payment', [{'invoice': invoice}])
        if not data.get('payment_hash'):
            raise FiberUnavailable('No payment hash returned from send_payment')
        return {'payment_hash': data['payment_hash'], 'status': data.get('status', 'Created')}

    def verify_outgoing(self, payment_hash):
        data = self.call('get_payment', [{'payment_hash': payment_hash}])
        if data.get('payment_hash', '').lower() != payment_hash.lower():
            raise FiberUnavailable('Outgoing payment hash mismatch')
        return {'settled': str(data.get('status', '')).lower() == 'success',
                'status': data.get('status', 'Unknown'),
                'error': data.get('failed_error')}
