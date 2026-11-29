import calendar
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Pivot Signals", page_icon="🚨", layout="centered")

# ───────────────────────── الإعدادات الثابتة ─────────────────────────
PAIRS = {
    "Bitcoin": "BTCUSDT", "Ethereum": "ETHUSDT", "Solana": "SOLUSDT",
    "Avalanche": "AVAXUSDT", "NEAR": "NEARUSDT", "Sui": "SUIUSDT",
    "Aptos": "APTUSDT", "Injective": "INJUSDT", "Sei": "SEIUSDT",
    "Celestia": "TIAUSDT", "Render": "RENDERUSDT", "Arbitrum": "ARBUSDT",
    "Polkadot": "DOTUSDT", "Chainlink": "LINKUSDT", "Cardano": "ADAUSDT",
    "Hedera": "HBARUSDT",
}
INTERVAL = "1h"
BASES = ["https://data-api.binance.vision", "https://api.binance.com"]
AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

# ───────────────────────── التنسيق ─────────────────────────
st.markdown(
    """
<style>
html, body, [data-testid="stAppViewContainer"] { direction: rtl; }
[data-testid="stAppViewContainer"] { background:#111; }
.num { direction:ltr; unicode-bidi:embed; display:inline-block; }
.month-card { border:2px solid #1db954; background:#12261a; border-radius:16px;
  padding:22px 12px; text-align:center; margin-bottom:14px; }
.month-card.neg { border-color:#d33; background:#2a1414; }
.month-card .t { color:#9aa7a0; font-size:1.05rem; }
.month-card .big { font-size:3rem; font-weight:800; margin:6px 0; }
.pos { color:#1ed760; } .neg-t { color:#ff4b4b; } .zero { color:#e6e6e6; }
.month-card .stats { color:#e6e6e6; font-size:1.05rem; margin-top:6px; }
.month-card .sub { color:#9aa7a0; margin-top:8px; }
.weeks { display:flex; gap:6px; direction:rtl; margin-bottom:10px; }
.wk { flex:1; border-radius:10px; padding:8px 2px; text-align:center;
  border:1px solid #444; background:#202326; }
.wk.g { border-color:#1db954; background:#12261a; }
.wk.r { border-color:#a33; background:#3a1a1a; }
.wk .a { color:#9aa7a0; font-size:.85rem; }
.wk .b { color:#667; font-size:.7rem; }
.wk .c { font-weight:800; font-size:.95rem; margin-top:4px; }
.rec { background:#1a2540; border-radius:10px; padding:14px; margin:10px 0;
  color:#cfe0ff; line-height:1.9; }
.rec.sell { background:#3a1a1a; color:#ffd0d0; }
.info { background:#1c2a44; color:#7fb0ff; border-radius:10px; padding:16px; margin:10px 0; }
.warn { background:#3b3217; color:#ffd24a; border-radius:10px; padding:16px; margin:10px 0; }
</style>
""",
    unsafe_allow_html=True,
)

# ───────────────────────── الإعدادات القابلة للتعديل ─────────────────────────
show = st.checkbox("⚙️ إظهار الإعدادات", value=False)


def setting(label, key, default, kind="num", **kw):
    """يحتفظ بالقيمة حتى عند إخفاء الإعدادات."""
    shadow = "_s_" + key
    cur = st.session_state.get(shadow, default)
    if not show:
        return cur
    if key not in st.session_state:
        st.session_state[key] = cur
    v = (st.checkbox(label, key=key) if kind == "bool"
         else st.number_input(label, key=key, **kw))
    st.session_state[shadow] = v
    return v


ATR_SL = setting("ATR SL:", "atr_sl", 2.6, min_value=0.1, max_value=10.0, step=0.1, format="%.2f")
RR = setting("R : R :", "rr", 2.9, min_value=0.1, max_value=10.0, step=0.1, format="%.2f")
PIVOT = setting("طول البيفوت (شمعة قبل/بعد):", "pivot", 30, min_value=2, max_value=100, step=1)
MIN_BARS = setting("أقل مسافة (Min Bars):", "min_bars", 8, min_value=0, max_value=200, step=1)
DEV_TICKS = setting("الانحراف (Deviation بالـ ticks):", "dev", 5, min_value=0, max_value=1000, step=1)
ATR_LEN = setting("طول ATR:", "atr_len", 13, min_value=2, max_value=100, step=1)
CAPITAL = setting("رأس المال لكل صفقة ($):", "cap", 100.0, min_value=1.0, max_value=100000.0, step=10.0)
ALLOW_SELL = setting("تفعيل صفقات البيع (SELL)", "sell", True, kind="bool")


