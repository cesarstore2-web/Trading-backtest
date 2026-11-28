import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
from datetime import datetime, timezone

st.set_page_config(page_title="استراتيجية الدايفرجنس والدعم الأخضر — سبوت العملات الحلال", layout="centered")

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

st.markdown("<h2 style='text-align: center;'>🟢 الدايفرجنس الأخضر + الدعم الأخضر — سبوت العملات الحلال</h2>", unsafe_allow_html=True)

# 14 عملة رقمية حلال قوية التذبذب وموثقة في yfinance
COINS_MAP = {
    "SOL/USDT": "SOL-USD",
    "SUI/USDT": "SUI20947-USD",
    "HBAR/USDT": "HBAR-USD",
    "TIA/USDT": "TIA22861-USD",
    "RENDER/USDT": "RENDER-USD",
    "FET/USDT": "FET-USD",
    "TAO/USDT": "TAO22974-USD",
    "AVAX/USDT": "AVAX-USD",
    "NEAR/USDT": "NEAR-USD",
    "SEI/USDT": "SEI-USD",
    "ICP/USDT": "ICP-USD",
    "LINK/USDT": "LINK-USD",
    "GRT/USDT": "GRT6719-USD",
    "APT/USDT": "APT21794-USD"
}

def calc_rsi(close_arr, period=14):
    delta = np.diff(close_arr, prepend=close_arr[0])
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    avg_gain = pd.Series(gain).ewm(alpha=1/period, min_periods=period, adjust=False).mean().to_numpy()
    avg_loss = pd.Series(loss).ewm(alpha=1/period, min_periods=period, adjust=False).mean().to_numpy()
    rs = np.divide(avg_gain, avg_loss, out=np.zeros_like(avg_gain), where=avg_loss != 0)
    return 100.0 - (100.0 / (1.0 + rs))

@st.cache_data(ttl=300, show_spinner=False)
def get_yf_data(coins_map, tf):
    tickers = list(coins_map.values())
    rev_map = {v: k for k, v in coins_map.items()}
    out = {}
    errs = []
    try:
        raw = yf.download(tickers, period="35d", interval=tf, group_by="ticker", progress=False, threads=True)
        for yf_sym in tickers:
            name = rev_map[yf_sym]
            try:
                df = raw[yf_sym].dropna() if len(tickers) > 1 else raw.dropna()
                if len(df) < 40:
                    errs.append(name)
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
                out[name] = (df.index, o, h, l, c, atr)
            except Exception:
                errs.append(name)
    except Exception:
        errs = list(coins_map.keys())
    return out, errs

def backtest_green_div_support(data, rsi_len, lookback, sl_m, rr):
    now = datetime.now(timezone.utc)
    start_m = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    trades = []
    open_pnl = 0.0
    open_count = 0

    for sym, (times, opn, high, low, close, atr) in data.items():
        if len(close) < max(rsi_len + 20, lookback + 10):
            continue

        rsi = calc_rsi(close, rsi_len)
        in_pos = False
        ep = sl = tp = 0.0

        for i in range(lookback, len(close)):
            if np.isnan(atr[i]) or np.isnan(rsi[i]):
                continue

            if not in_pos:
                if times[i] < start_m or atr[i] <= 0:
                    continue

                # 1. تحديد منطقة الدعم الخضراء السابقة (أدنى قاع ضمن نافذة البحث قبل آخر 3 شموع)
                sup_window_low = low[i - lookback:i - 3]
                sup_window_rsi = rsi[i - lookback:i - 3]
                if len(sup_window_low) < 5:
                    continue

                min_idx = int(np.argmin(sup_window_low))
                support_low = sup_window_low[min_idx]
                support_rsi = sup_window_rsi[min_idx]

                # نطاق منطقة الدعم الخضراء (سمك المنطقة = 0.6 ATR)
                zone_top = support_low + (atr[i] * 0.6)
                zone_bottom = support_low - (atr[i] * 0.3)

                # 2. السعر يلامس منطقة الدعم الخضراء بقاع أدنى أو مساوٍ للدعم
                curr_low = min(low[i], low[i - 1])
                curr_rsi = min(rsi[i], rsi[i - 1])
                in_green_support = (curr_low <= zone_top) and (curr_low >= zone_bottom)

                # 3. الدايفرجنس الإيجابي الأخضر: السعر عند/أدنى الدعم بينما RSI أعلى من قاع RSI السابق
                green_divergence = (curr_low <= support_low + (atr[i] * 0.15)) and (curr_rsi > support_rsi + 2.0) and (support_rsi < 45.0)

                # 4. تأكيد الارتداد بشمعة شراء خضراء
                bull_bounce = (close[i] > opn[i]) and (close[i] > zone_top * 0.998)

                if in_green_support and green_divergence and bull_bounce:
                    ep = close[i]
                    if sl_m > 0:
                        dist = atr[i] * sl_m
                        sl = ep - dist
                    else:
                        # إذا كان ATR SL = 0 يكون الوقف أسفل منطقة الدعم الخضراء مباشرة كما في الصورة
                        sl = zone_bottom - (atr[i] * 0.1)
                        dist = max(ep - sl, atr[i] * 0.5)

                    tp = ep + (dist * rr) if rr > 0 else float("inf")
                    in_pos = True
            else:
                if low[i] <= sl:
                    trades.append((sym, times[i], -100.0 * ((ep - sl) / ep)))
                    in_pos = False
                elif tp < float("inf") and high[i] >= tp:
                    trades.append((sym, times[i], 100.0 * ((tp - ep) / ep)))
                    in_pos = False
                elif tp == float("inf") and rsi[i] >= 70.0:
                    # إذا كان R:R = 0 يتم جني الربح عند وصول RSI إلى منطقة التشبع الشرائي 70
                    trades.append((sym, times[i], 100.0 * ((close[i] - ep) / ep)))
                    in_pos = False

        if in_pos:
            open_count += 1
            open_pnl += 100.0 * ((close[-1] - ep) / ep)

    return pd.DataFrame(trades, columns=["coin", "time", "pnl"]), open_pnl, open_count

