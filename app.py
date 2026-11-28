import streamlit as st
import ccxt
import pandas as pd
import numpy as np
from datetime import datetime, timezone

st.set_page_config(page_title="استراتيجية الشمعة الواحدة — سبوت أزواج USDT", layout="centered")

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

st.markdown("<h2 style='text-align: center;'>🕯️ استراتيجية الشمعة الواحدة — سبوت أزواج USDT</h2>", unsafe_allow_html=True)

# أفضل 9 عملات رقمية متوافقة شرعاً وذات تذبذب عالٍ بأزواج USDT
COINS = (
    "SOL/USDT",
    "SUI/USDT",
    "HBAR/USDT",
    "TIA/USDT",
    "RENDER/USDT",
    "FET/USDT",
    "TAO/USDT",
    "AVAX/USDT",
    "NEAR/USDT"
)

@st.cache_data(ttl=300, show_spinner=False)
def get_usdt_data(coins, tf):
    exchange = ccxt.okx({"enableRateLimit": True})
    limit = 750 if tf == "1h" else (250 if tf == "4h" else 60)
    out = {}
    errs = []
    for sym in coins:
        try:
            ohlcv = exchange.fetch_ohlcv(sym, timeframe=tf, limit=limit)
            if not ohlcv or len(ohlcv) < 20:
                errs.append(sym)
                continue
            arr = np.array(ohlcv, dtype=float)
            times = pd.to_datetime(arr[:, 0], unit="ms", utc=True)
            o, h, l, c = arr[:, 1], arr[:, 2], arr[:, 3], arr[:, 4]
            pc = np.roll(c, 1)
            pc[0] = c[0]
            tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
            atr = pd.Series(tr).rolling(14).mean().to_numpy()
            out[sym] = (times, o, h, l, c, atr)
        except Exception:
            errs.append(sym)
    return out, errs

def backtest_single_candle(data, sl_m, rr):
    now = datetime.now(timezone.utc)
    start_m = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    trades = []
    open_pnl = 0.0
    open_count = 0

    for sym, (times, opn, high, low, close, atr) in data.items():
        in_pos = False
        ep = sl = tp = 0.0
        for i in range(1, len(close)):
            if np.isnan(atr[i - 1]):
                continue
            candle_range = high[i - 1] - low[i - 1]
            candle_body = close[i - 1] - opn[i - 1]
            # فلتر جودة الشمعة الواحدة: صاعدة + جسمها يمثل 45% على الأقل من مداها لتقليل الاختراق الكاذب
            strong_bull = (candle_range > 0) and (candle_body >= 0.45 * candle_range)
            breakout = high[i] > high[i - 1]

            if not in_pos:
                if strong_bull and breakout and times[i] >= start_m and atr[i - 1] > 0:
                    ep = high[i - 1]
                    if sl_m > 0:
                        dist = atr[i - 1] * sl_m
                        sl = ep - dist
                    else:
                        sl = low[i - 1]
                        dist = max(ep - sl, atr[i - 1] * 0.5)
                    tp = ep + (dist * rr) if rr > 0 else float("inf")
                    in_pos = True
            else:
                if sl > 0 and low[i] <= sl:
                    trades.append((sym, times[i], -100.0 * ((ep - sl) / ep)))
                    in_pos = False
                elif tp < float("inf") and high[i] >= tp:
                    trades.append((sym, times[i], 100.0 * ((tp - ep) / ep)))
                    in_pos = False
                elif tp == float("inf") and close[i] < opn[i]:
                    trades.append((sym, times[i], 100.0 * ((close[i] - ep) / ep)))
                    in_pos = False

        # حساب الربح/الخسارة العائمة للصفقات التي لا تزال مفتوحة عند آخر شمعة
        if in_pos:
            open_count += 1
            open_pnl += 100.0 * ((close[-1] - ep) / ep)

    return pd.DataFrame(trades, columns=["coin", "time", "pnl"]), open_pnl, open_count

top_box = st.empty()

show_cfg = st.checkbox("⚙️ إظهار الإعدادات")
if show_cfg:
    box = st.container(border=True)
    box.markdown("#### 🛠️ إعدادات استراتيجية الشمعة الواحدة")
    c1, c2, c3 = box.columns(3)
    tf = c1.selectbox("فريم الشمعة", ["1h", "4h", "1d"], index=0, key="tf_usdt")
    sl_m = c2.number_input("ATR SL (0 - 6)", min_value=0.0, max_value=6.0, value=1.5, step=0.1, key="sl_usdt")
    rr = c3.number_input("R : R (0 - 6)", min_value=0.0, max_value=6.0, value=2.0, step=0.1, key="rr_usdt")
else:
    tf = st.session_state.get("tf_usdt", "1h")
    sl_m = st.session_state.get("sl_usdt", 1.5)
    rr = st.session_state.get("rr_usdt", 2.0)

mdata, errs = get_usdt_data(COINS, tf)
tdf, open_pnl, open_count = backtest_single_candle(mdata, sl_m, rr)

tot = tdf["pnl"].sum() if not tdf.empty else 0.0
cnt = len(tdf)
wr = (len(tdf[tdf["pnl"] > 0]) / cnt * 100) if cnt > 0 else 0.0
c_cls = "profit" if tot > 0 else ""
n_cls = "pos" if tot > 0 else ""
sgn = "+" if tot > 0 else ("-" if tot < 0 else "")
open_sgn = "+" if open_pnl > 0 else ("-" if open_pnl < 0 else "")

top_box.markdown(f"""
<div class="main-card {c_cls}">
    <div class="sub-text">صافي ربح شهر نوفمبر 2026 (UTC) • 9 أزواج USDT حلال • فريم {tf}</div>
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

# جدول ملخص أداء كل عملة من العملات الـ 9
if not tdf.empty:
    with st.expander("📊 ترتيب أداء العملات الـ 9 (اضغط للعرض)"):
        summary = tdf.groupby("coin").agg(
            الصفقات=("pnl", "count"),
            الربح_الصافي=("pnl", "sum")
        ).sort_values(by="الربح_الصافي", ascending=False)
        summary["الربح_الصافي"] = summary["الربح_الصافي"].map(lambda x: f"${x:+.2f}")
        st.dataframe(summary, use_container_width=True)

if errs:
    st.warning(f"تعذّر جلب: {', '.join(errs)}")

st.caption(f"آخر تحديث: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC • بيانات OKX Spot (USDT)")
