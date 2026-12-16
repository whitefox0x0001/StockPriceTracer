from datetime import date, datetime, timedelta
import decimal
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session
from app.database.models import User, Watchlist, WatchlistItem, StockFinancial, PortfolioTransaction
from app.services.security import hash_password, verify_password
from app.data.financials import fetch_quarterly_eps
from app.services.portfolio import calculate_costs
from app.services.portfolio_analysis import (
    METHOD_LABELS, allocation, contributors, format_quantity, pnl_totals, summarize_positions,
)

from app.database.connection import engine
from app.database.models import Stock, StockPrice, DataUpdateLog
from app.services.sync import sync_stock, should_sync_on_search
from app.data.stock_search import fetch_stock_directory, search_stock_directory

st.set_page_config(page_title="Stock Tracer", page_icon="📈", layout="wide")
st.title("Stock Tracer")
st.caption("臺灣股票價格追蹤系統 · MySQL / TWSE / yfinance")

# --- 多人帳號：所有觀察清單資料皆以 user_id 隔離 ---
if "auth_user_id" not in st.session_state:
    st.session_state["auth_user_id"] = None

if st.session_state["auth_user_id"] is None:
    st.subheader("帳號登入")
    login_tab, register_tab = st.tabs(["登入", "建立帳號"])
    with login_tab:
        with st.form("login_form"):
            login_name = st.text_input("帳號", key="login_username")
            login_password = st.text_input("密碼", type="password", key="login_password")
            login_submit = st.form_submit_button("登入", type="primary")
        if login_submit:
            with Session(engine) as session:
                user = session.scalar(select(User).where(User.username == login_name.strip(), User.is_active.is_(True)))
                if user and verify_password(login_password, user.password_hash):
                    st.session_state["auth_user_id"] = user.user_id
                    st.session_state["auth_username"] = user.username
                    st.rerun()
                st.error("帳號或密碼錯誤。")
    with register_tab:
        with st.form("register_form"):
            new_username = st.text_input("建立帳號（3–50 字元）", key="register_username")
            new_password = st.text_input("密碼（至少 10 個字元）", type="password", key="register_password")
            confirm_password = st.text_input("確認密碼", type="password", key="register_confirm")
            register_submit = st.form_submit_button("建立帳號")
        if register_submit:
            normalized_username = new_username.strip()
            if len(normalized_username) < 3 or len(normalized_username) > 50:
                st.error("帳號長度必須為 3–50 個字元。")
            elif len(new_password) < 10:
                st.error("密碼至少需要 10 個字元。")
            elif new_password != confirm_password:
                st.error("兩次輸入的密碼不一致。")
            else:
                with Session(engine) as session:
                    exists = session.scalar(select(User.user_id).where(User.username == normalized_username))
                    if exists:
                        st.error("此帳號已存在。")
                    else:
                        user = User(username=normalized_username, password_hash=hash_password(new_password))
                        session.add(user)
                        session.commit()
                        session.refresh(user)
                        st.session_state["auth_user_id"] = user.user_id
                        st.session_state["auth_username"] = user.username
                        st.success("帳號建立成功。")
                        st.rerun()
    st.stop()

current_user_id = int(st.session_state["auth_user_id"])
with st.sidebar:
    st.write(f"登入帳號：**{st.session_state.get('auth_username', '')}**")
    if st.button("登出", use_container_width=True):
        st.session_state["auth_user_id"] = None
        st.session_state.pop("auth_username", None)
        st.rerun()
    page = st.radio("功能", ["股票搜尋", "我的觀察清單", "庫存管理"], key="main_page")


def get_user_watchlists(session):
    return list(session.scalars(select(Watchlist).where(Watchlist.user_id == current_user_id).order_by(Watchlist.created_at)))


def period_metrics(price_frame: pd.DataFrame, latest_close: float, period_start: date):
    """Return average close, price difference, and percentage vs latest close."""
    subset = price_frame[
        (price_frame["trade_date"] >= period_start)
        & (price_frame["trade_date"] <= price_frame["trade_date"].max())
    ]
    avg = float(subset["close_price"].mean()) if not subset.empty else None
    difference = (latest_close - avg) if avg is not None else None
    change_pct = ((difference / avg) * 100) if avg not in (None, 0) else None
    return avg, difference, change_pct


def ten_trading_day_metrics(price_frame: pd.DataFrame, latest_close: float):
    """Average the latest ten available trading sessions; never use a partial window."""
    recent = price_frame.sort_values("trade_date").tail(10)
    if len(recent) < 10:
        return None, None, None
    average = float(recent["close_price"].mean())
    difference = latest_close - average
    change_pct = (difference / average * 100) if average else None
    return average, difference, change_pct


def comparison_style(value):
    if pd.isna(value):
        return ""
    if value > 0:
        return "color: #d32f2f"
    if value < 0:
        return "color: #16803c"
    return ""


