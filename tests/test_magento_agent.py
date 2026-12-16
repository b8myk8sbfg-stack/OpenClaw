import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from magento_agent.client import CurrentValues, MagentoAPIError, build_oauth_header
from magento_agent.input_file import (
    UpdateRow,
    group_prices_from_cost,
    load_updates,
    selling_price_from_cost,
)
from magento_agent.service import apply_plan, build_plan

STOCK_VALUE_REPORT = Path(
    "/Users/evon/OpenClaw/Agent2/Stock Value Report 20261103.xlsx"
)


class FakeMagentoClient:
    def __init__(self):
        self.values = {
            "SKU-1": CurrentValues(Decimal("10.00"), Decimal("5"), Decimal("7.00")),
            "SKU-2": CurrentValues(Decimal("20.00"), Decimal("1"), Decimal("10.00")),
        }
        self.price_updates = []
        self.stock_updates = []
        self.cost_updates = []
        self.created = []
        self.group_price_updates = []

    def get_current_values(self, sku):
        if sku not in self.values:
            raise MagentoAPIError(
                "Magento API 404: The product that was requested doesn't exist.",
                status_code=404,
            )
        return self.values[sku]

    def create_product(self, sku, name, price, quantity, cost=None):
        self.created.append((sku, name, price, quantity, cost))
        self.values[sku] = CurrentValues(price or Decimal("0"), quantity, cost)

    def update_price(self, sku, price):
        self.price_updates.append((sku, price))

    def update_stock(self, sku, stock):
        self.stock_updates.append((sku, stock))

    def update_cost(self, sku, cost):
        self.cost_updates.append((sku, cost))

    def update_group_prices(self, sku, prices):
        self.group_price_updates.append((sku, prices))


def _write_stock_value_xlsx(path: Path) -> None:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(["ROBOMATICS (JOHOR) SDN BHD"])
    sheet.append(["Stock Value Report"])
    sheet.append(["Criteria : Stock Book Qty and Value as at [ 11/2026 ].   Stock Value Based on FIFO Cost."])
    sheet.append(["FIFO"])
    sheet.append(
        ["#", "Stock Code", "Stock Name", "Category", "Total Qty", "Base", "Total Value", "Unit Cost"]
    )
    sheet.append(["", "", "", "", "(A)", "Unit", "(B)", "(B/A)"])
    sheet.append(["1", "1195", "2030-A-2-40", "BKBU4", "1", "", "349.65", "349.65"])
    sheet.append(["2", "0103 06 13", "0103 06 13", "LGFT", "18", "PCE", "0", "0"])
    sheet.append(["3", "0121 10 10", "0121 10 10", "LGFT", "9", "", "27.65", "3.07"])
    sheet.append(["", "", "", "", "", "", "Total Stock Value :", "330430.53"])
    sheet.append(["End of Report"])
    book.save(path)


