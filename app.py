import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
from datetime import datetime, timezone

st.set_page_config(page_title="تقاطع المتوسطات — سبوت العملات الحلال", layout="centered")

st.markdown("""
<style>
    .stApp { background-color: #0e1117; color: #ffffff; direction: rtl; text-align: right; }
    .main-card {
        background-color: #2b1114;
        border: 1px solid #7f1d1d;
        border-radius: 12px;
        padding: 20px;
        text-align: center;
        margin-bottom: 15px;
    }
    .main-card.profit { background-color: #112b1a; border-color: #15803d; }
    .week-card {
        background-color: #161b22;
        border: 1px solid #30363d;
        border-radius: 10px;
        padding: 12px;
        text-align: center;
        margin-bottom: 10px;
    }
    .week-card.loss { border-color: #7f1d1d; background-color: #211215; }
    .week-card.profit { border-color: #15803d; background-color: #122117; }
    .big-num { font-size: 36px; font-weight: bold; color: #ff4b4b; margin: 5px 0; }
    .big-num.pos { color: #00cc66; }
    .sub-text { font-size: 13px; color: #9ca3af; }
</style>
""", unsafe_allow_html=True)

st.markdown("<h2 style='text-align: center;'>📈 تقاطع المتوسطات — سبوت العملات الحلال</h2>", unsafe_allow_html=True)

COINS = ("BTC-USD", "ETH-USD", "SOL-USD", "ADA-USD")

if "ma1_type" not in st.session_state:
    st.session_state.ma1_type = "EMA"
if "ma1_len" not in st.session_state:
    st.session_state.ma1_len = 9
if "ma2_type" not in st.session_state:
    st.session_state.ma2_type = "EMA"
if "ma2_len" not in st.session_state:
    st.session_state.ma2_len = 21
if "timeframe" not in st.session_state:
    st.session_state.timeframe = "1h"
if "atr_sl" not in st.session_state:
    st.session_state.atr_sl = 1.5
if "rr_ratio" not in st.session_state:
    st.session_state.rr_ratio = 2.0

def calc_ma_fast(close_arr, ma_type, length):
    s = pd.Series(close_arr)
    if ma_type == "SMA":
        return s.rolling(window=length).mean().to_numpy()
    elif ma_type == "EMA":
        return s.ewm(span=length, adjust=False).mean().to_numpy()
    elif ma_type == "WMA":
        weights = np.arange(1, length + 1, dtype=float)
        weights /= weights.sum()
        res = np.convolve(close_arr, weights[::-1], mode="valid")
        return np.concatenate([np.full(length - 1, np.nan), res])

# 1. دالة جلب البيانات وتخزينها في الذاكرة (لا تتكرر عند تغيير الإعدادات)
@st.cache_data(ttl=300, show_spinner=False)
def fetch_market_data(coins, tf):
    fetch_period = "35d" if tf == "5m" else "45d"
    data_dict = {}
    errors = []
    try:
        raw = yf.download(list(coins), period=fetch_period, interval=tf, group_by="ticker", progress=False, threads=True)
        for symbol in coins:
            try:
                df = raw[symbol].dropna() if len(coins) > 1 else raw.dropna()
                if df.empty or len(df) < 20:
                    errors.append(symbol)
                    continue
                if df.index.tzinfo is None:
                    df.index = df.index.tz_localize("UTC")
                
                high = df["High"].to_numpy(dtype=float)
                low = df["Low"].to_numpy(dtype=float)
                close = df["Close"].to_numpy(dtype=float)
                
                prev_close = np.roll(close, 1)
                prev_close[0] = close[0]
                tr = np.maximum(high - low, np.maximum(np.abs(high - prev_close), np.abs(low - prev_close)))
                atr = pd.Series(tr).rolling(14).mean().to_numpy()

                data_dict[symbol] = {
                    "times": df.index,
                    "high": high,
                    "low": low,
                    "close": close,
                    "atr": atr
                }
            except Exception:
                errors.append(symbol)
    except Exception:
        errors = list(coins)
    return data_dict, errors

# 2. دالة محاكاة سريعة جداً تعمل على مصفوفات NumPy مباشرة
def run_fast_backtest(data_dict, ma1_t, ma1_l, ma2_t, ma2_l, atr_mult, rr):
    now = datetime.now(timezone.utc)
    start_of_month = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    trades = []
    capital_per_trade = 100.0

    for symbol, d in data_dict.items():
        close = d["close"]
        if len(close) < max(ma1_l, ma2_l) + 15:
            continue

        ma1 = calc_ma_fast(close, ma1_t, ma1_l)
        ma2 = calc_ma_fast(close, ma2_t, ma2_l)
        high = d["high"]
        low = d["low"]
        atr = d["atr"]
        times = d["times"]

        in_pos = False
        entry_price = 0.0
        sl = 0.0
        tp = 0.0

        for i in range(1, len(close)):
            if np.isnan(ma1[i]) or np.isnan(ma2[i]) or np.isnan(ma1[i - 1]) or np.isnan(ma2[i - 1]):
                continue

            bullish = ma1[i - 1] <= ma2[i - 1] and ma1[i] > ma2[i]
            bearish = ma1[i - 1] >= ma2[i - 1] and ma1[i] < ma2[i]

            if not in_pos:
                if bullish and times[i] >= start_of_month:
                    atr_val = atr[i]
                    if np.isnan(atr_val) or atr_val <= 0:
                        continue
                    entry_price = close[i]
                    if atr_mult > 0:
                        risk_dist = atr_val * atr_mult
                        sl = entry_price - risk_dist
                    else:
                        risk_dist = atr_val
                        sl = 0.0

                    tp = entry_price + (risk_dist * rr) if rr > 0 else float("inf")
                    in_pos = True
            else:
                if sl > 0 and low[i] <= sl:
                    pnl = -capital_per_trade * ((entry_price - sl) / entry_price)
                    trades.append({"time": times[i], "pnl": pnl})
                    in_pos = False
                elif tp < float("inf") and high[i] >= tp:
                    pnl = capital_per_trade * ((tp - entry_price) / entry_price)
                    trades.append({"time": times[i], "pnl": pnl})
                    in_pos = False
                elif bearish:
                    pnl = capital_per_trade * ((close[i] - entry_price) / entry_price)
                    trades.append({"time": times[i], "pnl": pnl})
                    in_pos = False

    return pd.DataFrame(trades)

