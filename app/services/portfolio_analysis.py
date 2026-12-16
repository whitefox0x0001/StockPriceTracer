"""Portfolio analysis built on top of ``calculate_costs``.

Pure functions (no database / Streamlit) so they can be unit-tested.
Method keys: "fifo" or "moving_average".
"""
from decimal import Decimal
from typing import Iterable, Mapping, Optional

from app.services.portfolio import LOT_SIZE, ZERO, calculate_costs

METHOD_LABELS = {"fifo": "FIFO（先進先出）", "moving_average": "移動加權平均"}


def split_lots(quantity: Decimal) -> tuple[int, int]:
    """Return (整張數, 零股數) for a share quantity."""
    qty = int(quantity)
    return qty // int(LOT_SIZE), qty % int(LOT_SIZE)


def format_quantity(quantity: Decimal) -> str:
    lots, odd = split_lots(quantity)
    parts = []
    if lots:
        parts.append(f"{lots:,} 張")
    if odd or not parts:
        parts.append(f"{odd:,} 股")
    return " ".join(parts)


def per_share_cost(total_cost: Decimal, quantity: Decimal) -> Decimal:
    """每股成本 = 整筆總成本 / 股數。"""
    if quantity <= ZERO:
        raise ValueError("股數必須大於 0。")
    return total_cost / quantity


def summarize_positions(
    ledger: Mapping[int, tuple[dict, Iterable[object]]],
    prices: Mapping[int, Optional[Decimal]],
    method: str,
) -> list[dict]:
    """One row per instrument, including fully closed positions.

    ledger: {stock_id: ({"symbol":..., "name":...}, [transactions])}
    prices: {stock_id: latest close or None}
    Closed positions are kept on purpose: their realized P&L still belongs in
    the portfolio's profit / loss analysis.
    """
    rows = []
    for stock_id, (info, transactions) in ledger.items():
        costs = calculate_costs(list(transactions))[method]
        qty = costs["quantity"]
        price = prices.get(stock_id)
        price = Decimal(str(price)) if price is not None else None
        market_value = price * qty if price is not None else None
        if qty == ZERO:
            unrealized = ZERO
        elif market_value is not None:
            unrealized = market_value - costs["total_cost"]
        else:
            unrealized = None  # 有庫存但沒有行情，無法估算
        realized = costs["realized_profit"]
        rows.append({
            "stock_id": stock_id,
            "symbol": info.get("symbol", str(stock_id)),
            "name": info.get("name") or "",
            "quantity": qty,
            "total_cost": costs["total_cost"],
            "average_cost": costs["average_cost"],
            "price": price,
            "market_value": market_value,
            "realized": realized,
            "unrealized": unrealized,
            "total_pnl": realized + (unrealized if unrealized is not None else ZERO),
        })
    rows.sort(key=lambda r: r["symbol"])
    return rows


def allocation(rows: list[dict], basis: str) -> list[dict]:
    """庫存配置。basis = "market_value"（市值）或 "total_cost"（成本）。

    Only open positions with a value on that basis are included; the share of
    each slice is computed against the included total.
    """
    items = [
        {"label": f"{r['symbol']} {r['name']}".strip(), "value": r[basis]}
        for r in rows
        if r["quantity"] > ZERO and r[basis] is not None and r[basis] > ZERO
    ]
    total = sum((i["value"] for i in items), ZERO)
    for item in items:
        item["share"] = item["value"] / total if total else ZERO
    items.sort(key=lambda i: i["value"], reverse=True)
    return items


def pnl_totals(rows: list[dict]) -> dict:
    """已實現、未實現分開加總。"""
    realized = sum((r["realized"] for r in rows), ZERO)
    unrealized = sum((r["unrealized"] for r in rows if r["unrealized"] is not None), ZERO)
    return {
        "realized": realized,
        "unrealized": unrealized,
        "total": realized + unrealized,
        "missing_price": [r["symbol"] for r in rows if r["unrealized"] is None],
    }


def contributors(rows: list[dict], kind: str) -> list[dict]:
    """Rank instruments by contribution to portfolio profit or loss.

    kind="profit": instruments with total_pnl > 0, largest first; ``share`` is the
    fraction of all gross profit.
    kind="loss": instruments with total_pnl < 0, largest loss first; ``share`` is the
    fraction of all gross loss.
    """
    if kind == "profit":
        picked = [r for r in rows if r["total_pnl"] > ZERO]
        picked.sort(key=lambda r: r["total_pnl"], reverse=True)
    elif kind == "loss":
        picked = [r for r in rows if r["total_pnl"] < ZERO]
        picked.sort(key=lambda r: r["total_pnl"])
    else:
        raise ValueError("kind 必須是 profit 或 loss。")
    gross = sum((abs(r["total_pnl"]) for r in picked), ZERO)
    return [
        {**r, "share": (abs(r["total_pnl"]) / gross) if gross else ZERO}
        for r in picked
    ]
