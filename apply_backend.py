#!/usr/bin/env python3
"""Apply Agie phase-2 source edits against a clean backend checkout.

Run in the repository root: python scripts/apply_backend.py
It refuses unknown source layouts and does not overwrite backups or delete data.
"""
from pathlib import Path

root = Path(__file__).resolve().parent
views = root / 'ledger' / 'views.py'
if not views.exists():
    raise SystemExit('Run this script from the root of agie-backend.')
source = views.read_text()
if 'from .accounting import receive_sale' in source:
    raise SystemExit('Patch already applied.')


def replace_once(old: str, new: str):
    global source
    n = source.count(old)
    if n != 1:
        raise SystemExit(f'Patch mismatch: expected one occurrence, found {n}: {old[:100]!r}')
    source = source.replace(old, new, 1)


replace_once('from .models import Record\n',
             'from .models import Record\nfrom .accounting import receive_sale, retain_repayment, balance as account_balance\n')
replace_once("    if action=='dashboard':\n",
             "    if action=='balance':\n"
             "        if user['role']=='merchant':\n"
             "            return {'available_shannons':account_balance('merchant',actor,'available'),\n"
             "                    'notice':'Internal testnet liability, not a withdrawable wallet balance'}\n"
             "        return {'retained_repayments_shannons':account_balance('lender',actor,'repayments'),\n"
             "                'notice':'Internal retained allocations only; no real payout made'}\n"
             "    if action=='dashboard':\n")
replace_once("            s.update(paid=True,settled_at=now())\n            allocate_repayments(s)\n",
             "            s.update(paid=True,settled_at=now())\n"
             "            receive_sale(s)\n"
             "            allocate_repayments(s)\n")
replace_once("    if action=='payout':\n        # Operator received sales funds.",
             "    if action=='payout':\n"
             "        # Disabled until an idempotent, authorized withdrawal ledger is implemented.\n"
             "        # Calling send_payment under DB transaction risks duplicate external sends.\n"
             "        raise ValueError('Legacy invoice-based payouts are disabled in ledger migration mode; withdrawals need a dedicated safe processor')\n"
             "        # Operator received sales funds.")
replace_once("        loan['allocations'].append({'sale':sale['id'],'due':due,'status':'retained','at':now()})",
             "        retain_repayment(loan,sale,due)\n"
             "        loan['allocations'].append({'sale':sale['id'],'due':due,'status':'retained','at':now()})")
views.write_text(source)
req = root/'requirements.txt'
if req.exists():
    content = req.read_text()
    if 'dj-database-url' not in content:
        req.write_text(content.rstrip()+'\ndj-database-url>=2.2,<4\n')
print('Applied server-side payment ledger integration to ledger/views.py and requirements.txt')
