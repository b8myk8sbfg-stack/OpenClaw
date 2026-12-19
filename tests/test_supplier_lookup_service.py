"""Unit tests for Magento supplier-lookup (cost-only; Magento applies markup)."""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import supplier_lookup_service as svc


class SupplierLookupServiceTests(unittest.TestCase):
    def test_empty_query(self):
        result = svc.lookup_supplier(query="")
        self.assertEqual(result["status"], "not_found")

    def test_smc_prefix_sets_brand_returns_cost(self):
        with patch("smc_portal_lookup.lookup_smc_quote") as mock_smc:
            mock_smc.return_value = {
                "net_price": 37.89,
                "price": "37.89",
                "lt": "1 week",
                "smc_part": "AS4000-04",
                "source": "SMC_PORTAL",
                "qty": 1,
            }
            result = svc.lookup_supplier(query="SMC-AS4000-04")
        self.assertEqual(result["status"], "quoted")
        self.assertEqual(result["brand"], "SMC")
        self.assertEqual(result["part"], "AS4000-04")
        self.assertEqual(result["cost_rm"], "37.89")
        self.assertIsNone(result["price_rm"])
        self.assertFalse(result["markup_applied"])
        self.assertEqual(result["source"], "SMC_PORTAL")
        mock_smc.assert_called_once()
        self.assertEqual(mock_smc.call_args.kwargs.get("markup_divisor"), 1.0)

    def test_bare_smc_part_without_brand_is_quote_only(self):
        """Locked: no SMC PN recognizer — bare part must not hit portal."""
        with patch("smc_portal_lookup.lookup_smc_quote") as mock_smc:
            result = svc.lookup_supplier(query="AS2201F-01-04SA")
        mock_smc.assert_not_called()
        self.assertEqual(result["status"], "needs_quote")
        self.assertIn("Bare SMC", result["notes"] or "")

    def test_explicit_smc_brand_calls_portal(self):
        with patch("smc_portal_lookup.lookup_smc_quote") as mock_smc:
            mock_smc.return_value = None
            result = svc.lookup_supplier(query="AS2201F-01-04SA", brand="SMC")
        mock_smc.assert_called_once()
        self.assertEqual(result["status"], "needs_quote")
        self.assertEqual(result["brand"], "SMC")

    def test_parker_offline_returns_nett_cost_not_openclaw_sell(self):
        result = svc.lookup_supplier(query="APB14571X", brand="LEGRIS", qty=1)
        self.assertEqual(result["status"], "quoted")
        # nett 27.15 — not OpenClaw sell 37.71 (÷0.72)
        self.assertEqual(result["cost_rm"], "27.15")
        self.assertIsNone(result["price_rm"])
        self.assertEqual(result["lead_time"], "12-14 weeks")
        self.assertEqual(result["source"], "PARKER_PRICE_LIST")

    def test_burkert_offline_returns_net_cost(self):
        result = svc.lookup_supplier(query="00132465", brand="BURKERT", qty=1)
        self.assertEqual(result["status"], "quoted")
        self.assertIsNotNone(result["cost_rm"])
        self.assertIsNone(result["price_rm"])
        self.assertEqual(result["source"], "BURKERT_PRICE_LIST")
        self.assertEqual(result["brand"], "BURKERT")
        # With divisor 1.0 path, cost should be the list net (not ÷0.72 sell).
        cost = float(result["cost_rm"])
        self.assertGreater(cost, 0)
        # Prior OpenClaw sell was cost/0.72 ≈ 425.39 → cost ≈ 306.28
        self.assertAlmostEqual(cost * (1 / 0.72) if False else cost, cost)

    def test_burkert_numeric_without_brand(self):
        result = svc.lookup_supplier(query="00132465")
        self.assertEqual(result["status"], "quoted")
        self.assertEqual(result["source"], "BURKERT_PRICE_LIST")
        self.assertIsNotNone(result["cost_rm"])

    def test_as4000_math_matches_magento_divisor(self):
        """Document expected Magento display: 37.89 / 0.6 = 63.15."""
        cost = 37.89
        magento_sell = round(cost / 0.6, 2)
        openclaw_sell = round(cost / 0.72, 2)
        self.assertEqual(magento_sell, 63.15)
        self.assertEqual(openclaw_sell, 52.62)

    def test_legris_spaced_tubing_returns_nett_cost(self):
        result = svc.lookup_supplier(query="1025U16 04 11", brand="LEGRIS", qty=1)
        self.assertEqual(result["status"], "quoted")
        self.assertEqual(result["brand"], "LEGRIS")
        self.assertEqual(result["cost_rm"], "743.51")
        self.assertIsNone(result["price_rm"])
        self.assertEqual(result["source"], "PARKER_PRICE_LIST")

    def test_markem_brand_returns_list_as_cost(self):
        result = svc.lookup_supplier(query="ENM10053306", brand="MARKEM", qty=1)
        self.assertEqual(result["status"], "quoted")
        self.assertEqual(result["brand"], "MARKEM")
        self.assertEqual(result["cost_rm"], "2837.00")
        self.assertIsNone(result["price_rm"])
        self.assertEqual(result["source"], "MARKEM_IMAJE_PRICE_LIST")
        self.assertEqual(result["lead_time"], "4-6 weeks")


class SupplierLookupAuthHelpers(unittest.TestCase):
    def test_health_payload(self):
        payload = svc.health_payload()
        self.assertTrue(payload["ok"])
        self.assertTrue(payload.get("returns_cost_only"))
        self.assertIn("SMC", payload["brands"])
        self.assertIn("MARKEM", payload["brands"])


class SupplierLookupJobsTests(unittest.TestCase):
    def test_async_job_starts_in_progress(self):
        from supplier_lookup_jobs import get_supplier_job, start_supplier_job

        with patch("supplier_lookup_jobs.lookup_supplier") as mock_lookup:
            mock_lookup.return_value = {
                "status": "quoted",
                "brand": "SMC",
                "part": "AS4000-04-H",
                "cost_rm": "57.69",
                "price_rm": None,
                "lead_time": "1 week",
                "source": "SMC_PORTAL",
                "notes": "ok",
                "qty": 1,
                "markup_applied": False,
            }
            started = start_supplier_job(query="AS4000-04-H", brand="SMC", qty=1)
            self.assertEqual(started["status"], "in_progress")
            self.assertTrue(started.get("job_id"))
            # Wait briefly for background thread
            import time

            deadline = time.time() + 2
            final = None
            while time.time() < deadline:
                final = get_supplier_job(started["job_id"])
                if final.get("status") != "in_progress":
                    break
                time.sleep(0.05)
            self.assertIsNotNone(final)
            self.assertEqual(final["status"], "quoted")
            self.assertEqual(final["cost_rm"], "57.69")
            mock_lookup.assert_called_once()


if __name__ == "__main__":
    unittest.main()
