import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import requests
import calendar
from datetime import datetime, timezone

st.set_page_config(page_title="ماسح ضغط الشراء والدعوم", layout="centered")
st.markdown("<style>.main .block-container { direction: rtl; text-align: right; }</style>", unsafe_allow_html=True)

TRADE_AMOUNT = 100.0
FEE_RATE = 0.001

TELEGRAM_BOT_TOKEN = st.secrets.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = st.secrets.get("TELEGRAM_CHAT_ID", "686708451")

if "sent_alerts" not in st.session_state:
    st.session_state.sent_alerts = set()

def send_telegram_msg(text):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    url = f"https://telegram.org{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = dict(chat_id=TELEGRAM_CHAT_ID, text=text, parse_mode="Markdown")
    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception:
        return False

HALAL_COINS = {
    "BTC-USD": "Bitcoin", "ETH-USD": "Ethereum", "SOL-USD": "Solana",
    "AVAX-USD": "Avalanche", "NEAR-USD": "NEAR", "SUI20947-USD": "Sui",
    "APT21794-USD": "Aptos", "INJ-USD": "Injective", "SEI-USD": "Sei",
    "TIA22861-USD": "Celestia", "RENDER-USD": "Render", "ARB11841-USD": "Arbitrum",
    "DOT-USD": "Polkadot", "LINK-USD": "Chainlink", "ADA-USD": "Cardano",
    "HBAR-USD": "Hedera", "XLM-USD": "Stellar", "ZEC-USD": "Zcash",
    "XRP-USD": "Ripple"
}

ARABIC_MONTHS = {
    1: "يناير", 2: "فبراير", 3: "مارس", 4: "أبريل",
    5: "مايو", 6: "يونيو", 7: "يوليو", 8: "أغسطس",
    9: "سبتمبر", 10: "أكتوبر", 11: "نوفمبر", 12: "ديسمبر"
}

timeframe = "1h"
min_buy_ratio = 80
zone_lookback = 100
atr_len = 13
atr_mult = 2.3
rr_ratio = 2.3

st.markdown("<h2 style='text-align:center; margin-bottom:14px;'>📈 ماسح ضغط الشراء والدعوم — العملات الحلال</h2>", unsafe_allow_html=True)

monthly_card_placeholder = st.empty()
weeks_grid_placeholder = st.empty()

show_settings = st.checkbox("⚙️ إظهار الإعدادات", value=False)
if show_settings:
    timeframe = st.selectbox("الإطار الزمني:", ["5m", "15m", "30m", "1h", "4h"], index=3)
    c1, c2 = st.columns(2)
    with c1:
        min_buy_ratio = st.number_input("نسبة سيطرة الشراء (%):", 51, 95, 80, 1)
    with c2:
        zone_lookback = st.number_input("نطاق البحث عن الدعوم:", 15, 200, 100, 5)
    r1, r2, r3 = st.columns(3)
    with r1:
        atr_len = st.number_input("ATR Length", 2, 100, 13, 1)
    with r2:
        atr_mult = st.number_input("ATR Multiplier (SL)", 0.1, 10.0, 2.3, 0.1)
    with r3:
        rr_ratio = st.number_input("Risk-to-Reward (1:X)", 0.1, 10.0, 2.3, 0.1)
    st.divider()

def calc_atr(df, length):
    hl = df['High'] - df['Low']
    hc = (df['High'] - df['Close'].shift()).abs()
    lc = (df['Low'] - df['Close'].shift()).abs()
    tr = pd.concat([hl, hc, lc], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / length, adjust=False).mean()

@st.cache_data(ttl=300)
def fetch_yf_data(ticker, tf):
    yf_int = "1h" if tf == "4h" else tf
    yf_period = "180d" if tf in ["1h", "4h"] else "60d"
    df = yf.download(ticker, period=yf_period, interval=yf_int, progress=False)
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    if df.index.tz is None:
        df.index = df.index.tz_localize('UTC')
    else:
        df.index = df.index.tz_convert('UTC')
    if tf == "4h":
        df = df.resample('4h').agg({'Open': 'first', 'High': 'max', 'Low': 'min', 'Close': 'last', 'Volume': 'sum'}).dropna()
    df = df.reset_index()
    first_col = df.columns[0]
    df = df.rename(columns={first_col: 'Open_time'})
    return df

def format_price(p):
    return f"{p:.4f}" if p < 10 else f"{p:.2f}"

def format_usd(val):
    if val > 0.004:
        return f"+${val:.2f}"
    if val < -0.004:
        return f"-${abs(val):.2f}"
    return "$0.00"

def get_style_colors(val, neutral_bg="rgba(148, 163, 184, 0.10)", neutral_brd="#475569"):
    if val > 0.004:
        return "#22c55e", "rgba(34, 197, 94, 0.14)", "#16a34a"
    if val < -0.004:
        return "#ef4444", "rgba(239, 68, 68, 0.14)", "#991b1b"
    return "#e2e8f0", neutral_bg, neutral_brd

