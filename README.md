# Agie

**Every sale becomes credit.**

Agie is a **full-stack testnet application** for small merchants who need portable, transparent sales records. Customers confirm cash receipts, Fiber users pay testnet invoices, merchants build a disclosed credit indicator, and lenders review merchants and fund testnet advances through a controlled clearing workflow.

> **Status:** Integrated source code; not production-ready or externally audited. The repository has working application logic for the flows listed below, but **live Fiber settlement, lending and CKB signing were not end-to-end verified in this delivery environment**. Running with real money is not supported. A node must be available for independently verified payment operations. A web page cannot prove payment settlement solely from a user's browser claim.

This is original Agie code, **not a copy of Veriga**. Veriga informed the product structure and feature checklist. Agie uses **Fiber + CKB**, not Veriga's QIE smart contracts.

## Contents

1. [Problem and proposed solution](#1-problem-and-proposed-solution)
2. [What the repository includes](#2-what-the-repository-includes)
3. [Full user flow](#3-full-user-flow)
4. [System architecture](#4-system-architecture)
5. [Run locally](#5-run-locally)
6. [Run testnet Fiber settlement](#6-run-testnet-fiber-settlement)
7. [Lending and automatic deductions](#7-lending-and-automatic-deductions)
8. [CKB receipt proofs](#8-ckb-receipt-proofs)
9. [Tests and acceptance checklist](#9-tests-and-acceptance-checklist)
10. [Limitations and security](#10-limitations-and-security)
11. [Roadmap and useful links](#11-roadmap-and-useful-links)

---

## 1. Problem and proposed solution

Many small shops sell every day but have no reliable, shareable trading history. Cash transactions are particularly difficult to evaluate. Agie helps merchants track sales without pretending that all sales are equally verifiable:

- **Cash:** merchants create receipts, customers sign them. These are customer attestations, *not independently settled funds*.
- **Fiber:** customers pay invoice-bound sales over the Fiber Network. A trusted receiving node must independently report **Paid** before a sale is settled.
- **CKB:** customer-signed receipt commitments can be broadcast by a wallet as transaction output data and verified against a committed transaction.
- **Credit:** an explainable activity indicator shows confirmed receipts, verified settlements and distinct customer participation. **Cash never increases the borrowing limit.**
- **Working capital:** lenders can approve requests and make testnet deposits. The operator verifies the deposit, transfers to a borrower invoice and checks that disbursement settled.
- **Repayments:** with a borrower-approved mandate, an agreed percentage of subsequent Fiber sales **received by the operator** is retained as a loan repayment. The rest is released to the merchant via a separately verified Fiber payout.

**Note:** The clearing/retention flow is *custodial*, not atomic smart-contract splitting. It requires a trusted operator wallet and liquidity. This is a **testnet example**, not a safe design for unaudited real money.

## 2. What the repository includes

| Feature | Code included | Production-ready? |
|---|---|---|
| Merchant/lender registration | Yes, token-based | No, no hardened auth |
| Cash receipt creation | Yes | No |
| Customer signing | Yes, persistent browser P-256 key in IndexedDB | No real-world identity/KYC |
| QR receipts | Yes | UX testing needed |
| Fiber browser wallet | Yes, `@fiber-pay/react` | Live channel testing needed |
| Fiber sale invoice | Yes, node-verified operator invoice | Operator node required |
| Independent Fiber settlement | Yes, `get_invoice` receiver-side status and amount/hash/address checks | Must live-test |
| CKB receipt commitment | Yes, deterministic hash and read verification | User wallet signs transaction externally |
| CKB broadcast | Accepts wallet-signed transaction and submits | Wallet transaction builder not included |
| Transparent score | Yes | Prototype, not regulated |
| Public profile | Yes | Prototype |
| Working-capital applications | Yes, with verified-volume cap | Prototype |
| Lender approval | Yes | Prototype |
| Lender deposit | Yes, Fiber operator invoice | Testnet operator required |
| Loan disbursement | Yes, borrower-registered invoice, outgoing payment with status verification | Testnet operator required |
| Automatic repayment retention | Yes, 1–30% authorized from subsequently settled operator invoices | Custodial; not on-chain atomic |
| Merchant net payouts | Yes, separate outgoing Fiber payment and settlement check | Testnet operator required |
| Statements and posters | CSV statements, printable QR shop poster | Prototype |
| Multi-screen design | Landing, onboarding, try, merchant, lender, sell, profile, capital | Visual QA needed |

## 3. Full user flow

```text
Merchant opens shop
       |
       v
Cash or Fiber sale created
       |
       +-- Cash ----------------> Customer scans receipt QR, signs
       |                                     |
       +-- Fiber --> Operator invoice --> Customer pays from second wallet
                                             |
                                   Receiver checks Paid on its own node
                                             |
                                     Customer signs receipt
                                             |
                                   CKB receipt commitment (optional)
                                             |
                                    Public merchant profile
                                             |
                              Credit indicator and borrowing limit
                                             |
                          Merchant applies --> Lender approves
                                             |
                              Merchant authorizes repayment mandate
                                             |
                              Lender pays operator deposit invoice
                                             |
                              Operator verifies deposit settled
                                             |
                              Borrower creates disbursement invoice
                                             |
                              Operator sends and verifies disbursement
                                             |
                           Future Fiber sale settles at operator wallet
                                             |
                         Mandate retains agreed % against loan balance
                                             |
                    Merchant supplies net-payout invoice -> payout verified
```

## 4. System architecture

```mermaid
flowchart TB
    M[Merchant / lender / customer UI<br/>Next.js + TypeScript + Tailwind] --> API[Django REST API]
    API --> PG[(PostgreSQL)]
    M --> BW[Browser Fiber wallet<br/>@fiber-pay/react]
    BW -->|pay invoice| FN[Fiber Network]
    API -->|private RPC| ON[Operator Fiber Node / funded testnet clearing wallet]
    FN --> ON
    API -->|verify chain transaction| CKB[CKB Pudge RPC]
    API -->|hash and state| PG
    ON -->|send disbursement / payouts| FN
```

**Why a server-controlled Fiber node?** A private receiver node can query its own `get_invoice` and verify settlement. A merchant-controlled browser node can create invoices but its self-reported status is not independent evidence of payment for lender credit. A trusted operator node is *not* a public/shared hackathon LSP; run your own, local or hosted.

## 5. Run locally

Requirements: **Node.js 22+, Python 3.11+, Docker + Compose**.

### Start PostgreSQL

```bash
cd agie-stack
docker compose up -d db
```

### Configure Django

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py check
python manage.py runserver
```

Backend: `http://localhost:8000/api/`.

### Start Next.js

Open another terminal:

```bash
cd agie-stack/frontend
npm install
cp .env.example .env.local
npm run dev
```

UI: `http://localhost:3000`.

Alternatively run all three services with Docker once `.env` exists:

```bash
docker compose up --build
```

The `.env` is read by Django via `python-dotenv`. Keep it private. Do not use default secrets outside local development.

### Main pages

- `/` landing
- `/how-it-works` product explainer
- `/try` guided tour
- `/onboard` merchant/lender registration
- `/dashboard` business history and score
- `/dashboard/sell` new sale, QR and trusted Fiber invoice
- `/receipt/[id]` customer review, Fiber payment and co-signature
- `/m/[id]` public merchant profile
- `/dashboard/capital` borrowing, lender deposit, disbursement and repayment
- `/dashboard/statements` CSV export
- `/dashboard/poster` printable shop profile QR
- `/fiber` browser wallet testing workbench

## 6. Run testnet Fiber settlement

The default **standalone wallet** needs no operator RPC. To **verify** payment and implement real testnet funding/payout, however, an independently controlled receiving node is required.

1. Start a Fiber **testnet** node using the [official native node instructions](https://www.fiber.world/docs/quick-start/run-a-node/rust). Provide testnet CKB, channels and usable routing/liquidity. There is no automatically provided public LSP.
2. In `backend/.env`, set `AGIE_OPERATOR_FIBER_RPC=http://127.0.0.1:8227` **only when that URL really points to your private operator node**. If Django runs in Docker, `127.0.0.1` is *inside the container*; use a reachable private service address instead.
3. If you use an authenticated reverse proxy, set `AGIE_OPERATOR_FIBER_AUTH`. Keep credentials and RPC admin ports server-side; never put them in `NEXT_PUBLIC_*` variables.
4. Restart Django. Create a merchant and record a **Fiber** sale. Click **Create secure Fiber invoice** in Sell. The server creates an invoice bound to the sale amount and stores the invoice/payment hash.
5. From a **different** funded browser Fiber wallet, pay the invoice. Self-payments are not supported by default.
6. As the merchant, click **Verify receiver settlement**. Only a `Paid` response from the operator node, with matching hash/amount/invoice, marks the receipt settled. The merchant can then ask the customer to co-sign.
7. On public merchant profile, settled Fiber volume is distinct from cash attestations.

### Browser-only option

The legacy `MerchantSaleInvoice` component remains for experimentation with a merchant-owned browser invoice. Its invoice cannot be independently verified by the operator and **does not** increase borrowing eligibility. Do not treat browser-returned success as an accounting settlement.

## 7. Lending and automatic deductions

1. Merchant accumulates *real receiver-verified* Fiber sales.
2. The eligibility cap is `min(verified Fiber volume / 3, 10 CKB)` in shannons (the cap is a demo parameter, not an affordability assessment).
3. Merchant requests a loan within the cap.
4. Lender approves it.
5. Merchant authorizes a 1–30% repayment rate (default 10%).
6. Lender creates and pays the operator's unique deposit invoice. Backend verifies the incoming invoice is `Paid`.
7. Borrower creates a **borrower-controlled** Fiber invoice for the loan amount. The lender triggers disbursement from the operator node, and backend verifies `get_payment.status == Success`.
8. Subsequent **operator-received** Fiber sales automatically retain the authorized percentage and decrement loan balance, once per sale. Funds have already reached the operator wallet.
9. Merchant creates a separate invoice for the remainder. The operator pays it and independently verifies payout status.
10. When retained repayments equal principal, loan state becomes `repaid`.

**Critical risk:** The operator controls the clearing wallet. This example does **not** implement decentralized lender-vault contracts, insolvency protections, fee accounting, institutional custody controls, borrower collection rights or an atomic split that directly pays two recipients. Never use production capital with this MVP.

## 8. CKB receipt proofs

A customer-signed receipt produces a deterministic SHA-256 commitment through `backend/ledger/ckb_service.py`. Merchant requests `/api/anchor/` with receipt ID, receives commitment. Their **CKB wallet must create and sign a transaction** that includes that exact 32-byte commitment in one `outputs_data` cell. The endpoint can broadcast a fully signed transaction (`signed_transaction`) and later verify committed inclusion (`tx` or previously returned hash) against the configured CKB node. It never signs with a hardcoded private key, and **uncommitted transactions are not counted as anchored**.

This signing step is still external. The repository does not ship a complete wallet transaction builder/fee-selection flow. This is a material remaining integration, not a hidden mocked success.

## 9. Tests and acceptance checklist

No-node tests:

```bash
cd backend
python -m unittest discover -s tests -v
python manage.py test ledger
```

Frontend checks (after npm installation):

```bash
cd frontend
npm run typecheck
npm run build
```

We ran `python -m unittest discover -s tests -v` successfully here (seven isolated tests covering invoice integrity and outgoing payment state) and Python syntax checks. **The Django test suite, frontend build and live Fiber/CKB payment tests have not been executed in the delivery environment** because the runtime cannot download dependencies or access testnet infrastructure.

### Live acceptance tests still required

- Open a funded channel between two different wallets.
- Customer pays operator invoice; operator reports `Paid`.
- Wrong amount, duplicate invoice, unverified browser payment all fail validation.
- Customer co-signs cash and paid Fiber receipts; incorrect signatures are rejected.
- Merchant signs/broadcasts CKB proof; only committed matching proof is marked anchored.
- Lender deposit is settled and attributed to the correct loan.
- Loan disbursement reaches the borrower's wallet and is independently marked `Success`.
- Authorized next-sale deduction is retained exactly once, verified remainder reaches merchant.
- Loan closes only after retained repayments reach principal; failure routes reconcile safely.

## 10. Limitations and security

- **No production-grade authentication:** development bearer tokens are stored in browser local storage. Add real auth, customer identity and RBAC.
- **Customer identity:** IndexedDB retains non-exportable P-256 keys per browser; these prove only that the same browser key signed. They do not establish a customer's real-world identity or prevent collusion.
- **Cash evidence:** co-signing does not prove a cash transfer. Cash never increases borrowing eligibility.
- **Fiber infrastructure:** private node with correct testnet protocol version, funded channels, liquidity, routed peers and secure RPC access is required. The node must remain online during invoice settlement and payout checks.
- **Not atomic:** operator-based retention/payout is a trusted custodial flow. Funds may temporarily be in operator custody; failures need operational reconciliation.
- **CKB anchoring:** signed-transaction creation/fee selection remains external. The server only submits completed signed transactions and verifies committed data.
- **Security hardening required:** add robust user identity, anti-fraud/AML/KYB, secure key custody, invoice expiry checks, ledger accounting, reconciliation, webhook authentication where applicable, idempotency for all outbound payments, retry/recovery logic, concurrency and stress tests, monitoring, refund/dispute workflows, privacy consent, backup and external audits.
- **Credit model:** illustrative score only. No legitimate lending should be approved without affordability, legal/regulatory and fair-lending checks.
- **Licensing:** do not launch custodial payments or lending without checking local requirements.

## 11. Roadmap and useful links

- [x] Landing, onboarding, merchant dashboard, Sell, receipt and public profile
- [x] Django REST Framework and PostgreSQL
- [x] Browser Fiber wallet / testnet payer
- [x] Trusted operator invoice generation and verification logic
- [x] Lender deposits, outgoing payment orchestration and status verification logic
- [x] Borrower-authorized automatic deduction from operator-received sales
- [x] CSV statements, printable QR poster, persistent browser signing identity
- [ ] Successfully run full live demo with multiple funded Fiber wallets and channels
- [ ] Integrate native CKB wallet transaction builder for automatic anchor submission
- [ ] Replace custodial clearing with audited escrow or programmable settlement design
- [ ] Security audit, KYC/KYB, affordability, compliance and anti-fraud validation
- [ ] Verified production deployment, uptime monitoring, professional onboarding and market pilot

Documentation: [Fiber Network](https://www.fiber.world/docs) · [Fiber invoice RPC](https://www.fiber.world/docs/concept/payments/invoice-guide) · [CKB documentation](https://docs.nervos.org/) · [Django REST Framework](https://www.django-rest-framework.org/) · [Veriga product reference](https://veriga.xyz/)

### License

No reuse license is granted by this README. Choose a license before publishing.


 Agie: Phase 2 backend implementation patch (testnet only)

**Implements:** normalized append-only two-sided ledger postings, idempotent verified-sale credits, retained lender repayment postings, balances API, a polling settlement worker, CKB pending-confirmation checker, and a **private relayer submission interface**. **Does not implement:** a CKB signer/transaction builder or production-grade on-chain anchoring, external withdrawal settlement, full loan custody/disbursement model, or real Fiber testnet deployment. The backend still uses existing JSON `Record` objects for merchants, sales, and loans, and its legacy loan disbursement route still requires a recipient's Fiber invoice. No claim of completed end-to-end integration is made.

## Install into backend

1. Backup/commit your working code first. Extract the archive into a temporary folder.
2. Copy all files under `ledger/` into the existing backend `ledger/` folder. **Replace** `ledger/models.py` but **retain** original `ledger/migrations/0001_initial.py` (this archive only includes migration 0002).
3. Copy `apply_backend.py` into the backend root and execute `python apply_backend.py` **once**. It checks the exact expected source text in `ledger/views.py` and exits without touching the file if the source differs. It also adds `dj-database-url` to `requirements.txt` if absent.
4. Install requirements; run `python manage.py check`, `python manage.py makemigrations --check --dry-run`, then `python manage.py migrate`.
5. Run `python manage.py test ledger.tests ledger.tests_accounting ledger.tests_relayer`.
6. Configure `AGIE_OPERATOR_FIBER_RPC` pointing to an independently deployed operator testnet node. Set `AGIE_OPERATOR_FIBER_AUTH` if your private RPC gateway uses Bearer authentication. **Never publish RPC port or any secrets to the browser.**
7. Run `python manage.py reconcile_fiber --limit 100` periodically through your scheduler, and `python manage.py check_ckb_anchors` to confirm pending on-chain receipts. Do not run two reconciler instances without a serialization/single-leader arrangement; database locks cover each sale but no distributed lease is included.
8. Optional: `python manage.py submit_ckb_anchors --limit 25` requires a **separately built, deployed, authenticated** signing relayer at `AGIE_RELAYER_URL` and token `AGIE_RELAYER_TOKEN`. The relayer must return `{ "tx_hash": "0x..." }` after signing and broadcasting a transaction embedding the **exact** `outputs_data` commitment. Do NOT expose an unauthenticated signing endpoint. The command does not sign, and transaction submission is not confirmation.

## New API

`POST /api/balance/`, `Authorization: Bearer <merchant-or-lender-token>`, JSON `{}`.

Merchants receive `available_shannons`; lenders receive `retained_repayments_shannons`. These are internal testnet accounting entries, **not** a withdrawal guarantee or evidence of a lender having received funds. Only operator-verified Fiber sale receipts enter merchant available balances. Loan allocations move available merchant liabilities into lender repayment liabilities. Ledger transfer pairs sum to zero, keyed uniquely by sale or loan/sale to prevent duplicate credits/allocations.

## Critical limitations and upgrade path

- Existing data **is not backfilled** into the new ledger. Treat balances as accounting entries from the migration point onwards; preserve old records. Do not run a blind backfill on historical sales that may already have been paid out.
- New ledger integration **intentionally disables the legacy `/api/payout/` route** because sending a non-idempotent external payment while holding a DB transaction can double-send on retries. Your legacy `SalePayout` frontend may show an error until replaced. Implement a durable withdrawal intent, reserve funds, require merchant authorization, use unique payment intents, and reconcile outgoing network payments before enabling withdrawals.
- Existing disbursement remains the original operator-to-borrower-invoice route, not walletless disbursement, and does not create a proper loan principal ledger credit. This patch does not assert the loan lifecycle is complete.
- The original `/api/payment/` still makes an RPC under `transaction.atomic`; production-grade deployment should use a proper fetch-then-locked-commit service. The new management command uses that pattern for pending invoices.
- The relayer client alone cannot anchor receipts; it deliberately fails closed when relayer service is not configured. Running a signed sponsor transaction requires a separately secured CKB signing implementation and live testnet verification.
- The existing merchant registration uses bearer token storage and no recovery; production-grade authentication, account recovery, audit trails, business identity, compliance and financial security review are outstanding.
- Never enable mainnet custody using this patch. Test thoroughly with funded independent testnet Fiber nodes, channel liquidity, real CKB transactions and failure injection.

## Run under version control

```sh
python3 apply_backend.py
python3 -m pip install -r requirements.txt
python3 manage.py check
python3 manage.py makemigrations --check --dry-run
python3 manage.py migrate
python3 manage.py test ledger.tests ledger.tests_accounting ledger.tests_relayer
python3 manage.py reconcile_fiber --limit 100
python3 manage.py check_ckb_anchors
```
