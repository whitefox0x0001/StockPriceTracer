"""Portfolio cost calculations for Taiwan-listed stocks and ETFs.

All monetary arithmetic uses Decimal. Transactions are replayed in chronological
order so edits/deletions automatically recalculate both cost methods.
"""
from decimal import Decimal
from typing import Iterable

ZERO = Decimal("0")
LOT_SIZE = Decimal("1000")  # 整張 = 1,000 股


def D(value):
    return value if isinstance(value, Decimal) else Decimal(str(value or 0))


def calculate_costs(transactions: Iterable[object]):
    """Calculate FIFO and moving-average inventory from transaction objects.

    Each object must expose transaction_type, quantity, unit_price, fee, tax,
    trade_date and transaction_id. A BUY may also carry ``total_cost`` (the full
    amount paid including fees); when present it is used as-is, otherwise buy
    cost is quantity x price + fee. Sell fees and tax reduce net proceeds.
    """
    ordered = sorted(
        transactions,
        key=lambda x: (x.trade_date, x.transaction_id or 0),
    )

    fifo_lots = []  # mutable [remaining_qty, remaining_total_cost]
    fifo_qty = ZERO
    fifo_cost = ZERO
    fifo_realized = ZERO

    avg_qty = ZERO
    avg_cost = ZERO
    avg_realized = ZERO

    for tx in ordered:
        kind = tx.transaction_type.upper()
        qty = D(tx.quantity)
        gross = qty * D(tx.unit_price)
        fee = D(tx.fee)
        tax = D(tx.tax)

        if fee < ZERO or tax < ZERO:
            raise ValueError("手續費及交易稅不可為負數。")
        if qty <= ZERO:
            raise ValueError("交易股數必須大於 0。")
        if D(tx.unit_price) <= ZERO:
            raise ValueError("成交價格必須大於 0。")

        if kind == "BUY":
            # 新資料：使用者輸入的整筆總成本（已含手續費及其他買進費用）；舊資料：股數 × 單價 + 手續費。
            declared_total = getattr(tx, "total_cost", None)
            if declared_total is not None and D(declared_total) <= ZERO:
                raise ValueError("買入總成本必須大於 0。")
            buy_total = D(declared_total) if declared_total is not None else gross + fee
            fifo_lots.append([qty, buy_total])
            fifo_qty += qty
            fifo_cost += buy_total

            avg_cost += buy_total
            avg_qty += qty
        elif kind == "SELL":
            if qty > fifo_qty or qty > avg_qty:
                raise ValueError(
                    f"{tx.trade_date} 賣出 {qty:,.0f} 股，但當時庫存只有 {fifo_qty:,.0f} 股。"
                )

            net_proceeds = gross - fee - tax

            # FIFO: allocate each original buy lot's remaining cost proportionally.
            remaining = qty
            allocated_fifo_cost = ZERO
            while remaining > ZERO:
                lot_qty, lot_cost = fifo_lots[0]
                take = min(remaining, lot_qty)
                allocated = lot_cost if take == lot_qty else lot_cost * take / lot_qty
                allocated_fifo_cost += allocated
                lot_qty -= take
                lot_cost -= allocated
                remaining -= take
                if lot_qty == ZERO:
                    fifo_lots.pop(0)
                else:
                    fifo_lots[0] = [lot_qty, lot_cost]

            fifo_qty -= qty
            fifo_cost -= allocated_fifo_cost
            fifo_realized += net_proceeds - allocated_fifo_cost

            # Moving weighted average: the average unit cost remains unchanged on sale.
            average_unit_cost = avg_cost / avg_qty if avg_qty else ZERO
            allocated_average_cost = average_unit_cost * qty
            avg_qty -= qty
            avg_cost -= allocated_average_cost
            if avg_qty == ZERO:
                avg_cost = ZERO
            avg_realized += net_proceeds - allocated_average_cost
        else:
            raise ValueError("交易類型必須是 BUY 或 SELL。")

    fifo_average = fifo_cost / fifo_qty if fifo_qty else ZERO
    moving_average = avg_cost / avg_qty if avg_qty else ZERO

    return {
        "fifo": {
            "quantity": fifo_qty,
            "total_cost": fifo_cost,
            "average_cost": fifo_average,
            "realized_profit": fifo_realized,
        },
        "moving_average": {
            "quantity": avg_qty,
            "total_cost": avg_cost,
            "average_cost": moving_average,
            "realized_profit": avg_realized,
        },
    }
