<div align="center">

# Agie Backend

### Verified payments. Transparent sales history. Working capital.

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB)
![Django](https://img.shields.io/badge/Django-5.2-092E20)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-336791)
![Fiber](https://img.shields.io/badge/Fiber-CKB_Testnet-166534)

Django REST API, transaction ledger, Fiber payment reconciliation, CKB receipt anchoring and loan servicing for the Agie testnet application.

**[Main project](https://github.com/moa-mel/agie)** · **[Frontend](https://github.com/moa-mel/agie-frontend)** · **[Run locally](#getting-started)**

</div>

---

## Overview

Agie helps merchants build verifiable sales histories and request working-capital loans based on settled Fiber payments. The backend is responsible for authorization, payment verification, accounting, loan eligibility, repayment allocation and receipt anchoring.

Agie operates dedicated self-hosted Fiber testnet nodes through private JSON-RPC. Users interact with the frontend using workspace credentials rather than handling node keys or using a mandatory third-party wallet login.

> **Status:** Functional testnet MVP. The project has demonstrated managed customer payments, lender funding, a fully repaid 5 CKB loan, merchant and lender withdrawals, and CKB transaction commitments on the local testnet. This is an operator-managed clearing prototype, not a mainnet-ready custody or lending service.

For market research, team details, product roadmap and the hackathon submission, visit the [main Agie repository](https://github.com/moa-mel/agie).



https://github.com/user-attachments/assets/1f5905ec-0fea-4028-aa6f-24974e0cc7ba



Demo Link: https://youtu.be/KYdNuCRtZEI?si=ymmfsFJx4Q1tS_sE

## To test the credit ckb claim use the agie credit code is 382cbcda4476e8e5575a7783ff902c66

## Core capabilities

- Workspace registration, role authorization and recovery with hashed secrets.
- Merchant cash and Fiber sales, invoice-specific receiver verification and customer receipt signatures.
- Transparent credit/trust indicators, borrowing limits and loan eligibility checks.
- Separate backed managed testnet allotments for customer payments and lender deposits.
- Durable incoming/outgoing reconciliation, reservations, ledger postings and payment state.
- Borrower-authorized repayment deductions from subsequent settled sales.
- Internal loan credit or externally verified Fiber disbursements.
- Merchant withdrawals, lender repayment withdrawals and properly tracked pending transfers.
- Authenticated CCC relayer requests and independent CKB transaction commitment verification.

## System architecture

```mermaid
flowchart TB
    U["Next.js frontend"] -->|"JSON POST + bearer token"| API["Django REST API"]
    API -->|"Business logic and authorizations"| DB[("PostgreSQL: records, ledger and outbox")]

    subgraph PROCESSING["Private background processing"]
        W["Single receipt and reconciliation worker"]
        R["Separate CCC relayer"]
        S[("SQLite signed transaction journal")]
        W -->|Authenticated anchor request| R
        R -->|Persist signed transaction| S
    end

    W <-->|Claim jobs, update state and reconcile| DB

    subgraph NETWORKS["Fiber and CKB testnet"]
        M["Managed payer FNN: 8237"]
        O["Operator FNN: 8227"]
        EXT["External Fiber recipient wallet"]
        C["CKB testnet RPC"]
        M <-->|Funded Fiber channel| O
        O -->|Withdrawals and disbursements| EXT
    end

    API -->|Create and inspect invoices| O
    W -->|Send and verify payer payments| M
    W -->|Verify receiver and outgoing payments| O
    R -->|Sign and broadcast CKB transaction| C
    W -->|Independently verify commitment| C

    classDef service fill:#E6F4ED,stroke:#1E6248,color:#18362E
    classDef storage fill:#E8F0F9,stroke:#315885,color:#18362E
    classDef network fill:#FFF4DA,stroke:#926017,color:#18362E
    class U,API,W,R service
    class DB,S storage
    class M,O,EXT,C network
```

The backend must share the same PostgreSQL database between its web process and receipt worker. The relayer and Fiber node data stores must remain persistent. The relayer is a separate Node.js/CCC service from Phase 3; its source is not contained in this backend repository. Obtain that component separately from the working Agie development setup.

## Project structure

```text
agie-backend/
├── manage.py
├── settings.py
├── urls.py
├── requirements.txt
├── ledger/
│   ├── models.py
│   ├── views.py
│   ├── security.py
│   ├── accounting.py
│   ├── fiber_service.py
│   ├── fiber_outbox.py
│   ├── managed_payments.py
│   ├── ckb_service.py
│   ├── receipt_anchors.py
│   ├── relayer_client.py
│   ├── migrations/
│   ├── management/
│   │   └── commands/
│   ├── tests.py
│   ├── tests_accounting.py
│   ├── tests_phase4.py
│   └── tests_relayer.py
├── tests/
└── README.md
```

| Module | Responsibility |
|---|---|
| `views.py` | Role-specific API actions, sales, receipts, eligibility and loans |
| `models.py` | Persistent application records, accounting tables, transfers, deposits and managed payments |
| `security.py` | Workspace access and recovery token management |
| `accounting.py` | Ledger accounts, postings, balances and reconciliation |
| `fiber_service.py` | Private Fiber RPC adapter and invoice/payment verification |
| `fiber_outbox.py` | Outgoing transfer reservation, dispatch, reconciliation and node binding |
| `managed_payments.py` | Backed customer/lender allotments and managed payment lifecycle |
| `ckb_service.py` | CKB RPC and deterministic receipt commitment verification |
| `receipt_anchors.py`, `relayer_client.py` | Receipt eligibility, anchor state and authenticated relayer integration |
| `management/commands/` | Jobs, audits, node binding and operator actions |

## Technology stack

| Technology | Purpose |
|---|---|
| Python 3.11+ | Backend runtime |
| Django 5.2 | Application and ORM |
| Django REST Framework 3.16 | JSON API |
| PostgreSQL / psycopg | Transactional ledger, state and outbox |
| Cryptography | Customer P-256 signature verification |
| python-dotenv / dj-database-url | Server configuration |
| Fiber Network Node (FNN) | Testnet invoices, payment and settlement |
| Node.js / CCC SDK (separate service) | CKB transaction building and signing |

## Getting started

### 1. Install dependencies

```bash
git clone https://github.com/moa-mel/agie-backend.git
cd agie-backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Use PostgreSQL. The managed payer binding and backed credit grant commands explicitly require PostgreSQL, and finance flows depend on transactional locking.

### 2. Configure environment variables

Create a private `.env` in the same directory as `manage.py`. Replace the example values with your own testnet configuration:

```env
# Django / PostgreSQL
SECRET_KEY=replace_with_a_strong_random_secret
DATABASE_URL=postgresql://USER:PASSWORD@HOST:5432/DBNAME

# CKB testnet verification and separate CCC relayer
CKB_RPC=https://testnet.ckbapp.dev/
AGIE_RELAYER_URL=http://127.0.0.1:8787
AGIE_RELAYER_TOKEN=replace_with_same_private_relayer_token

# Dedicated operator Fiber node
AGIE_OPERATOR_FIBER_RPC=http://127.0.0.1:8227
AGIE_OPERATOR_FIBER_AUTH=
AGIE_FIBER_OPERATOR_PUBKEY=replace_with_operator_node_pubkey

# Distinct, funded managed payer Fiber node
AGIE_MANAGED_PAYER_RPC=http://127.0.0.1:8237
AGIE_MANAGED_PAYER_AUTH=
AGIE_MANAGED_PAYER_PUBKEY=replace_with_payer_node_pubkey

# Keep sends disabled until identity binding and liquidity checks pass
AGIE_FIBER_TRANSFERS_ENABLED=0
AGIE_MANAGED_PAYMENTS_ENABLED=0

# Optional spending and fee bounds, integer shannons
AGIE_FIBER_MAX_FEE_SHANNONS=1000000
AGIE_MANAGED_MAX_TOTAL_SHANNONS=10000000000
AGIE_MANAGED_FEE_BUFFER_SHANNONS=10000000
```

Do not commit this file. If using a hosted database such as Supabase, follow the provider's connection and TLS requirements. The current settings use `conn_max_age=0` to avoid keeping database sessions open between requests.

The CKB signing private key belongs only to the separately configured relayer, not Django. Keep RPC URLs and credentials server-side. The optional RPC authorization values depend on how the nodes are configured.

### 3. Migrate the database

```bash
python manage.py migrate
python manage.py check
```

### 4. Start the local API

```bash
python manage.py runserver
```

The development API is available at `http://localhost:8000/api/<action>/`. The frontend uses `http://localhost:3000`.

## Fiber and CKB integration

### Dedicated Fiber nodes

The application uses two distinct private Fiber testnet nodes:

| Node | RPC port | Responsibility |
|---|---:|---|
| Operator | 8227 | Create merchant sale and lender deposit invoices; verify incoming settlement; send authorized external withdrawals and disbursements |
| Managed payer | 8237 | Send authorized customer payments and lender funding using backed testnet allotments |

Install and run compatible Fiber Network Node binaries using the [official Fiber repository](https://github.com/nervosnetwork/fiber). The tested setup used FNN v0.9.0. Fund the managed payer with testnet CKB, establish a usable direct channel to the operator and ensure sufficient directional liquidity. The operator needs outbound liquidity for external payouts. A separate receiving wallet/node supplies fresh receiving invoices during withdrawal tests.

Check the configured node identities, peers and channels:

```bash
curl -sS http://127.0.0.1:8227 \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"node_info","params":[]}'

curl -sS http://127.0.0.1:8237 \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"list_channels","params":[{}]}'
```

These examples assume loopback RPCs without additional authentication. Adapt privately when the RPC requires configured authorization. Verify chain, expected distinct pubkeys and ChannelReady status. Do not point a live ledger at replacement node identities or open duplicate channels.

### Bind and audit

With transfer flags disabled and the correct nodes configured:

```bash
python manage.py bind_fiber_operator
python manage.py bind_managed_payer
python manage.py audit_fiber_ledger
python manage.py audit_managed_payer
```

Do not enable new sends unless the audits and direct node checks confirm funded capacity, valid node bindings and no blocking unresolved conditions. Enable the intended testnet flows with:

```env
AGIE_FIBER_TRANSFERS_ENABLED=1
AGIE_MANAGED_PAYMENTS_ENABLED=1
```

Restart affected API/worker processes after changing configuration.

### Provision managed testnet spending

New customers and lenders have zero managed spending balance. An operator can grant a backed allotment after checking liquidity:

```bash
python manage.py grant_managed_credit WORKSPACE_ID 1000000000 \
  --reference demo-allotment-001
```

Here, 1,000,000,000 shannons = 10 CKB. Replace the workspace ID and use a unique reference; existing grants are reference-bound. This creates an internal allocation against the dedicated funded payer's capacity, not new testnet CKB or a personal wallet.

### CKB relayer

Start the separate CCC relayer on `127.0.0.1:8787` using the working Phase 3 implementation, Node.js 24+, its own `.env`, persistent SQLite store and funded testnet signing account. Use the same relayer token in Django and the relayer. Django sends receipt-anchor requests and independently checks a committed transaction for the exact expected output-data commitment. Submitting an anchor does not mean it has committed.

## Payment and receipt workflow

```mermaid
flowchart TD
    S(["START: Merchant creates Fiber sale"]) --> A["Django creates exact operator invoice"]
    A --> B["Persist sale ID, amount, invoice and payment hash"]
    B --> C["Customer authorizes managed payment"]
    C --> D["Reserve backed spending and queue job"]
    D --> E["Worker sends through managed payer"]
    E --> F{"Payer success and receiver Paid verified?"}
    F -->|No or uncertain| G["Hold unresolved reservation; reconcile first"]
    G -.->|Check status| F
    F -->|Yes| H["Settle sale and update merchant ledger"]
    H --> I["Allocate repayment against active loans"]
    I --> J["Customer signs receipt commitment"]
    J --> K["Submit commitment to CCC relayer"]
    K --> L{"CKB transaction committed with expected data?"}
    L -->|No| M["Keep anchor pending"]
    M -.->|Check status| L
    L -->|Yes| N(["END: Verified receipt anchor"])

    classDef terminal fill:#1E6248,stroke:#164C37,color:#FFFFFF
    classDef decision fill:#FFF4DA,stroke:#926017,color:#18362E
    classDef process fill:#E6F4ED,stroke:#1E6248,color:#18362E
    class S,N terminal
    class F,L decision
    class A,B,C,D,E,G,H,I,J,K,M process
```

This describes the successful managed purchase path and its pending/uncertain branches. The implementation also handles terminal failure and unsent cancellation according to job state. Cash receipts may be signed and anchored but must not increase verified Fiber volume or borrowing eligibility.

## API reference

All current actions are mounted at `POST /api/<action>/`. Most workspace actions require the application's bearer credential:

```http
Content-Type: application/json
Authorization: Bearer YOUR_WORKSPACE_TOKEN
```

Register/recover and public receipt/profile reads use the appropriate body and do not require a previously issued bearer credential. Confirmation of a managed payment requires the authenticated paying customer and settled job. These are action groups, not an exhaustive request schema; see `ledger/views.py` and the [frontend API client](https://github.com/moa-mel/agie-frontend/blob/main/lib/api.ts) for concrete integration.

| Category | Actions |
|---|---|
| Workspace | `register`, `recover`, `recovery_setup`, `dashboard`, `profile` |
| Sales & verification | `sale`, `checkout`, `receipt`, `confirm`, `payment`, `anchor` |
| Customer payments | `customer_dashboard`, `save_purchase`, `managed_balance`, `managed_pay`, `cancel_managed` |
| Financing | `loan`, `approve`, `mandate`, `funding_invoice`, `managed_fund`, `verify_deposit` |
| Loan servicing | `loan_credit`, `borrower_invoice`, `disburse`, `verify_disbursement`, `loan_refund` |
| Funds | `balance`, `transfers`, `withdraw`, `cancel_transfer`, `statement` |

### Example: create a workspace

```bash
curl -X POST http://localhost:8000/api/register/ \
  -H "Content-Type: application/json" \
  -d '{"name":"Demo merchant","role":"merchant"}'
```

The API returns a workspace ID, name, role, token and recovery code. Store the credentials privately. Registration does not fund any wallet or grant managed spending.

### Example: record a Fiber sale

```bash
curl -X POST http://localhost:8000/api/sale/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_MERCHANT_TOKEN" \
  -d '{"method":"fiber","amount":700000000,"description":"Grocery purchase"}'
```

Amounts use integer shannons (100,000,000 shannons = 1 CKB). Follow the separate `checkout` action to create an invoice for the recorded sale. A sale record by itself is not a settled payment. With the operator node bound and configured, use the returned sale ID:

```bash
curl -X POST http://localhost:8000/api/checkout/ \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer YOUR_MERCHANT_TOKEN" \
  -d '{"id":"YOUR_SALE_ID"}'
```

The returned invoice is associated with the sale. Only subsequent independent settlement verification updates the sale as paid.

## Working-capital policy

The current implementation separates the illustrative activity score from borrowing eligibility. The activity score uses capped contributions from anchored receipts, customer keys and active trading days. The demo's base borrowing cap is the lower of one-third of settled Fiber sale volume and 10 CKB, subject to existing loan exposure. Confirmed cash receipts never contribute to the Fiber borrowing cap.

A loan requires lender approval, a borrower-authorized repayment rate and verified funding. A designated portion of each subsequent settled Fiber sale reduces outstanding principal until fully repaid. The retained allocation becomes a lender ledger balance; the merchant receives the remaining sale allocation. These are internal accounting entries backed by operator-managed testnet funds, not atomic smart-contract splits.

## Automatic background jobs

Run **one** combined worker, separately from Django's API server:

```bash
python manage.py run_receipt_worker --interval 15
```

The worker runs the following six commands sequentially, closes old database connections and sleeps between cycles. It catches individual command errors so remaining tasks can continue.

```mermaid
flowchart TD
    S(["START: Receipt worker"]) --> A["process_managed_payments"]
    A --> B["reconcile_fiber"]
    B --> C["reconcile_loan_deposits"]
    C --> D["process_fiber_transfers"]
    D --> E["check_ckb_anchors"]
    E --> F["submit_ckb_anchors"]
    F --> G["Wait 15 seconds after cycle"]
    G -->|Repeat| A
```

| Job | Responsibility |
|---|---|
| `process_managed_payments` | Dispatch and reconcile customer purchases and managed lender funding |
| `reconcile_fiber` | Verify incoming sale invoices and apply settlement/repayments |
| `reconcile_loan_deposits` | Verify funding deposits |
| `process_fiber_transfers` | Dispatch and reconcile authorized external transfers |
| `check_ckb_anchors` | Independently verify committed CKB receipt transactions |
| `submit_ckb_anchors` | Submit eligible commitments to the private relayer |

The relayer has its own independent reconciliation loop. The Django web server does not start these jobs automatically; deploy the worker as a separate supervised process. Do not start a second worker against the same financial ledger or schedule all six commands independently while it is running.

### Diagnostic commands

```bash
python manage.py audit_fiber_ledger
python manage.py audit_managed_payer
python manage.py check_ckb_anchors
```

Use manual processing commands only when the supervised worker is stopped. Investigate unknown payments before retrying any external send.

## Testing

```bash
python manage.py check
python manage.py test --keepdb
```

Use a disposable PostgreSQL test database and ensure test credentials never point to real funds or a live payment service. The code includes accounting, transfer, relayer and core tests. Passing unit tests does not establish live network settlement or production security.

Observed local integration example: a 30 CKB sale produced borrowing eligibility, a 5 CKB loan became active, repayments of 0.7 and 4.3 CKB closed the loan, and merchant/lender withdrawals of 5 and 1 CKB respectively were marked verified paid. CKB relayer records were committed on testnet. See the [project overview](https://github.com/moa-mel/agie) for the evidence and remaining acceptance checks.

## Deployment

For an always-on testnet demo, run the Django API, a dedicated receipt worker, separate CCC relayer, and both Fiber nodes as supervised services. Use persistent PostgreSQL and retain the relayer SQLite journal plus the two FNN node data directories. The frontend can use a same-origin HTTPS reverse proxy or a separately configured public API origin.

**The checked-in `settings.py` is development-oriented**: it currently uses `DEBUG=True` and local allowed hosts/CORS settings. Before deploying externally, configure a strong secret, `DEBUG=False`, exact allowed hosts and trusted origins, secure HTTPS handling, a production WSGI server, and restricted access. Do not expose Fiber or relayer RPC ports. Gunicorn and VPS service files are proposed deployment additions, not dependencies already present in this backend repository.

### Example: supervise the worker on a Linux VPS

After installing the backend, configuring the private environment and migrating PostgreSQL, create a dedicated non-root service account and adjust paths to match your installation. Example `/etc/systemd/system/agie-worker.service`:

```ini
[Unit]
Description=Agie Fiber and CKB reconciliation worker
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=agie
WorkingDirectory=/opt/agie/backend
EnvironmentFile=/opt/agie/backend/.env
ExecStart=/opt/agie/backend/.venv/bin/python manage.py run_receipt_worker --interval 15
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now agie-worker
sudo systemctl status agie-worker
sudo journalctl -u agie-worker -f
```

The same supervision approach applies to the API, relayer and Fiber nodes, with separate service definitions and persistent state. This worker unit is an example, not a live-tested VPS configuration; provision its dependencies and check logs and reconciliation after startup.

Use one supervised worker and one instance per dedicated node identity/relayer store. Backup persistent state consistently; do not run the same identities on multiple machines. The automated worker retries reconciliation, not arbitrary missing liquidity, new grants or unsafe duplicate sends.

## Security and limitations

- Testnet only. Agie is operator-managed, not decentralized escrow or independent custody.
- All financial state transitions must be supported by server-side verification and authorization, not browser claims.
- Workspace tokens and recovery codes are secrets. The prototype is not KYC or a hardened identity provider.
- A signed CKB receipt commitment proves inclusion, not the underlying truth of a cash attestation.
- Keep signing keys in the dedicated signer and all RPC credentials private. Never publish keys, recovery secrets or database URLs.
- Required before real-money operation: reviewed custody, reserve reconciliation, abuse controls, regulated lending arrangements, independent security review and operational recovery planning.

## Related repositories

- [Agie — main project and hackathon submission](https://github.com/moa-mel/agie)
- [Agie Frontend — merchant, customer and lender interface](https://github.com/moa-mel/agie-frontend)
- [Fiber Network](https://github.com/nervosnetwork/fiber)
- [Nervos CKB](https://github.com/nervosnetwork/ckb)
- [CCC SDK](https://github.com/ckb-ecofund/ccc)

Built by [Olaitan Akano](https://github.com/moa-mel).
