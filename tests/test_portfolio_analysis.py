import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from app.services.portfolio_analysis import (
    allocation, contributors, format_quantity, per_share_cost, pnl_totals, summarize_positions,
)


def tx(kind, qty, price, day, identity, total_cost=None, fee=0, tax=0):
    return SimpleNamespace(
        transaction_type=kind, quantity=Decimal(str(qty)), unit_price=Decimal(str(price)),
        fee=Decimal(str(fee)), tax=Decimal(str(tax)), trade_date=day, transaction_id=identity,
        total_cost=None if total_cost is None else Decimal(str(total_cost)),
    )


def sample_ledger():
    return {
        1: ({"symbol": "2330", "name": "台積電"}, [
            tx("BUY", 1000, 100, date(2026, 1, 1), 1, total_cost="100000"),
            tx("SELL", 500, 120, date(2026, 1, 5), 2),            # 已實現 +10,000
        ]),
        2: ({"symbol": "0050", "name": "元大台灣50"}, [
            tx("BUY", 200, 50, date(2026, 1, 2), 3, total_cost="10000"),
        ]),
        3: ({"symbol": "2603", "name": "長榮"}, [                  # 已出清、虧損
            tx("BUY", 1000, 200, date(2026, 1, 3), 4, total_cost="200000"),
            tx("SELL", 1000, 190, date(2026, 1, 6), 5),           # 已實現 -10,000
        ]),
    }


PRICES = {1: Decimal("130"), 2: Decimal("45"), 3: Decimal("195")}


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.rows = summarize_positions(sample_ledger(), PRICES, "fifo")
        self.by_symbol = {r["symbol"]: r for r in self.rows}

    def test_per_share_cost(self):
        self.assertEqual(per_share_cost(Decimal("100142"), Decimal("1000")), Decimal("100.142"))
        with self.assertRaises(ValueError):
            per_share_cost(Decimal("1"), Decimal("0"))

    def test_format_quantity(self):
        self.assertEqual(format_quantity(Decimal("2500")), "2 張 500 股")
        self.assertEqual(format_quantity(Decimal("3000")), "3 張")
        self.assertEqual(format_quantity(Decimal("20")), "20 股")

    def test_realized_and_unrealized_are_separate(self):
        tsmc = self.by_symbol["2330"]
        self.assertEqual(tsmc["realized"], Decimal("10000"))
        self.assertEqual(tsmc["unrealized"], Decimal("130") * 500 - Decimal("50000"))  # 15,000
        t = pnl_totals(self.rows)
        self.assertEqual(t["realized"], Decimal("0"))        # +10,000 與 -10,000
        self.assertEqual(t["unrealized"], Decimal("15000") + Decimal("-1000"))
        self.assertEqual(t["total"], t["realized"] + t["unrealized"])

    def test_closed_position_keeps_realized_loss(self):
        evergreen = self.by_symbol["2603"]
        self.assertEqual(evergreen["quantity"], Decimal("0"))
        self.assertEqual(evergreen["realized"], Decimal("-10000"))
        self.assertEqual(evergreen["unrealized"], Decimal("0"))

    def test_missing_price_is_flagged_not_zeroed(self):
        rows = summarize_positions(sample_ledger(), {1: Decimal("130")}, "fifo")
        t = pnl_totals(rows)
        self.assertEqual(sorted(t["missing_price"]), ["0050"])

    def test_allocation_by_market_value_and_cost(self):
        by_value = allocation(self.rows, "market_value")
        self.assertEqual([i["label"] for i in by_value], ["2330 台積電", "0050 元大台灣50"])
        self.assertAlmostEqual(float(sum(i["share"] for i in by_value)), 1.0)
        self.assertEqual(by_value[0]["value"], Decimal("65000"))
        by_cost = allocation(self.rows, "total_cost")
        self.assertEqual(by_cost[0]["value"], Decimal("50000"))

    def test_contributors(self):
        profit = contributors(self.rows, "profit")
        loss = contributors(self.rows, "loss")
        self.assertEqual(profit[0]["symbol"], "2330")
        self.assertEqual(profit[0]["total_pnl"], Decimal("25000"))
        self.assertEqual(profit[0]["share"], Decimal("1"))
        self.assertEqual(loss[0]["symbol"], "2603")       # -10,000 最大虧損
        self.assertEqual(loss[1]["symbol"], "0050")       # -1,000
        self.assertEqual(loss[0]["share"], Decimal("10000") / Decimal("11000"))

    def test_moving_average_method_differs_from_fifo(self):
        ledger = {1: ({"symbol": "X", "name": ""}, [
            tx("BUY", 100, 10, date(2026, 1, 1), 1, total_cost="1000"),
            tx("BUY", 100, 20, date(2026, 1, 2), 2, total_cost="2000"),
            tx("SELL", 100, 30, date(2026, 1, 3), 3),
        ])}
        fifo = summarize_positions(ledger, {1: Decimal("30")}, "fifo")[0]
        avg = summarize_positions(ledger, {1: Decimal("30")}, "moving_average")[0]
        self.assertEqual(fifo["realized"], Decimal("2000"))   # 3000 - 1000
        self.assertEqual(avg["realized"], Decimal("1500"))    # 3000 - 1500


if __name__ == "__main__":
    unittest.main()