top_box = st.empty()

show_cfg = st.checkbox("⚙️ إظهار الإعدادات")
if show_cfg:
    box = st.container(border=True)
    box.markdown("#### 🛠️ إعدادات الدايفرجنس الأخضر + الدعم الأخضر")

    r1a, r1b = box.columns(2)
    rsi_len = r1a.number_input("إعداد مؤشر RSI", min_value=2, max_value=50, value=14, step=1, key="rsi_div_len")
    lookback = r1b.number_input("نطاق الدعم والدايفرجنس (شموع)", min_value=10, max_value=120, value=30, step=5, key="div_lb")

    r2a, r2b, r2c = box.columns(3)
    tf = r2a.selectbox("الفريم", ["5m", "15m", "30m"], index=1, key="tf_div")
    sl_m = r2b.number_input("ATR SL (0 - 6)", min_value=0.0, max_value=6.0, value=0.0, step=0.1, key="sl_div")
    rr = r2c.number_input("R : R (0 - 6)", min_value=0.0, max_value=6.0, value=3.0, step=0.1, key="rr_div")
else:
    rsi_len = st.session_state.get("rsi_div_len", 14)
    lookback = st.session_state.get("div_lb", 30)
    tf = st.session_state.get("tf_div", "15m")
    sl_m = st.session_state.get("sl_div", 0.0)
    rr = st.session_state.get("rr_div", 3.0)

mdata, errs = get_yf_data(COINS_MAP, tf)
tdf, open_pnl, open_count = backtest_green_div_support(mdata, rsi_len, lookback, sl_m, rr)

tot = tdf["pnl"].sum() if not tdf.empty else 0.0
cnt = len(tdf)
wr = (len(tdf[tdf["pnl"] > 0]) / cnt * 100) if cnt > 0 else 0.0
c_cls = "profit" if tot > 0 else ""
n_cls = "pos" if tot > 0 else ""
sgn = "+" if tot > 0 else ("-" if tot < 0 else "")
open_sgn = "+" if open_pnl > 0 else ("-" if open_pnl < 0 else "")

top_box.markdown(f"""
<div class="main-card {c_cls}">
    <div class="sub-text">صافي ربح شهر نوفمبر 2026 (UTC) • 14 عملة حلال • فريم {tf}</div>
    <div class="big-num {n_cls}">{sgn}${abs(tot):.2f}</div>
    <div class="sub-text">{cnt} صفقة مغلقة • نسبة النجاح {wr:.0f}% • عائم ({open_count} مفتوحة): {open_sgn}${abs(open_pnl):.2f}</div>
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
col5.markdown(wk_html("الأسبوع 5 (29–30)", wk_pnl(29, 31)), unsafe_allow_html=True)

if not tdf.empty:
    with st.expander("📊 ترتيب أداء العملات الـ 14 (اضغط للعرض)"):
        summary = tdf.groupby("coin").agg(
            الصفقات=("pnl", "count"),
            الربح_الصافي=("pnl", "sum")
        ).sort_values(by="الربح_الصافي", ascending=False)
        summary["الربح_الصافي"] = summary["الربح_الصافي"].map(lambda x: f"${x:+.2f}")
        st.dataframe(summary, use_container_width=True)

if errs:
