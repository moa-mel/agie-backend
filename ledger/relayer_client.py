"""Private CKB relayer client. The signing service must be deployed separately.

No wallet keys belong in Django, requests from browsers, or this repo.
The relayer is required to construct, sign and send a CKB transaction whose
outputs_data contains the exact 32-byte commitment; this client never claims
that submitting a job means the transaction is committed.
"""
import json
import os
import urllib.request
from urllib.error import HTTPError, URLError

class RelayerUnavailable(RuntimeError):
    pass


def submit_receipt_anchor(sale_id: str, commitment: str):
    url = os.getenv('AGIE_RELAYER_URL', '').rstrip('/')
    token = os.getenv('AGIE_RELAYER_TOKEN', '')
    if not url or not token:
        raise RelayerUnavailable('CKB relayer is not configured')
    if not (isinstance(commitment, str) and len(commitment) == 66 and commitment.startswith('0x') and
            all(x in '0123456789abcdefABCDEF' for x in commitment[2:])):
        raise ValueError('Expected 32-byte hex receipt commitment')
    if not isinstance(sale_id, str) or not sale_id or len(sale_id) > 64:
        raise ValueError('Invalid sale id')
    request = urllib.request.Request(
        f'{url}/v1/anchors',
        data=json.dumps({'sale_id':sale_id, 'commitment':commitment}).encode(),
        headers={'Content-Type':'application/json', 'Authorization':f'Bearer {token}'},
        method='POST')
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            result = json.load(response)
    except (HTTPError, URLError, TimeoutError, ValueError) as exc:
        raise RelayerUnavailable('Private CKB relayer unavailable') from exc
    tx_hash = result.get('tx_hash')
    if not isinstance(tx_hash, str) or len(tx_hash) != 66 or not tx_hash.startswith('0x') or not all(c in '0123456789abcdefABCDEF' for c in tx_hash[2:]):
        raise RelayerUnavailable('Relayer did not return a valid CKB transaction hash')
    return tx_hash
