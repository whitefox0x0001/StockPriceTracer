import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from app.services.portfolio import calculate_costs


def tx(kind, qty, price, fee, tax, day, identity):
    return SimpleNamespace(
        transaction_type=kind, quantity=Decimal(str(qty)),
        unit_price=Decimal(str(price)), fee=Decimal(str(fee)),
        tax=Decimal(str(tax)), trade_date=day, transaction_id=identity,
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

    def test_oversell_is_rejected(self):
        rows = [
            tx("BUY", 100, 10, 0, 0, date(2026, 1, 1), 1),
            tx("SELL", 101, 12, 0, 0, date(2026, 1, 2), 2),
        ]
        with self.assertRaises(ValueError):
            calculate_costs(rows)


if __name__ == "__main__":
    unittest.main()
