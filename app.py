import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
from datetime import datetime, timezone

st.set_page_config(page_title="استراتيجية الشمعة الواحدة — سبوت العملات الحلال", layout="centered")

st.markdown("""
<style>
.stApp { background-color: #0e1117; color: #ffffff; direction: rtl; text-align: right; }
.main-card { background-color: #2b1114; border: 1px solid #7f1d1d; border-radius: 12px; padding: 20px; text-align: center; margin-bottom: 15px; }
.main-card.profit { background-color: #112b1a; border-color: #15803d; }
.week-card { background-color: #161b22; border: 1px solid #30363d; border-radius: 10px; padding: 12px; text-align: center; margin-bottom: 10px; }
.week-card.loss { border-color: #7f1d1d; background-color: #211215; }
.week-card.profit { border-color: #15803d; background-color: #122117; }
.big-num { font-size: 36px; font-weight: bold; color: #ff4b4b; margin: 5px 0; }
.big-num.pos { color: #00cc66; }
.sub-text { font-size: 13px; color: #9ca3af; }
</style>
""", unsafe_allow_html=True)

st.markdown("<h2 style='text-align: center;'>🕯️ استراتيجية الشمعة الواحدة — سبوت العملات الحلال</h2>", unsafe_allow_html=True)

COINS = ("BTC-USD", "ETH-USD", "SOL-USD", "ADA-USD")

@st.cache_data(ttl=300, show_spinner=False)
def get_data(coins, tf):
    period = "60d"
    out = {}
    errs = []
    try:
        raw = yf.download(list(coins), period=period, interval=tf, group_by="ticker", progress=False, threads=True)
        for sym in coins:
            try:
                df = raw[sym].dropna() if len(coins) > 1 else raw.dropna()
                if len(df) < 20:
                    errs.append(sym)
                    continue
                if df.index.tzinfo is None:
                    df.index = df.index.tz_localize("UTC")
                o = df["Open"].to_numpy(dtype=float)
                h = df["High"].to_numpy(dtype=float)
                l = df["Low"].to_numpy(dtype=float)
                c = df["Close"].to_numpy(dtype=float)
                pc = np.roll(c, 1)
                pc[0] = c[0]
                tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
                atr = pd.Series(tr).rolling(14).mean().to_numpy()
                out[sym] = (df.index, o, h, l, c, atr)
            except Exception:
                errs.append(sym)
    except Exception:
        errs = list(coins)
    return out, errs

def backtest_single_candle(data, sl_m, rr):
    now = datetime.now(timezone.utc)
    start_m = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    trades = []
    for sym, (times, opn, high, low, close, atr) in data.items():
        if len(close) < 16:
            continue
        in_pos = False
        ep = sl = tp = 0.0
        for i in range(1, len(close)):
            if np.isnan(atr[i - 1]):
                continue
            # الشمعة المرجعية السابقة صاعدة (إغلاقها أعلى من افتتاحها)
            prev_bullish = close[i - 1] > opn[i - 1]
            # اختراق قمة الشمعة السابقة في الشمعة الحالية
            breakout = high[i] > high[i - 1]

            if not in_pos:
                if prev_bullish and breakout and times[i] >= start_m and atr[i - 1] > 0:
                    ep = high[i - 1]
                    if sl_m > 0:
                        dist = atr[i - 1] * sl_m
                        sl = ep - dist
                    else:
                        # إذا كان ATR SL = 0 يكون الوقف هو قاع الشمعة المرجعية نفسها
                        sl = low[i - 1]
                        dist = max(ep - sl, atr[i - 1] * 0.5)

                    if rr > 0:
                        tp = ep + (dist * rr)
                    else:
                        # إذا كان R:R = 0 يكون الخروج عند إغلاق أول شمعة هابطة
                        tp = float("inf")
                    in_pos = True
            else:
                if sl > 0 and low[i] <= sl:
                    trades.append((times[i], -100.0 * ((ep - sl) / ep)))
                    in_pos = False
                elif tp < float("inf") and high[i] >= tp:
                    trades.append((times[i], 100.0 * ((tp - ep) / ep)))
                    in_pos = False
                elif tp == float("inf") and close[i] < opn[i]:
                    trades.append((times[i], 100.0 * ((close[i] - ep) / ep)))
                    in_pos = False
    return pd.DataFrame(trades, columns=["time", "pnl"])

top_box = st.empty()

show_cfg = st.checkbox("⚙️ إظهار الإعدادات")
if show_cfg:
    box = st.container(border=True)
    box.markdown("#### 🛠️ إعدادات استراتيجية الشمعة الواحدة")
    c1, c2, c3 = box.columns(3)
    tf = c1.selectbox("فريم الشمعة", ["1h", "4h", "1d"], index=0, key="tf_sc")
    sl_m = c2.number_input("ATR SL (0 - 6)", min_value=0.0, max_value=6.0, value=1.5, step=0.1, key="sl_sc")
    rr = c3.number_input("R : R (0 - 6)", min_value=0.0, max_value=6.0, value=2.0, step=0.1, key="rr_sc")
else:
    tf = st.session_state.get("tf_sc", "1h")
    sl_m = st.session_state.get("sl_sc", 1.5)
    rr = st.session_state.get("rr_sc", 2.0)

mdata, errs = get_data(COINS, tf)
tdf = backtest_single_candle(mdata, sl_m, rr)

tot = tdf["pnl"].sum() if not tdf.empty else 0.0
cnt = len(tdf)
wr = (len(tdf[tdf["pnl"] > 0]) / cnt * 100) if cnt > 0 else 0.0
c_cls = "profit" if tot > 0 else ""
n_cls = "pos" if tot > 0 else ""
sgn = "+" if tot > 0 else ("-" if tot < 0 else "")

top_box.markdown(f"""
<div class="main-card {c_cls}">
    <div class="sub-text">صافي ربح شهر نوفمبر 2026 (UTC) • فريم {tf}</div>
    <div class="big-num {n_cls}">{sgn}${abs(tot):.2f}</div>
    <div class="sub-text">{cnt} صفقة مغلقة • نسبة النجاح {wr:.0f}% • عائم على المفتوحة: $0.00</div>
</div>
""", unsafe_allow_html=True)

def wk_pnl(d1, d2):
    if tdf.empty:
        return 0.0
    return tdf.loc[(tdf["time"].dt.day >= d1) & (tdf["time"].dt.day <= d2), "pnl"].sum()

def wk_html(title, val):
    cls = "loss" if val < 0 else ("profit" if val > 0 else "")
    return f'<div class="week-card {cls}"><div class="sub-text">{title}</div><b>${val:.2f}</b></div>'

col1, col2, col3 = st.columns(3)
col1.markdown(wk_html("الأسبوع 1 (1–7)", wk_pnl(1, 7)), unsafe_allow_html=True)
col2.markdown(wk_html("الأسبوع 2 (8–14)", wk_pnl(8, 14)), unsafe_allow_html=True)
col3.markdown(wk_html("الأسبوع 3 (15–21)", wk_pnl(15, 21)), unsafe_allow_html=True)

col4, col5 = st.columns(2)
col4.markdown(wk_html("الأسبوع 4 (22–28)", wk_pnl(22, 28)), unsafe_allow_html=True)
col5.markdown('<div class="week-card"><div class="sub-text">الأسبوع 5 (29–30)</div><b>—</b></div>', unsafe_allow_html=True)

if errs:
    st.warning(f"تعذّر جلب: {', '.join(errs)}")

st.caption(f"آخر تحديث: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC • بيانات yfinance")