# ───────────────────────── البيانات ─────────────────────────
def _get(path, params):
    last = None
    for base in BASES:
        try:
            r = requests.get(base + path, params=params, timeout=15)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            last = e
    raise last


@st.cache_data(ttl=300, show_spinner=False)
def fetch_klines(symbol):
    data = _get("/api/v3/klines", {"symbol": symbol, "interval": INTERVAL, "limit": 1000})
    df = pd.DataFrame(data, columns=[
        "ot", "open", "high", "low", "close", "vol", "ct", "qv", "n", "tb", "tq", "ig"])
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    df = df[df["ct"] < now_ms].copy()  # حذف الشمعة غير المغلقة
    for c in ["open", "high", "low", "close"]:
        df[c] = df[c].astype(float)
    df["time"] = pd.to_datetime(df["ot"], unit="ms", utc=True)
    return df.reset_index(drop=True)[["time", "open", "high", "low", "close"]]


@st.cache_data(ttl=86400, show_spinner=False)
def fetch_tick(symbol):
    try:
        info = _get("/api/v3/exchangeInfo", {"symbol": symbol})
        for f in info["symbols"][0]["filters"]:
            if f["filterType"] == "PRICE_FILTER":
                return float(f["tickSize"])
    except Exception:  # noqa: BLE001
        pass
    return 0.0


