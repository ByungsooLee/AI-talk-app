"""Billing: auto-stop, concurrent reservations, Budget C scopes, fail-closed."""

from __future__ import annotations

import threading
import unittest

from teatender_v2.billing.controller import BillingController, KNOWN_RATES_JPY_PER_MIN
from teatender_v2.config.settings import Settings
from teatender_v2.db.sqlite_repo import SqliteRepository


class BillingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SqliteRepository(":memory:")
        self.settings = Settings(
            production_monthly_budget_jpy=100.0,
            development_monthly_budget_jpy=50.0,
            auto_stop_ratio=1.0,
            warn_ratio=0.85,
        )
        self.billing = BillingController(self.repo, self.settings)

    def tearDown(self) -> None:
        self.repo.close()

    def test_free_reserve_ok(self) -> None:
        r = self.billing.reserve("mock", 120, scope="production", lane="free")
        self.assertTrue(r.ok)
        self.assertEqual(r.estimated_jpy, 0.0)

    def test_billed_forbidden(self) -> None:
        r = self.billing.reserve("openai_live_av", 60, scope="production", lane="paid")
        self.assertFalse(r.ok)
        self.assertEqual(r.reason, "billed_api_forbidden")

    def test_pricing_unknown_blocks(self) -> None:
        r = self.billing.reserve("totally_unknown_api", 60, scope="production", lane="free")
        self.assertFalse(r.ok)
        self.assertEqual(r.reason, "pricing_unknown")

    def test_production_and_development_separate(self) -> None:
        # Inject a production spend via settling a custom reservation by temporarily
        # adding a known non-zero free-ish rate for test — use development scope with
        # a patched rate on a free-named api that has cost in KNOWN map.
        # Prefer: write settled rows directly to simulate prior spend.
        from teatender_v2.billing.controller import month_key, utc_now_iso
        import uuid

        mk = month_key()
        self.repo.execute(
            "INSERT INTO budget_reservations "
            "(id, month_key, scope, session_id, api_name, estimated_jpy, status, created_at, settled_at, actual_jpy) "
            "VALUES (?, ?, 'production', NULL, 'manual', 80, 'settled', ?, ?, 80)",
            (str(uuid.uuid4()), mk, utc_now_iso(), utc_now_iso()),
        )
        # production nearly full — but mock free still reserves 0
        r_prod = self.billing.reserve("mock", 60, scope="production", lane="free")
        self.assertTrue(r_prod.ok)
        # development untouched
        spent_d, reserved_d = self.billing.spent_and_reserved("development")
        self.assertEqual(spent_d, 0.0)
        snap = self.billing.snapshot()
        self.assertEqual(snap["production"]["spent_jpy"], 80.0)
        self.assertEqual(snap["development"]["spent_jpy"], 0.0)

    def test_concurrent_reservations_no_double_spend(self) -> None:
        # Use a temporary known rate > 0 under a free-named key for concurrency stress
        KNOWN_RATES_JPY_PER_MIN["gemini_free_live"] = 40.0  # ¥40/min
        repo = SqliteRepository(":memory:")
        try:
            settings = Settings(
                production_monthly_budget_jpy=50.0,
                development_monthly_budget_jpy=50.0,
                auto_stop_ratio=1.0,
            )
            billing = BillingController(repo, settings)
            results = []

            def worker():
                # 60s → ¥40 estimated — only one should succeed under 50 cap
                results.append(
                    billing.reserve(
                        "gemini_free_live", 60, scope="production", lane="free"
                    )
                )

            threads = [threading.Thread(target=worker) for _ in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            ok_count = sum(1 for r in results if r.ok)
            # With IMMEDIATE transactions, at most one 40-yen reserve fits in 50
            self.assertLessEqual(ok_count, 1)
            self.assertGreaterEqual(ok_count, 1)
        finally:
            KNOWN_RATES_JPY_PER_MIN["gemini_free_live"] = 0.0
            repo.close()

    def test_metering_fail_closed(self) -> None:
        r = self.billing.reserve("mock", 30, scope="development", lane="free")
        self.assertTrue(r.ok)
        ok, reason = self.billing.settle(r.reservation_id, metering_ok=False)
        self.assertTrue(ok)
        self.assertEqual(reason, "metering_failed_fail_closed")
        stop, sreason = self.billing.stop_new_paid_work("development")
        self.assertTrue(stop)
        self.assertEqual(sreason, "metering_failed")

    def test_auto_stop_ratio(self) -> None:
        from teatender_v2.billing.controller import month_key, utc_now_iso
        import uuid

        mk = month_key()
        self.repo.execute(
            "INSERT INTO budget_reservations "
            "(id, month_key, scope, session_id, api_name, estimated_jpy, status, created_at, settled_at, actual_jpy) "
            "VALUES (?, ?, 'production', NULL, 'manual', 100, 'settled', ?, ?, 100)",
            (str(uuid.uuid4()), mk, utc_now_iso(), utc_now_iso()),
        )
        stop, reason = self.billing.should_auto_stop("production")
        self.assertTrue(stop)
        self.assertIn("budget_auto_stop", reason)


if __name__ == "__main__":
    unittest.main()
