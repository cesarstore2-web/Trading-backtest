import streamlit as st
import pandas as pd
import numpy as np
import requests
import calendar
from datetime import datetime, timezone

st.set_page_config(page_title="ماسح ضغط الشراء والدعوم", layout="centered")

# ضبط اتجاه الصفحة بالكامل من اليمين لليسار (RTL) مثل الصورة الثانية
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

BINANCE_PAIRS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "AVAXUSDT",
    "NEARUSDT", "SUIUSDT", "APTUSDT", "INJUSDT",
    "SEIUSDT", "TIAUSDT", "RENDERUSDT", "ARBUSDT",
    "DOTUSDT", "LINKUSDT", "ADAUSDT", "HBARUSDT"
]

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
def fetch_binance_klines(symbol, tf):
    url = "https://binance.com"
    params = dict(symbol=symbol, interval=tf, limit=1000)
    try:
        r = requests.get(url, params=params, timeout=10)
        data = r.json()
        if not isinstance(data, list) or len(data) == 0:
            return pd.DataFrame()
        cols = ['Open_time', 'Open', 'High', 'Low', 'Close', 'Volume', 'Close_time', 'QAV', 'Trades', 'TBBAV', 'TBQAV', 'Ignore']
        df = pd.DataFrame(data, columns=cols)
        for col in ['Open', 'High', 'Low', 'Close', 'Volume']:
            df[col] = df[col].astype(float)
        df['Open_time'] = pd.to_datetime(df['Open_time'], unit='ms', utc=True)
        return df
    except Exception:
        return pd.DataFrame()

def format_price(p):
    return f"{p:.4f}" if p < 10 else f"{p:.2f}"

def format_usd(val):
    if val > 0.004:
        return f"+${val:.2f}"
    elif val < -0.004:
        return f"-${abs(val):.2f}"
    return "$0.00"