# ───────────────────────── الاستراتيجية ─────────────────────────
def atr_wilder(df, n):
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"],
                    (df["high"] - pc).abs(),
                    (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def find_signals(df, L, min_bars, dev_ticks, tick):
    """قمة/قاع بيفوت على L شمعة قبل وبعد، تأكيد عند إغلاق الشمعة p+L، مع التناوب."""
    h, l, c = df["high"].values, df["low"].values, df["close"].values
    n = len(df)
    if n < 2 * L + 2:
        return []
    w = 2 * L + 1
    hmax = df["high"].rolling(w, center=True).max().values
    lmin = df["low"].rolling(w, center=True).min().values

    sigs, last_side, last_p, last_price = [], None, None, None
    for p in range(L, n - L):
        is_h, is_l = h[p] == hmax[p], l[p] == lmin[p]
        if is_h == is_l:  # لا شيء، أو الاثنان معًا (نتجاهله)
            continue
        side = "SELL" if is_h else "BUY"
        price = h[p] if is_h else l[p]
        if side == last_side:  # التناوب إلزامي
            continue
        if last_p is not None:
            if p - last_p < min_bars:
                continue
            if abs(price - last_price) < dev_ticks * tick:
                continue
        last_side, last_p, last_price = side, p, price
        i = p + L
        sigs.append({"side": side, "p": p, "i": i, "time": df["time"].iloc[i], "entry": c[i]})
    return sigs


def simulate(df, sigs, atr, sl_mult, rr, capital, allow_sell, name):
    h, l, c = df["high"].values, df["low"].values, df["close"].values
    n = len(df)
    out = []
    for s in sigs:
        if s["side"] == "SELL" and not allow_sell:
            continue
        i, e = s["i"], s["entry"]
        risk = atr.iloc[i] * sl_mult
        if not np.isfinite(risk) or risk <= 0:
            continue
        buy = s["side"] == "BUY"
        sl = e - risk if buy else e + risk
        tp = e + risk * rr if buy else e - risk * rr
        status, exit_time, pnl = "OPEN", None, None
        for j in range(i + 1, n):
            hit_sl = l[j] <= sl if buy else h[j] >= sl
            hit_tp = h[j] >= tp if buy else l[j] <= tp
            if hit_sl:  # عند التزامن نعتبرها خسارة (حذر)
                status, exit_time, pnl = "SL", df["time"].iloc[j], -capital * risk / e
                break
            if hit_tp:
                status, exit_time, pnl = "TP", df["time"].iloc[j], capital * risk * rr / e
                break
        if status == "OPEN":
            move = (c[-1] - e) if buy else (e - c[-1])
            pnl = capital * move / e
        out.append({"name": name, "side": s["side"], "time": s["time"], "entry": e,
                    "sl": sl, "tp": tp, "status": status, "exit": exit_time,
                    "pnl": pnl, "fresh": i == n - 1})
    return out


# ───────────────────────── التشغيل ─────────────────────────
trades, errors, last_candle = [], [], None
with st.spinner("جاري جلب البيانات..."):
    for name, sym in PAIRS.items():
        try:
            df = fetch_klines(sym)
            tick = fetch_tick(sym)
            atr = atr_wilder(df, ATR_LEN)
            sigs = find_signals(df, PIVOT, MIN_BARS, DEV_TICKS, tick)
            trades += simulate(df, sigs, atr, ATR_SL, RR, CAPITAL, ALLOW_SELL, name)
            t = df["time"].iloc[-1]
            last_candle = t if last_candle is None or t > last_candle else last_candle
        except Exception as e:  # noqa: BLE001
            errors.append((name, str(e)[:120]))

T = pd.DataFrame(trades)
now = datetime.now(timezone.utc)
days_in_month = calendar.monthrange(now.year, now.month)[1]

realized, floating, wins, losses = 0.0, 0.0, 0, 0
weeks = [0.0] * 5
if not T.empty:
    closed = T[(T["status"] != "OPEN")]
    closed = closed[(closed["exit"].dt.year == now.year) & (closed["exit"].dt.month == now.month)]
    realized = float(closed["pnl"].sum())
    wins = int((closed["status"] == "TP").sum())
    losses = int((closed["status"] == "SL").sum())
    for _, r in closed.iterrows():
        weeks[min((r["exit"].day - 1) // 7, 4)] += r["pnl"]
    floating = float(T[T["status"] == "OPEN"]["pnl"].sum())

total = realized + floating
cnt = wins + losses
rate = (wins / cnt * 100) if cnt else 0.0


def money(v):
    if abs(v) < 0.005:
        return "$0.00"
    return f"{'+' if v > 0 else '-'}${abs(v):,.2f}"


def cls(v):
    return "pos" if v > 0.005 else "neg-t" if v < -0.005 else "zero"


st.markdown(
    f"""
<div class="month-card {'neg' if total < 0 else ''}">
  <div class="t">📅 أداء شهر {AR_MONTHS[now.month - 1]} {now.year} — فريم {INTERVAL}</div>
  <div class="big {cls(total)}"><span class="num">{money(total)}</span></div>
  <div class="stats">✅ رابحة: {wins} &nbsp;|&nbsp; ❌ خاسرة: {losses} &nbsp;|&nbsp;
    🎯 النسبة: <span class="num">{rate:.1f}%</span></div>
  <div class="sub">محققة: <span class="num">{money(realized)}</span> &nbsp;|&nbsp;
    عائمة: <span class="num">{money(floating)}</span></div>
</div>
""",
    unsafe_allow_html=True,
)

ranges = [(1, 7), (8, 14), (15, 21), (22, 28), (29, days_in_month)]
boxes = ""
for k, (a, b) in enumerate(ranges):
    if a > days_in_month:
        break
    v = weeks[k]
    c = "g" if v > 0.005 else "r" if v < -0.005 else ""
    boxes += (f'<div class="wk {c}"><div class="a">أسبوع {k + 1}</div>'
              f'<div class="b">{a}-{b}</div>'
              f'<div class="c {cls(v)}"><span class="num">{money(v)}</span></div></div>')
st.markdown(f'<div class="weeks">{boxes}</div>', unsafe_allow_html=True)

# ───────────────────────── التوصيات الحالية ─────────────────────────
st.markdown("## 🚨 التوصيات الحالية")
if last_candle is not None:
    st.caption(f"آخر شمعة مغلقة: {last_candle.strftime('%Y-%m-%d %H:%M')} UTC")

fresh = T[T["fresh"]] if not T.empty else T
if fresh is None or fresh.empty:
    st.markdown('<div class="info">لا توجد توصيات حالياً.</div>', unsafe_allow_html=True)
else:
    for _, r in fresh.iterrows():
        buy = r["side"] == "BUY"
        st.markdown(
            f"""
<div class="rec {'' if buy else 'sell'}">
  {'🟢 شراء' if buy else '🔴 بيع'} <b>{r['name']}</b><br>
  الدخول: <span class="num">{r['entry']:.6g}</span><br>
  وقف الخسارة: <span class="num">{r['sl']:.6g}</span><br>
  الهدف: <span class="num">{r['tp']:.6g}</span>
</div>""",
            unsafe_allow_html=True,
        )

for name, reason in errors:
    st.markdown(f'<div class="warn">تعذّر جلب بيانات: {name}</div>', unsafe_allow_html=True)
    st.caption(reason)

# ───────────────────────── الصفقات المفتوحة ─────────────────────────
if not T.empty and (T["status"] == "OPEN").any():
    with st.expander("📂 الصفقات المفتوحة"):
        o = T[T["status"] == "OPEN"][["name", "side", "time", "entry", "sl", "tp", "pnl"]].copy()
        o["time"] = o["time"].dt.strftime("%m-%d %H:%M")
        o["pnl"] = o["pnl"].round(2)
        st.dataframe(o, use_container_width=True, hide_index=True)
