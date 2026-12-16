"""Official Taiwan listed/OTC stock and ETF directory lookups."""
from __future__ import annotations
import logging
from typing import Any
import requests
log = logging.getLogger("stock_tracer.stock_search")
TWSE_STOCKS_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TPEX_STOCKS_URL = "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O"
TWSE_ETFS_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap47_L"
TPEX_ETFS_URL = "https://info.tpex.org.tw/api/etfFilter"
HEADERS = {"User-Agent": "Mozilla/5.0 StockTracer/1.0", "Accept": "application/json,text/plain,*/*"}

def _first(record: dict[str, Any], *names: str) -> str:
    normalized = {str(key).strip().lower(): value for key, value in record.items()}
    for name in names:
        value = normalized.get(name.lower())
        if value is not None and str(value).strip(): return str(value).strip()
    return ""

def _records(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list): return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("data", "result", "records", "items", "rows"):
            value = payload.get(key)
            if isinstance(value, list): return [row for row in value if isinstance(row, dict)]
        for value in payload.values():
            if isinstance(value, dict):
                try: return _records(value)
                except ValueError: pass
    raise ValueError("Unexpected stock/ETF directory API response format")

def _fetch_json(url: str) -> Any:
    response = requests.get(url, headers=HEADERS, timeout=25)
    response.raise_for_status()
    return response.json()

def _normalize_companies(payload: Any, market: str) -> list[dict[str, str]]:
    output=[]
    for row in _records(payload):
        symbol=_first(row,"公司代號","公司代碼","Code","SecuritiesCompanyCode")
        name=_first(row,"公司簡稱","公司名稱","有價證券名稱","Name","CompanyName")
        if symbol and name: output.append({"symbol":symbol,"name":name,"market":market,"asset_type":"STOCK"})
    return output

def _normalize_etfs(payload: Any, market: str) -> list[dict[str, str]]:
    output=[]
    for row in _records(payload):
        symbol=_first(row,"基金代號","證券代號","ETF代號","代號","Code","code")
        name=_first(row,"基金簡稱","ETF名稱","基金中文名稱","證券名稱","名稱","Name","name")
        if symbol and name: output.append({"symbol":symbol,"name":name,"market":market,"asset_type":"ETF"})
    return output

def fetch_stock_directory() -> tuple[list[dict[str, str]], list[str]]:
    sources=(("TWSE stocks",TWSE_STOCKS_URL,_normalize_companies,"TWSE"),("TPEx stocks",TPEX_STOCKS_URL,_normalize_companies,"TPEX"),("TWSE ETFs",TWSE_ETFS_URL,_normalize_etfs,"TWSE"),("TPEx ETFs",TPEX_ETFS_URL,_normalize_etfs,"TPEX"))
    records=[]; errors=[]
    for label,url,normalizer,market in sources:
        try: records.extend(normalizer(_fetch_json(url),market))
        except (requests.RequestException,ValueError) as exc:
            log.warning("%s directory API failed: %s",label,exc); errors.append(f"{label}: {exc}")
    unique={(x["market"],x["symbol"],x["asset_type"]):x for x in records}
    if not unique and errors: raise RuntimeError("無法取得交易所股票／ETF清單；"+"；".join(errors))
    return sorted(unique.values(),key=lambda x:(x["asset_type"],x["market"],x["symbol"])),errors

def search_stock_directory(stocks: list[dict[str,str]], keyword: str, market_filter: str="全部市場", asset_type_filter: str="全部類型", limit: int=200) -> list[dict[str,str]]:
    term=keyword.strip().casefold(); market_map={"上市":"TWSE","上櫃":"TPEX"}; result=[]
    for item in stocks:
        if market_filter in market_map and item["market"] != market_map[market_filter]: continue
        if asset_type_filter == "ETF" and item.get("asset_type") != "ETF": continue
        if asset_type_filter == "一般股票" and item.get("asset_type","STOCK") != "STOCK": continue
        if term and term not in item["symbol"].casefold() and term not in item["name"].casefold(): continue
        result.append(item)
        if len(result)>=limit: break
    return result
