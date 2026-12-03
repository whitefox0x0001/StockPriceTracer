from datetime import date
import calendar
import requests
import pandas as pd

BASE_URL = "https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY"
HEADERS = {"User-Agent": "Mozilla/5.0 StockTracer/1.0"}

def fetch_month(symbol: str, year: int, month: int) -> pd.DataFrame:
    query_date = f"{year}{month:02d}01"
    response = requests.get(
        BASE_URL,
        params={"date": query_date, "stockNo": symbol, "response": "json"},
        headers=HEADERS,
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("stat") != "OK" or not payload.get("data"):
        return pd.DataFrame()
    frame = pd.DataFrame(payload["data"], columns=payload.get("fields", []))
    # TWSE field labels are Chinese and stable for this endpoint.
    mapping = {
        "日期": "trade_date",
        "成交股數": "volume",
        "開盤價": "open",
        "最高價": "high",
        "最低價": "low",
        "收盤價": "close",
    }
    frame = frame.rename(columns=mapping)
    required = ["trade_date", "volume", "open", "high", "low", "close"]
    if not set(required).issubset(frame.columns):
        raise ValueError(f"Unexpected TWSE response fields: {list(frame.columns)}")
    frame = frame[required].copy()
    frame["trade_date"] = frame["trade_date"].map(parse_roc_date)
    frame["volume"] = frame["volume"].map(parse_number).astype("Int64")
    for col in ("open", "high", "low", "close"):
        frame[col] = frame[col].map(parse_number)
    return frame.dropna(subset=["trade_date", "close"])

def parse_roc_date(value: str):
    try:
        year, month, day = str(value).strip().split("/")
        return date(int(year) + 1911, int(month), int(day))
    except Exception:
        return None

def parse_number(value):
    try:
        cleaned = str(value).replace(",", "").replace("--", "").strip()
        return float(cleaned) if cleaned not in ("", "X", "除權息") else None
    except Exception:
        return None

def fetch_history(symbol: str, start: date, end: date) -> pd.DataFrame:
    frames = []
    cursor = date(start.year, start.month, 1)
    while cursor <= end:
        frames.append(fetch_month(symbol, cursor.year, cursor.month))
        if cursor.month == 12:
            cursor = date(cursor.year + 1, 1, 1)
        else:
            cursor = date(cursor.year, cursor.month + 1, 1)
    if not frames:
        return pd.DataFrame()
    result = pd.concat(frames, ignore_index=True)
    return result[(result.trade_date >= start) & (result.trade_date <= end)].copy()