def analyze_coin(df, name, buy_req, lookback, a_len, a_m, rr, curr_ym):
    min_bars = max(lookback, a_len) + 5
    if len(df) < min_bars:
        return 0, 0, 0.0, 0.0, {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}, {}, None

    df = df.copy()
    df['ATR'] = calc_atr(df, a_len)
    df['Vol_MA'] = df['Volume'].rolling(window=10).mean()

    live_sig = None
    for idx, status in [(-2, "مؤكدة (مغلقة)"), (-1, "قيد التشكّل")]:
        row = df.iloc[idx]
        if pd.isna(row['ATR']) or pd.isna(row['Vol_MA']):
            continue
        c_range = float(row['High']) - float(row['Low'])
        buy_ratio = ((float(row['Close']) - float(row['Low'])) / c_range * 100.0) if (c_range > 0 and float(row['Volume']) > 0) else 50.0
        if (float(row['Close']) > float(row['Open'])) and (buy_ratio >= buy_req) and (float(row['Volume']) >= float(row['Vol_MA']) * 0.8):
            end_pos = len(df) + idx
            sup = float(np.min(df.iloc[end_pos - lookback : end_pos]['Low'].values))
            if (float(row['Low']) <= sup * 1.005) and (float(row['Close']) >= sup):
                sl_dist = float(row['ATR']) * a_m
                if sl_dist > 0:
                    live_sig = dict(coin=name, status=status, is_closed=(idx == -2), buy_ratio=round(buy_ratio, 1), entry=float(row['Close']), sl=float(row['Close']) - sl_dist, tp=float(row['Close']) + (sl_dist * rr), time=str(row['Open_time']))
                    break

    wins, losses = 0, 0
    realized_profit, floating_profit = 0.0, 0.0
    wk_profits = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}
    past_months = {}

    total_len = len(df)
    last_close_price = float(df.iloc[-1]['Close'])
    first_valid_ym = (int(df.iloc[min_bars]['Open_time'].year), int(df.iloc[min_bars]['Open_time'].month))

    i = min_bars
    while i < total_len - 1:
        row = df.iloc[i]
        if pd.isna(row['ATR']) or pd.isna(row['Vol_MA']):
            i += 1
            continue

        c_range = float(row['High']) - float(row['Low'])
        buy_ratio = ((float(row['Close']) - float(row['Low'])) / c_range * 100.0) if (c_range > 0 and float(row['Volume']) > 0) else 50.0

        if (float(row['Close']) > float(row['Open'])) and (buy_ratio >= buy_req) and (float(row['Volume']) >= float(row['Vol_MA']) * 0.8):
            sup = float(np.min(df.iloc[i - lookback : i]['Low'].values))
            if (float(row['Low']) <= sup * 1.005) and (float(row['Close']) >= sup):
                entry = float(row['Close'])
                sl_dist = float(row['ATR']) * a_m
                if sl_dist > 0:
                    sl = entry - sl_dist
                    tp = entry + (sl_dist * rr)
                    closed = False

                    for j in range(i + 1, total_len - 1):
                        fut = df.iloc[j]
                        c_time = fut['Open_time']
                        c_ym = (int(c_time.year), int(c_time.month))
                        close_day = int(c_time.day)

                        if float(fut['Low']) <= sl:
                            loss_val = TRADE_AMOUNT * (sl_dist / entry) + (TRADE_AMOUNT * FEE_RATE * 2)
                            if c_ym == curr_ym:
                                losses += 1
                                realized_profit -= loss_val
                                wk_idx = min(5, ((close_day - 1) // 7) + 1)
                                wk_profits[wk_idx] -= loss_val
                            elif c_ym > first_valid_ym:
                                if c_ym not in past_months:
                                    past_months[c_ym] = dict(wins=0, losses=0, profit=0.0)
                                past_months[c_ym]["losses"] += 1
                                past_months[c_ym]["profit"] -= loss_val
                            closed = True
                            i = j
                            break

                        if float(fut['High']) >= tp:
                            win_val = TRADE_AMOUNT * ((tp - entry) / entry) - (TRADE_AMOUNT * FEE_RATE * 2)
                            if c_ym == curr_ym:
                                wins += 1
                                realized_profit += win_val
                                wk_idx = min(5, ((close_day - 1) // 7) + 1)
                                wk_profits[wk_idx] += win_val
                            elif c_ym > first_valid_ym:
                                if c_ym not in past_months:
                                    past_months[c_ym] = dict(wins=0, losses=0, profit=0.0)
                                past_months[c_ym]["wins"] += 1
                                past_months[c_ym]["profit"] += win_val
                            closed = True
                            i = j
                            break

                    if not closed:
                        flt = TRADE_AMOUNT * ((last_close_price - entry) / entry) - (TRADE_AMOUNT * FEE_RATE * 2)
                        floating_profit += flt
                        break
        i += 1

    return wins, losses, realized_profit, floating_profit, wk_profits, past_months, live_sig

now_utc = datetime.now(timezone.utc)
curr_ym = (now_utc.year, now_utc.month)
_, days_in_month = calendar.monthrange(now_utc.year, now_utc.month)
month_name_ar = ARABIC_MONTHS[now_utc.month]

tot_w, tot_l = 0, 0
tot_realized, tot_floating = 0.0, 0.0
agg_weeks = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}
agg_past_months = {}
live_signals = []
failed_coins = []
last_candle_str = ""

with st.spinner("جاري تحديث البيانات..."):
    for ticker, name in HALAL_COINS.items():
        try:
            df_k = fetch_yf_data(ticker, timeframe)
            if df_k.empty:
                failed_coins.append(name)
                continue