def render_watchlist_page():
    st.subheader("我的觀察清單")
    with st.expander("建立新清單", expanded=False):
        with st.form("create_watchlist_form"):
            list_name = st.text_input("清單名稱", placeholder="例如：長期投資、短線交易、高股息 ETF")
            list_description = st.text_input("說明（選填）")
            create_list = st.form_submit_button("建立清單")
        if create_list:
            if not list_name.strip():
                st.error("請輸入清單名稱。")
            else:
                with Session(engine) as session:
                    duplicate = session.scalar(select(Watchlist.watchlist_id).where(Watchlist.user_id == current_user_id, Watchlist.name == list_name.strip()))
                    if duplicate:
                        st.error("你已經有同名清單。")
                    else:
                        session.add(Watchlist(user_id=current_user_id, name=list_name.strip(), description=list_description.strip() or None))
                        session.commit()
                        st.success("清單已建立。")
                        st.rerun()
    with Session(engine) as session:
        lists = get_user_watchlists(session)
    if not lists:
        st.info("目前沒有觀察清單。請先建立清單，再到「股票搜尋」加入股票或 ETF。")
        return
    list_map = {f"{item.name}（{item.description}）" if item.description else item.name: item.watchlist_id for item in lists}
    selected_list_label = st.selectbox("選擇清單", list(list_map))
    selected_list_id = list_map[selected_list_label]
    manage_col, delete_col = st.columns([3, 1])
    with manage_col:
        with st.form("rename_watchlist_form"):
            renamed_list = st.text_input("清單名稱", value=next(item.name for item in lists if item.watchlist_id == selected_list_id))
            rename_submit = st.form_submit_button("更新清單名稱")
        if rename_submit and renamed_list.strip():
            with Session(engine) as session:
                owned_list = session.scalar(select(Watchlist).where(Watchlist.watchlist_id == selected_list_id, Watchlist.user_id == current_user_id))
                duplicate = session.scalar(select(Watchlist.watchlist_id).where(Watchlist.user_id == current_user_id, Watchlist.name == renamed_list.strip(), Watchlist.watchlist_id != selected_list_id))
                if duplicate:
                    st.error("已有同名清單。")
                elif owned_list:
                    owned_list.name = renamed_list.strip()
                    session.commit()
                    st.success("清單名稱已更新。")
                    st.rerun()
    with delete_col:
        if st.button("刪除整份清單", type="secondary"):
            st.session_state["confirm_delete_watchlist"] = selected_list_id
        if st.session_state.get("confirm_delete_watchlist") == selected_list_id:
            st.warning("刪除清單會一併刪除清單內項目，但不會刪除股票或行情資料。")
            if st.button("確認刪除", type="primary"):
                with Session(engine) as session:
                    owned_list = session.scalar(select(Watchlist).where(Watchlist.watchlist_id == selected_list_id, Watchlist.user_id == current_user_id))
                    if owned_list:
                        session.delete(owned_list)
                        session.commit()
                st.session_state.pop("confirm_delete_watchlist", None)
                st.rerun()
    with Session(engine) as session:
        selected_list = session.scalar(select(Watchlist).where(Watchlist.watchlist_id == selected_list_id, Watchlist.user_id == current_user_id))
        items = list(session.scalars(select(WatchlistItem).where(WatchlistItem.watchlist_id == selected_list_id).order_by(WatchlistItem.created_at.desc())))
        item_data = []
        for watch_item in items:
            stock_obj = session.get(Stock, watch_item.stock_id)
            if not stock_obj:
                continue
            price_data = session.execute(select(StockPrice.trade_date, StockPrice.close_price).where(StockPrice.stock_id == stock_obj.stock_id).order_by(StockPrice.trade_date)).all()
            frame = pd.DataFrame([{"trade_date": r.trade_date, "close_price": float(r.close_price) if r.close_price is not None else None} for r in price_data]).dropna()
            latest_close = float(frame.iloc[-1]["close_price"]) if not frame.empty else None
            latest_date = frame.iloc[-1]["trade_date"] if not frame.empty else None
            # Anchor every period to the latest price date in MySQL, not the
            # computer's current date (which may be later than the latest quote).
            reference_date = latest_date or date.today()
            month_start = reference_date.replace(day=1)
            quarter_month = ((reference_date.month - 1) // 3) * 3 + 1
            quarter_start = date(reference_date.year, quarter_month, 1)
            ytd_start = date(reference_date.year, 1, 1)
            rolling_start = reference_date - timedelta(days=365)
            metrics = {}
            periods = [
                ("月均價", month_start),
                ("季均價", quarter_start),
                ("年均價(YTD)", ytd_start),
                ("年均價(近12月)", rolling_start),
            ]
            for key, start in periods:
                average, difference, change_pct = (
                    period_metrics(frame, latest_close, start)
                    if latest_close is not None else (None, None, None)
                )
                metrics[key] = average
                metrics[key + "價差"] = difference
                metrics[key + "漲跌幅"] = change_pct

            ten_avg, ten_diff, ten_pct = (
                ten_trading_day_metrics(frame, latest_close)
                if latest_close is not None else (None, None, None)
            )
            metrics["10日均價"] = ten_avg
            metrics["10日均價價差"] = ten_diff
            metrics["10日均價漲跌幅"] = ten_pct
            eps_rows = list(session.scalars(select(StockFinancial).where(StockFinancial.stock_id == stock_obj.stock_id).order_by(StockFinancial.fiscal_year.desc(), StockFinancial.quarter.desc()).limit(4)))
            latest_eps = float(eps_rows[0].eps) if eps_rows and eps_rows[0].eps is not None else None
            item_data.append({"item_id": watch_item.item_id, "stock_id": stock_obj.stock_id, "股票代號": stock_obj.symbol, "名稱": stock_obj.name, "類型": "ETF" if stock_obj.asset_type == "ETF" else "股票", "最新交易日": latest_date, "最新收盤價": latest_close, **metrics, "最新季度EPS": latest_eps, "備註": watch_item.note or ""})
    if item_data:
        display_rows = []
        for row in item_data:
            out = {k: v for k, v in row.items() if k not in ("item_id", "stock_id")}
            display_rows.append(out)
        display_frame = pd.DataFrame(display_rows)
        price_columns = [
            "最新收盤價", "月均價", "季均價", "10日均價",
            "年均價(YTD)", "年均價(近12月)",
            "月均價價差", "季均價價差", "10日均價價差",
            "年均價(YTD)價差", "年均價(近12月)價差",
        ]
        percent_columns = [
            "月均價漲跌幅", "季均價漲跌幅", "10日均價漲跌幅",
            "年均價(YTD)漲跌幅", "年均價(近12月)漲跌幅",
        ]
        column_config = {
            column: st.column_config.NumberColumn(format="%.2f")
            for column in price_columns
        }
        column_config.update({
            column: st.column_config.NumberColumn(format="%.2f%%")
            for column in percent_columns
        })
        # Taiwan-market convention: above average is red; below average is green.
        styled_frame = display_frame.style.map(comparison_style, subset=price_columns[6:] + percent_columns)
        st.dataframe(
            styled_frame,
            use_container_width=True,
            hide_index=True,
            column_config=column_config,
        )
        remove_map = {f"{r['股票代號']} {r['名稱'] or ''}": r["item_id"] for r in item_data}
        remove_label = st.selectbox("從此清單移除商品", ["（不移除）"] + list(remove_map))
        if remove_label != "（不移除）" and st.button("移除選取商品"):
            with Session(engine) as session:
                obj = session.scalar(select(WatchlistItem).where(WatchlistItem.item_id == remove_map[remove_label], WatchlistItem.watchlist_id == selected_list_id))
                if obj:
                    session.delete(obj)
                    session.commit()
            st.rerun()
        selected_item_label = st.selectbox("編輯備註／目標價", list(remove_map), key="edit_watch_item")
        selected_item_id = remove_map[selected_item_label]
        with Session(engine) as session:
            current_item = session.scalar(select(WatchlistItem).where(WatchlistItem.item_id == selected_item_id, WatchlistItem.watchlist_id == selected_list_id))
            current_note = current_item.note or "" if current_item else ""
            current_target = float(current_item.target_price) if current_item and current_item.target_price is not None else 0.0
        with st.form("watchlist_item_edit_form"):
            note_value = st.text_area("個人備註", value=current_note)
            target_value = st.number_input("目標價格（0 表示不設定）", min_value=0.0, value=current_target, step=0.5)
            save_item = st.form_submit_button("儲存備註與目標價")
        if save_item:
            with Session(engine) as session:
                current_item = session.scalar(select(WatchlistItem).where(WatchlistItem.item_id == selected_item_id, WatchlistItem.watchlist_id == selected_list_id))
                if current_item:
                    current_item.note = note_value.strip() or None
                    current_item.target_price = target_value if target_value > 0 else None
                    session.commit()
                    st.success("觀察項目已更新。")
                    st.rerun()
    else:
        st.info("這個清單還沒有股票或 ETF。可到股票搜尋頁面加入。")
    st.caption("均價以 MySQL 每日收盤價算術平均計算；月／季為最新交易日所在期間迄今，10 日均價採最近 10 個交易日，資料不足 10 筆時不計算；YTD 為當年度迄今，近 12 個月以最新交易日往前 365 日計算。價差＝最新收盤價－均價；漲跌幅＝價差／均價。高於均價標示紅色，低於均價標示綠色。")


PROFIT_COLOR = "#d62728"  # 台股慣例：紅＝賺
LOSS_COLOR = "#2ca02c"    # 台股慣例：綠＝賠
LOT_SHARES = 1000


def _dec(value) -> decimal.Decimal:
    return decimal.Decimal(str(value))


def _signed_colors(values):
    return [PROFIT_COLOR if v >= 0 else LOSS_COLOR for v in values]


def _unit_and_shares(key_prefix: str, default_unit: str, default_shares: int):
    """整張／零股切換 + 股數輸入。回傳 (trade_unit, 股數)。"""
    unit_label = st.radio(
        "交易單位", ["整張（1 張 = 1,000 股）", "零股"],
        index=0 if default_unit == "LOT" else 1,
        horizontal=True, key=f"{key_prefix}_unit",
    )
    if unit_label.startswith("整張"):
        default_lots = max(1, default_shares // LOT_SHARES) if default_shares else 1
        lots = st.number_input("張數", min_value=1, value=default_lots, step=1, key=f"{key_prefix}_lots")
        shares = int(lots) * LOT_SHARES
        st.caption(f"= {shares:,} 股")
        return "LOT", shares
    # 零股通常 1–999 股；舊資料若已超過 999 股，編輯時放寬上限避免無法開啟。
    upper = max(999, default_shares)
    shares = st.number_input(
        "零股股數", min_value=1, max_value=upper,
        value=min(max(default_shares, 1), upper) if default_shares else 1,
        step=1, key=f"{key_prefix}_odd",
    )
    return "ODD", int(shares)


def _buy_cost_inputs(key_prefix: str, shares: int, default_total: float):
    total = st.number_input(
        "買入總成本（整筆，含手續費及其他買進費用）",
        min_value=0.0, value=float(default_total), step=100.0, format="%.2f",
        key=f"{key_prefix}_total",
    )
    if total > 0 and shares > 0:
        st.metric("每股成本（自動換算）", f"{_dec(total) / shares:,.4f}")
    else:
        st.caption("輸入總成本後，系統會自動換算每股成本。")
    return _dec(total)


def _sell_inputs(key_prefix: str, shares: int, default_price: float, default_fee: float, default_tax: float):
    c1, c2, c3 = st.columns(3)
    price = c1.number_input("成交單價", min_value=0.0001, value=max(float(default_price), 0.0001),
                            step=0.1, format="%.4f", key=f"{key_prefix}_price")
    fee = c2.number_input("手續費", min_value=0.0, value=float(default_fee), step=1.0, key=f"{key_prefix}_fee")
    tax = c3.number_input("交易稅", min_value=0.0, value=float(default_tax), step=1.0, key=f"{key_prefix}_tax")
    net = _dec(price) * shares - _dec(fee) - _dec(tax)
    st.metric("賣出淨收入（成交金額 − 手續費 − 交易稅）", f"{net:,.2f}")
    return _dec(price), _dec(fee), _dec(tax)


def _effective_unit(tx) -> str:
    """舊資料沒有 trade_unit（預設 ODD）：整千股的舊紀錄視為整張顯示。"""
    qty = int(tx.quantity)
    if tx.trade_unit == "LOT" or (qty >= LOT_SHARES and qty % LOT_SHARES == 0):
        return "LOT"
    return "ODD"


def _ledger_history(session, stock_id: int):
    return list(session.scalars(
        select(PortfolioTransaction).where(
            PortfolioTransaction.user_id == current_user_id,
            PortfolioTransaction.stock_id == stock_id,
        ).order_by(PortfolioTransaction.trade_date, PortfolioTransaction.transaction_id)
    ))


def render_portfolio_page():
    st.subheader("我的庫存")
    st.caption("支援台灣上市／上櫃股票及 ETF。買入以「整筆總成本」輸入，每股成本由系統換算；"
               "成本同時支援 FIFO 與移動加權平均，所有交易依日期及建立順序重播。")

    if st.session_state.get("pf_flash"):
        st.success(st.session_state.pop("pf_flash"))

    with Session(engine) as session:
        instruments = list(session.scalars(
            select(Stock).where(
                Stock.active.is_(True),
                Stock.market.in_(["TWSE", "TPEX"]),
            ).order_by(Stock.symbol)
        ))
    if not instruments:
        st.info("目前股票資料庫沒有可選商品。請先到「股票搜尋」搜尋並新增股票或 ETF。")
        return

    instrument_map = {
        f"{item.symbol} — {item.name or '未設定名稱'} ({'上市' if item.market == 'TWSE' else '上櫃'}{' ETF' if item.asset_type == 'ETF' else ''})": item.stock_id
        for item in instruments
    }

    method = st.radio(
        "成本計算方式（影響下方持股、配置、損益與貢獻分析）",
        list(METHOD_LABELS), format_func=METHOD_LABELS.get, horizontal=True, key="pf_method",
    )

    # ---- 載入交易、商品資訊與最新收盤價 ----
    with Session(engine) as session:
        transactions = list(session.scalars(
            select(PortfolioTransaction).where(
                PortfolioTransaction.user_id == current_user_id
            ).order_by(PortfolioTransaction.trade_date.desc(), PortfolioTransaction.transaction_id.desc())
        ))
        by_stock = {}
        for tx in transactions:
            by_stock.setdefault(tx.stock_id, []).append(tx)
        stock_info, latest_price, latest_date = {}, {}, {}
        for stock_id in by_stock:
            instrument = session.get(Stock, stock_id)
            stock_info[stock_id] = {
                "symbol": instrument.symbol if instrument else str(stock_id),
                "name": instrument.name if instrument else "",
            }
            row = session.execute(
                select(StockPrice.close_price, StockPrice.trade_date).where(
                    StockPrice.stock_id == stock_id, StockPrice.close_price.is_not(None),
                ).order_by(StockPrice.trade_date.desc()).limit(1)
            ).first()
            latest_price[stock_id] = _dec(row[0]) if row else None
            latest_date[stock_id] = row[1] if row else None

    ledger = {}
    for stock_id, history_desc in by_stock.items():
        history = sorted(history_desc, key=lambda x: (x.trade_date, x.transaction_id))
        try:
            calculate_costs(history)
        except ValueError as exc:
            st.error(f"{stock_info[stock_id]['symbol']} 的交易紀錄有問題：{exc}")
            continue
        ledger[stock_id] = (stock_info[stock_id], history)

    rows = summarize_positions(ledger, latest_price, method)
    rows_fifo = {r["stock_id"]: r for r in summarize_positions(ledger, latest_price, "fifo")}
    rows_avg = {r["stock_id"]: r for r in summarize_positions(ledger, latest_price, "moving_average")}

    tab_add, tab_hold, tab_alloc, tab_pnl, tab_contrib, tab_manage = st.tabs(
        ["新增交易", "持股總覽", "庫存配置", "損益分析", "獲利／虧損貢獻", "交易紀錄管理"]
    )

    # ---------------- 新增交易 ----------------
    with tab_add:
        n = st.session_state.setdefault("pf_form_n", 0)
        prefix = f"pf_add_{n}"
        selected_instrument = st.selectbox("股票／ETF", list(instrument_map), key=f"{prefix}_stock")
        c1, c2 = st.columns(2)
        with c1:
            tx_type_label = st.radio("交易類型", ["買進", "賣出"], horizontal=True, key=f"{prefix}_type")
            tx_date = st.date_input("交易日期", value=date.today(), key=f"{prefix}_date")
        with c2:
            trade_unit, shares = _unit_and_shares(prefix, "LOT", LOT_SHARES)
        is_buy = tx_type_label == "買進"
        if is_buy:
            total_cost = _buy_cost_inputs(prefix, shares, 0.0)
        else:
            sell_price, sell_fee, sell_tax = _sell_inputs(prefix, shares, 1.0, 0.0, 0.0)
        tx_note = st.text_input("備註（選填）", key=f"{prefix}_note")

        if st.button("新增交易", type="primary", key=f"{prefix}_submit"):
            try:
                if is_buy and total_cost <= 0:
                    raise ValueError("買入總成本必須大於 0。")
                with Session(engine) as session:
                    stock_id = instrument_map[selected_instrument]
                    if is_buy:
                        record = PortfolioTransaction(
                            user_id=current_user_id, stock_id=stock_id, transaction_type="BUY",
                            trade_date=tx_date, quantity=shares, trade_unit=trade_unit,
                            total_cost=total_cost.quantize(decimal.Decimal("0.0001")),
                            unit_price=(total_cost / shares).quantize(decimal.Decimal("0.000001")),
                            fee=0, tax=0, note=tx_note.strip() or None,
                        )
                    else:
                        record = PortfolioTransaction(
                            user_id=current_user_id, stock_id=stock_id, transaction_type="SELL",
                            trade_date=tx_date, quantity=shares, trade_unit=trade_unit,
                            total_cost=None, unit_price=sell_price, fee=sell_fee, tax=sell_tax,
                            note=tx_note.strip() or None,
                        )
                    session.add(record)
                    session.flush()
                    calculate_costs(_ledger_history(session, stock_id))  # 超賣或資料異常時，commit 前拒絕
                    session.commit()
                st.session_state["pf_form_n"] = n + 1
                st.session_state["pf_flash"] = "交易紀錄已新增，兩種成本已重新計算。"
                st.rerun()
            except ValueError as exc:
                st.error(str(exc))
            except Exception as exc:
                st.error(f"新增交易失敗：{exc}")

    # ---------------- 持股總覽 ----------------
    with tab_hold:
        open_ids = [sid for sid, r in rows_fifo.items() if r["quantity"] > 0]
        if not open_ids:
            st.info("目前沒有未平倉庫存。新增買進紀錄後會顯示於此。")
        else:
            table = []
            for sid in open_ids:
                f, a = rows_fifo[sid], rows_avg[sid]
                table.append({
                    "股票代號": f["symbol"], "名稱": f["name"],
                    "持股": format_quantity(f["quantity"]), "股數": float(f["quantity"]),
                    "最新收盤價": float(f["price"]) if f["price"] is not None else None,
                    "行情日期": latest_date.get(sid),
                    "FIFO 每股成本": float(f["average_cost"]), "FIFO 總成本": float(f["total_cost"]),
                    "FIFO 未實現損益": float(f["unrealized"]) if f["unrealized"] is not None else None,
                    "移動平均每股成本": float(a["average_cost"]), "移動平均總成本": float(a["total_cost"]),
                    "移動平均未實現損益": float(a["unrealized"]) if a["unrealized"] is not None else None,
                })
            st.dataframe(
                pd.DataFrame(table), use_container_width=True, hide_index=True,
                column_config={
                    "股數": st.column_config.NumberColumn(format="%d"),
                    "最新收盤價": st.column_config.NumberColumn(format="%.2f"),
                    "FIFO 每股成本": st.column_config.NumberColumn(format="%.4f"),
                    "移動平均每股成本": st.column_config.NumberColumn(format="%.4f"),
                    "FIFO 總成本": st.column_config.NumberColumn(format="%.0f"),
                    "移動平均總成本": st.column_config.NumberColumn(format="%.0f"),
                    "FIFO 未實現損益": st.column_config.NumberColumn(format="%.0f"),
                    "移動平均未實現損益": st.column_config.NumberColumn(format="%.0f"),
                },
            )
            st.caption("未實現損益以資料庫最新收盤價估算；若沒有行情則留白。尚未扣除未來賣出時可能產生的手續費與交易稅。")

    # ---------------- 庫存配置（圓餅圖） ----------------
    with tab_alloc:
        basis_label = st.radio("配置依據", ["市值（最新收盤價 × 股數）", "成本"], horizontal=True, key="pf_alloc_basis")
        basis = "market_value" if basis_label.startswith("市值") else "total_cost"
        slices = allocation(rows, basis)
        if not slices:
            st.info("目前沒有可配置的庫存。" if basis == "total_cost" else "目前沒有可用市值的庫存（需有最新收盤價）。")
        else:
            fig = go.Figure(go.Pie(
                labels=[s["label"] for s in slices], values=[float(s["value"]) for s in slices],
                hole=0.4, textinfo="label+percent", sort=False,
            ))
            fig.update_layout(margin=dict(t=20, b=20, l=20, r=20), legend_title_text="標的")
            st.plotly_chart(fig, use_container_width=True)
            st.dataframe(pd.DataFrame([
                {"標的": s["label"], "金額": float(s["value"]), "占比": float(s["share"])} for s in slices
            ]), hide_index=True, use_container_width=True, column_config={
                "金額": st.column_config.NumberColumn(format="%.0f"),
                "占比": st.column_config.NumberColumn(format="percent"),
            })
        if basis == "market_value":
            missing = [r["symbol"] for r in rows if r["quantity"] > 0 and r["market_value"] is None]
            if missing:
                st.warning(f"以下持股沒有行情，未列入市值配置：{'、'.join(missing)}")

    # ---------------- 損益分析（已實現／未實現分開） ----------------
    with tab_pnl:
        totals = pnl_totals(rows)
        m1, m2, m3 = st.columns(3)
        m1.metric("已實現損益", f"{totals['realized']:,.0f}", help="賣出時已落袋：賣出淨收入 − 配對成本（含已完全出清的標的）")
        m2.metric("未實現損益", f"{totals['unrealized']:,.0f}", help="持股以最新收盤價估算的帳面損益")
        m3.metric("合計", f"{totals['total']:,.0f}")
        if totals["missing_price"]:
            st.warning(f"以下標的有庫存但沒有行情，未實現損益未計入：{'、'.join(totals['missing_price'])}")
        if rows:
            st.dataframe(pd.DataFrame([{
                "股票代號": r["symbol"], "名稱": r["name"],
                "持股": format_quantity(r["quantity"]) if r["quantity"] > 0 else "已出清",
                "已實現損益": float(r["realized"]),
                "未實現損益": float(r["unrealized"]) if r["unrealized"] is not None else None,
                "合計": float(r["total_pnl"]),
            } for r in rows]), hide_index=True, use_container_width=True, column_config={
                "已實現損益": st.column_config.NumberColumn(format="%.0f"),
                "未實現損益": st.column_config.NumberColumn(format="%.0f"),
                "合計": st.column_config.NumberColumn(format="%.0f"),
            })
            labels = [f"{r['symbol']} {r['name']}".strip() for r in rows]
            fig = go.Figure()
            fig.add_bar(name="已實現", x=labels, y=[float(r["realized"]) for r in rows], marker_color="#1f77b4")
            fig.add_bar(name="未實現", x=labels,
                        y=[float(r["unrealized"]) if r["unrealized"] is not None else 0 for r in rows],
                        marker_color="#ff7f0e")
            fig.update_layout(barmode="group", margin=dict(t=20, b=20), yaxis_title="損益")
            st.plotly_chart(fig, use_container_width=True)
        else:
            st.info("尚無交易紀錄。")
        st.caption("已實現損益 = 賣出淨收入（扣除手續費及交易稅）− 依所選成本法配對的成本；"
                   "未實現損益 = 最新收盤價 × 持股 − 剩餘持股成本。兩者分開呈現，不互相抵銷後才顯示。")

    # ---------------- 獲利／虧損貢獻 ----------------
    with tab_contrib:
        st.caption("以各標的「已實現 + 未實現」合計損益排序。占比 = 該標的損益 ÷ 全部獲利（或全部虧損）標的的損益總和。")
        for kind, title, color in (("profit", "最大獲利貢獻標的", PROFIT_COLOR), ("loss", "最大虧損貢獻標的", LOSS_COLOR)):
            st.markdown(f"#### {title}")
            ranked = contributors(rows, kind)
            if not ranked:
                st.info("目前沒有獲利標的。" if kind == "profit" else "目前沒有虧損標的。")
                continue
            top = ranked[0]
            k1, k2, k3 = st.columns(3)
            k1.metric("標的", f"{top['symbol']} {top['name']}".strip())
            k2.metric("合計損益", f"{top['total_pnl']:,.0f}")
            k3.metric("占比", f"{top['share'] * 100:.1f}%")
            fig = go.Figure(go.Bar(
                x=[float(r["total_pnl"]) for r in ranked],
                y=[f"{r['symbol']} {r['name']}".strip() for r in ranked],
                orientation="h", marker_color=color,
            ))
            fig.update_layout(margin=dict(t=10, b=10), yaxis=dict(autorange="reversed"), height=max(180, 60 * len(ranked)))
            st.plotly_chart(fig, use_container_width=True)
            st.dataframe(pd.DataFrame([{
                "排名": i, "股票代號": r["symbol"], "名稱": r["name"],
                "已實現": float(r["realized"]),
                "未實現": float(r["unrealized"]) if r["unrealized"] is not None else None,
                "合計損益": float(r["total_pnl"]), "占比": float(r["share"]),
            } for i, r in enumerate(ranked, 1)]), hide_index=True, use_container_width=True, column_config={
                "已實現": st.column_config.NumberColumn(format="%.0f"),
                "未實現": st.column_config.NumberColumn(format="%.0f"),
                "合計損益": st.column_config.NumberColumn(format="%.0f"),
                "占比": st.column_config.NumberColumn(format="percent"),
            })

    # ---------------- 交易紀錄管理 ----------------
    with tab_manage:
        if not transactions:
            st.info("尚無交易紀錄。")
            return
        symbol_of = {sid: info["symbol"] for sid, info in stock_info.items()}
        st.dataframe(pd.DataFrame([{
            "編號": tx.transaction_id, "日期": tx.trade_date,
            "代號": symbol_of.get(tx.stock_id, str(tx.stock_id)),
            "類型": "買進" if tx.transaction_type == "BUY" else "賣出",
            "單位": "整張" if _effective_unit(tx) == "LOT" else "零股",
            "股數": int(tx.quantity),
            "買入總成本": float(tx.total_cost if tx.total_cost is not None else tx.quantity * tx.unit_price + tx.fee)
            if tx.transaction_type == "BUY" else None,
            "每股成本／成交價": float((tx.total_cost / tx.quantity) if (tx.transaction_type == "BUY" and tx.total_cost is not None) else tx.unit_price),
            "手續費": float(tx.fee), "交易稅": float(tx.tax), "備註": tx.note or "",
        } for tx in transactions]), hide_index=True, use_container_width=True, column_config={
            "買入總成本": st.column_config.NumberColumn(format="%.2f"),
            "每股成本／成交價": st.column_config.NumberColumn(format="%.4f"),
        })

        tx_labels = {
            f"#{tx.transaction_id}｜{tx.trade_date}｜{'買進' if tx.transaction_type == 'BUY' else '賣出'}｜"
            f"{symbol_of.get(tx.stock_id, tx.stock_id)}｜{format_quantity(tx.quantity)}": tx.transaction_id
            for tx in transactions
        }
        selected_tx_id = tx_labels[st.selectbox("選擇要修改或刪除的交易", list(tx_labels))]
        with Session(engine) as session:
            selected_tx = session.scalar(select(PortfolioTransaction).where(
                PortfolioTransaction.transaction_id == selected_tx_id,
                PortfolioTransaction.user_id == current_user_id,
            ))
            if not selected_tx:
                return
            ek = f"pf_edit_{selected_tx.transaction_id}"
            qty_now = int(selected_tx.quantity)
            default_unit = _effective_unit(selected_tx)
            edit_is_buy_default = selected_tx.transaction_type == "BUY"
            edit_type = st.radio("交易類型", ["買進", "賣出"], index=0 if edit_is_buy_default else 1,
                                 horizontal=True, key=f"{ek}_type")
            edit_date = st.date_input("交易日期", value=selected_tx.trade_date, key=f"{ek}_date")
            edit_unit, edit_shares = _unit_and_shares(ek, default_unit, qty_now)
            if edit_type == "買進":
                default_total = float(selected_tx.total_cost) if selected_tx.total_cost is not None else float(
                    selected_tx.quantity * selected_tx.unit_price + selected_tx.fee)
                edit_total = _buy_cost_inputs(ek, edit_shares, default_total)
            else:
                edit_price, edit_fee, edit_tax = _sell_inputs(
                    ek, edit_shares, float(selected_tx.unit_price), float(selected_tx.fee), float(selected_tx.tax))
            edit_note = st.text_input("備註", value=selected_tx.note or "", key=f"{ek}_note")

            if st.button("儲存交易修改", key=f"{ek}_save"):
                try:
                    if edit_type == "買進":
                        if edit_total <= 0:
                            raise ValueError("買入總成本必須大於 0。")
                        selected_tx.transaction_type = "BUY"
                        selected_tx.total_cost = edit_total.quantize(decimal.Decimal("0.0001"))
                        selected_tx.unit_price = (edit_total / edit_shares).quantize(decimal.Decimal("0.000001"))
                        selected_tx.fee, selected_tx.tax = 0, 0
                    else:
                        selected_tx.transaction_type = "SELL"
                        selected_tx.total_cost = None
                        selected_tx.unit_price, selected_tx.fee, selected_tx.tax = edit_price, edit_fee, edit_tax
                    selected_tx.trade_date = edit_date
                    selected_tx.quantity = edit_shares
                    selected_tx.trade_unit = edit_unit
                    selected_tx.note = edit_note.strip() or None
                    session.flush()
                    calculate_costs(_ledger_history(session, selected_tx.stock_id))
                    session.commit()
                    st.session_state["pf_flash"] = "交易已更新，兩種成本已重新計算。"
                    st.rerun()
                except ValueError as exc:
                    session.rollback()
                    st.error(str(exc))
            if st.button("刪除這筆交易", type="secondary", key=f"{ek}_delete"):
                try:
                    stock_id_deleted = selected_tx.stock_id
                    session.delete(selected_tx)
                    session.flush()
                    calculate_costs(_ledger_history(session, stock_id_deleted))
                    session.commit()
                    st.session_state["pf_flash"] = "交易已刪除，成本已重新計算。"
                    st.rerun()
                except ValueError as exc:
                    session.rollback()
                    st.error(f"無法刪除此交易：{exc}")


if page == "我的觀察清單":
    render_watchlist_page()
    st.stop()

if page == "庫存管理":
    render_portfolio_page()
    st.stop()

# --- 股票搜尋：MySQL 優先，查無資料時自動回退官方 API ---
@st.cache_data(ttl=3600, show_spinner=False)
def get_official_stock_directory():
    return fetch_stock_directory()


st.subheader("股票搜尋")
with st.form("stock_search_form", clear_on_submit=False):
    search_col, market_col, type_col = st.columns([3, 1, 1])
    with search_col:
        keyword_input = st.text_input(
            "搜尋股票代號或名稱",
            value=st.session_state.get("stock_search_keyword", ""),
            placeholder="例如：2330、台積電、0050",
            help="優先查詢 MySQL；若沒有符合資料，系統會自動查詢 TWSE／TPEx 股票與 ETF 清單，並將結果寫入 MySQL。",
        ).strip()
    with market_col:
        market_filter_input = st.selectbox(
            "市場篩選", ["全部市場", "上市", "上櫃"],
            index=["全部市場", "上市", "上櫃"].index(st.session_state.get("stock_search_market", "全部市場")),
        )
    with type_col:
        asset_type_filter_input = st.selectbox(
            "商品類型", ["全部類型", "一般股票", "ETF"],
            index=["全部類型", "一般股票", "ETF"].index(st.session_state.get("stock_search_type", "全部類型")),
        )
    search_submitted = st.form_submit_button("搜尋", type="primary")

if search_submitted:
    st.session_state["stock_search_keyword"] = keyword_input
    st.session_state["stock_search_market"] = market_filter_input
    st.session_state["stock_search_type"] = asset_type_filter_input
    st.session_state["stock_search_request_id"] = st.session_state.get("stock_search_request_id", 0) + 1

keyword = st.session_state.get("stock_search_keyword", "").strip()
market_filter = st.session_state.get("stock_search_market", "全部市場")
asset_type_filter = st.session_state.get("stock_search_type", "全部類型")

market_values = {"上市": "TWSE", "上櫃": "TPEX"}

def query_stocks(session):
    conditions = [Stock.active.is_(True)]
    if keyword:
        pattern = f"%{keyword}%"
        conditions.append(or_(Stock.symbol.like(pattern), Stock.name.like(pattern)))
    if market_filter != "全部市場":
        conditions.append(Stock.market == market_values[market_filter])
    if asset_type_filter == "ETF":
        conditions.append(Stock.asset_type == "ETF")
    elif asset_type_filter == "一般股票":
        conditions.append(Stock.asset_type == "STOCK")
    return list(session.scalars(
        select(Stock).where(and_(*conditions)).order_by(Stock.symbol).limit(200)
    ))

api_error = None
with Session(engine) as session:
    matching_stocks = query_stocks(session)

# Cache miss: query official exchange directories automatically and persist matches.
if keyword and not matching_stocks:
    try:
        with st.spinner("MySQL 查無資料，正在自動查詢 TWSE／TPEx 官方股票清單…"):
            directory, api_errors = get_official_stock_directory()
            api_results = search_stock_directory(directory, keyword, market_filter, asset_type_filter)
            if api_results:
                with Session(engine) as write_session:
                    for item in api_results:
                        existing = write_session.scalar(select(Stock).where(
                            Stock.symbol == item["symbol"], Stock.market == item["market"]
                        ))
                        if existing:
                            existing.name = item["name"]
                            existing.asset_type = item.get("asset_type", "STOCK")
                            existing.active = True
                        else:
                            write_session.add(Stock(
                                symbol=item["symbol"], name=item["name"],
                                market=item["market"], asset_type=item.get("asset_type", "STOCK"), active=True,
                            ))
                    write_session.commit()
                st.success(f"官方 API 找到 {len(api_results)} 檔股票，已自動寫入 MySQL。")
                with Session(engine) as session:
                    matching_stocks = query_stocks(session)
            elif api_errors:
                api_error = "；".join(api_errors)
    except Exception as exc:
        api_error = str(exc)

if api_error:
    st.warning(f"官方股票 API 暫時無法查詢：{api_error}")

stock_ids = [item.stock_id for item in matching_stocks]
price_rows = []
if stock_ids:
    ranked_prices = (
        select(
            StockPrice.stock_id.label("stock_id"),
            StockPrice.trade_date.label("trade_date"),
            StockPrice.close_price.label("close_price"),
            func.row_number().over(
                partition_by=StockPrice.stock_id,
                order_by=StockPrice.trade_date.desc(),
            ).label("row_num"),
        )
        .where(StockPrice.stock_id.in_(stock_ids))
        .subquery()
    )
    with Session(engine) as session:
        price_rows = session.execute(
            select(ranked_prices.c.stock_id, ranked_prices.c.trade_date, ranked_prices.c.close_price)
            .where(ranked_prices.c.row_num <= 2)
            .order_by(ranked_prices.c.stock_id, ranked_prices.c.row_num)
        ).all()

price_by_stock = {}
for row in price_rows:
    price_by_stock.setdefault(row.stock_id, []).append(row)

if matching_stocks:
    result_records = []
    for item in matching_stocks:
        prices = price_by_stock.get(item.stock_id, [])
        latest = prices[0] if prices else None
        previous = prices[1] if len(prices) > 1 else None
        latest_close = float(latest.close_price) if latest and latest.close_price is not None else None
        previous_close = float(previous.close_price) if previous and previous.close_price is not None else None
        change_pct = (
            (latest_close - previous_close) / previous_close * 100
            if latest_close is not None and previous_close not in (None, 0)
            else None
        )
        result_records.append({
            "股票代號": item.symbol,
            "股票名稱": item.name or "未設定名稱",
            "市場": "上市" if item.market == "TWSE" else ("上櫃" if item.market == "TPEX" else item.market),
            "類型": "ETF" if item.asset_type == "ETF" else "一般股票",
            "最新交易日": latest.trade_date if latest else None,
            "最新收盤價": latest_close,
            "漲跌幅(%)": change_pct,
        })
    st.caption(f"找到 {len(matching_stocks)} 檔商品（最多顯示 200 檔）；API 查詢結果會自動快取至 MySQL")
    st.dataframe(
        pd.DataFrame(result_records),
        use_container_width=True,
        hide_index=True,
        column_config={
            "最新收盤價": st.column_config.NumberColumn(format="%.2f"),
            "漲跌幅(%)": st.column_config.NumberColumn(format="%.2f%%"),
        },
    )
else:
    if keyword and not api_error:
        st.info("MySQL 與官方 API 都沒有找到符合條件的股票。")
    elif not keyword:
        st.info("輸入股票代號或名稱開始搜尋。")

if not matching_stocks:
    st.stop()

stock_options = {
    f"{item.symbol} — {item.name or '未設定名稱'}": item
    for item in matching_stocks
}
selected_label = st.selectbox("選擇要查看的股票", list(stock_options))
stock = stock_options[selected_label]

@st.cache_data(ttl=86400, show_spinner=False)
def cached_eps_lookup(symbol: str, market: str):
    return fetch_quarterly_eps(symbol, market)

# Missing or stale EPS is refreshed automatically on first visit (cached for 24 hours).
if stock.asset_type != "ETF":
    with Session(engine) as session:
        latest_financial_update = session.scalar(select(func.max(StockFinancial.updated_at)).where(StockFinancial.stock_id == stock.stock_id))
    eps_is_stale = latest_financial_update is None or (datetime.now() - latest_financial_update).days >= 30
    if eps_is_stale:
        with st.spinner("正在檢查最新季度 EPS…"):
            try:
                auto_eps_records = cached_eps_lookup(stock.symbol, stock.market)
                if auto_eps_records:
                    with Session(engine) as session:
                        for record in auto_eps_records:
                            existing = session.scalar(select(StockFinancial).where(StockFinancial.stock_id == stock.stock_id, StockFinancial.fiscal_year == record["fiscal_year"], StockFinancial.quarter == record["quarter"]))
                            if existing:
                                existing.eps = record["eps"]
                            else:
                                session.add(StockFinancial(stock_id=stock.stock_id, fiscal_year=record["fiscal_year"], quarter=record["quarter"], eps=record["eps"], source="TWSE/TPEx OpenAPI"))
                        session.commit()
            except Exception as exc:
                st.caption(f"EPS 自動更新暫時無法完成：{exc}")

with Session(engine) as session:
    user_lists = get_user_watchlists(session)
if user_lists:
    add_col, eps_col = st.columns([2, 1])
    with add_col:
        chosen_watchlist = st.selectbox("加入我的觀察清單", user_lists, format_func=lambda item: item.name, key="add_to_watchlist")
        if st.button("＋ 加入觀察清單"):
            with Session(engine) as session:
                exists = session.scalar(select(WatchlistItem.item_id).where(WatchlistItem.watchlist_id == chosen_watchlist.watchlist_id, WatchlistItem.stock_id == stock.stock_id))
                if exists:
                    st.info("此商品已在該清單中。")
                else:
                    session.add(WatchlistItem(watchlist_id=chosen_watchlist.watchlist_id, stock_id=stock.stock_id))
                    session.commit()
                    st.success(f"已將 {stock.symbol} 加入「{chosen_watchlist.name}」。")
    with eps_col:
        if stock.asset_type == "ETF":
            st.caption("ETF 不適用一般公司 EPS 指標。")
        elif st.button("更新季度 EPS", help="從 TWSE／TPEx 公開資料端點嘗試取得最近可用季度 EPS"):
            with st.spinner("查詢交易所財報資料…"):
                eps_records = fetch_quarterly_eps(stock.symbol, stock.market)
            if eps_records:
                with Session(engine) as session:
                    for record in eps_records:
                        existing = session.scalar(select(StockFinancial).where(StockFinancial.stock_id == stock.stock_id, StockFinancial.fiscal_year == record["fiscal_year"], StockFinancial.quarter == record["quarter"]))
                        if existing:
                            existing.eps = record["eps"]
                        else:
                            session.add(StockFinancial(stock_id=stock.stock_id, fiscal_year=record["fiscal_year"], quarter=record["quarter"], eps=record["eps"], source="TWSE/TPEx OpenAPI"))
                    session.commit()
                st.success(f"已更新 {len(eps_records)} 筆季度 EPS。")
                st.rerun()
            else:
                st.warning("目前官方端點沒有回傳此股票可辨識的季度 EPS；可能尚未申報、欄位格式不同或端點暫時無法使用。")
else:
    st.info("尚未建立觀察清單。請先到左側「我的觀察清單」建立分類。")

# Auto-sync exactly once for each submitted search + selected stock pair.
search_request_id = st.session_state.get("stock_search_request_id", 0)
auto_sync_token = (search_request_id, stock.stock_id)
if search_request_id and st.session_state.get("last_auto_sync_token") != auto_sync_token:
    st.session_state["last_auto_sync_token"] = auto_sync_token
    should_sync, sync_reason = should_sync_on_search(stock.stock_id)
    if should_sync:
        with st.spinner(f"自動更新 {stock.symbol} 行情中…"):
            auto_result = sync_stock(stock.stock_id)
        if auto_result["status"] == "success":
            st.success(f"自動同步完成：{auto_result['rows']} 筆，來源：{auto_result['source']}。{sync_reason}")
            st.rerun()
        elif auto_result["status"] == "failed":
            st.warning(f"自動同步失敗，仍顯示資料庫既有行情：{auto_result.get('error', '未知錯誤')}")
    else:
        st.caption(f"自動同步略過：{sync_reason}")

st.divider()
st.subheader(f"{stock.symbol} — {stock.name or '未設定名稱'}")
if stock.asset_type != "ETF":
    with Session(engine) as session:
        eps_history = list(session.scalars(select(StockFinancial).where(StockFinancial.stock_id == stock.stock_id).order_by(StockFinancial.fiscal_year.desc(), StockFinancial.quarter.desc()).limit(12)))
    if eps_history:
        eps_frame = pd.DataFrame([{"年度": item.fiscal_year, "季度": f"Q{item.quarter}", "EPS(元)": float(item.eps) if item.eps is not None else None, "來源": item.source} for item in eps_history])
        st.subheader("季度 EPS")
        st.dataframe(eps_frame, use_container_width=True, hide_index=True)
    else:
        st.caption("尚無季度 EPS 資料。可使用上方「更新季度 EPS」嘗試從交易所公開資料取得。")
start_date, end_date = st.date_input(
    "查詢日期區間",
    value=(date.today() - timedelta(days=90), date.today()),
)

c1, c2 = st.columns([1, 3])
with c1:
    if st.button("立即同步此股票", type="primary"):
        if start_date > end_date:
            st.error("開始日期不可晚於結束日期。")
        else:
            with st.spinner("正在向資料來源同步資料…"):
                result = sync_stock(stock.stock_id, start_date, end_date)
            if result["status"] == "success":
                st.success(f"同步完成：{result['rows']} 筆，來源：{result['source']}")
                st.rerun()
            else:
                st.error(result.get("error", "同步失敗"))
with c2:
    st.caption("搜尋時會依台灣時間自動判斷是否同步：平日 08:30–14:30 每次搜尋同步；其他時間僅在最新行情早於最近完成的交易日時同步。")

with Session(engine) as session:
    rows = session.execute(
        select(StockPrice).where(
            StockPrice.stock_id == stock.stock_id,
            StockPrice.trade_date >= start_date,
            StockPrice.trade_date <= end_date,
        ).order_by(StockPrice.trade_date)
    ).scalars().all()

with Session(engine) as session:
    all_price_rows = session.execute(
        select(StockPrice.trade_date, StockPrice.close_price)
        .where(StockPrice.stock_id == stock.stock_id)
        .order_by(StockPrice.trade_date)
    ).all()

all_price_frame = pd.DataFrame([
    {"交易日": row.trade_date, "收盤價": float(row.close_price) if row.close_price is not None else None}
    for row in all_price_rows
]).dropna(subset=["收盤價"])

if not all_price_frame.empty:
    # 均價分析一律使用資料庫最新交易日作為基準，不受下方圖表查詢區間影響。
    latest_trade_date = all_price_frame["交易日"].max()
    latest_close_price = float(
        all_price_frame.loc[all_price_frame["交易日"] == latest_trade_date, "收盤價"].iloc[-1]
    )
    month_start = latest_trade_date.replace(day=1)
    quarter_start = date(
        latest_trade_date.year,
        ((latest_trade_date.month - 1) // 3) * 3 + 1,
        1,
    )
    ytd_start = date(latest_trade_date.year, 1, 1)
    rolling_start = latest_trade_date - timedelta(days=365)

    def _average_since(start_day):
        values = all_price_frame.loc[
            (all_price_frame["交易日"] >= start_day)
            & (all_price_frame["交易日"] <= latest_trade_date),
            "收盤價",
        ]
        return float(values.mean()) if not values.empty else None

    average_metrics = [
        ("10 日均價", all_price_frame.tail(10)["收盤價"].mean() if len(all_price_frame) >= 10 else None),
        ("月均價", _average_since(month_start)),
        ("季均價（本季）", _average_since(quarter_start)),
        ("年均價（YTD）", _average_since(ytd_start)),
        ("近 12 個月均價", _average_since(rolling_start)),
    ]

    st.subheader("股價均價分析")
    st.caption(f"計算基準：資料庫最新交易日 {latest_trade_date}；使用每日收盤價算術平均。")
    metric_columns = st.columns(len(average_metrics))
    for column, (metric_name, average_value) in zip(metric_columns, average_metrics):
        if average_value is None or pd.isna(average_value):
            column.metric(metric_name, "資料不足")
        else:
            difference = latest_close_price - float(average_value)
            percentage = difference / float(average_value) * 100 if average_value else None
            delta_text = f"{difference:+.2f} 元"
            if percentage is not None:
                delta_text += f"（{percentage:+.2f}%）"
            column.metric(metric_name, f"{float(average_value):,.2f} 元", delta=delta_text, delta_color="inverse")

    st.subheader("各季度均價")
    quarter_frame = all_price_frame.copy()
    quarter_frame["年度"] = quarter_frame["交易日"].apply(lambda value: value.year)
    quarter_frame["季度"] = quarter_frame["交易日"].apply(lambda value: f"Q{((value.month - 1) // 3) + 1}")
    quarterly_summary = (
        quarter_frame.groupby(["年度", "季度"], as_index=False)
        .agg(
            季均價=("收盤價", "mean"),
            交易日數=("收盤價", "count"),
            期間起日=("交易日", "min"),
            期間迄日=("交易日", "max"),
        )
        .sort_values(["年度", "季度"], ascending=[False, True])
    )
    quarterly_summary["季均價"] = quarterly_summary["季均價"].round(2)
    st.dataframe(
        quarterly_summary,
        use_container_width=True,
        hide_index=True,
        column_config={
            "季均價": st.column_config.NumberColumn(format="%.2f 元"),
            "交易日數": st.column_config.NumberColumn(format="%d"),
            "期間起日": st.column_config.DateColumn(format="YYYY-MM-DD"),
            "期間迄日": st.column_config.DateColumn(format="YYYY-MM-DD"),
        },
    )
else:
    st.info("目前資料庫沒有此股票的歷史收盤價，暫時無法計算均價與各季度均價。")

if rows:
    frame = pd.DataFrame([{
        "日期": r.trade_date,
        "開盤": float(r.open_price) if r.open_price is not None else None,
        "最高": float(r.high_price) if r.high_price is not None else None,
        "最低": float(r.low_price) if r.low_price is not None else None,
        "收盤": float(r.close_price) if r.close_price is not None else None,
        "成交量": r.volume,
    } for r in rows])
    latest = frame.iloc[-1]
    a, b, c = st.columns(3)
    a.metric("最新收盤價", f"{latest['收盤']:,.2f}" if pd.notna(latest["收盤"]) else "—")
    b.metric("最新成交量", f"{int(latest['成交量']):,}" if pd.notna(latest["成交量"]) else "—")
    c.metric("資料筆數", f"{len(frame):,}")
    fig = go.Figure(data=[go.Candlestick(
        x=frame["日期"], open=frame["開盤"], high=frame["最高"],
        low=frame["最低"], close=frame["收盤"], name=stock.symbol
    )])
    fig.update_layout(height=520, xaxis_rangeslider_visible=False, title=f"{stock.symbol} 股價 K 線")
    st.plotly_chart(fig, use_container_width=True)
    st.subheader("歷史資料")
    st.dataframe(frame.sort_values("日期", ascending=False), use_container_width=True)
else:
    st.info("所選區間尚無資料。可按「立即同步此股票」，或等待排程執行。")

with Session(engine) as session:
    logs = session.execute(
        select(DataUpdateLog).order_by(DataUpdateLog.started_at.desc()).limit(20)
    ).scalars().all()
if logs:
    st.subheader("最近同步紀錄")
    st.dataframe([{
        "開始時間": item.started_at,
        "狀態": item.status,
        "筆數": item.rows_affected,
        "訊息": item.message,
    } for item in logs], use_container_width=True)
