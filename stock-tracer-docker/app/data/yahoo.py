from datetime import date, timedelta
import pandas as pd
import yfinance as yf

def fetch_history(symbol: str, market: str, start: date, end: date) -> pd.DataFrame:
    suffix = ".TWO" if market.upper() in ("TPEX", "OTC", "上櫃") else ".TW"
    ticker = yf.Ticker(f"{symbol}{suffix}")
    # yfinance end is exclusive; add one day to include requested end date.
    frame = ticker.history(
        start=start.isoformat(),
        end=(end + timedelta(days=1)).isoformat(),
        auto_adjust=False,
        actions=False,
    )
    if frame.empty:
        return pd.DataFrame()
    frame = frame.reset_index()
    date_col = "Date" if "Date" in frame.columns else "Datetime"
    frame = frame.rename(columns={
        date_col: "trade_date",
        "Open": "open",
        "High": "high",
        "Low": "low",
        "Close": "close",
        "Adj Close": "adjusted_close",
        "Volume": "volume",
    })
    frame["trade_date"] = pd.to_datetime(frame["trade_date"]).dt.date
    columns = ["trade_date", "open", "high", "low", "close", "volume"]
    if "adjusted_close" in frame.columns:
        columns.append("adjusted_close")
    return frame[columns].copy()
