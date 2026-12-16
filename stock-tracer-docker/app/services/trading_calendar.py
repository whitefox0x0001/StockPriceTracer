"""Taiwan stock-market trading calendar helpers."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import requests

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
HOLIDAY_URL = "https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule"
HEADERS = {"User-Agent": "Mozilla/5.0 StockTracer/1.0", "Accept": "application/json"}


@lru_cache(maxsize=4)
def _closed_dates(year: int) -> frozenset[date]:
    """Return exchange closure dates from the official TWSE calendar.

    The endpoint lists holiday rows and informational trading-day rows. A row
    explicitly labelled as a trading day is not treated as a closure.
    """
    roc_year = year - 1911
    response = requests.get(
        HOLIDAY_URL,
        params={"response": "json", "queryYear": str(roc_year)},
        headers=HEADERS,
        timeout=15,
    )
    response.raise_for_status()
    payload = response.json()
    if str(payload.get("stat", "")).lower() != "ok":
        raise RuntimeError("TWSE holiday calendar returned an unexpected status")

    closed: set[date] = set()
    for row in payload.get("data", []):
        if not isinstance(row, (list, tuple)) or len(row) < 2:
            continue
        try:
            day = date.fromisoformat(str(row[0]).strip())
        except (TypeError, ValueError):
            continue
        name = str(row[1]).strip()
        description = str(row[2]).strip() if len(row) > 2 else ""
        is_trading_day_notice = "交易日" in name and "無交易" not in name
        is_closure_notice = "無交易" in name or "休市" in name
        if is_closure_notice or (not is_trading_day_notice and name):
            closed.add(day)
        # Some holiday descriptions explicitly state the market does not trade.
        if "市場無交易" in description or "不交易" in description:
            closed.add(day)
    return frozenset(closed)


def is_trading_day(day: date) -> bool:
    if day.weekday() >= 5:
        return False
    return day not in _closed_dates(day.year)


def previous_completed_trading_day(now: datetime | None = None) -> date:
    """Most recent completed trading date at the supplied Taipei time."""
    now = now.astimezone(TAIPEI_TZ) if now and now.tzinfo else (now.replace(tzinfo=TAIPEI_TZ) if now else datetime.now(TAIPEI_TZ))
    today = now.date()

    # After the regular session window, today's trading session is considered
    # the latest completed session. Before the open, use the prior session.
    if now.time() >= time(14, 30) and is_trading_day(today):
        return today

    candidate = today - timedelta(days=1)
    for _ in range(15):
        if is_trading_day(candidate):
            return candidate
        candidate -= timedelta(days=1)
    raise RuntimeError("Unable to determine the previous Taiwan trading day")


def is_regular_query_window(now: datetime | None = None) -> bool:
    now = now.astimezone(TAIPEI_TZ) if now and now.tzinfo else (now.replace(tzinfo=TAIPEI_TZ) if now else datetime.now(TAIPEI_TZ))
    return (
        now.weekday() < 5
        and time(8, 30) <= now.time() < time(14, 30)
        and is_trading_day(now.date())
    )