def analyze_coin(df, symbol, buy_req, lookback, a_len, a_m, rr, month_start):
    min_bars = max(lookback, a_len) + 5
    if len(df) < min_bars:
        return 0, 0, 0.0, 0.0, {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}, None

    df = df.copy().reset_index(drop=True)
    df['ATR'] = calc_atr(df, a_len)
    df['Vol_MA'] = df['Volume'].rolling(window=10).mean()

    live_sig = None
    for idx, status in [(-2, "مؤكدة (مغلقة)"), (-1, "قيد التشكّل")]:
        row = df.iloc[idx]
        if pd.isna(row['ATR']) or pd.isna(row['Vol_MA']):
            continue
        c_range = row['High'] - row['Low']
        buy_ratio = ((row['Close'] - row['Low']) / c_range * 100.0) if (c_range > 0 and row['Volume'] > 0) else 50.0
        if (row['Close'] > row['Open']) and (buy_ratio >= buy_req) and (row['Volume'] >= row['Vol_MA'] * 0.8):
            end_pos = len(df) + idx
            sup = np.min(df.iloc[end_pos - lookback : end_pos]['Low'].values)
            if (row['Low'] <= sup * 1.005) and (row['Close'] >= sup):
                sl_dist = row['ATR'] * a_m
                if sl_dist > 0:
                    live_sig = dict(coin=symbol.replace("USDT", "/USDT"), status=status, is_closed=(idx == -2), buy_ratio=round(buy_ratio, 1), entry=row['Close'], sl=row['Close'] - sl_dist, tp=row['Close'] + (sl_dist * rr), time=str(row['Open_time']))
                    break

    wins, losses = 0, 0
    realized_profit, floating_profit = 0.0, 0.0
    wk_profits = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}

    month_indices = df.index[df['Open_time'] >= month_start].tolist()
    if len(month_indices) == 0:
        return 0, 0, 0.0, 0.0, wk_profits, live_sig

    start_i = max(min_bars, int(month_indices))
    total_len = len(df)
    last_close_price = float(df.iloc[-1]['Close'])

    i = start_i
    while i < total_len - 1:
        row = df.iloc[i]
        if pd.isna(row['ATR']) or pd.isna(row['Vol_MA']):
            i += 1
            continue

        c_range = row['High'] - row['Low']
        buy_ratio = ((row['Close'] - row['Low']) / c_range * 100.0) if (c_range > 0 and row['Volume'] > 0) else 50.0

        if (row['Close'] > row['Open']) and (buy_ratio >= buy_req) and (row['Volume'] >= row['Vol_MA'] * 0.8):
            sup = np.min(df.iloc[i - lookback : i]['Low'].values)
            if (row['Low'] <= sup * 1.005) and (row['Close'] >= sup):
                entry = float(row['Close'])
                sl_dist = float(row['ATR']) * a_m
                if sl_dist > 0:
                    sl = entry - sl_dist
                    tp = entry + (sl_dist * rr)
                    closed = False

                    for j in range(i + 1, total_len - 1):
                        fut = df.iloc[j]
                        close_day = int(fut['Open_time'].day)
                        wk_idx = min(5, ((close_day - 1) // 7) + 1)

                        if float(fut['Low']) <= sl:
                            loss_val = TRADE_AMOUNT * (sl_dist / entry) + (TRADE_AMOUNT * FEE_RATE * 2)
                            losses += 1
                            realized_profit -= loss_val
                            wk_profits[wk_idx] -= loss_val
                            closed = True
                            i = j
                            break
                        elif float(fut['High']) >= tp:
                            win_val = TRADE_AMOUNT * ((tp - entry) / entry) - (TRADE_AMOUNT * FEE_RATE * 2)
                            wins += 1
                            realized_profit += win_val
                            wk_profits[wk_idx] += win_val
                            closed = True
                            i = j
                            break

                    if not closed:
                        flt = TRADE_AMOUNT * ((last_close_price - entry) / entry) - (TRADE_AMOUNT * FEE_RATE * 2)
                        floating_profit += flt
                        break
        i += 1

    return wins, losses, realized_profit, floating_profit, wk_profits, live_sig

now_utc = datetime.now(timezone.utc)
month_start_utc = now_utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
_, days_in_month = calendar.monthrange(now_utc.year, now_utc.month)
month_name_ar = ARABIC_MONTHS[now_utc.month]

tot_w, tot_l = 0, 0
tot_realized, tot_floating = 0.0, 0.0
agg_weeks = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}
live_signals = []
failed_coins = []
last_candle_str = ""

with st.spinner("جاري تحديث البيانات من باينانس..."):
    for sym in BINANCE_PAIRS:
        df_k = fetch_binance_klines(sym, timeframe)
        if df_k.empty:
            failed_coins.append(sym.replace("USDT", ""))
            continue
        if not last_candle_str and len(df_k) >= 2:
            last_candle_str = df_k.iloc[-2]['Open_time'].strftime("%d-%m-%Y %H:%M UTC")

        w, l, r_prof, f_prof, w_profs, sig = analyze_coin(df_k, sym, int(min_buy_ratio), int(zone_lookback), int(atr_len), float(atr_mult), float(rr_ratio), month_start_utc)
        tot_w += w
        tot_l += l
        tot_realized += r_prof
        tot_floating += f_prof
        for k in range(1, 6):
            agg_weeks[k] += w_profs[k]

        if sig:
            live_signals.append(sig)
            alert_key = f"{sig['coin']}_{sig['time']}_{sig['status']}"
            if alert_key not in st.session_state.sent_alerts:
                msg = f"🚨 *توصية شراء باينانس ({timeframe})*\n\n🪙 *العملة:* `{sig['coin']}`\n📌 *الحالة:* {sig['status']}\n💪 *ضغط الشراء:* {sig['buy_ratio']}%\n🔵 *الدخول:* `{format_price(sig['entry'])}`\n🟢 *الهدف (TP):* `{format_price(sig['tp'])}`\n🔴 *وقف الخسارة (SL):* `{format_price(sig['sl'])}`"
                if send_telegram_msg(msg):
                    st.session_state.sent_alerts.add(alert_key)

closed_trades = tot_w + tot_l
win_rate = (tot_w / closed_trades * 100) if closed_trades > 0 else 0.0

if tot_realized > 0.004:
    m_color, m_bg, m_border = "#22c55e", "rgba(34, 197, 94, 0.14)", "#16a34a"
elif tot_realized < -0.004:
    m_color, m_bg, m_border = "#ef4444", "rgba(239, 68, 68, 0.14)", "#991b1b"
else:
    m_color, m_bg, m_border = "#e2e8f0", "rgba(148, 163, 184, 0.10)", "#475569"