# 1. مربع الربح الصافي للشهر الحالي (يُحجز مكانه أولاً ليظهر فوراً)
header_placeholder = st.empty()

# 2. زر الإعدادات بين مربع الشهر الحالي ومربعات الأسابيع
show_settings = st.checkbox("⚙️ إظهار الإعدادات")

if show_settings:
    with st.container(border=True):
        st.markdown("#### 🛠️ إعدادات استراتيجية تقاطع المتوسطين")

        c1, c2 = st.columns(2)
        with c1:
            st.session_state.ma1_type = st.selectbox("نوع المتوسط الأول", ["EMA", "SMA", "WMA"], index=["EMA", "SMA", "WMA"].index(st.session_state.ma1_type))
        with c2:
            st.session_state.ma1_len = st.number_input("رقم المتوسط الأول", min_value=2, value=st.session_state.ma1_len, step=1)

        c3, c4 = st.columns(2)
        with c3:
            st.session_state.ma2_type = st.selectbox("نوع المتوسط الثاني", ["EMA", "SMA", "WMA"], index=["EMA", "SMA", "WMA"].index(st.session_state.ma2_type))
        with c4:
            st.session_state.ma2_len = st.number_input("رقم المتوسط الثاني", min_value=2, value=st.session_state.ma2_len, step=1)

        tf_options = ["5m", "15m", "30m", "1h", "4h"]
        if st.session_state.timeframe not in tf_options:
            st.session_state.timeframe = "1h"

        c5, c6, c7 = st.columns(3)
        with c5:
            st.session_state.timeframe = st.selectbox("الفريم (Timeframe)", tf_options, index=tf_options.index(st.session_state.timeframe))
        with c6:
            st.session_state.atr_sl = st.number_input("ATR SL (0 - 6)", min_value=0.0, max_value=6.0, value=float(st.session_state.atr_sl), step=0.1)
        with c7:
            st.session_state.rr_ratio = st.number_input("R : R (0 - 6)", min_value=0.0, max_value=6.0, value=float(st.session_state.rr_ratio), step=0.1)

# جلب البيانات وتشغيل الاستراتيجية
market_data, failed_coins = fetch_market_data(COINS, st.session_state.timeframe)
trades_df = run_fast_backtest(
    market_data,
    st.session_state.ma1_type,
    st.session_state.ma1_len,
    st.session_state.ma2_type,
    st.session_state.ma2_len,
    st.session_state.atr_sl,
    st.session_state.rr_ratio
)

total_pnl = trades_df["pnl"].sum() if not trades_df.empty else 0.0
closed_count = len(trades_df)
win_rate = (len(trades_df[trades_df["pnl"] > 0]) / closed_count * 100) if closed_count > 0 else 0.0

card_cls = "profit" if total_pnl > 0 else ""
num_cls = "pos" if total_pnl > 0 else ""
sign = "+" if total_pnl > 0 else ("-" if total_pnl < 0 else "")

header_placeholder.markdown(f"""
<div class="main-card {card_cls}">
    <div class="sub-text">صافي ربح شهر نوفمبر 2026 (UTC)</div>
    <div class="big-num {num_cls}">{sign}${abs(total_pnl):.2f}</div>
    <div class="sub-text">{closed_count} صفقة مغلقة • نسبة النجاح {win_rate:.0f}% • عائم على المفتوحة: $0.00</div>
</div>
""", unsafe_allow_html=True)

# 3. مربعات الربح الصافي للأسابيع
def get_week_pnl(start_day, end_day):
    if trades_df.empty:
        return 0.0
    mask = (trades_df["time"].dt.day >= start_day) & (trades_df["time"].dt.day <= end_day)
    return trades_df.loc[mask, "pnl"].sum()

w1 = get_week_pnl(1, 7)
w2 = get_week_pnl(8, 14)
w3 = get_week_pnl(15, 21)
w4 = get_week_pnl(22, 28)

c_w1 = "loss" if w1 < 0 else ("profit" if w1 > 0 else "")
c_w2 = "loss" if w2 < 0 else ("profit" if w2 > 0 else "")
c_w3 = "loss" if w3 < 0 else ("profit" if w3 > 0 else "")
c_w4 = "loss" if w4 < 0 else ("profit" if w4 > 0 else "")

col1, col2, col3 = st.columns(3)
with col1:
    st.markdown(f'<div class="week-card {c_w1}"><div class="sub-text">الأسبوع 1 (1–7)</div><b>${w1:.2f}</b></div>', unsafe_allow_html=True)
with col2:
