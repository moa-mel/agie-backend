import os
import uuid
from unittest.mock import Mock, patch
from unittest import skipUnless

from django.db import connection
from django.test import TestCase

from . import demo_credit
from .accounting import balance
from .fiber_service import FiberGateway, FiberUnavailable
from .models import (
    Record,
    FinancialMutex,
    ManagedPayer,
    ManagedCreditGrant,
)


@skipUnless(
    connection.vendor == "postgresql",
    "Requires PostgreSQL",
)
class DemoCreditTests(TestCase):

    def setUp(self):
        self.operator_key = "02" + "11" * 32
        self.payer_key = "03" + "22" * 32
        self.code = "test-demo-code-123456"
        self.capacity = 10000000000

        env = patch.dict(
            os.environ,
            {
                "AGIE_DEMO_CREDIT_ENABLED": "1",
                "AGIE_DEMO_CREDIT_CODE": self.code,
                "AGIE_DEMO_CUSTOMER_SHANNONS": "2500000000",
                "AGIE_DEMO_LENDER_SHANNONS": "200000000",
                "AGIE_DEMO_CREDIT_MAX_TOTAL_SHANNONS": "10000000000",
                "AGIE_MANAGED_MAX_TOTAL_SHANNONS": "10000000000",
                "AGIE_MANAGED_PAYMENTS_ENABLED": "1",
                "AGIE_FIBER_TRANSFERS_ENABLED": "1",
                "AGIE_FIBER_OPERATOR_PUBKEY": self.operator_key,
                "AGIE_MANAGED_PAYER_PUBKEY": self.payer_key,
                "AGIE_MANAGED_FEE_BUFFER_SHANNONS": "10000000",
            },
        )

        env.start()
        self.addCleanup(env.stop)

        FinancialMutex.objects.update_or_create(
            pk="fiber",
            defaults={"node_pubkey": self.operator_key},
        )

        ManagedPayer.objects.update_or_create(
            pk="payer",
            defaults={"pubkey": self.payer_key},
        )

        self.customer = self.create_user("customer")

        self.receiver = Mock()
        self.receiver.pubkey.return_value = self.operator_key
        self.receiver.call.return_value = {
            "chain_hash": demo_credit.TESTNET_CHAIN_HASH,
        }

        self.payer = Mock()
        self.payer.pubkey.return_value = self.payer_key

        self.payer.normalized_amount.side_effect = (
            FiberGateway.normalized_amount
        )

        self.payer.call.side_effect = self.payer_rpc

        receiver_patch = patch(
            "ledger.demo_credit.FiberGateway",
            return_value=self.receiver,
        )

        payer_patch = patch(
            "ledger.demo_credit.managed.payer_gateway",
            return_value=self.payer,
        )

        receiver_patch.start()
        payer_patch.start()

        self.addCleanup(receiver_patch.stop)
        self.addCleanup(payer_patch.stop)

    def create_user(self, role):
        user = {
            "id": str(uuid.uuid4()),
            "name": "Demo " + role,
            "role": role,
        }

        Record.objects.create(
            pk=user["id"],
            kind="user",
            data=user,
        )

        return user

    def payer_rpc(self, method, params):
        if method == "node_info":
            return {
                "chain_hash": demo_credit.TESTNET_CHAIN_HASH,
            }

        if method == "list_channels":
            return {
                "channels": [
                    {
                        "pubkey": self.operator_key,
                        "enabled": True,
                        "funding_udt_type_script": None,
                        "state": {
                            "state_name": "ChannelReady"
                        },
                        "local_balance": hex(self.capacity),
                    }
                ]
            }

        raise AssertionError(method)

    def test_customer_claim(self):
        result = demo_credit.claim(
            self.customer,
            self.code,
        )

        self.assertTrue(result["claimed"])

        self.assertEqual(
            result["available_shannons"],
            "2500000000",
        )

    def test_duplicate_claim(self):
        demo_credit.claim(self.customer, self.code)
        demo_credit.claim(self.customer, self.code)

        self.assertEqual(
            ManagedCreditGrant.objects.count(),
            1,
        )

        self.assertEqual(
            balance(
                "customer",
                self.customer["id"],
                "managed_available",
            ),
            2500000000,
        )

    def test_invalid_code(self):
        with self.assertRaises(ValueError):
            demo_credit.claim(self.customer, "wrong-code")

        self.assertEqual(
            ManagedCreditGrant.objects.count(),
            0,
        )

    def test_lender_claim(self):
        lender = self.create_user("lender")

        result = demo_credit.claim(lender, self.code)

        self.assertEqual(
            result["available_shannons"],
            "200000000",
        )

    def test_merchant_cannot_claim(self):
        merchant = self.create_user("merchant")

        with self.assertRaises(ValueError):
            demo_credit.claim(merchant, self.code)

    def test_insufficient_channel_liquidity(self):
        self.capacity = 100000000

        with self.assertRaises(ValueError):
            demo_credit.claim(self.customer, self.code)

        self.assertEqual(
            ManagedCreditGrant.objects.count(),
            0,
        )

    def test_global_claim_limit(self):
        with patch.dict(
            os.environ,
            {
                "AGIE_DEMO_CREDIT_MAX_TOTAL_SHANNONS":
                    "2500000000",
            },
        ):
            demo_credit.claim(self.customer, self.code)

            second_customer = self.create_user("customer")

            with self.assertRaises(ValueError):
                demo_credit.claim(
                    second_customer,
                    self.code,
                )

    def test_wrong_network(self):
        self.receiver.call.return_value = {
            "chain_hash": "wrong-network",
        }

        with self.assertRaises(FiberUnavailable):
            demo_credit.claim(self.customer, self.code)

        self.assertEqual(
            ManagedCreditGrant.objects.count(),
            0,
        )

    def test_disabled_credit(self):
        with patch.dict(
            os.environ,
            {"AGIE_DEMO_CREDIT_ENABLED": "0"},
        ):
            with self.assertRaises(ValueError):
                demo_credit.claim(self.customer, self.code)