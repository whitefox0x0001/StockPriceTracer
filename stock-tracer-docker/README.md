# Stock Tracer — Docker 本機服務

本專案提供 MySQL 8.4、Streamlit、資料庫初始化管理、TWSE / yfinance 歷史價格同步，以及每日自動排程。

## 服務
- `mysql`：MySQL 8.4，資料持久化於 `mysql_data` Volume
- `db-init`：等待 MySQL 健康後執行 SQLAlchemy `create_all` 與初始資料種子
- `app`：Streamlit 使用者介面
- `scheduler`：獨立 APScheduler 服務，週一至週五依台北時間自動同步所有啟用股票；多檔股票採有限併發加速

## 快速開始
1. 複製 `.env.example` 為 `.env`（若資料夾內沒有範例檔，請使用本專案附上的 `.env.example`）。
2. 設定兩組不同且足夠長的資料庫密碼。
3. 專案不會建立預設／測試股票；請直接在首頁搜尋想追蹤的股票或 ETF。
4. 執行：

   ```bash
   docker compose up -d --build
   ```

5. 開啟 http://localhost:8501

## 股票搜尋與官方 API 查詢
首頁提供股票搜尋欄，可輸入完整或部分股票代號／名稱，並篩選全部市場、上市或上櫃。
- 先搜尋 MySQL 已追蹤股票，顯示最新交易日、最新收盤價及以前一筆交易日收盤價計算的漲跌幅。
- MySQL 優先查詢；查無結果時自動查詢 TWSE／TPEx 股票及 ETF 清單，並自動寫入 MySQL，不需要手動按 API 查詢或加入追蹤。
- 商品類型可篩選一般股票或 ETF；市場可篩選上市／上櫃。
- 官方股票／ETF 目錄快取 1 小時。ETF 基本資料來自 TWSE 基金基本資料 OpenAPI 與 TPEx ETF 資訊服務；基本資料查詢不代表即時報價，行情仍由 TWSE／yfinance 同步流程取得。
- 舊版初始化器建立且尚無任何歷史行情的 2330、2317、2454 測試資料（名稱為 NULL）會在初始化時清除；已有行情資料的紀錄會保留，避免誤刪歷史資料。

官方 API：
- TWSE：<https://openapi.twse.com.tw/v1/opendata/t187ap03_L>
- TPEx：<https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O>

## 搜尋時自動行情同步
- 搜尋改為表單送出；每次按「搜尋」視為一次查詢事件，避免輸入每個字元都觸發行情 API。
- 選定要查看的股票後，該次搜尋對該股票最多自動同步一次；Streamlit 後續重新整理不會重複觸發同一查詢。
- 台灣時間週一至週五 08:30–14:30：每次搜尋均同步所選股票一次。
- 其他時間：只在 MySQL 最新行情日期早於最近一個已完成的台股交易日時同步；若已是前一交易日則略過。
- 前一交易日以 TWSE 官方開休市日曆判斷，涵蓋週末與公告休市日；若日曆 API 無法取得，非盤中時段採保守策略暫不自動同步，避免錯誤判斷造成多餘請求。
- 搜尋觸發的同步只更新所選股票，不會因搜尋名稱而對整批搜尋結果逐檔發送行情請求。

## 自動行情同步
- 預設每週一至週五 18:30（Asia/Taipei）自動同步所有 `active=1` 股票，不需要逐檔按手動同步。
- 多檔股票使用 ThreadPoolExecutor 平行抓取，預設 5 個 worker；每個 worker 使用獨立資料庫 Session。
- `SYNC_WORKERS` 可設為 1–10。建議先維持 5，避免對 TWSE／yfinance 來源造成過高請求量。
- `SYNC_LOOKBACK_DAYS=10` 代表每次補抓最近 10 個日曆日，並以「股票＋交易日」唯一鍵更新資料，重複執行不會產生重複行情。
- 可在 `.env` 修改 `SYNC_ENABLED`、`SYNC_HOUR`、`SYNC_MINUTE`、`SYNC_LOOKBACK_DAYS`、`SYNC_WORKERS`。
- 修改環境變數後，執行 `docker compose up -d --force-recreate scheduler`。
- 查看執行狀態：`docker compose logs -f scheduler`；每檔成功／失敗及筆數會寫入 `data_update_logs`。

## 資料來源策略
- 上市股票（`market=TWSE`）：優先呼叫 TWSE 每月日成交資訊 endpoint。
- TWSE 取不到資料或回傳空資料時：fallback 到 yfinance `.TW`。
- 上櫃股票：設定 `market=TPEX`，由 yfinance `.TWO` 取得資料。
- 同一股票、同一交易日以唯一鍵避免重複；重跑會更新既有 OHLCV。
- TWSE endpoint 的回傳格式及可用性可能調整；同步紀錄會保留失敗訊息。

注意：TWSE 與 yfinance 的資料涵蓋、調整價格、成交量單位及可用時間可能不同。此範本以「成交股數」為 volume，正式分析前應持續驗證來源欄位與單位。

## 管理指令
```bash
docker compose ps
docker compose logs -f
docker compose logs -f scheduler
docker compose logs -f app
docker compose run --rm db-init
docker compose exec mysql mysql -ustock_tracer -p stock_tracer
docker compose down
```

## 備份 / 還原
```bash
sh scripts/backup.sh
sh scripts/restore.sh backups/your_backup.sql
```

## 初始化與 schema 變更
- MySQL 容器首次初始化時會執行 `db/init/` 下的 SQL。
- 應用程式啟動依賴 `db-init`，以 SQLAlchemy `create_all` 建立缺少的資料表，並寫入 `schema_version`。
- `create_all` 不會修改既有資料表欄位。未來需要 ALTER TABLE 時，請加入 Alembic migration；不要刪除 Volume 來套用 schema 變更。
- `docker compose down -v` 會永久刪除資料庫 Volume，請先備份。

