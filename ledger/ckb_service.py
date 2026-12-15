"""CKB receipt-proof verification and broadcast of *pre-signed* transactions.

Transaction signing is performed by the user's CKB wallet, not the Django app.
No CKB tx is reported as anchored before committed inclusion is observed.
"""
import json
import os
import urllib.request
import hashlib

class CKBError(RuntimeError):
    pass

def rpc(method, params):
    url = os.getenv('CKB_RPC', '').strip()
    if not url:
        raise CKBError('CKB_RPC not configured on server')
    request = urllib.request.Request(url, json.dumps({'jsonrpc':'2.0','id':1,'method':method,'params':params}).encode(),
                                     {'Content-Type':'application/json'}, method='POST')
    with urllib.request.urlopen(request,timeout=12) as response:
        output=json.load(response)
    if output.get('error'):
        raise CKBError(str(output['error']))
    return output['result']

def receipt_commitment(sale):
    claim = [sale['commitment'], sale.get('key',''), sale.get('signature',''),
             sale.get('payment_hash','') if sale['method']=='fiber' else 'cash']
    return '0x' + hashlib.sha256(json.dumps(claim,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def broadcast_signed_transaction(signed_transaction):
    if not isinstance(signed_transaction, dict) or not signed_transaction.get('witnesses'):
        raise CKBError('Provide a complete wallet-signed CKB transaction with witnesses')
    return rpc('send_transaction',[signed_transaction,'passthrough'])

def verify_commitment(tx_hash, commitment):
    tx = rpc('get_transaction',[tx_hash])
    if not tx or tx.get('tx_status',{}).get('status') != 'committed':
        raise CKBError('Transaction is not committed on CKB yet')
    outputs = tx.get('transaction',{}).get('outputs_data',[])
    if commitment not in outputs:
        raise CKBError('Committed transaction does not contain the receipt commitment')
    return True
