import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Strategy Lab", page_icon="🧪", layout="centered")

# ───────────────────── ثوابت عامة (مخفية) ─────────────────────
ATR_LEN = 14       # ATR بمتوسط بسيط (SMA)
RISK_USD = 100.0   # مخاطرة ثابتة لكل صفقة: الخسارة = -100$ والربح = 100$ × R:R
ONE_TRADE_PER_COIN = False  # False = دخول كل الإشارات حتى لو كانت صفقة سابقة مفتوحة

_NOW = datetime.now(timezone.utc)
HISTORY_DAYS = (_NOW - datetime(_NOW.year, 1, 1, tzinfo=timezone.utc)).days + 16  # من 1 يناير + إحماء

TIMEFRAMES = {"15m": ("⏱ فريم 15 دقيقة", 15), "1h": ("⏱ فريم 1 ساعة", 60)}

PAIRS = {
    "Bitcoin": "BTCUSDT", "Ethereum": "ETHUSDT", "Solana": "SOLUSDT",
    "Avalanche": "AVAXUSDT", "NEAR": "NEARUSDT", "Sui": "SUIUSDT",
    "Aptos": "APTUSDT", "Injective": "INJUSDT", "Sei": "SEIUSDT",
    "Celestia": "TIAUSDT", "Render": "RENDERUSDT", "Arbitrum": "ARBUSDT",
    "Polkadot": "DOTUSDT", "Chainlink": "LINKUSDT", "Cardano": "ADAUSDT",
    "Hedera": "HBARUSDT",
}
BASES = ["https://data-api.binance.vision", "https://api.binance.com"]
AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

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
.mrow { display:flex; justify-content:space-between; gap:8px; background:#1a1d21; border-radius:8px;
  padding:8px 14px; margin:4px 0; color:#e6e6e6; }
.mrow b { direction:ltr; unicode-bidi:embed; }
.mrow small { color:#9aa7a0; }
.rec { background:#1a2540; border-radius:10px; padding:14px; margin:10px 0;
  color:#cfe0ff; line-height:1.9; }
.rec.sell { background:#3a1a1a; color:#ffd0d0; }
.info { background:#1c2a44; color:#7fb0ff; border-radius:10px; padding:16px; margin:10px 0; }
.warn { background:#3b3217; color:#ffd24a; border-radius:10px; padding:16px; margin:10px 0; }
</style>
""",
    unsafe_allow_html=True,
)

# ───────────────────── الإعدادات (تظهر عند التفعيل) ─────────────────────
show = st.checkbox("⚙️ إظهار الإعدادات", value=False)


def setting(label, key, default, **kw):
    shadow = "_s_" + key
    cur = st.session_state.get(shadow, default)
    if not show:
        return cur
    if key not in st.session_state:
        st.session_state[key] = cur
    v = st.number_input(label, key=key, **kw)
    st.session_state[shadow] = v
    return v


def setting_bool(label, key, default):
    shadow = "_s_" + key
    cur = st.session_state.get(shadow, default)
    if not show:
        return cur
    if key not in st.session_state:
        st.session_state[key] = cur
    v = st.checkbox(label, key=key)
    st.session_state[shadow] = v
    return v


ATR_SL = setting("ATR SL:", "atr_sl", 2.6, min_value=0.1, max_value=10.0, step=0.1, format="%.2f")
RR = setting("R : R :", "rr", 2.9, min_value=0.1, max_value=10.0, step=0.1, format="%.2f")
ALLOW_SELL = setting_bool("تفعيل صفقات SELL (بيع على المكشوف)", "allow_sell", False)
TREND_FILTER = setting_bool("تفعيل فلتر الاتجاه (شراء فوق EMA فقط، وبيع تحتها)", "trend_filter", True)
TREND_EMA = int(setting("طول EMA لفلتر الاتجاه:", "trend_ema", 200, min_value=5, max_value=1000, step=5))
BE_ON = setting_bool("تفعيل Breakeven (نقل الوقف إلى سعر الدخول)", "be_on", False)
BE_R = setting("تفعيل Breakeven عند ربح (R):", "be_r", 1.0, min_value=0.1, max_value=10.0, step=0.1, format="%.1f")
BE_TRIGGER = BE_R if BE_ON else 0.0


# ───────────────────── البيانات ─────────────────────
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


CACHE_DIR = os.path.join(tempfile.gettempdir(), "pivot_cache")
COLS = ["ot", "open", "high", "low", "close", "vol", "ct", "qv", "n", "tb", "tq", "ig"]


def _rows_to_df(rows):
    df = pd.DataFrame(rows, columns=COLS)[["ot", "open", "high", "low", "close", "ct"]]
    for c in ["open", "high", "low", "close"]:
        df[c] = df[c].astype(float)
    return df


def load_symbol(symbol, interval, mins):
    """يحمّل الشموع من 1 يناير. يحفظها على القرص ويجلب فقط الجديد في المرات التالية."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, f"{symbol}_{interval}_{_NOW.year}.pkl")
    start_ms = int(datetime(_NOW.year, 1, 1, tzinfo=timezone.utc).timestamp() * 1000) - 16 * 86400000
    old = None
    try:
        old = pd.read_pickle(path)
        if old.empty or old["ot"].iloc[0] > start_ms + 2 * mins * 60000:
            old = None
    except Exception:  # noqa: BLE001
        old = None

    nxt = int(old["ot"].iloc[-1]) + 1 if old is not None else start_ms
    new = []
    while True:
        data = _get("/api/v3/klines", {"symbol": symbol, "interval": interval,
                                       "startTime": nxt, "limit": 1000})
        if not data:
            break
        new += data
        nxt = data[-1][0] + 1
        if len(data) < 1000:
            break

    df = old
    if new:
        nd = _rows_to_df(new)
        now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
        nd = nd[nd["ct"] < now_ms]  # حذف الشمعة غير المغلقة
        df = nd if old is None else pd.concat([old, nd])
    df = df.drop_duplicates("ot").sort_values("ot").reset_index(drop=True)
    try:
        df.to_pickle(path)
    except Exception:  # noqa: BLE001
        pass
    df = df.copy()
    df["time"] = pd.to_datetime(df["ot"], unit="ms", utc=True)
    return df[["time", "open", "high", "low", "close"]]


# ───────────────────── مؤشرات مساعدة ─────────────────────
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(s, n=14):
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def atr_sma(df, n):
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"],
                    (df["high"] - pc).abs(),
                    (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean().bfill()


def cross_up(a, b):
    return (a > b) & (a.shift(1) <= (b.shift(1) if isinstance(b, pd.Series) else b))


def cross_dn(a, b):
    return (a < b) & (a.shift(1) >= (b.shift(1) if isinstance(b, pd.Series) else b))


def to_signals(df, buy, sell):
    """يحوّل أقنعة منطقية إلى إشارات: الدخول عند إغلاق الشمعة i."""
    out = []
    close, times = df["close"].values, df["time"]
    for side, mask in (("BUY", buy), ("SELL", sell)):
        m = pd.Series(mask).fillna(False).values.astype(bool)
        for i in np.flatnonzero(m):
            out.append({"side": side, "i": int(i), "time": times.iloc[i], "entry": float(close[i])})
    out.sort(key=lambda s: s["i"])
    return out


# ───────────────────── الاستراتيجيات (كل واحدة مستقلة) ─────────────────────
def strat_ema_cross(df, fast=9, slow=21):
    f, s = ema(df["close"], fast), ema(df["close"], slow)
    return to_signals(df, cross_up(f, s), cross_dn(f, s))


def strat_rsi_reversal(df, n=14, lo=30, hi=70):
    r = rsi(df["close"], n)
    return to_signals(df, cross_up(r, lo), cross_dn(r, hi))


def strat_donchian(df, n=20):
    c = df["close"]
    hh = df["high"].rolling(n).max().shift(1)
    ll = df["low"].rolling(n).min().shift(1)
    buy = (c > hh) & (c.shift(1) <= hh.shift(1))
    sell = (c < ll) & (c.shift(1) >= ll.shift(1))
    return to_signals(df, buy, sell)


def strat_bollinger(df, n=20, mult=2.0):
    c = df["close"]
    m, sd = c.rolling(n).mean(), c.rolling(n).std()
    up, lo = m + mult * sd, m - mult * sd
    return to_signals(df, cross_up(c, lo), cross_dn(c, up))


def strat_macd(df, fast=12, slow=26, sig=9):
    macd = ema(df["close"], fast) - ema(df["close"], slow)
    sg = ema(macd, sig)
    return to_signals(df, cross_up(macd, sg) & (macd < 0), cross_dn(macd, sg) & (macd > 0))


def strat_supertrend(df, n=10, mult=3.0):
    atr = atr_sma(df, n).values
    hl2 = ((df["high"] + df["low"]) / 2).values
    c = df["close"].values
    ub, lb = hl2 + mult * atr, hl2 - mult * atr
    fub, flb, d = ub.copy(), lb.copy(), np.ones(len(c))
    for i in range(1, len(c)):
        fub[i] = ub[i] if (ub[i] < fub[i - 1] or c[i - 1] > fub[i - 1]) else fub[i - 1]
        flb[i] = lb[i] if (lb[i] > flb[i - 1] or c[i - 1] < flb[i - 1]) else flb[i - 1]
        if d[i - 1] == 1 and c[i] < flb[i]:
            d[i] = -1
        elif d[i - 1] == -1 and c[i] > fub[i]:
            d[i] = 1
        else:
            d[i] = d[i - 1]
    d = pd.Series(d)
    return to_signals(df, (d == 1) & (d.shift(1) == -1), (d == -1) & (d.shift(1) == 1))


def strat_ema_pullback(df, n=50, trend=200):
    c, e_n, e_t = df["close"], ema(df["close"], n), ema(df["close"], trend)
    up = (c > e_t) & (df["low"] <= e_n) & (c > e_n)
    dn = (c < e_t) & (df["high"] >= e_n) & (c < e_n)
    return to_signals(df, up & ~up.shift(1, fill_value=False), dn & ~dn.shift(1, fill_value=False))


STRATEGIES = {
    "EMA 9/21 Cross": (strat_ema_cross,
                       "شراء عند تقاطع EMA 9 فوق EMA 21، وبيع عند تقاطعه تحتها."),
    "RSI Reversal": (strat_rsi_reversal,
                     "شراء عند عودة RSI(14) للأعلى فوق 30 بعد تشبّع بيعي، وبيع عند عودته تحت 70."),
    "Donchian Breakout 20": (strat_donchian,
                             "شراء عند إغلاق فوق أعلى قمة لآخر 20 شمعة (اختراق)، وبيع عند الإغلاق تحت أدنى قاع."),
    "Bollinger Reversion": (strat_bollinger,
                            "شراء عند عودة الإغلاق فوق نطاق بولنجر السفلي (20، 2)، وبيع عند عودته تحت العلوي."),
    "MACD Cross": (strat_macd,
                   "شراء عند تقاطع MACD فوق خط الإشارة وهو تحت الصفر، وبيع عند تقاطعه تحت الإشارة وهو فوق الصفر."),
    "Supertrend 10/3": (strat_supertrend,
                        "شراء عند انقلاب Supertrend (10، 3) إلى صاعد، وبيع عند انقلابه إلى هابط."),
    "EMA 50 Pullback": (strat_ema_pullback,
                        "شراء عند ارتداد السعر من EMA 50 فوق EMA 200 (ارتداد في اتجاه صاعد)، والعكس للبيع."),
}


# ───────────────────── المحاكاة ─────────────────────
def simulate(df, sigs, atr, sl_mult, rr, risk_usd, allow_sell, name, trend=None, be_r=0.0):
    """مخاطرة ثابتة risk_usd لكل صفقة.
    be_r > 0: عند بلوغ السعر ربح be_r×R يُنقل الوقف إلى سعر الدخول (من الشمعة التالية)،
    فإن عاد السعر إليه تُغلق الصفقة بالتعادل (BE) بربح 0."""
    h, l, c = df["high"].values, df["low"].values, df["close"].values
    times = df["time"]
    n = len(df)
    out, busy = [], -1
    first = lambda arr: int(arr[0]) if arr.size else None  # noqa: E731
    for s in sigs:
        i, e = s["i"], s["entry"]
        if ONE_TRADE_PER_COIN and i <= busy:
            continue
        if s["side"] == "SELL" and not allow_sell:
            continue
        if trend is not None:  # فلتر الاتجاه: لا دخول عكس EMA
            tv = trend.iloc[i]
            if (s["side"] == "BUY" and e <= tv) or (s["side"] == "SELL" and e >= tv):
                continue
        risk = atr.iloc[i] * sl_mult
        if not np.isfinite(risk) or risk <= 0:
            continue
        buy = s["side"] == "BUY"
        sl = e - risk if buy else e + risk
        tp = e + risk * rr if buy else e - risk * rr
        lo, hi = l[i + 1:], h[i + 1:]
        js = first(np.flatnonzero(lo <= sl) if buy else np.flatnonzero(hi >= sl))
        jt = first(np.flatnonzero(hi >= tp) if buy else np.flatnonzero(lo <= tp))
        jb = None
        if be_r and be_r < rr:
            trig = e + risk * be_r if buy else e - risk * be_r
            jb = first(np.flatnonzero(hi >= trig) if buy else np.flatnonzero(lo <= trig))

        status, exit_time, pnl, j = "OPEN", None, None, None
        if jb is not None and (js is None or jb < js):
            nxt_lo, nxt_hi = lo[jb + 1:], hi[jb + 1:]
            jbe = first(np.flatnonzero(nxt_lo <= e) if buy else np.flatnonzero(nxt_hi >= e))
            jbe = jbe + jb + 1 if jbe is not None else None
            if jt is not None and (jbe is None or jt < jbe):
                status, pnl, j = "TP", risk_usd * rr, jt
            elif jbe is not None:
                status, pnl, j = "BE", 0.0, jbe
        elif js is not None or jt is not None:
            win = jt is not None and (js is None or jt < js)  # عند التزامن نعتبرها خسارة
            status = "TP" if win else "SL"
            pnl = risk_usd * rr if win else -risk_usd
            j = jt if win else js

        if j is not None:
            j = i + 1 + j
            exit_time = times.iloc[j]
            busy = j
        else:
            busy = n
            move = (c[-1] - e) if buy else (e - c[-1])
            pnl = risk_usd * move / risk
        out.append({"name": name, "side": s["side"], "time": s["time"], "entry": e,
                    "sl": sl, "tp": tp, "status": status, "exit": exit_time,
                    "pnl": pnl, "fresh": i == n - 1})
    return out


@st.cache_data(ttl=600, show_spinner=False)
def compute(interval, mins, atr_sl, rr, allow_sell, trend_filter, trend_ema, be_r):
    """يحسب كل الاستراتيجيات لكل العملات بالتوازي. النتيجة تُخزَّن 10 دقائق."""
    def work(item):
        name, sym = item
        try:
            df = load_symbol(sym, interval, mins)
            atr = atr_sma(df, ATR_LEN)
            trend = ema(df["close"], trend_ema) if trend_filter else None
            res = {}
            for sname, (fn, _) in STRATEGIES.items():
                res[sname] = simulate(df, fn(df), atr, atr_sl, rr, RISK_USD, allow_sell, name, trend, be_r)
            return name, res, df["time"].iloc[-1], None
        except Exception as e:  # noqa: BLE001
            return name, {}, None, str(e)[:120]

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(work, PAIRS.items()))

    by_strategy = {k: [] for k in STRATEGIES}
    errors, last_candle = [], None
    for name, res, t, err in results:
        for k, v in res.items():
            by_strategy[k] += v
        if err:
            errors.append((name, err))
        elif last_candle is None or t > last_candle:
            last_candle = t
    return by_strategy, errors, last_candle


# ───────────────────── العرض ─────────────────────
def money(v):
    if abs(v) < 0.005:
        return "$0.00"
    return f"{'+' if v > 0 else '-'}${abs(v):,.2f}"


def cls(v):
    return "pos" if v > 0.005 else "neg-t" if v < -0.005 else "zero"


def summarize(trades, now):
    T = pd.DataFrame(trades)
    r = {"T": T, "realized": 0.0, "floating": 0.0, "wins": 0, "losses": 0, "be": 0,
         "monthly": {m: 0.0 for m in range(1, now.month + 1)}}
    if T.empty:
        return r
    closed = T[T["status"] != "OPEN"]
    closed = closed[closed["exit"].dt.year == now.year]
    r["realized"] = float(closed["pnl"].sum())
    r["wins"] = int((closed["status"] == "TP").sum())
    r["losses"] = int((closed["status"] == "SL").sum())
    r["be"] = int((closed["status"] == "BE").sum())
    r["floating"] = float(T[T["status"] == "OPEN"]["pnl"].sum())
    for m, v in closed.groupby(closed["exit"].dt.month)["pnl"].sum().items():
        r["monthly"][int(m)] = float(v)
    r["monthly"][now.month] += r["floating"]  # العائمة تُحسب في الشهر الحالي
    return r


def render(interval, strategy, by_strategy, errors, last_candle):
    now = datetime.now(timezone.utc)
    S = summarize(by_strategy[strategy], now)
    T, monthly = S["T"], S["monthly"]
    wins, losses, be = S["wins"], S["losses"], S["be"]
    total = S["realized"] + S["floating"]
    cnt = wins + losses
    rate = (wins / cnt * 100) if cnt else 0.0
    be_txt = f" &nbsp;|&nbsp; ➖ تعادل: {be}" if be else ""

    st.markdown(
        f"""
<div class="month-card {'neg' if total < 0 else ''}">
  <div class="t">📅 {strategy} — أداء سنة {now.year} — فريم {interval}</div>
  <div class="big {cls(total)}"><span class="num">{money(total)}</span></div>
  <div class="stats">✅ رابحة: {wins} &nbsp;|&nbsp; ❌ خاسرة: {losses}{be_txt} &nbsp;|&nbsp;
    🎯 النسبة: <span class="num">{rate:.1f}%</span></div>
  <div class="sub">محققة: <span class="num">{money(S['realized'])}</span> &nbsp;|&nbsp;
    عائمة: <span class="num">{money(S['floating'])}</span></div>
</div>
""",
        unsafe_allow_html=True,
    )

    boxes = ""
    for m, v in list(monthly.items())[-4:]:  # آخر 4 شهور
        c = "g" if v > 0.005 else "r" if v < -0.005 else ""
        boxes += (f'<div class="wk {c}"><div class="a">{AR_MONTHS[m - 1]}</div>'
                  f'<div class="b">{now.year}</div>'
                  f'<div class="c {cls(v)}"><span class="num">{money(v)}</span></div></div>')
    st.markdown(f'<div class="weeks">{boxes}</div>', unsafe_allow_html=True)

    st.markdown("#### 📆 الربح الصافي لكل شهر")
    rows = "".join(
        f'<div class="mrow"><span>{AR_MONTHS[m - 1]}</span>'
        f'<b class="{cls(v)}">{money(v)}</b></div>'
        for m, v in monthly.items())
    st.markdown(rows, unsafe_allow_html=True)

    # مقارنة كل الاستراتيجيات لدراستها
    st.markdown("#### 📊 مقارنة الاستراتيجيات")
    comp = []
    for name in STRATEGIES:
        X = summarize(by_strategy[name], now)
        n_cl = X["wins"] + X["losses"] + X["be"]
        wr = X["wins"] / (X["wins"] + X["losses"]) * 100 if (X["wins"] + X["losses"]) else 0.0
        comp.append((name, n_cl, wr, X["realized"] + X["floating"]))
    comp.sort(key=lambda x: -x[3])
    html = "".join(
        f'<div class="mrow"><span>{"👉 " if nm == strategy else ""}{nm}<br>'
        f'<small>{n} صفقة مغلقة — نجاح {wr:.1f}%</small></span>'
        f'<b class="{cls(t)}">{money(t)}</b></div>'
        for nm, n, wr, t in comp)
    st.markdown(html, unsafe_allow_html=True)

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
  {'🟢 شراء' if buy else '🔴 بيع'} <b>{r['name']}</b> — {interval}<br>
  الدخول: <span class="num">{r['entry']:.6g}</span><br>
  وقف الخسارة: <span class="num">{r['sl']:.6g}</span><br>
  الهدف: <span class="num">{r['tp']:.6g}</span>
</div>""",
                unsafe_allow_html=True,
            )

    for name, reason in errors:
        st.markdown(f'<div class="warn">تعذّر جلب بيانات: {name}</div>', unsafe_allow_html=True)
        st.caption(reason)

    if not T.empty and (T["status"] == "OPEN").any():
        with st.expander("📂 الصفقات المفتوحة"):
            o = T[T["status"] == "OPEN"][["name", "side", "time", "entry", "sl", "tp", "pnl"]].copy()
            o["time"] = o["time"].dt.strftime("%m-%d %H:%M")
            o["pnl"] = o["pnl"].round(2)
            st.dataframe(o, use_container_width=True, hide_index=True)


tf = st.radio("الفريم", list(TIMEFRAMES), format_func=lambda k: TIMEFRAMES[k][0],
              horizontal=True, label_visibility="collapsed")
strategy = st.selectbox("الاستراتيجية:", list(STRATEGIES))
st.caption(STRATEGIES[strategy][1])

with st.spinner("جاري جلب البيانات... (أول تشغيل قد يستغرق دقيقة، وبعدها يصبح سريعًا)"):
    by_strategy, errors, last_candle = compute(
        tf, TIMEFRAMES[tf][1], ATR_SL, RR, ALLOW_SELL, TREND_FILTER, TREND_EMA, BE_TRIGGER)

render(tf, strategy, by_strategy, errors, last_candle)
