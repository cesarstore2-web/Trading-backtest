import streamlit as st
import requests
import pandas as pd
import numpy as np
from datetime import datetime, timezone

st.set_page_config(page_title="استراتيجية EMA 9 × VWAP — دعم ومقاومة", layout="centered")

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

st.markdown("<h2 style='text-align: center;'>📈 استراتيجية EMA 9 × VWAP — سبوت أزواج USDT</h2>", unsafe_allow_html=True)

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

def fetch_kucoin_candles(symbol, tf, start_sec):
    k_sym = symbol.replace("/", "-")
    k_tf = {"5m": "5min", "15m": "15min", "30m": "30min"}[tf]
    step_sec = {"5m": 300, "15m": 900, "30m": 1800}[tf]
    now_sec = int(datetime.now(timezone.utc).timestamp())
    all_rows = []
    cur_end = now_sec

    for _ in range(8):
        cur_start = max(start_sec, cur_end - (1400 * step_sec))
        url = f"https://kucoin.com{k_tf}&symbol={k_sym}&startAt={cur_start}&endAt={cur_end}"
        r = requests.get(url, timeout=10).json()
        data = r.get("data", [])
        if not data:
            break
        all_rows.extend(data)
        cur_end = cur_start - 1
        if cur_start <= start_sec:
            break

    if not all_rows:
        return None
    # KuCoin format: [time, open, close, high, low, volume, turnover]
    arr = np.array(all_rows, dtype=float)
    arr = arr[np.argsort(arr[:, 0])]
    _, idx = np.unique(arr[:, 0], return_index=True)
    arr = arr[idx]
    times = pd.to_datetime(arr[:, 0], unit="s", utc=True)
    o, c, h, l, v = arr[:, 1], arr[:, 2], arr[:, 3], arr[:, 4], arr[:, 5]
    return times, o, h, l, c, v

@st.cache_data(ttl=300, show_spinner=False)
def get_usdt_data(coins, tf):
    now = datetime.now(timezone.utc)
    start_m = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    start_sec = int(start_m.timestamp() - 86400 * 2)
    out = {}
    errs = []

    for sym in coins:
        try:
            res = fetch_kucoin_candles(sym, tf, start_sec)
            if res is None or len(res[0]) < 30:
                errs.append(sym)
                continue
            times, o, h, l, c, v = res

            # حساب VWAP اليومي
            tp = (h + l + c) / 3.0
            df_v = pd.DataFrame({"tp_v": tp * v, "v": v, "day": times.date})
            vwap = (df_v.groupby("day")["tp_v"].cumsum() / df_v.groupby("day")["v"].cumsum().replace(0, np.nan)).to_numpy()

            # حساب ATR
            pc = np.roll(c, 1)
            pc[0] = c[0]
            tr = np.maximum(h - l, np.maximum(np.abs(h - pc), np.abs(l - pc)))
            atr = pd.Series(tr).rolling(14).mean().to_numpy()

            out[sym] = (times, o, h, l, c, vwap, atr)
        except Exception:
            errs.append(sym)
    return out, errs

