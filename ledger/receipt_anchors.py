"""Receipt state helpers. Never conflate signing, payment and chain inclusion."""
from .ckb_service import receipt_commitment

def eligible(sale):
    return bool(sale.get('signature') and
                (sale.get('method') == 'cash' or
                 (sale.get('method') == 'fiber' and sale.get('paid') and
                  sale.get('payment_verification') == 'receiver_rpc')))

def anchor_status(sale):
    if sale.get('anchor'):
        return 'committed'
    if sale.get('anchor_error'):
        return 'needs_attention'
    if sale.get('anchor_pending'):
        return 'pending'
    if eligible(sale):
        return 'queued'
    if sale.get('method') == 'fiber' and not sale.get('paid'):
        return 'awaiting_payment'
    return 'awaiting_signature' if not sale.get('signature') else 'ineligible'

def anchor_details(sale):
    return {'anchor_status': anchor_status(sale),
            'anchor_tx': sale.get('anchor') or sale.get('anchor_pending'),
            'anchor_commitment': receipt_commitment(sale) if eligible(sale) else None}