class MagentoAgentTests(unittest.TestCase):
    def test_load_csv_preserves_sku_and_optional_values(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "updates.csv"
            path.write_text(
                "sku,stock,price\n00123,7,12.50\nSKU-2,,20\n",
                encoding="utf-8",
            )
            rows = load_updates(path)

        self.assertEqual(rows[0].sku, "00123")
        self.assertEqual(rows[0].stock, Decimal("7"))
        self.assertEqual(rows[0].price, Decimal("12.50"))
        self.assertIsNone(rows[1].stock)

    def test_oauth_header_is_signed(self):
        header = build_oauth_header(
            "GET",
            "https://www.robomatics.sg/rest/V1/products/4501%2006%2019",
            consumer_key="ck",
            consumer_secret="cs",
            token="tk",
            token_secret="ts",
            nonce="abc",
            timestamp="1700000000",
        )
        self.assertTrue(header.startswith("OAuth "))
        self.assertIn("oauth_signature=", header)
        self.assertIn('oauth_token="tk"', header)

    def test_group_prices_use_configured_divisors(self):
        prices = group_prices_from_cost(Decimal("3.07"))
        self.assertEqual(prices["END USER"], Decimal("4.39"))
        self.assertEqual(prices["Retailer"], Decimal("4.09"))
        self.assertEqual(prices["Wholesale"], Decimal("3.84"))
        self.assertEqual(prices["RoboCEO"], Decimal("3.07"))

    def test_selling_price_is_fifo_divided_by_zero_point_six(self):
        self.assertEqual(
            selling_price_from_cost(Decimal("349.65")),
            Decimal("582.75"),
        )
        self.assertEqual(
            selling_price_from_cost(Decimal("3.07")),
            Decimal("5.12"),
        )

    def test_stock_value_report_uses_qty_and_fifo_markup(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "stock_value.xlsx"
            _write_stock_value_xlsx(path)
            rows = load_updates(path)

        by_sku = {row.sku: row for row in rows}
        self.assertEqual(set(by_sku), {"1195", "0103 06 13", "0121 10 10"})

        first = by_sku["1195"]
        self.assertEqual(first.stock, Decimal("1"))
        self.assertEqual(first.cost, Decimal("349.65"))
        self.assertEqual(first.price, Decimal("582.75"))
        self.assertEqual(first.name, "2030-A-2-40")

        zero = by_sku["0103 06 13"]
        self.assertEqual(zero.stock, Decimal("18"))
        self.assertIsNone(zero.cost)
        self.assertIsNone(zero.price)
        self.assertIn("FIFO cost is 0", zero.warning)

        marked = by_sku["0121 10 10"]
        self.assertEqual(marked.stock, Decimal("9"))
        self.assertEqual(marked.cost, Decimal("3.07"))
        self.assertEqual(marked.price, Decimal("5.12"))

    @unittest.skipUnless(STOCK_VALUE_REPORT.is_file(), "OBM stock value report not present")
    def test_real_stock_value_report(self):
        rows = load_updates(STOCK_VALUE_REPORT)
        self.assertEqual(len(rows), 863)
        first = next(row for row in rows if row.sku == "1195")
        self.assertEqual(first.stock, Decimal("1"))
        self.assertEqual(first.cost, Decimal("349.65"))
        self.assertEqual(first.price, Decimal("582.75"))

    def test_dry_run_does_not_write(self):
        client = FakeMagentoClient()
        rows = [UpdateRow(2, "SKU-1", Decimal("8"), Decimal("11.00"), Decimal("8.00"))]
        plan = build_plan(client, rows)

        self.assertTrue(plan[0].stock_changed)
        self.assertTrue(plan[0].price_changed)
        self.assertTrue(plan[0].cost_changed)
        self.assertEqual(client.stock_updates, [])
        self.assertEqual(client.price_updates, [])
        self.assertEqual(client.cost_updates, [])

    def test_apply_writes_approved_changes(self):
        client = FakeMagentoClient()
        rows = [UpdateRow(2, "SKU-1", Decimal("8"), Decimal("11.00"), Decimal("8.00"))]
        plan = build_plan(client, rows)
        apply_plan(client, plan)

        self.assertEqual(client.stock_updates, [("SKU-1", Decimal("8"))])
        self.assertEqual(client.price_updates, [("SKU-1", Decimal("11.00"))])
        self.assertEqual(client.cost_updates, [("SKU-1", Decimal("8.00"))])
        self.assertEqual(plan[0].status, "applied")
        self.assertEqual(client.group_price_updates[0][0], "SKU-1")
        self.assertEqual(client.group_price_updates[0][1]["RoboCEO"], Decimal("8.00"))
        self.assertEqual(client.group_price_updates[0][1]["END USER"], Decimal("11.43"))

    def test_missing_sku_is_created_on_apply(self):
        client = FakeMagentoClient()
        rows = [
            UpdateRow(
                2,
                "1195",
                Decimal("1"),
                Decimal("582.75"),
                Decimal("349.65"),
                "",
                "2030-A-2-40",
            )
        ]
        plan = build_plan(client, rows)
        self.assertEqual(plan[0].status, "missing")
        self.assertEqual(client.created, [])

        apply_plan(client, plan)

        self.assertEqual(plan[0].status, "created")
        self.assertEqual(
            client.created,
            [("1195", "2030-A-2-40", Decimal("582.75"), Decimal("1"), Decimal("349.65"))],
        )
        self.assertEqual(client.price_updates, [])
        self.assertEqual(client.group_price_updates[0][0], "1195")
        self.assertEqual(client.group_price_updates[0][1]["RoboCEO"], Decimal("349.65"))

    def test_large_price_change_is_blocked(self):
        client = FakeMagentoClient()
        rows = [UpdateRow(2, "SKU-2", None, Decimal("100.00"))]
        plan = build_plan(client, rows)
        apply_plan(client, plan)

        self.assertEqual(client.price_updates, [])
        self.assertEqual(plan[0].status, "blocked")

    def test_zero_fifo_cost_still_updates_stock(self):
        client = FakeMagentoClient()
        rows = [
            UpdateRow(
                2,
                "SKU-1",
                Decimal("8"),
                None,
                None,
                "FIFO cost is 0; cost and selling price not updated",
            )
        ]
        plan = build_plan(client, rows)
        apply_plan(client, plan)

        self.assertEqual(client.stock_updates, [("SKU-1", Decimal("8"))])
        self.assertEqual(client.price_updates, [])
        self.assertEqual(client.cost_updates, [])
        self.assertEqual(plan[0].status, "applied")


if __name__ == "__main__":
    unittest.main()