## 安全
- `.env` 不可提交 Git。
- MySQL 與 Streamlit 預設只綁定 `127.0.0.1`。
- 不要將此開發設定直接暴露到公網。

## 多人帳號與觀察清單（新增）
- 首次使用先建立帳號，再登入；帳號以唯一 username 區分。
- 密碼使用 PBKDF2-HMAC-SHA256 加鹽雜湊儲存，不保存明文密碼。
- 每位使用者可建立、重新命名、刪除自己的觀察清單；清單內可加入／移除股票與 ETF，並編輯個人備註及目標價格。
- `watchlists.user_id` 將清單歸屬使用者；查詢與修改均同時檢查 user_id，使用者之間不共用清單資料。
- 新增資料表：`users`、`watchlists`、`watchlist_items`、`stock_financials`。初始化器透過 SQLAlchemy `create_all` 增加缺少的資料表，不刪除現有股票或行情資料。

## 均價分析
觀察清單顯示最新收盤價，以及月均價、季均價、最近 10 個交易日均價、年均價（YTD）和年均價（近 12 個月）。各期間均顯示均價、最新收盤價與均價的價差及漲跌幅。均價以 MySQL 已存每日收盤價算術平均計算；月／季以最新交易日所在期間起算，YTD 從最新交易日當年度年初起算，近 12 個月以最新交易日往前 365 日為窗口。10 日均價使用最近 10 筆有效交易日收盤價，少於 10 筆時顯示資料不足。最新收盤價高於均價標示紅色，低於均價標示綠色。若資料庫歷史價格不完整，期間均價只代表目前已儲存資料範圍。

## EPS 資料
- 新增季度財務資料表 `stock_financials`，並提供個股頁面的「更新季度 EPS」功能，嘗試從 TWSE／TPEx 公開資訊端點讀取資料。
- ETF 不顯示一般公司 EPS。
- EPS 端點的資料欄位、申報期間與季度／累計口徑可能因產業及來源而異；在完成逐端點口徑驗證前，不會把季度數字直接相加宣稱為 TTM EPS。查無資料時會明確顯示，不以 0 代替。
- EPS 目前為使用者在個股頁面觸發更新，尚未納入每日行情排程。

## 多人帳號安全注意
目前帳號系統適合本機或可信任內網使用。若要對外公開服務，仍需補上 HTTPS、登入節流／鎖定、密碼重設、管理員及備份復原流程；不要直接將目前服務暴露到公網。


## 庫存管理（新增）

登入後可從側邊欄進入「庫存管理」，新增台灣上市／上櫃股票及 ETF 的買進、賣出紀錄。每筆交易包含日期、股數、單價、手續費、交易稅及備註。系統依交易日期與建立順序重播交易，同時計算：

- FIFO（先進先出）：按買進批次分配賣出成本。
- 移動加權平均：買進時重新計算平均單位成本，賣出時沿用當時平均成本。
- 買進手續費計入成本；賣出手續費及交易稅自賣出收入扣除。
- 賣出數量超過當時庫存時拒絕儲存。
- 修改或刪除交易後，會依完整交易紀錄重新計算，不需手動維護成本快取。

新增資料表 `portfolio_transactions` 由 `db-init` 在啟動時透過 SQLAlchemy `create_all` 建立，不會刪除既有資料表或 MySQL Volume。新版本更新時保留原本 `.env`，不要以 `.env.example` 覆蓋。

可在專案根目錄執行成本計算單元測試：

```bash
python -m unittest discover -s tests
```

庫存未實現損益使用 MySQL 中最新可取得的收盤價估算；此版本尚未加入盤中即時報價、股利／股票分割調整、融資融券及跨幣別資產。


## 庫存管理 v2：整張／零股、總成本輸入與損益分析（新增）

**輸入方式**
- 「交易單位」可切換整張或零股：整張以「張數」輸入，1 張 = 1,000 股，系統自動換算股數；零股以股數輸入（1–999 股）。
- 買進以「整筆總成本」輸入（含手續費及其他買進費用），系統自動換算每股成本 = 總成本 ÷ 股數，輸入時即時顯示。
- 賣出仍輸入成交單價、手續費、交易稅；賣出淨收入 = 成交金額 − 手續費 − 交易稅。
- 買進紀錄保存 `total_cost`（整筆總成本）作為成本依據，不會因單價四捨五入產生誤差；舊版買進紀錄（`total_cost` 為 NULL）仍以「股數 × 單價 + 手續費」計算，不需轉換。

**分析頁籤**（頂端可選 FIFO 或移動加權平均，影響配置成本、損益與貢獻分析）
- 持股總覽：同時列出 FIFO 與移動平均的每股成本、總成本與未實現損益。
- 庫存配置：圓餅圖，可依「市值」（最新收盤價 × 股數）或「成本」。沒有行情的持股不列入市值配置，並會提示。
- 損益分析：已實現與未實現分開呈現（合計另列），含已完全出清的標的；已實現 = 賣出淨收入 − 配對成本。
- 獲利／虧損貢獻：依各標的（已實現 + 未實現）合計損益排名，分別標出最大獲利貢獻標的與最大虧損貢獻標的及占比。圖表顏色採台股慣例（紅＝賺、綠＝賠）。

**升級**
- 直接 `docker compose up -d --build`：`db-init` 會自動為 `portfolio_transactions` 補上 `total_cost`、`trade_unit` 兩個欄位（冪等，不刪除任何資料，schema version 4）。建議升級前先 `sh scripts/backup.sh`。
- 單元測試：`python -m unittest discover -s tests`