def backtest_ema_vwap_sr(data, ema_len, sr_lookback):
    now = datetime.now(timezone.utc)
    start_m = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
    trades = []
    open_pnl = 0.0
    open_count = 0

    for sym, (times, opn, high, low, close, vwap, atr) in data.items():
        if len(close) < max(ema_len + 15, sr_lookback + 5):
            continue

        ema = pd.Series(close).ewm(span=ema_len, adjust=False).mean().to_numpy()
        in_pos = False
        ep = sl = tp = 0.0
        cross_high = 0.0
        waiting_breakout = False

        for i in range(sr_lookback, len(close)):
            if np.isnan(vwap[i]) or np.isnan(vwap[i - 1]) or np.isnan(atr[i]):
                continue

            crossed_up = (ema[i - 1] <= vwap[i - 1]) and (ema[i] > vwap[i])
            clear_gap = (ema[i] - vwap[i]) >= (atr[i] * 0.08)
            price_above_both = (close[i] > ema[i]) and (close[i] > vwap[i])

            if not in_pos:
                if crossed_up and price_above_both:
                    cross_high = high[i]
                    waiting_breakout = True
                elif waiting_breakout:
                    if (ema[i] > vwap[i]) and clear_gap and price_above_both and (high[i] > cross_high) and times[i] >= start_m:
                        ep = max(cross_high, opn[i])

                        # 1. ستوب لوس أدنى من الدعم السابق
                        prev_support = np.min(low[i - sr_lookback:i])
                        sl = prev_support - (atr[i] * 0.15)
                        if sl >= ep:
                            sl = ep - (atr[i] * 1.0)

                        # 2. الهدف أقرب مقاومة قادمة
                        res_window = high[max(0, i - sr_lookback * 2):i]
                        higher_peaks = res_window[res_window >= ep + (atr[i] * 0.5)]
                        if len(higher_peaks) > 0:
                            tp = float(np.min(higher_peaks))
                        else:
                            tp = ep + ((ep - sl) * 2.0)

                        in_pos = True
                        waiting_breakout = False
                    elif ema[i] <= vwap[i]:
                        waiting_breakout = False
            else:
                if low[i] <= sl:
                    trades.append((sym, times[i], -100.0 * ((ep - sl) / ep)))
                    in_pos = False
                elif high[i] >= tp:
                    trades.append((sym, times[i], 100.0 * ((tp - ep) / ep)))
                    in_pos = False

        if in_pos:
            open_count += 1
            open_pnl += 100.0 * ((close[-1] - ep) / ep)

    return pd.DataFrame(trades, columns=["coin", "time", "pnl"]), open_pnl, open_count

top_box = st.empty()

show_cfg = st.checkbox("⚙️ إظهار الإعدادات")
if show_cfg:
    box = st.container(border=True)
    box.markdown("#### 🛠️ إعدادات استراتيجية EMA × VWAP (دعم ومقاومة)")

    c1, c2, c3 = box.columns(3)
    ema_len = c1.number_input("رقم متوسط EMA", min_value=2, max_value=200, value=9, step=1, key="ema_sr_len")
    tf = c2.selectbox("الفريم", ["5m", "15m", "30m"], index=1, key="tf_sr")
    sr_lb = c3.number_input("شموع الدعم والمقاومة", min_value=10, max_value=200, value=30, step=5, key="sr_lb")
else:
    ema_len = st.session_state.get("ema_sr_len", 9)
    tf = st.session_state.get("tf_sr", "15m")
    sr_lb = st.session_state.get("sr_lb", 30)

mdata, errs = get_usdt_data(COINS, tf)
tdf, open_pnl, open_count = backtest_ema_vwap_sr(mdata, ema_len, sr_lb)

tot = tdf["pnl"].sum() if not tdf.empty else 0.0
cnt = len(tdf)
wr = (len(tdf[tdf["pnl"] > 0]) / cnt * 100) if cnt > 0 else 0.0
c_cls = "profit" if tot > 0 else ""
n_cls = "pos" if tot > 0 else ""
sgn = "+" if tot > 0 else ("-" if tot < 0 else "")
open_sgn = "+" if open_pnl > 0 else ("-" if open_pnl < 0 else "")

top_box.markdown(f"""
<div class="main-card {c_cls}">
    <div class="sub-text">صافي ربح شهر نوفمبر 2026 (UTC) • EMA {ema_len} × VWAP • فريم {tf}</div>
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
    with st.expander("📊 ترتيب أداء العملات الـ 9 (اضغط للعرض)"):
        summary = tdf.groupby("coin").agg(
            الصفقات=("pnl", "count"),
            الربح_الصافي=("pnl", "sum")
        ).sort_values(by="الربح_الصافي", ascending=False)
        summary["الربح_الصافي"] = summary["الربح_الصافي"].map(lambda x: f"${x:+.2f}")
        st.dataframe(summary, use_container_width=True)

if errs:
    st.warning(f"تعذّر جلب: {', '.join(errs)}")

st.caption(f"آخر تحديث: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC • بيانات KuCoin Spot (USDT)")
