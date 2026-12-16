import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from app.services.portfolio import calculate_costs


def tx(kind, qty, price, fee, tax, day, identity, total_cost=None):
    return SimpleNamespace(
        transaction_type=kind, quantity=Decimal(str(qty)),
        unit_price=Decimal(str(price)), fee=Decimal(str(fee)),
        tax=Decimal(str(tax)), trade_date=day, transaction_id=identity,
        total_cost=None if total_cost is None else Decimal(str(total_cost)),
    )


class PortfolioCostTests(unittest.TestCase):
    def test_fifo_and_moving_average_are_both_calculated(self):
        rows = [
            tx("BUY", 100, 10, 10, 0, date(2026, 1, 1), 1),
            tx("BUY", 100, 20, 10, 0, date(2026, 1, 2), 2),
            tx("SELL", 150, 25, 10, 20, date(2026, 1, 3), 3),
        ]
        result = calculate_costs(rows)
        self.assertEqual(result["fifo"]["quantity"], Decimal("50"))
        self.assertEqual(result["fifo"]["total_cost"], Decimal("1005"))
        self.assertEqual(result["fifo"]["realized_profit"], Decimal("1705"))
        self.assertEqual(result["moving_average"]["quantity"], Decimal("50"))
        self.assertEqual(result["moving_average"]["total_cost"], Decimal("755.0"))
        self.assertEqual(result["moving_average"]["realized_profit"], Decimal("1455.0"))

    def test_buy_total_cost_is_used_as_entered(self):
        # 1 張（1,000 股）總成本 100,142（含手續費等）→ 每股 100.142，不再另加手續費
        rows = [
            tx("BUY", 1000, 100.142, 0, 0, date(2026, 1, 1), 1, total_cost="100142"),
            tx("SELL", 400, 110, 0, 0, date(2026, 1, 2), 2),
        ]
        result = calculate_costs(rows)
        for method in ("fifo", "moving_average"):
            self.assertEqual(result[method]["quantity"], Decimal("600"))
            self.assertEqual(result[method]["total_cost"], Decimal("60085.2"))
            self.assertEqual(result[method]["realized_profit"], Decimal("3943.2"))

    def test_odd_lot_and_lot_buys_mix_in_fifo(self):
        rows = [
            tx("BUY", 1000, 50, 0, 0, date(2026, 1, 1), 1, total_cost="50100"),   # 整張 每股 50.1
            tx("BUY", 300, 60, 0, 0, date(2026, 1, 2), 2, total_cost="18020"),    # 零股
            tx("SELL", 1100, 70, 0, 0, date(2026, 1, 3), 3),
        ]
        result = calculate_costs(rows)
        # FIFO：先賣完 1000 股（50100），再賣 100 股零股（18020 × 100/300）
        self.assertEqual(result["fifo"]["realized_profit"], Decimal("77000") - Decimal("50100") - Decimal("18020") / 3)
        self.assertEqual(result["fifo"]["quantity"], Decimal("200"))

    def test_non_positive_total_cost_rejected(self):
        with self.assertRaises(ValueError):
            calculate_costs([tx("BUY", 1000, 10, 0, 0, date(2026, 1, 1), 1, total_cost="0")])

    def test_oversell_is_rejected(self):
        rows = [
            tx("BUY", 100, 10, 0, 0, date(2026, 1, 1), 1),
            tx("SELL", 101, 12, 0, 0, date(2026, 1, 2), 2),
        ]
        with self.assertRaises(ValueError):
            calculate_costs(rows)


if __name__ == "__main__":
    unittest.main()
