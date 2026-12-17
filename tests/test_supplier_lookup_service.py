"""Unit tests for Magento supplier-lookup Phase 1 (no live SMC portal)."""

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

    def test_smc_prefix_sets_brand(self):
        with patch("openclaw_inquiry_engine._try_smc_portal_row") as mock_smc:
            mock_smc.return_value = {
                "price": "12.34",
                "lt": "1 week",
                "brand": "SMC",
                "source": "SMC_PORTAL",
                "customer_part": "AS2201F-01-04SA",
                "needs_supplier": False,
            }
            result = svc.lookup_supplier(query="SMC-AS2201F-01-04SA")
        self.assertEqual(result["status"], "quoted")
        self.assertEqual(result["brand"], "SMC")
        self.assertEqual(result["part"], "AS2201F-01-04SA")
        self.assertEqual(result["price_rm"], "12.34")
        self.assertEqual(result["source"], "SMC_PORTAL")
        mock_smc.assert_called_once()

    def test_bare_smc_part_without_brand_is_quote_only(self):
        """Locked: no SMC PN recognizer — bare part must not hit portal."""
        with patch("openclaw_inquiry_engine._try_smc_portal_row") as mock_smc:
            result = svc.lookup_supplier(query="AS2201F-01-04SA")
        mock_smc.assert_not_called()
        self.assertEqual(result["status"], "needs_quote")
        self.assertIn("Bare SMC", result["notes"] or "")

    def test_explicit_smc_brand_calls_portal(self):
        with patch("openclaw_inquiry_engine._try_smc_portal_row") as mock_smc:
            mock_smc.return_value = None
            result = svc.lookup_supplier(query="AS2201F-01-04SA", brand="SMC")
        mock_smc.assert_called_once()
        self.assertEqual(result["status"], "needs_quote")
        self.assertEqual(result["brand"], "SMC")

    def test_parker_offline_quote(self):
        result = svc.lookup_supplier(query="APB14571X", brand="LEGRIS", qty=1)
        self.assertEqual(result["status"], "quoted")
        self.assertEqual(result["price_rm"], "37.71")
        self.assertEqual(result["lead_time"], "12-14 weeks")
        self.assertEqual(result["source"], "PARKER_PRICE_LIST")

    def test_burkert_offline_quote(self):
        result = svc.lookup_supplier(query="00132465", brand="BURKERT", qty=1)
        self.assertEqual(result["status"], "quoted")
        self.assertIsNotNone(result["price_rm"])
        self.assertEqual(result["source"], "BURKERT_PRICE_LIST")
        self.assertEqual(result["brand"], "BURKERT")

    def test_burkert_numeric_without_brand(self):
        result = svc.lookup_supplier(query="00132465")
        self.assertEqual(result["status"], "quoted")
        self.assertEqual(result["source"], "BURKERT_PRICE_LIST")


class SupplierLookupAuthHelpers(unittest.TestCase):
    def test_health_payload(self):
        payload = svc.health_payload()
        self.assertTrue(payload["ok"])
        self.assertIn("SMC", payload["brands"])


if __name__ == "__main__":
    unittest.main()
