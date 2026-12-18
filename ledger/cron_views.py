import hmac
import io
import logging
import os
import time

import psycopg

from django.core.management import call_command
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST


logger = logging.getLogger(__name__)

CRON_LOCK_ID = 8427823701


@csrf_exempt
@require_POST
def run_jobs(request):
    secret = os.getenv("AGIE_CRON_SECRET", "")
    authorization = request.headers.get("Authorization", "")

    # Authenticate the Supabase cron request.
    if len(secret) < 32 or not hmac.compare_digest(
        authorization.encode(),
        f"Bearer {secret}".encode(),
    ):
        return JsonResponse(
            {"error": "Unauthorized"},
            status=401,
        )

    # Allow the operator to disable scheduled processing.
    if os.getenv("AGIE_CRON_ENABLED") != "1":
        return JsonResponse(
            {"error": "Scheduled processing disabled"},
            status=503,
        )

    jobs = [
        ("process_managed_payments", {}),
        ("reconcile_fiber", {"limit": 10}),
        ("reconcile_loan_deposits", {}),
        ("process_fiber_transfers", {}),
    ]

    # Independently verify previously submitted CKB receipts.
    if os.getenv("CKB_RPC"):
        jobs.append(("check_ckb_anchors", {}))

    # Enable submission only when the relayer is ready.
    if os.getenv("AGIE_CRON_ANCHORS_ENABLED") == "1":
        if not all(
            os.getenv(key)
            for key in (
                "CKB_RPC",
                "AGIE_RELAYER_URL",
                "AGIE_RELAYER_TOKEN",
            )
        ):
            return JsonResponse(
                {"error": "Relayer configuration incomplete"},
                status=503,
            )

        jobs.append(
            ("submit_ckb_anchors", {"limit": 1})
        )

    results = []
    started = time.monotonic()

    try:
        # Use a separate PostgreSQL connection to prevent
        # overlapping cron executions without wrapping
        # payment operations in one database transaction.
        with psycopg.connect(
            os.environ["DATABASE_URL"],
            connect_timeout=5,
        ) as lock_connection:

            with lock_connection.cursor() as cursor:
                cursor.execute(
                    "SET LOCAL idle_in_transaction_session_timeout = '5min'"
                )

                cursor.execute(
                    "SELECT pg_try_advisory_xact_lock(%s)",
                    (CRON_LOCK_ID,),
                )

                acquired = cursor.fetchone()[0]

            if not acquired:
                return JsonResponse({
                    "status": "skipped",
                    "reason": "Another job cycle is running",
                })

            for command, options in jobs:

                # Defer remaining commands if this cycle
                # has already been running for 90 seconds.
                if time.monotonic() - started >= 90:
                    results.append({
                        "job": command,
                        "status": "deferred",
                    })
                    continue

                errors = io.StringIO()

                try:
                    call_command(
                        command,
                        stderr=errors,
                        **options,
                    )

                    warnings = errors.getvalue().strip()

                    if warnings:
                        logger.warning(
                            "Agie cron: %s reported warnings",
                            command,
                        )

                    results.append({
                        "job": command,
                        "status": (
                            "completed_with_warnings"
                            if warnings
                            else "completed"
                        ),
                    })

                except Exception as exc:
                    logger.error(
                        "Agie cron: %s failed: %s",
                        command,
                        type(exc).__name__,
                    )

                    results.append({
                        "job": command,
                        "status": "failed",
                    })

        failed = any(
            result["status"] == "failed"
            for result in results
        )

        return JsonResponse(
            {
                "status": (
                    "partial_failure"
                    if failed
                    else "cycle_finished"
                ),
                "jobs": results,
                "duration_seconds": round(
                    time.monotonic() - started,
                    2,
                ),
            },
            status=503 if failed else 200,
        )

    except Exception as exc:
        logger.error(
            "Agie cron unavailable: %s",
            type(exc).__name__,
        )

        return JsonResponse(
            {"error": "Job processor unavailable"},
            status=503,
        )