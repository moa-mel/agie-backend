import hmac
import os

from django.db import connection, transaction
from django.db.models import Sum

from . import managed_payments as managed
from . import fiber_outbox as outbox
from .accounting import balance
from .fiber_service import FiberGateway, FiberUnavailable
from .models import ManagedCreditGrant


CLAIM_PREFIX = "demo-claim-v1-"

TESTNET_CHAIN_HASH = (
    "0x10639e0895502b5688a6be8cf69460d765"
    "41bfa4821629d86d62ba0aae3f9606"
)

ALLOWED_ROLES = ("customer", "lender")


def is_enabled():
    code = os.getenv("AGIE_DEMO_CREDIT_CODE", "")

    return (
        os.getenv("AGIE_DEMO_CREDIT_ENABLED") == "1"
        and 12 <= len(code) <= 128
        and managed.enabled()
        and outbox.enabled()
    )


def claim_amount(role):
    if role == "customer":
        return outbox.parse_amount(
            os.getenv(
                "AGIE_DEMO_CUSTOMER_SHANNONS",
                "2500000000",
            )
        )

    if role == "lender":
        return outbox.parse_amount(
            os.getenv(
                "AGIE_DEMO_LENDER_SHANNONS",
                "200000000",
            )
        )

    raise ValueError(
        "Only customer and lender workspaces "
        "can claim demonstration credit."
    )


def claim_reference(user):
    return CLAIM_PREFIX + user["id"]


def existing_claim(user):
    grant = ManagedCreditGrant.objects.filter(
        pk=claim_reference(user)
    ).first()

    if grant and (
        grant.owner_id != user["id"]
        or grant.role != user["role"]
    ):
        raise ValueError("Demo grant ownership mismatch")

    return grant


def status(user):
    amount = claim_amount(user["role"])
    grant = existing_claim(user)

    return {
        "enabled": is_enabled(),
        "claimed": grant is not None,
        "claim_amount_shannons": str(amount),
        "claimed_amount_shannons": str(
            grant.amount if grant else 0
        ),
        "available_shannons": str(
            balance(
                user["role"],
                user["id"],
                "managed_available",
            )
        ),
        "workspace_id": user["id"],
    }


def verify_testnet(gateway):
    info = gateway.call("node_info", [])

    if (
        not isinstance(info, dict)
        or info.get("chain_hash") != TESTNET_CHAIN_HASH
    ):
        raise FiberUnavailable(
            "Demo credit requires a CKB testnet Fiber node"
        )


@transaction.atomic
def claim(user, code):
    if user["role"] not in ALLOWED_ROLES:
        raise ValueError(
            "Only customers and lenders can claim "
            "testnet spending credit"
        )

    if connection.vendor != "postgresql":
        raise ValueError("Demo credit requires PostgreSQL")

    if not is_enabled():
        raise ValueError("Demo credit is currently disabled")

    expected = os.getenv("AGIE_DEMO_CREDIT_CODE", "")

    if (
        not isinstance(code, str)
        or len(code) > 128
        or not hmac.compare_digest(
            code.encode("utf-8"),
            expected.encode("utf-8"),
        )
    ):
        raise ValueError("Invalid demo access code")

    # Serialize claims with existing financial operations.
    outbox.lock_finance()

    # A retry must never grant credit twice.
    if existing_claim(user):
        return status(user)

    managed.check_enabled()

    amount = claim_amount(user["role"])

    lifetime_cap = outbox.parse_amount(
        os.getenv(
            "AGIE_DEMO_CREDIT_MAX_TOTAL_SHANNONS",
            "10000000000",
        )
    )

    total_claimed = (
        ManagedCreditGrant.objects.filter(
            reference__startswith=CLAIM_PREFIX
        ).aggregate(total=Sum("amount"))["total"]
        or 0
    )

    if total_claimed + amount > lifetime_cap:
        raise ValueError(
            "The demonstration credit budget is exhausted"
        )

    payer = managed.payer_gateway()
    receiver = FiberGateway()

    # Fail closed if either node is not on CKB testnet.
    verify_testnet(payer)
    verify_testnet(receiver)

    # Reuse the existing grant service.
    # It verifies node identity, available channel liquidity,
    # outstanding liabilities, and the configured balance cap.
    managed.grant(
        actor=user["id"],
        amount=amount,
        reference=claim_reference(user),
        payer=payer,
        receiver=receiver,
    )

    return status(user)