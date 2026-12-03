"""Best-effort quarterly EPS ingestion from exchange open-data endpoints."""
from __future__ import annotations
import requests

TWSE_ENDPOINTS = [
    "t187ap06_L_ci", "t187ap06_L_basi", "t187ap06_L_fh",
    "t187ap06_L_ins", "t187ap06_L_mim", "t187ap06_L_bd",
]
TPEX_ENDPOINTS = [
    "mopsfin_t187ap06_O_ci", "mopsfin_t187ap06_O_basi", "mopsfin_t187ap06_O_fh",
    "mopsfin_t187ap06_O_ins", "mopsfin_t187ap06_O_mim", "mopsfin_t187ap06_O_bd",
]


def _pick(row: dict, candidates: tuple[str, ...]):
    normalized = {str(k).replace(" ", "").replace("　", ""): v for k, v in row.items()}
    for key in candidates:
        for actual, value in normalized.items():
            if key in actual and value not in (None, "", "-"):
                return value
    return None


def fetch_quarterly_eps(symbol: str, market: str) -> list[dict]:
    """Fetch latest exchange-published EPS rows for a symbol; returns parsed periods."""
    endpoints = TWSE_ENDPOINTS if market == "TWSE" else TPEX_ENDPOINTS
    base = "https://openapi.twse.com.tw/v1/opendata/" if market == "TWSE" else "https://www.tpex.org.tw/openapi/v1/"
    results: dict[tuple[int, int], dict] = {}
    headers = {"User-Agent": "StockTracer/1.0"}
    for endpoint in endpoints:
        try:
            response = requests.get(base + endpoint, headers=headers, timeout=6)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list):
                continue
            for row in payload:
                code = str(_pick(row, ("公司代號", "股票代號", "證券代號", "代號")) or "").strip()
                if code != symbol:
                    continue
                raw_year = str(_pick(row, ("年度", "年") ) or "").strip()
                raw_quarter = str(_pick(row, ("季別", "季度", "季")) or "").strip()
                raw_eps = _pick(row, ("基本每股盈餘", "每股盈餘"))
                if not raw_year or not raw_quarter or raw_eps is None:
                    continue
                try:
                    year_num = int(float(raw_year))
                    year = year_num + 1911 if year_num < 1911 else year_num
                    quarter_digits = "".join(ch for ch in raw_quarter if ch.isdigit())
                    if quarter_digits:
                        quarter = int(quarter_digits[:1])
                    else:
                        quarter = next((idx for idx, token in enumerate(("一", "二", "三", "四"), start=1) if token in raw_quarter), 0)
                    eps = float(str(raw_eps).replace(",", "").replace("元", "").strip())
                except (ValueError, TypeError):
                    continue
                if 1 <= quarter <= 4:
                    results[(year, quarter)] = {"fiscal_year": year, "quarter": quarter, "eps": eps}
            if results:
                break
        except (requests.RequestException, ValueError):
            continue
    return [results[key] for key in sorted(results)]
