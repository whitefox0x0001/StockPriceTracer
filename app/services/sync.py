from datetime import date, timedelta, datetime
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor, as_completed
import logging
import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.mysql import insert
from sqlalchemy.orm import Session

from app.database.connection import engine
from app.database.models import Stock, StockPrice, DataSource, DataUpdateLog
from app.data.twse import fetch_history as fetch_twse
from app.data.yahoo import fetch_history as fetch_yahoo
from app import config
from app.services.trading_calendar import is_regular_query_window, previous_completed_trading_day

log = logging.getLogger("stock_tracer.sync")

def _source_id(session: Session, name: str):
    return session.scalar(select(DataSource.source_id).where(DataSource.source_name == name))

def _as_decimal(value):
    if pd.isna(value) or value is None:
        return None
    return Decimal(str(float(value))).quantize(Decimal("0.0001"))

def _fetch(stock: Stock, start: date, end: date):
    if stock.market.upper() == "TWSE":
        try:
            data = fetch_twse(stock.symbol, start, end)
            if not data.empty:
                return data, "TWSE"
        except Exception as exc:
            log.warning("TWSE fetch failed for %s: %s; trying yfinance", stock.symbol, exc)
    data = fetch_yahoo(stock.symbol, stock.market, start, end)
    return data, "yfinance"

def sync_stock(stock_id: int, start: date | None = None, end: date | None = None) -> dict:
    end = end or date.today()
    start = start or (end - timedelta(days=config.SYNC_LOOKBACK_DAYS))
    with Session(engine) as session:
        stock = session.get(Stock, stock_id)
        if not stock or not stock.active:
            return {"stock_id": stock_id, "status": "skipped", "rows": 0}
        log_row = DataUpdateLog(stock_id=stock_id, status="running", message="Sync started")
        session.add(log_row)
        session.commit()
        log_id = log_row.log_id
        try:
            frame, source_name = _fetch(stock, start, end)
            if frame.empty:
                raise RuntimeError("No price data returned by TWSE or yfinance")
            source_id = _source_id(session, source_name)
            records = []
            for row in frame.to_dict("records"):
                records.append({
                    "stock_id": stock.stock_id,
                    "trade_date": row["trade_date"],
                    "open_price": _as_decimal(row.get("open")),
                    "high_price": _as_decimal(row.get("high")),
                    "low_price": _as_decimal(row.get("low")),
                    "close_price": _as_decimal(row.get("close")),
                    "adjusted_close": _as_decimal(row.get("adjusted_close")),
                    "volume": int(row["volume"]) if pd.notna(row.get("volume")) else None,
                    "source_id": source_id,
                })
            if records:
                stmt = insert(StockPrice).values(records)
                stmt = stmt.on_duplicate_key_update(
                    open_price=stmt.inserted.open_price,
                    high_price=stmt.inserted.high_price,
                    low_price=stmt.inserted.low_price,
                    close_price=stmt.inserted.close_price,
                    adjusted_close=stmt.inserted.adjusted_close,
                    volume=stmt.inserted.volume,
                    source_id=stmt.inserted.source_id,
                    updated_at=datetime.now(),
                )
                session.execute(stmt)
            log_row = session.get(DataUpdateLog, log_id)
            log_row.source_id = source_id
            log_row.status = "success"
            log_row.message = f"Updated from {source_name}"
            log_row.rows_affected = len(records)
            log_row.finished_at = datetime.now()
            session.commit()
            return {"stock_id": stock_id, "status": "success", "rows": len(records), "source": source_name}
        except Exception as exc:
            session.rollback()
            failed = session.get(DataUpdateLog, log_id)
            if failed:
                failed.status = "failed"
                failed.message = str(exc)[:4000]
                failed.finished_at = datetime.now()
                session.commit()
            log.exception("Sync failed for stock_id=%s", stock_id)
            return {"stock_id": stock_id, "status": "failed", "rows": 0, "error": str(exc)}


def should_sync_on_search(stock_id: int, now: datetime | None = None) -> tuple[bool, str]:
    """Decide whether a search-triggered sync is required for one stock.

    During weekday market hours (08:30-14:30 Taipei), every submitted search
    synchronizes the selected stock once. Outside that window, synchronize only
    when the newest stored price date is older than the most recent completed
    Taiwan trading day.
    """
    if is_regular_query_window(now):
        return True, "平日 08:30–14:30 查詢時段：依規則每次搜尋同步一次"

    try:
        target_date = previous_completed_trading_day(now)
    except Exception as exc:
        log.warning("Cannot determine previous Taiwan trading day: %s", exc)
        return False, f"無法取得台股交易日曆，暫不自動同步：{exc}"

    with Session(engine) as session:
        latest_date = session.scalar(
            select(StockPrice.trade_date)
            .where(StockPrice.stock_id == stock_id)
            .order_by(StockPrice.trade_date.desc())
            .limit(1)
        )

    if latest_date is None:
        return True, "資料庫沒有行情資料，需要同步"
    if latest_date < target_date:
        return True, f"最新資料日期 {latest_date} 早於前一交易日 {target_date}，需要補同步"
    return False, f"最新資料日期 {latest_date} 已是前一交易日 {target_date}，略過同步"

def sync_all():
    """Synchronize all active stocks concurrently with a bounded worker pool."""
    with Session(engine) as session:
        stock_ids = list(session.scalars(
            select(Stock.stock_id).where(Stock.active.is_(True)).order_by(Stock.stock_id)
        ))

    if not stock_ids:
        log.info("No active stocks to synchronize.")
        return []

    results = []
    workers = min(config.SYNC_WORKERS, len(stock_ids))
    log.info("Starting automatic sync for %s stocks with %s workers", len(stock_ids), workers)

    # Each sync_stock call creates its own SQLAlchemy Session, so workers do not
    # share sessions or ORM objects.
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="stock-sync") as pool:
        futures = {pool.submit(sync_stock, stock_id): stock_id for stock_id in stock_ids}
        for future in as_completed(futures):
            stock_id = futures[future]
            try:
                results.append(future.result())
            except Exception as exc:
                log.exception("Unexpected sync error for stock_id=%s", stock_id)
                results.append({
                    "stock_id": stock_id,
                    "status": "failed",
                    "rows": 0,
                    "error": str(exc),
                })

    success = sum(1 for item in results if item["status"] == "success")
    failed = sum(1 for item in results if item["status"] == "failed")
    skipped = sum(1 for item in results if item["status"] == "skipped")
    total_rows = sum(item.get("rows", 0) for item in results)
    log.info(
        "Automatic sync finished: %s success, %s failed, %s skipped, %s rows, %s total",
        success, failed, skipped, total_rows, len(results),
    )
    return results
