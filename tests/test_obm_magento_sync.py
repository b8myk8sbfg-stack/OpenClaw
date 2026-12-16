import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from magento_agent.obm_fifo_csv import find_latest_fifo_csv, parse_fifo_costing_csv
from magento_agent.obm_products import ObmProduct, collapse_store_products
from magento_agent.obm_sync import MagentoSnapshot, build_sync_plan


MINI_FIFO = """ROBOMATICS (JOHOR) SDN BHD
Stock FIFO Cost Report
Criteria : As At Date [31/12/2026]
#,Stock Code,,Stock Name,,Category
,,,,Stock Book Qty (A),Stock Cost (B),Average Cost (B/A)
1,CDM2B2550,,CDM2B25-50,,SMCY
,30/07/2012,SALES RETURN,3605,1.0000,114.48,114.48
2,NEWSKU,,New Product,,OTHERS
3,ZEROCOST,,Zero,,X
,01/01/2020,PURCHASE,1,1.0000,0,0
"""


class ObmFifoCsvTests(unittest.TestCase):
    def test_parse_average_cost_b_over_a(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "fifo.csv"
            path.write_text(MINI_FIFO, encoding="utf-8")
            products = parse_fifo_costing_csv(path)
            self.assertEqual(products["CDM2B2550"].average_cost, Decimal("114.48"))
            self.assertEqual(products["CDM2B2550"].stock_name, "CDM2B25-50")
            self.assertIsNone(products["NEWSKU"].average_cost)
            self.assertEqual(products["ZEROCOST"].average_cost, Decimal("0"))

    def test_find_latest_prefers_fifo_letterhead(self):
        with tempfile.TemporaryDirectory() as directory:
            inbox = Path(directory)
            other = inbox / "random.csv"
            other.write_text("a,b\n1,2\n")
            fifo = inbox / "stock.csv"
            fifo.write_text(MINI_FIFO)
            self.assertEqual(find_latest_fifo_csv(inbox), fifo)


class ObmCollapseTests(unittest.TestCase):
    def test_store_qty_only_from_store_location(self):
        rows = [
            {
                "product_id": "A",
                "product_name": "Name A",
                "location": "SALES",
                "stock_qty": 9,
            },
            {
                "product_id": "B",
                "product_name": "Name B",
                "location": "STORE",
                "stock_qty": 3,
            },
        ]
        products = collapse_store_products(rows)
        self.assertEqual(products["A"].store_qty, Decimal("0"))
        self.assertEqual(products["B"].store_qty, Decimal("3"))


class ObmSyncPlanTests(unittest.TestCase):
    def test_create_update_disable_and_inquire(self):
        obm = {
            "KEEP": ObmProduct("KEEP", "Keep Name", Decimal("5"), "STORE"),
            "NEW": ObmProduct("NEW", "Brand New", Decimal("0"), "SALES"),
            "COSTED": ObmProduct("COSTED", "Costed", Decimal("2"), "STORE"),
        }
        from magento_agent.obm_fifo_csv import FifoCostRow

        fifo = {
            "COSTED": FifoCostRow("COSTED", "Costed", "", Decimal("10")),
            "NEW": FifoCostRow("NEW", "Brand New", "", None),
        }
        magento = {
            "KEEP": MagentoSnapshot("KEEP", "Keep Name", Decimal("5"), None, 1),
            "COSTED": MagentoSnapshot("COSTED", "Costed", Decimal("1"), Decimal("8"), 1),
            "ORPHAN": MagentoSnapshot("ORPHAN", "Gone", Decimal("0"), None, 1),
            "ORPHAN_OFF": MagentoSnapshot("ORPHAN_OFF", "Gone", Decimal("0"), None, 2),
        }
        plan = build_sync_plan(obm, fifo, magento)
        create_skus = {a.sku for a in plan.creates}
        self.assertEqual(create_skus, {"NEW"})
        self.assertTrue(plan.creates[0].fields["inquire"])
        disable_skus = {a.sku for a in plan.disables}
        self.assertEqual(disable_skus, {"ORPHAN"})
        update_by = {a.sku: a for a in plan.updates}
        self.assertIn("COSTED", update_by)
        self.assertEqual(update_by["COSTED"].fields["qty"], "2")
        self.assertEqual(update_by["COSTED"].fields["cost"], "10")
        self.assertNotIn("KEEP", update_by)

    def test_orphan_allowlist_skips_disable(self):
        from magento_agent.obm_fifo_csv import FifoCostRow

        obm = {"KEEP": ObmProduct("KEEP", "Keep", Decimal("1"), "STORE")}
        fifo: dict = {}
        magento = {
            "KEEP": MagentoSnapshot("KEEP", "Keep", Decimal("1"), None, 1),
            "ORPHAN": MagentoSnapshot("ORPHAN", "Gone", Decimal("0"), None, 1),
            "PROTECTED": MagentoSnapshot("PROTECTED", "Keep Me", Decimal("0"), None, 1),
        }
        plan = build_sync_plan(
            obm, fifo, magento, orphan_allowlist={"PROTECTED"}
        )
        self.assertEqual({a.sku for a in plan.disables}, {"ORPHAN"})

        plan_off = build_sync_plan(obm, fifo, magento, disable_orphans=False)
        self.assertEqual(plan_off.disables, [])


if __name__ == "__main__":
    unittest.main()
