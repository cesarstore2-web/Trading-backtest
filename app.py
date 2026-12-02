import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, import os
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
BLOCKED_WEEKDAYS = {0, 5}  # منع الدخول يوم الاثنين (0) والسبت (5) بتوقيت UTC
ONE_TRADE_PER_COIN = False  # False = دخول كل الإشارات حتى لو كانت صفقة سابقة مفتوحة

_NOW = datetime.now(timezone.utc)
HISTORY_DAYS = (_NOW - datetime(_NOW.year, 1, 1, tzinfo=timezone.utc)).days + 16  # من 1 يناير + إحماء

TIMEFRAMES = {
    "15m": ("⏱ 15 دقيقة", 15), "30m": ("⏱ 30 دقيقة", 30),
    "1h": ("⏱ 1 ساعة", 60), "4h": ("⏱ 4 ساعات", 240),
    "1d": ("⏱ 1 يوم", 1440),
}

PAIRS = {
    "NEAR": "NEARUSDT", "Injective": "INJUSDT", "Chainlink": "LINKUSDT",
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


ATR_SL = setting("ATR SL:", "atr_sl", 10.0, min_value=0.1, max_value=30.0, step=0.1, format="%.2f")
RR = setting("R : R :", "rr", 10.0, min_value=0.1, max_value=30.0, step=0.1, format="%.2f")
HT_ON = setting_bool("فلتر HalfTrend: شراء فقط إذا كان HalfTrend صاعدًا", "ht_on", False)
HT_AMP = int(setting("Amplitude لـ HalfTrend:", "ht_amp", 2, min_value=1, max_value=50, step=1))
MAX_PER_COIN = int(setting("عدد الصفقات المسموح بها لكل عملة (مفتوحة معًا، 0 = بلا حد):", "max_per_coin", 0,
                           min_value=0, max_value=50, step=1))

# ── إعدادات Donchian ──
if show:
    st.markdown("**إعدادات Donchian:**")
DON_N = int(setting("فترة Donchian (عدد الشموع):", "don_n", 2, min_value=2, max_value=200, step=1))
CONF_ON = setting_bool("تأكيد الاختراق: شمعة ثانية تغلق فوق المستوى", "conf_on", False)

# ── الاستراتيجيات (مربعات ظاهرة دائمًا) ──
st.markdown("**الاستراتيجيات (فعّل واحدة أو أكثر):**")
STRAT_NAMES = ["Donchian Breakout", "EMA2 × WMA20 — 1H", "EMA4 × EMA24 — 1H"]
_cols = st.columns(2)
SELECTED = tuple(k for j, k in enumerate(STRAT_NAMES)
                 if _cols[j % 2].checkbox(k, value=(j == 0), key=f"s_{j}"))
if not SELECTED:
    st.markdown('<div class="info">فعّل استراتيجية واحدة على الأقل.</div>', unsafe_allow_html=True)
    st.stop()

# ── العملات (مربعات ظاهرة دائمًا) ──
st.markdown("**العملات (فعّل واحدة أو أكثر):**")
_ccols = st.columns(3)
COINS = tuple(k for j, k in enumerate(PAIRS)
              if _ccols[j % 3].checkbox(k, value=True, key=f"c_{j}"))
if not COINS:
    st.markdown('<div class="info">فعّل عملة واحدة على الأقل.</div>', unsafe_allow_html=True)
    st.stop()

# ── الفلاتر (مربعات ظاهرة دائمًا) ──
st.markdown("**الفلاتر:**")
VWAP_ON = st.checkbox("فلتر VWAP: شراء فقط إذا كان السعر فوق VWAP", value=False, key="vwap_on")
MA_ON = st.checkbox("فلتر المتوسط: شراء فقط إذا كان السعر فوق المتوسط", value=False, key="ma_on_box")
_mc1, _mc2 = st.columns(2)
MA_TYPE = _mc1.selectbox("نوع المتوسط", ["EMA", "SMA", "WMA"], index=0, key="ma_type")
MA_LEN = int(_mc2.number_input("رقم المتوسط (الفترة)", min_value=2, max_value=500, value=200, step=1, key="ma_len"))

# ثوابت معطّلة (حُذفت من الواجهة)
ALLOW_SELL = False
ADX_ON, ADX_MIN = False, 25.0
VOL_ON, VOL_MULT = False, 1.5
TRAIL_ON, TRAIL_X = False, 1.0

SIZE_NOTIONAL = True   # المبلغ = رأس المال المستثمر في الصفقة (مخفي)
TRADE_USD = 100.0      # المبلغ لكل صفقة بالدولار (مخفي)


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
    df = pd.DataFrame(rows, columns=COLS)[["ot", "open", "high", "low", "close", "vol", "tb", "ct"]]
    for c in ["open", "high", "low", "close", "vol", "tb"]:
        df[c] = df[c].astype(float)
    return df


def load_symbol(symbol, interval, mins, warm_days=16):
    """يحمّل الشموع من 1 يناير. يحفظها على القرص ويجلب فقط الجديد في المرات التالية."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    tag = "" if warm_days == 16 else f"_w{warm_days}"
    path = os.path.join(CACHE_DIR, f"{symbol}_{interval}_{_NOW.year}{tag}_v3.pkl")  # v3: يتضمن الحجم وحجم الشراء العدواني
    start_ms = int(datetime(_NOW.year, 1, 1, tzinfo=timezone.utc).timestamp() * 1000) - warm_days * 86400000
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
    return df[["time", "open", "high", "low", "close", "vol", "tb"]]


# ───────────────────── مؤشرات مساعدة ─────────────────────
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def wma(s, n):
    w = np.arange(1, n + 1)
    return s.rolling(n).apply(lambda x: np.dot(x, w) / w.sum(), raw=True)


def ma_calc(s, kind, n):
    """متوسط يختاره المستخدم: EMA / SMA / WMA."""
    if kind == "EMA":
        return ema(s, n)
    if kind == "WMA":
        return wma(s, n)
    return s.rolling(n).mean()


def vwap_calc(df, mins):
    """VWAP يُعاد ضبطه كل يوم UTC (وكل أسبوع إذا كان الفريم يوميًا)."""
    tp = (df["high"] + df["low"] + df["close"]) / 3
    t = df["time"].dt.tz_localize(None)
    key = t.dt.to_period("W") if mins >= 1440 else t.dt.floor("D")
    cum_pv = (tp * df["vol"]).groupby(key).cumsum()
    cum_v = df["vol"].groupby(key).cumsum()
    return (cum_pv / cum_v.replace(0, np.nan)).values


def strat_htf_cross(df, sym, interval, mins, fast, slow, kind):
    """إشارة شراء عند تقاطع صاعد (وبيع عند تقاطع هابط) على فريم 1H/1D.
    الدخول عند إغلاق أول شمعة من الفريم الحالي تُغلق عند/بعد إغلاق شمعة التقاطع (بدون نظر للمستقبل)."""
    h = load_symbol(sym, interval, mins, warm_days=16 if interval == "1h" else 90)
    f = ema(h["close"], fast)
    sl_ = ema(h["close"], slow) if kind == "ema" else wma(h["close"], slow)
    up = ((f > sl_) & (f.shift(1) <= sl_.shift(1))).values
    dn = ((f < sl_) & (f.shift(1) >= sl_.shift(1))).values
    avail = (h["time"] + pd.Timedelta(minutes=mins)).values
    step = df["time"].iloc[1] - df["time"].iloc[0]
    base_close = (df["time"] + step).values
    n = len(df)
    out = []
    for mask in (up, dn):
        idx = np.unique(np.searchsorted(base_close, avail[mask], side="left"))
        m = np.zeros(n, bool)
        m[idx[idx < n]] = True
        out.append(m)
    return to_signals(df, out[0], out[1])


def halftrend_dir(df, amp=2):
    """HalfTrend (everget): 0 = صاعد، 1 = هابط."""
    h, l, c = df["high"].values, df["low"].values, df["close"].values
    hp = df["high"].rolling(amp).max().values
    lp = df["low"].rolling(amp).min().values
    hma = df["high"].rolling(amp).mean().values
    lma = df["low"].rolling(amp).mean().values
    n = len(c)
    trend, cur, nxt = np.zeros(n, int), 0, 0
    max_low = l[0]
    min_high = h[0]
    for i in range(amp, n):
        pl, ph = l[i - 1], h[i - 1]
        if nxt == 1:
            max_low = max(lp[i], max_low)
            if hma[i] < max_low and c[i] < pl:
                cur, nxt, min_high = 1, 0, hp[i]
        else:
            min_high = min(hp[i], min_high)
            if lma[i] > min_high and c[i] > ph:
                cur, nxt, max_low = 0, 1, lp[i]
        trend[i] = cur
    return trend


def atr_sma(df, n):
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"],
                    (df["high"] - pc).abs(),
                    (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean().bfill()


def adx_wilder(df, n=14):
    """ADX بطريقة Wilder."""
    h, l = df["high"], df["low"]
    up, dn = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    pc = df["close"].shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    a = 1 / n
    atr = tr.ewm(alpha=a, adjust=False).mean()
    pdi = 100 * pdm.ewm(alpha=a, adjust=False).mean() / atr
    mdi = 100 * mdm.ewm(alpha=a, adjust=False).mean() / atr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=a, adjust=False).mean().values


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
def strat_donchian(df, n=20, confirm=False):
    c = df["close"]
    hh = df["high"].rolling(n).max().shift(1)
    ll = df["low"].rolling(n).min().shift(1)
    buy = (c > hh) & (c.shift(1) <= hh.shift(1))
    sell = (c < ll) & (c.shift(1) >= ll.shift(1))
    if confirm:  # الدخول عند الشمعة التالية إن أغلقت أيضًا فوق/تحت المستوى المخترق
        buy = buy.shift(1, fill_value=False) & (c > hh.shift(1))
        sell = sell.shift(1, fill_value=False) & (c < ll.shift(1))
    return to_signals(df, buy, sell)


_CROSS_DESC = "شراء عند تقاطع {a} صاعدًا (إغلاق شمعة {tf})، وبيع عند التقاطع الهابط."
STRATEGIES = {
    "Donchian Breakout": (lambda df, sym, n, c: strat_donchian(df, n, c),
                          "شراء عند إغلاق فوق أعلى قمة لآخر {n} شمعة (اختراق)، وبيع عند الإغلاق تحت أدنى قاع."),
    "EMA2 × WMA20 — 1H": (lambda df, sym, n, c: strat_htf_cross(df, sym, "1h", 60, 2, 20, "wma"),
                          _CROSS_DESC.format(a="EMA2 فوق WMA20", tf="1H")),
    "EMA4 × EMA24 — 1H": (lambda df, sym, n, c: strat_htf_cross(df, sym, "1h", 60, 4, 24, "ema"),
                          _CROSS_DESC.format(a="EMA4 فوق EMA24", tf="1H")),
}


# ───────────────────── المحاكاة ─────────────────────
def _first(arr):
    return int(arr[0]) if arr.size else None


def resolve(lo, hi, buy, sl, tp, risk_usd, rr):
    """يحدد نتيجة الصفقة داخل نافذة الشموع (lo, hi). يعيد (الحالة, الربح, الفهرس) أو None إن لم تُحسم."""
    js = _first(np.flatnonzero(lo <= sl) if buy else np.flatnonzero(hi >= sl))
    jt = _first(np.flatnonzero(hi >= tp) if buy else np.flatnonzero(lo <= tp))
    if js is None and jt is None:
        return None
    win = jt is not None and (js is None or jt < js)  # عند التزامن نعتبرها خسارة
    return ("TP", risk_usd * rr, jt) if win else ("SL", -risk_usd, js)


def resolve_trail(lo, hi, buy, e, sl, tp, trail, risk_usd, risk):
    """وقف متحرك: يتبع أعلى قمة (أدنى قاع للبيع) بمسافة trail، ولا يتراجع أبدًا."""
    if lo.size == 0:
        return None
    if buy:
        prev = np.concatenate([[e], np.maximum.accumulate(hi)[:-1]])
        stop = np.maximum(sl, prev - trail)
        js, jt = _first(np.flatnonzero(lo <= stop)), _first(np.flatnonzero(hi >= tp))
    else:
        prev = np.concatenate([[e], np.minimum.accumulate(lo)[:-1]])
        stop = np.minimum(sl, prev + trail)
        js, jt = _first(np.flatnonzero(hi >= stop)), _first(np.flatnonzero(lo <= tp))
    if js is None and jt is None:
        return None
    if jt is not None and (js is None or jt < js):
        return "TP", risk_usd * abs(tp - e) / risk, jt
    move = (stop[js] - e) if buy else (e - stop[js])
    pnl = risk_usd * move / risk
    return ("TP" if pnl > 0 else "SL"), pnl, js


def simulate(df, sigs, atr, sl_mult, rr, risk_usd, allow_sell, name, trend=None, flags=None, opts=None):
    """مخاطرة ثابتة risk_usd لكل صفقة."""
    h, l, c = df["high"].values, df["low"].values, df["close"].values
    times = df["time"]
    n = len(df)
    out, busy = [], -1
    step = times.iloc[1] - times.iloc[0] if n > 1 else pd.Timedelta(0)
    for s in sigs:
        i, e = s["i"], s["entry"]
        if BLOCKED_WEEKDAYS and (s["time"] + step).weekday() in BLOCKED_WEEKDAYS:
            continue  # لحظة الدخول = إغلاق الشمعة
        if ONE_TRADE_PER_COIN and i <= busy:
            continue
        if s["side"] == "SELL" and not allow_sell:
            continue
        if trend is not None:  # فلتر الاتجاه: لا دخول عكس EMA
            tv = trend.iloc[i]
            if (s["side"] == "BUY" and e <= tv) or (s["side"] == "SELL" and e >= tv):
                continue
        if opts and flags is not None:
            if opts["adx_on"] and not flags["adx"][i] > opts["adx_min"]:
                continue
            if opts["ma_on"] and not ((e > flags["ma"][i]) if s["side"] == "BUY" else (e < flags["ma"][i])):
                continue
            if opts["vwap_on"] and not ((e > flags["vwap"][i]) if s["side"] == "BUY" else (e < flags["vwap"][i])):
                continue
            if opts["vol_on"] and not flags["volr"][i] >= opts["vol_mult"]:
                continue
        risk = atr.iloc[i] * sl_mult
        if not np.isfinite(risk) or risk <= 0:
            continue
        buy = s["side"] == "BUY"
        sl = e - risk if buy else e + risk
        tp = e + risk * rr if buy else e - risk * rr
        lo_all, hi_all = l[i + 1:], h[i + 1:]
        w, res = 1500, None
        while True:  # نافذة بحث تتسع تدريجيًا (أسرع بكثير على الفريمات الصغيرة)
            if opts and opts["trail_on"]:
                res = resolve_trail(lo_all[:w], hi_all[:w], buy, e, sl, tp, risk * opts["trail_x"], risk_usd, risk)
            else:
                res = resolve(lo_all[:w], hi_all[:w], buy, sl, tp, risk_usd, rr)
            if res is not None or w >= lo_all.size:
                break
            w *= 4
        if res is not None:
            status, pnl, j = res
            j = i + 1 + j
            exit_time = times.iloc[j]
            busy = j
        else:
            status, exit_time, busy = "OPEN", None, n
            move = (c[-1] - e) if buy else (e - c[-1])
            pnl = risk_usd * move / risk
        out.append({"name": name, "side": s["side"], "time": s["time"], "entry": e,
                    "sl": sl, "tp": tp, "status": status, "exit": exit_time,
                    "pnl": pnl, "fresh": i == n - 1,
                    "ht_up": True if flags is None else bool(flags["ht"][i])})
    return out


def month_stats(df):
    """لكل شهر من السنة: تغير السعر % ومؤشر الاتجاهية ER (0 = عرضي تمامًا، 1 = اتجاه نظيف)."""
    d = df[df["time"].dt.year == _NOW.year]
    out = {}
    for m, g in d.groupby(d["time"].dt.month):
        c, o = g["close"].values, g["open"].values
        path = float(np.abs(np.diff(c)).sum())
        out[int(m)] = (float((c[-1] / o[0] - 1) * 100), abs(c[-1] - c[0]) / path if path > 0 else 0.0)
    return out


@st.cache_data(ttl=600, show_spinner=False)
def compute(interval, mins, atr_sl, rr, allow_sell, ht_amp, names,
            adx_on, adx_min, ma_on, conf_on, vol_on, vol_mult, trail_on, trail_x, don_n, coins, vwap_on, ma_type, ma_len):
    """يحسب كل الاستراتيجيات للعملات المختارة بالتوازي. النتيجة تُخزَّن 10 دقائق."""
    opts = {"adx_on": adx_on, "adx_min": adx_min, "ma_on": ma_on, "vol_on": vol_on,
            "vol_mult": vol_mult, "trail_on": trail_on, "trail_x": trail_x, "vwap_on": vwap_on}

    def work(item):
        name, sym = item
        try:
            df = load_symbol(sym, interval, mins)
            atr = atr_sma(df, ATR_LEN)
            vavg = df["vol"].rolling(20).mean().values
            flags = {"ht": halftrend_dir(df, ht_amp) == 0,
                     "adx": adx_wilder(df),
                     "ma": ma_calc(df["close"], ma_type, ma_len).values,
                     "vwap": vwap_calc(df, mins),
                     "volr": df["vol"].values / vavg}
            res = {}
            for sname in names:
                fn = STRATEGIES[sname][0]
                tr = simulate(df, fn(df, sym, don_n, conf_on), atr, atr_sl, rr, RISK_USD,
                              allow_sell, name, None, flags, opts)
                for t in tr:
                    t["strat"] = sname
                res[sname] = tr
            return name, res, df["time"].iloc[-1], None, month_stats(df)
        except Exception as e:  # noqa: BLE001
            return name, {}, None, str(e)[:120], {}

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(work, [(k, PAIRS[k]) for k in coins]))

    by_strategy = {k: [] for k in names}
    errors, last_candle, market = [], None, {}
    for name, res, t, err, mm in results:
        market[name] = mm
        for k, v in res.items():
            by_strategy[k] += v
        if err:
            errors.append((name, err))
        elif last_candle is None or t > last_candle:
            last_candle = t
    if "Bitcoin" not in market:  # BTC مرجع لحالة السوق فقط (لا تُفتح عليه صفقات)
        try:
            market["Bitcoin"] = month_stats(load_symbol("BTCUSDT", interval, mins))
        except Exception:  # noqa: BLE001
            pass
    return by_strategy, errors, last_candle, market


# ───────────────────── العرض ─────────────────────
def money(v):
    if abs(v) < 0.005:
        return "$0.00"
    return f"{'+' if v > 0 else '-'}${abs(v):,.2f}"


def cls(v):
    return "pos" if v > 0.005 else "neg-t" if v < -0.005 else "zero"


def summarize(trades, now):
    T = pd.DataFrame(trades)
    r = {"T": T, "realized": 0.0, "floating": 0.0, "wins": 0, "losses": 0,
         "monthly": {m: 0.0 for m in range(1, now.month + 1)}}
    if T.empty:
        return r
    closed = T[T["status"] != "OPEN"]
    closed = closed[closed["exit"].dt.year == now.year]
    r["realized"] = float(closed["pnl"].sum())
    r["wins"] = int((closed["status"] == "TP").sum())
    r["losses"] = int((closed["status"] == "SL").sum())
    r["floating"] = float(T[T["status"] == "OPEN"]["pnl"].sum())
    for m, v in closed.groupby(closed["exit"].dt.month)["pnl"].sum().items():
        r["monthly"][int(m)] = float(v)
    r["monthly"][now.month] += r["floating"]  # العائمة تُحسب في الشهر الحالي
    return r


MIN_N = 20  # أقل عدد صفقات لإصدار حكم
DOW = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


def verdict(n, net, net1, net2):
    if n < MIN_N:
        return "⚪", "عيّنة صغيرة"
    if net < 0 and net1 < 0 and net2 < 0:
        return "🚫", "استغنِ"
    if net < 0:
        return "⚠️", "راقب"
    return "✅", "أبقِ"


def group_rows(cl, key):
    rows = []
    for k, g in cl.groupby(key):
        w, l = int((g["status"] == "TP").sum()), int((g["status"] == "SL").sum())
        net = float(g["pnl"].sum())
        n1 = float(g[g["half"] == 1]["pnl"].sum())
        n2 = float(g[g["half"] == 2]["pnl"].sum())
        icon, label = verdict(len(g), net, n1, n2)
        rows.append({"key": str(k), "n": len(g), "wr": w / (w + l) * 100 if (w + l) else 0.0,
                     "net": net, "n1": n1, "n2": n2, "icon": icon, "label": label})
    rows.sort(key=lambda r: r["net"])
    return rows


def render_analysis(T, now, rr):
    st.markdown("## 🧹 العمليات التي يجب الاستغناء عنها")
    if T.empty:
        st.markdown('<div class="info">لا توجد صفقات كافية للتحليل.</div>', unsafe_allow_html=True)
        return
    cl = T[T["status"] != "OPEN"]
    cl = cl[cl["exit"].dt.year == now.year].copy()
    if cl.empty:
        st.markdown('<div class="info">لا توجد صفقات مغلقة بعد.</div>', unsafe_allow_html=True)
        return
    mid = cl["exit"].sort_values().iloc[len(cl) // 2]
    cl["half"] = np.where(cl["exit"] <= mid, 1, 2)
    hb = (cl["time"].dt.hour // 4) * 4
    dims = {
        "العملات": cl["name"],
        "ساعات الدخول (UTC)": hb.map(lambda x: f"{x:02d}:00–{(x + 4) % 24:02d}:00"),
        "أيام الأسبوع": cl["time"].dt.dayofweek.map(lambda x: DOW[x]),
        "الجهة": cl["side"].map({"BUY": "شراء", "SELL": "بيع"}),
    }
    n_all, net_all = len(cl), float(cl["pnl"].sum())
    n1_all = float(cl[cl["half"] == 1]["pnl"].sum())
    n2_all = float(cl[cl["half"] == 2]["pnl"].sum())
    icon, label = verdict(n_all, net_all, n1_all, n2_all)
    be_wr = 100 / (1 + rr)
    st.markdown(
        f'<div class="mrow"><span>{icon} الاستراتيجية بأكملها: <b>{label}</b><br>'
        f'<small>{n_all} صفقة — نقطة التعادل لنسبة النجاح {be_wr:.1f}% — '
        f'النصف الأول {money(n1_all)} / النصف الثاني {money(n2_all)}</small></span>'
        f'<b class="{cls(net_all)}">{money(net_all)}</b></div>', unsafe_allow_html=True)
    st.caption(f"الحكم 🚫 يتطلب {MIN_N} صفقة على الأقل وخسارة في **نصفي** السنة معًا. "
               "هذا تحليل على نفس البيانات، فقد يكون الاستغناء عنها صدفة؛ لا تعتمد عليه وحده.")

    all_rows = {t: group_rows(cl, k) for t, k in dims.items()}
    summary = ""
    for title, rows in all_rows.items():
        drop = [r for r in rows if r["icon"] == "🚫"]
        saving = -sum(r["net"] for r in drop)
        names = "، ".join(r["key"] for r in drop) or "لا شيء"
        extra = f' <small>(توفير {money(saving)})</small>' if drop else ""
        summary += f'<div class="mrow"><span>{title}</span><span>🚫 {names}{extra}</span></div>'
    st.markdown("**ملخص ما يُنصح بالاستغناء عنه:**", unsafe_allow_html=True)
    st.markdown(summary, unsafe_allow_html=True)

    for title, rows in all_rows.items():
        with st.expander(f"تفصيل: {title}"):
            html = "".join(
                f'<div class="mrow"><span>{r["icon"]} {r["key"]} — <b>{r["label"]}</b><br>'
                f'<small>{r["n"]} صفقة — نجاح {r["wr"]:.1f}% — '
                f'نصف 1: {money(r["n1"])} / نصف 2: {money(r["n2"])}</small></span>'
                f'<b class="{cls(r["net"])}">{money(r["net"])}</b></div>' for r in rows)
            st.markdown(html, unsafe_allow_html=True)


def max_concurrent(g, step):
    ev = [(t + step, 1) for t in g["time"]] + [(x, -1) for x in g["exit"]]
    ev.sort(key=lambda z: (z[0], z[1]))  # الإغلاق قبل الفتح عند التساوي
    cur = best = 0
    for _, d in ev:
        cur += d
        best = max(best, cur)
    return best


def render_diagnosis(T, now, mins, rr, monthly, market):
    st.markdown("## 🔍 تشخيص الأشهر الخاسرة")
    cl = T[T["status"] != "OPEN"] if not T.empty else T
    if cl.empty:
        st.markdown('<div class="info">لا توجد صفقات مغلقة للتشخيص.</div>', unsafe_allow_html=True)
        return
    cl = cl[cl["exit"].dt.year == now.year].copy()
    cl["m"] = cl["exit"].dt.month
    step, be_wr = pd.Timedelta(minutes=mins), 100 / (1 + rr)
    ref = market.get("Bitcoin") or (next((v for v in market.values() if v), {}))
    ers = {m: ref[m][1] for m in monthly if m in ref}
    lo = np.percentile(list(ers.values()), 33) if ers else None
    hi = np.percentile(list(ers.values()), 67) if ers else None

    def regime(m):
        if m not in ers:
            return "—"
        return "↔ عرضي" if ers[m] <= lo else "📈 اتجاهي" if ers[m] >= hi else "• متوسط"

    # نظرة عامة: كل الأشهر جنبًا إلى جنب
    rows = ""
    for m, v in monthly.items():
        btc = f'{ref[m][0]:+.1f}%' if m in ref else "—"
        rows += (f'<div class="mrow"><span>{AR_MONTHS[m - 1]}<br><small>BTC {btc} — {regime(m)}</small></span>'
                 f'<b class="{cls(v)}">{money(v)}</b></div>')
    st.markdown("**مقارنة كل الأشهر مع حالة السوق:**")
    st.markdown(rows, unsafe_allow_html=True)

    win_er = [ers[m] for m, v in monthly.items() if v > 0 and m in ers]
    lose_er = [ers[m] for m, v in monthly.items() if v < 0 and m in ers]
    if win_er and lose_er:
        a, b = float(np.mean(win_er)), float(np.mean(lose_er))
        msg = ("الأشهر الخاسرة أكثر عرضية من الرابحة، وهذا يدعم فرضية الاختراقات الكاذبة."
               if b < a * 0.85 else "لا يظهر ارتباط واضح بين خسارة الشهر وكونه عرضيًا.")
        st.caption(f"متوسط مؤشر الاتجاهية: الرابحة {a:.3f} مقابل الخاسرة {b:.3f}. {msg} "
                   "العيّنة صغيرة (بضعة أشهر)، فاعتبرها مؤشرًا لا دليلًا.")

    for m, v in monthly.items():
        if v >= 0:
            continue
        g = cl[cl["m"] == m]
        with st.expander(f"{AR_MONTHS[m - 1]} — {money(v)}"):
            if g.empty:
                st.markdown('<div class="info">الخسارة عائمة (صفقات ما زالت مفتوحة)، لا صفقات مغلقة بعد.</div>',
                            unsafe_allow_html=True)
                continue
            n = len(g)
            w, l = int((g["status"] == "TP").sum()), int((g["status"] == "SL").sum())
            wr = w / (w + l) * 100 if (w + l) else 0.0
            mc = max_concurrent(g, step)
            day = g.groupby(g["exit"].dt.date)["pnl"].sum()
            wd, wd_val = day.idxmin(), float(day.min())
            tot_loss = -float(g[g["pnl"] < 0]["pnl"].sum())
            share = (-wd_val / tot_loss) if tot_loss > 0 and wd_val < 0 else 0.0
            coins = g.groupby("name")["pnl"].sum().sort_values()
            worst = "، ".join(f"{k} ({money(x)})" for k, x in coins.head(3).items() if x < 0) or "—"

            info = [("الصفقات المغلقة", f"{n} (رابحة {w} / خاسرة {l})"),
                    ("نسبة النجاح", f"{wr:.1f}% (نقطة التعادل {be_wr:.1f}%)"),
                    ("أقصى صفقات مفتوحة معًا", str(mc)),
                    ("أسوأ يوم", f"{wd} ({money(wd_val)})"),
                    ("أكثر العملات خسارة", worst)]
            if m in ref:
                info.append(("BTC خلال الشهر", f"{ref[m][0]:+.1f}% — {regime(m)}"))
            st.markdown("".join(f'<div class="mrow"><span>{a}</span><b>{b}</b></div>' for a, b in info),
                        unsafe_allow_html=True)

            causes = []
            if n >= 10 and wr < be_wr:
                causes.append(f"نسبة النجاح {wr:.1f}% أقل من نقطة التعادل {be_wr:.1f}%.")
            if m in ers and ers[m] <= lo:
                causes.append("السوق كان عرضيًا (مؤشر الاتجاهية منخفض)، وهذا يناسب الاختراقات الكاذبة.")
            if m in ref and ref[m][0] <= -5:
                causes.append(f"BTC هبط {abs(ref[m][0]):.1f}% خلال الشهر.")
            if mc >= 5:
                causes.append(f"تداخلت {mc} صفقات معًا، فالعملات تتحرك معًا وتتضاعف الخسارة.")
            if share >= 0.3:
                causes.append(f"{share * 100:.0f}% من إجمالي الخسائر وقعت في يوم واحد ({wd}).")
            if not causes:
                causes.append("لا يظهر مؤشر واضح؛ الأرجح تذبذب عادي أو سلسلة خسائر متتالية.")
            st.markdown("**مؤشرات السبب (من بياناتك):**")
            st.markdown("".join(f"- {c}\n" for c in causes))


def scale_trades(trades, notional, amount):
    """النتائج الأساسية محسوبة بمخاطرة RISK_USD لكل صفقة (وحدات R).
    notional=False: المبلغ = المخاطرة (الخسارة عند الوقف = المبلغ).
    notional=True : المبلغ = رأس المال المستثمر، فالخسارة عند الوقف = المبلغ × مسافة الوقف %."""
    out = []
    for t in trades:
        r = t["pnl"] / RISK_USD
        k = amount * abs(t["entry"] - t["sl"]) / t["entry"] if notional else amount
        out.append({**t, "pnl": r * k})
    return out


def render_sizing(base_trades, now, mins):
    st.markdown("## 📐 صافي الربح حسب المبلغ المستثمر في كل صفقة")
    T = pd.DataFrame(base_trades)
    c = T[T["status"] != "OPEN"] if not T.empty else T
    c = c[c["exit"].dt.year == now.year] if not c.empty else c
    if c.empty:
        st.markdown('<div class="info">لا توجد صفقات مغلقة بعد.</div>', unsafe_allow_html=True)
        return
    r = c["pnl"] / RISK_USD                                    # نتيجة كل صفقة بوحدات R
    pct = (c["entry"] - c["sl"]).abs() / c["entry"]            # مسافة الوقف %
    fee = 0.002                                                # رسوم تقريبية: 0.1% دخول + 0.1% خروج
    n_tr = len(c)
    mc = max_concurrent(c, pd.Timedelta(minutes=mins))
    avg_pct = float(pct.mean())

    rows = ""
    for a in [10, 20, 50, 100]:
        net = float((r * pct).sum()) * a
        fees = n_tr * a * fee
        rows += (f'<div class="mrow"><span><b>${a} في كل صفقة</b><br>'
                 f'<small>{n_tr} صفقة — رسوم تقريبية ${fees:,.0f} — الصافي بعد الرسوم {money(net - fees)} — '
                 f'رأس المال اللازم لأقصى تزامن ({mc}): ${a * mc:,}</small></span>'
                 f'<b class="{cls(net)}">{money(net)}</b></div>')
    st.markdown(rows, unsafe_allow_html=True)
    st.caption(f"الأرقام الكبيرة = قبل الرسوم. متوسط مسافة الوقف {avg_pct * 100:.2f}%. "
               "للصفقات المغلقة بعد الفلاتر الحالية.")


def apply_dir(trades, ht_on):
    """HalfTrend: شراء فقط إذا كان صاعدًا، وبيع فقط إذا كان هابطًا."""
    if not ht_on:
        return trades
    return [t for t in trades
            if (t["side"] == "BUY" and t["ht_up"]) or (t["side"] == "SELL" and not t["ht_up"])]


def apply_max_per_coin(trades, n):
    """الحد الأقصى لعدد الصفقات المفتوحة معًا لكل عملة. الإشارة التي تأتي والعدد ممتلئ تُتجاهل.
    n = 0: بلا حد. n = 1: صفقة واحدة فقط لكل عملة في كل وقت."""
    if n <= 0 or not trades:
        return trades
    import heapq
    by_coin = {}
    for t in sorted(trades, key=lambda t: t["time"]):
        by_coin.setdefault(t["name"], []).append(t)
    taken = []
    for lst in by_coin.values():
        exits, forever = [], 0  # أوقات إغلاق الصفقات المقبولة / عدد التي ما زالت مفتوحة
        for t in lst:
            while exits and exits[0] <= t["time"]:
                heapq.heappop(exits)
            if forever + len(exits) >= n:
                continue
            taken.append(t)
            if t["status"] == "OPEN":
                forever += 1
            else:
                heapq.heappush(exits, t["exit"])
    taken.sort(key=lambda t: t["time"])
    return taken


def halves(trades, now):
    """نتائج نصفي السنة (يناير–يونيو / يوليو–ديسمبر) للصفقات المغلقة."""
    T = pd.DataFrame(trades)
    r = {"n": 0, "w": 0, "l": 0, "h1": 0.0, "h2": 0.0, "n1": 0, "n2": 0}
    if T.empty:
        return r
    c = T[T["status"] != "OPEN"]
    c = c[c["exit"].dt.year == now.year]
    for half, mask in ((1, c["exit"].dt.month <= 6), (2, c["exit"].dt.month > 6)):
        g = c[mask]
        r[f"h{half}"] = float(g["pnl"].sum())
        r[f"n{half}"] = len(g)
    r["n"] = len(c)
    r["w"], r["l"] = int((c["status"] == "TP").sum()), int((c["status"] == "SL").sum())
    return r


def render_filters(raw, now):
    st.markdown("## ⚖️ فلتر HalfTrend: معه وبدونه")
    base, h = halves(raw, now), halves(apply_dir(raw, True), now)
    rows = ""
    for label, x in (("بدون فلتر", base), ("HalfTrend", h)):
        wr = x["w"] / (x["w"] + x["l"]) * 100 if (x["w"] + x["l"]) else 0.0
        badge = ""
        if x is h:
            checks = []
            if base["n1"]:
                checks.append(h["h1"] > base["h1"])
            if base["n2"]:
                checks.append(h["h2"] > base["h2"])
            badge = ("✅ تحسّن في النصفين" if checks and all(checks) else
                     "❌ لم يتحسّن" if not any(checks) else "⚠️ تحسّن في نصف واحد")
        rows += (f'<div class="mrow"><span><b>{label}</b> {badge}<br>'
                 f'<small>{x["n"]} صفقة — نجاح {wr:.1f}% — يناير–يونيو {money(x["h1"])} / '
                 f'يوليو–ديسمبر {money(x["h2"])}</small></span>'
                 f'<b class="{cls(x["h1"] + x["h2"])}">{money(x["h1"] + x["h2"])}</b></div>')
    st.markdown(rows, unsafe_allow_html=True)
    st.caption("اعتمد الفلتر فقط إذا ظهرت ✅ في النصفين معًا. الفلتر يقلّل عدد الصفقات، فقد يحذف الرابحة مع الخاسرة.")


def render_compare(by_strategy, now):
    st.markdown("## 🧪 مقارنة الاستراتيجيات المفعّلة")
    rows = ""
    for k, tr in by_strategy.items():
        S = summarize(apply_max_per_coin(apply_dir(scale_trades(tr, SIZE_NOTIONAL, TRADE_USD), HT_ON), MAX_PER_COIN), now)
        tot, cnt = S["realized"] + S["floating"], S["wins"] + S["losses"]
        wr = S["wins"] / cnt * 100 if cnt else 0.0
        rows += (f'<div class="mrow"><span><b>{k}</b><br><small>{cnt} صفقة مغلقة — نجاح {wr:.1f}% — '
                 f'محققة {money(S["realized"])} / عائمة {money(S["floating"])}</small></span>'
                 f'<b class="{cls(tot)}">{money(tot)}</b></div>')
    st.markdown(rows, unsafe_allow_html=True)
    st.caption("الإجمالي أعلاه يدمج الاستراتيجيات المفعّلة مع إزالة الصفقات المتطابقة (نفس العملة والوقت).")


def render(interval, strategy, by_strategy, errors, last_candle, market):
    now = datetime.now(timezone.utc)
    mins = TIMEFRAMES[interval][1]

    seen, raw_base = set(), []
    for _tr in by_strategy.values():  # دمج الاستراتيجيات المفعّلة وإزالة التكرار (نفس العملة/الوقت/الجهة)
        for t in _tr:
            key = (t["name"], t["time"], t["side"])
            if key not in seen:
                seen.add(key)
                raw_base.append(t)
    raw = scale_trades(raw_base, SIZE_NOTIONAL, TRADE_USD)
    trades = apply_max_per_coin(apply_dir(raw, HT_ON), MAX_PER_COIN)
    S = summarize(trades, now)
    size_txt = (f"رأس مال ${TRADE_USD:,.0f} لكل صفقة" if SIZE_NOTIONAL
                else f"مخاطرة ${TRADE_USD:,.0f} لكل صفقة")
    T, monthly = S["T"], S["monthly"]
    wins, losses = S["wins"], S["losses"]
    total = S["realized"] + S["floating"]
    cnt = wins + losses
    rate = (wins / cnt * 100) if cnt else 0.0
    opens = int((T["status"] == "OPEN").sum()) if not T.empty else 0

    st.markdown(
        f"""
<div class="month-card {'neg' if total < 0 else ''}">
  <div class="t">📅 {strategy} — أداء سنة {now.year} — فريم {interval}<br><small>{size_txt}</small></div>
  <div class="big {cls(total)}"><span class="num">{money(total)}</span></div>
  <div class="stats">✅ رابحة: {wins} &nbsp;|&nbsp; ❌ خاسرة: {losses} &nbsp;|&nbsp;
    🎯 النسبة: <span class="num">{rate:.1f}%</span></div>
  <div class="sub">محققة: <span class="num">{money(S['realized'])}</span> &nbsp;|&nbsp;
    عائمة: <span class="num">{money(S['floating'])}</span> &nbsp;|&nbsp; 🔓 مفتوحة: {opens}</div>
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

    st.markdown("## 🚨 التوصيات الحالية")
    if last_candle is not None:
        st.caption(f"آخر شمعة مغلقة: {last_candle.strftime('%Y-%m-%d %H:%M')} UTC")

    fresh = T[T["fresh"]] if not T.empty else T
    if fresh is None or fresh.empty:
        st.markdown('<div class="info">لا توجد توصيات حالياً.</div>', unsafe_allow_html=True)
    else:
        for _, r in fresh.iterrows():
            buy = r["side"] == "BUY"
            pos = TRADE_USD if SIZE_NOTIONAL else TRADE_USD * r["entry"] / abs(r["entry"] - r["sl"])
            st.markdown(
                f"""
<div class="rec {'' if buy else 'sell'}">
  {'🟢 شراء' if buy else '🔴 بيع'} <b>{r['name']}</b> — {interval}<br>
  الدخول: <span class="num">{r['entry']:.6g}</span><br>
  وقف الخسارة: <span class="num">{r['sl']:.6g}</span><br>
  الهدف: <span class="num">{r['tp']:.6g}</span><br>
  💵 المبلغ المقترح للشراء: <span class="num">${pos:,.2f}</span>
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

    render_compare(by_strategy, now)
    render_sizing(raw_base, now, mins)
    render_filters(raw, now)
    render_analysis(T, now, RR)
    render_diagnosis(T, now, mins, RR, monthly, market)


tf = st.radio("الفريم", list(TIMEFRAMES), index=list(TIMEFRAMES).index("1h"),
              format_func=lambda k: TIMEFRAMES[k][0], horizontal=True, label_visibility="collapsed")
strategy = SELECTED[0] if len(SELECTED) == 1 else f"{len(SELECTED)} استراتيجيات"
for _k in SELECTED:
    st.caption(f"{_k}: " + STRATEGIES[_k][1].format(n=DON_N))
st.caption("ممنوع الدخول يومي الاثنين والسبت (UTC).")
if VWAP_ON:
    st.caption("📊 فلتر VWAP مفعّل (يُعاد ضبطه يوميًا UTC، وأسبوعيًا على فريم اليوم).")
if MA_ON:
    st.caption(f"📈 فلتر المتوسط مفعّل: {MA_TYPE} {MA_LEN}.")
if MAX_PER_COIN > 0:
    st.caption(f"🔒 لكل عملة: لا تُفتح صفقة جديدة إذا كان عدد المفتوحة {MAX_PER_COIN}، حتى تُغلق واحدة.")

with st.spinner("جاري جلب البيانات... (أول تشغيل قد يستغرق دقيقة، وبعدها يصبح سريعًا)"):
    by_strategy, errors, last_candle, market = compute(
        tf, TIMEFRAMES[tf][1], ATR_SL, RR, ALLOW_SELL, HT_AMP, SELECTED,
        ADX_ON, ADX_MIN, MA_ON, CONF_ON, VOL_ON, VOL_MULT, TRAIL_ON, TRAIL_X, DON_N, COINS, VWAP_ON, MA_TYPE, MA_LEN)

render(tf, strategy, by_strategy, errors, last_candle, market)


import numpy as np
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Strategy Lab", page_icon="🧪", layout="centered")

# ───────────────────── ثوابت عامة (مخفية) ─────────────────────
ATR_LEN = 14       # ATR بمتوسط بسيط (SMA)
RISK_USD = 100.0   # مخاطرة ثابتة لكل صفقة: الخسارة = -100$ والربح = 100$ × R:R
BLOCKED_WEEKDAYS = {0, 5}  # منع الدخول يوم الاثنين (0) والسبت (5) بتوقيت UTC
ONE_TRADE_PER_COIN = False  # False = دخول كل الإشارات حتى لو كانت صفقة سابقة مفتوحة

_NOW = datetime.now(timezone.utc)
HISTORY_DAYS = (_NOW - datetime(_NOW.year, 1, 1, tzinfo=timezone.utc)).days + 16  # من 1 يناير + إحماء

TIMEFRAMES = {
    "15m": ("⏱ 15 دقيقة", 15), "30m": ("⏱ 30 دقيقة", 30),
    "1h": ("⏱ 1 ساعة", 60), "4h": ("⏱ 4 ساعات", 240),
    "1d": ("⏱ 1 يوم", 1440),
}

PAIRS = {
    "NEAR": "NEARUSDT", "Injective": "INJUSDT", "Chainlink": "LINKUSDT",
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


ATR_SL = setting("ATR SL:", "atr_sl", 10.0, min_value=0.1, max_value=30.0, step=0.1, format="%.2f")
RR = setting("R : R :", "rr", 10.0, min_value=0.1, max_value=30.0, step=0.1, format="%.2f")
HT_ON = setting_bool("فلتر HalfTrend: شراء فقط إذا كان HalfTrend صاعدًا", "ht_on", True)
HT_AMP = int(setting("Amplitude لـ HalfTrend:", "ht_amp", 2, min_value=1, max_value=50, step=1))
MAX_PER_COIN = int(setting("عدد الصفقات المسموح بها لكل عملة (مفتوحة معًا، 0 = بلا حد):", "max_per_coin", 0,
                           min_value=0, max_value=50, step=1))

# ── إعدادات Donchian ──
if show:
    st.markdown("**إعدادات Donchian:**")
DON_N = int(setting("فترة Donchian (عدد الشموع):", "don_n", 2, min_value=2, max_value=200, step=1))
CONF_ON = setting_bool("تأكيد الاختراق: شمعة ثانية تغلق فوق المستوى", "conf_on", False)

# ── الاستراتيجيات (مربعات ظاهرة دائمًا) ──
st.markdown("**الاستراتيجيات (فعّل واحدة أو أكثر):**")
STRAT_NAMES = ["Donchian Breakout", "EMA2 × WMA20 — 1H", "EMA2 × WMA20 — 1D",
               "EMA4 × EMA24 — 1H", "EMA4 × EMA24 — 1D"]
_cols = st.columns(2)
SELECTED = tuple(k for j, k in enumerate(STRAT_NAMES)
                 if _cols[j % 2].checkbox(k, value=(j == 0), key=f"s_{j}"))
if not SELECTED:
    st.markdown('<div class="info">فعّل استراتيجية واحدة على الأقل.</div>', unsafe_allow_html=True)
    st.stop()

# ── العملات (مربعات ظاهرة دائمًا) ──
st.markdown("**العملات (فعّل واحدة أو أكثر):**")
_ccols = st.columns(3)
COINS = tuple(k for j, k in enumerate(PAIRS)
              if _ccols[j % 3].checkbox(k, value=True, key=f"c_{j}"))
if not COINS:
    st.markdown('<div class="info">فعّل عملة واحدة على الأقل.</div>', unsafe_allow_html=True)
    st.stop()

# ثوابت معطّلة (حُذفت من الواجهة)
ALLOW_SELL = False
ADX_ON, ADX_MIN = False, 25.0
MA_ON = False
VOL_ON, VOL_MULT = False, 1.5
TRAIL_ON, TRAIL_X = False, 1.0

SIZE_NOTIONAL = True   # المبلغ = رأس المال المستثمر في الصفقة (مخفي)
TRADE_USD = 100.0      # المبلغ لكل صفقة بالدولار (مخفي)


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
    df = pd.DataFrame(rows, columns=COLS)[["ot", "open", "high", "low", "close", "vol", "tb", "ct"]]
    for c in ["open", "high", "low", "close", "vol", "tb"]:
        df[c] = df[c].astype(float)
    return df


def load_symbol(symbol, interval, mins, warm_days=16):
    """يحمّل الشموع من 1 يناير. يحفظها على القرص ويجلب فقط الجديد في المرات التالية."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    tag = "" if warm_days == 16 else f"_w{warm_days}"
    path = os.path.join(CACHE_DIR, f"{symbol}_{interval}_{_NOW.year}{tag}_v3.pkl")  # v3: يتضمن الحجم وحجم الشراء العدواني
    start_ms = int(datetime(_NOW.year, 1, 1, tzinfo=timezone.utc).timestamp() * 1000) - warm_days * 86400000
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
    return df[["time", "open", "high", "low", "close", "vol", "tb"]]


# ───────────────────── مؤشرات مساعدة ─────────────────────
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def wma(s, n):
    w = np.arange(1, n + 1)
    return s.rolling(n).apply(lambda x: np.dot(x, w) / w.sum(), raw=True)


def strat_htf_cross(df, sym, interval, mins, fast, slow, kind):
    """إشارة شراء عند تقاطع صاعد (وبيع عند تقاطع هابط) على فريم 1H/1D.
    الدخول عند إغلاق أول شمعة من الفريم الحالي تُغلق عند/بعد إغلاق شمعة التقاطع (بدون نظر للمستقبل)."""
    h = load_symbol(sym, interval, mins, warm_days=16 if interval == "1h" else 90)
    f = ema(h["close"], fast)
    sl_ = ema(h["close"], slow) if kind == "ema" else wma(h["close"], slow)
    up = ((f > sl_) & (f.shift(1) <= sl_.shift(1))).values
    dn = ((f < sl_) & (f.shift(1) >= sl_.shift(1))).values
    avail = (h["time"] + pd.Timedelta(minutes=mins)).values
    step = df["time"].iloc[1] - df["time"].iloc[0]
    base_close = (df["time"] + step).values
    n = len(df)
    out = []
    for mask in (up, dn):
        idx = np.unique(np.searchsorted(base_close, avail[mask], side="left"))
        m = np.zeros(n, bool)
        m[idx[idx < n]] = True
        out.append(m)
    return to_signals(df, out[0], out[1])


def halftrend_dir(df, amp=2):
    """HalfTrend (everget): 0 = صاعد، 1 = هابط."""
    h, l, c = df["high"].values, df["low"].values, df["close"].values
    hp = df["high"].rolling(amp).max().values
    lp = df["low"].rolling(amp).min().values
    hma = df["high"].rolling(amp).mean().values
    lma = df["low"].rolling(amp).mean().values
    n = len(c)
    trend, cur, nxt = np.zeros(n, int), 0, 0
    max_low = l[0]
    min_high = h[0]
    for i in range(amp, n):
        pl, ph = l[i - 1], h[i - 1]
        if nxt == 1:
            max_low = max(lp[i], max_low)
            if hma[i] < max_low and c[i] < pl:
                cur, nxt, min_high = 1, 0, hp[i]
        else:
            min_high = min(hp[i], min_high)
            if lma[i] > min_high and c[i] > ph:
                cur, nxt, max_low = 0, 1, lp[i]
        trend[i] = cur
    return trend


def atr_sma(df, n):
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"],
                    (df["high"] - pc).abs(),
                    (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean().bfill()


def adx_wilder(df, n=14):
    """ADX بطريقة Wilder."""
    h, l = df["high"], df["low"]
    up, dn = h.diff(), -l.diff()
    pdm = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    mdm = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    pc = df["close"].shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    a = 1 / n
    atr = tr.ewm(alpha=a, adjust=False).mean()
    pdi = 100 * pdm.ewm(alpha=a, adjust=False).mean() / atr
    mdi = 100 * mdm.ewm(alpha=a, adjust=False).mean() / atr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=a, adjust=False).mean().values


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
def strat_donchian(df, n=20, confirm=False):
    c = df["close"]
    hh = df["high"].rolling(n).max().shift(1)
    ll = df["low"].rolling(n).min().shift(1)
    buy = (c > hh) & (c.shift(1) <= hh.shift(1))
    sell = (c < ll) & (c.shift(1) >= ll.shift(1))
    if confirm:  # الدخول عند الشمعة التالية إن أغلقت أيضًا فوق/تحت المستوى المخترق
        buy = buy.shift(1, fill_value=False) & (c > hh.shift(1))
        sell = sell.shift(1, fill_value=False) & (c < ll.shift(1))
    return to_signals(df, buy, sell)


_CROSS_DESC = "شراء عند تقاطع {a} صاعدًا (إغلاق شمعة {tf})، وبيع عند التقاطع الهابط."
STRATEGIES = {
    "Donchian Breakout": (lambda df, sym, n, c: strat_donchian(df, n, c),
                          "شراء عند إغلاق فوق أعلى قمة لآخر {n} شمعة (اختراق)، وبيع عند الإغلاق تحت أدنى قاع."),
    "EMA2 × WMA20 — 1H": (lambda df, sym, n, c: strat_htf_cross(df, sym, "1h", 60, 2, 20, "wma"),
                          _CROSS_DESC.format(a="EMA2 فوق WMA20", tf="1H")),
    "EMA2 × WMA20 — 1D": (lambda df, sym, n, c: strat_htf_cross(df, sym, "1d", 1440, 2, 20, "wma"),
                          _CROSS_DESC.format(a="EMA2 فوق WMA20", tf="1D")),
    "EMA4 × EMA24 — 1H": (lambda df, sym, n, c: strat_htf_cross(df, sym, "1h", 60, 4, 24, "ema"),
                          _CROSS_DESC.format(a="EMA4 فوق EMA24", tf="1H")),
    "EMA4 × EMA24 — 1D": (lambda df, sym, n, c: strat_htf_cross(df, sym, "1d", 1440, 4, 24, "ema"),
                          _CROSS_DESC.format(a="EMA4 فوق EMA24", tf="1D")),
}


# ───────────────────── المحاكاة ─────────────────────
def _first(arr):
    return int(arr[0]) if arr.size else None


def resolve(lo, hi, buy, sl, tp, risk_usd, rr):
    """يحدد نتيجة الصفقة داخل نافذة الشموع (lo, hi). يعيد (الحالة, الربح, الفهرس) أو None إن لم تُحسم."""
    js = _first(np.flatnonzero(lo <= sl) if buy else np.flatnonzero(hi >= sl))
    jt = _first(np.flatnonzero(hi >= tp) if buy else np.flatnonzero(lo <= tp))
    if js is None and jt is None:
        return None
    win = jt is not None and (js is None or jt < js)  # عند التزامن نعتبرها خسارة
    return ("TP", risk_usd * rr, jt) if win else ("SL", -risk_usd, js)


def resolve_trail(lo, hi, buy, e, sl, tp, trail, risk_usd, risk):
    """وقف متحرك: يتبع أعلى قمة (أدنى قاع للبيع) بمسافة trail، ولا يتراجع أبدًا."""
    if lo.size == 0:
        return None
    if buy:
        prev = np.concatenate([[e], np.maximum.accumulate(hi)[:-1]])
        stop = np.maximum(sl, prev - trail)
        js, jt = _first(np.flatnonzero(lo <= stop)), _first(np.flatnonzero(hi >= tp))
    else:
        prev = np.concatenate([[e], np.minimum.accumulate(lo)[:-1]])
        stop = np.minimum(sl, prev + trail)
        js, jt = _first(np.flatnonzero(hi >= stop)), _first(np.flatnonzero(lo <= tp))
    if js is None and jt is None:
        return None
    if jt is not None and (js is None or jt < js):
        return "TP", risk_usd * abs(tp - e) / risk, jt
    move = (stop[js] - e) if buy else (e - stop[js])
    pnl = risk_usd * move / risk
    return ("TP" if pnl > 0 else "SL"), pnl, js


def simulate(df, sigs, atr, sl_mult, rr, risk_usd, allow_sell, name, trend=None, flags=None, opts=None):
    """مخاطرة ثابتة risk_usd لكل صفقة."""
    h, l, c = df["high"].values, df["low"].values, df["close"].values
    times = df["time"]
    n = len(df)
    out, busy = [], -1
    step = times.iloc[1] - times.iloc[0] if n > 1 else pd.Timedelta(0)
    for s in sigs:
        i, e = s["i"], s["entry"]
        if BLOCKED_WEEKDAYS and (s["time"] + step).weekday() in BLOCKED_WEEKDAYS:
            continue  # لحظة الدخول = إغلاق الشمعة
        if ONE_TRADE_PER_COIN and i <= busy:
            continue
        if s["side"] == "SELL" and not allow_sell:
            continue
        if trend is not None:  # فلتر الاتجاه: لا دخول عكس EMA
            tv = trend.iloc[i]
            if (s["side"] == "BUY" and e <= tv) or (s["side"] == "SELL" and e >= tv):
                continue
        if opts and flags is not None:
            if opts["adx_on"] and not flags["adx"][i] > opts["adx_min"]:
                continue
            if opts["ma_on"] and not ((e > flags["sma"][i]) if s["side"] == "BUY" else (e < flags["sma"][i])):
                continue
            if opts["vol_on"] and not flags["volr"][i] >= opts["vol_mult"]:
                continue
        risk = atr.iloc[i] * sl_mult
        if not np.isfinite(risk) or risk <= 0:
            continue
        buy = s["side"] == "BUY"
        sl = e - risk if buy else e + risk
        tp = e + risk * rr if buy else e - risk * rr
        lo_all, hi_all = l[i + 1:], h[i + 1:]
        w, res = 1500, None
        while True:  # نافذة بحث تتسع تدريجيًا (أسرع بكثير على الفريمات الصغيرة)
            if opts and opts["trail_on"]:
                res = resolve_trail(lo_all[:w], hi_all[:w], buy, e, sl, tp, risk * opts["trail_x"], risk_usd, risk)
            else:
                res = resolve(lo_all[:w], hi_all[:w], buy, sl, tp, risk_usd, rr)
            if res is not None or w >= lo_all.size:
                break
            w *= 4
        if res is not None:
            status, pnl, j = res
            j = i + 1 + j
            exit_time = times.iloc[j]
            busy = j
        else:
            status, exit_time, busy = "OPEN", None, n
            move = (c[-1] - e) if buy else (e - c[-1])
            pnl = risk_usd * move / risk
        out.append({"name": name, "side": s["side"], "time": s["time"], "entry": e,
                    "sl": sl, "tp": tp, "status": status, "exit": exit_time,
                    "pnl": pnl, "fresh": i == n - 1,
                    "ht_up": True if flags is None else bool(flags["ht"][i])})
    return out


def month_stats(df):
    """لكل شهر من السنة: تغير السعر % ومؤشر الاتجاهية ER (0 = عرضي تمامًا، 1 = اتجاه نظيف)."""
    d = df[df["time"].dt.year == _NOW.year]
    out = {}
    for m, g in d.groupby(d["time"].dt.month):
        c, o = g["close"].values, g["open"].values
        path = float(np.abs(np.diff(c)).sum())
        out[int(m)] = (float((c[-1] / o[0] - 1) * 100), abs(c[-1] - c[0]) / path if path > 0 else 0.0)
    return out


@st.cache_data(ttl=600, show_spinner=False)
def compute(interval, mins, atr_sl, rr, allow_sell, ht_amp, names,
            adx_on, adx_min, ma_on, conf_on, vol_on, vol_mult, trail_on, trail_x, don_n, coins):
    """يحسب كل الاستراتيجيات للعملات المختارة بالتوازي. النتيجة تُخزَّن 10 دقائق."""
    opts = {"adx_on": adx_on, "adx_min": adx_min, "ma_on": ma_on, "vol_on": vol_on,
            "vol_mult": vol_mult, "trail_on": trail_on, "trail_x": trail_x}

    def work(item):
        name, sym = item
        try:
            df = load_symbol(sym, interval, mins)
            atr = atr_sma(df, ATR_LEN)
            vavg = df["vol"].rolling(20).mean().values
            flags = {"ht": halftrend_dir(df, ht_amp) == 0,
                     "adx": adx_wilder(df),
                     "sma": df["close"].rolling(200).mean().values,
                     "volr": df["vol"].values / vavg}
            res = {}
            for sname in names:
                fn = STRATEGIES[sname][0]
                tr = simulate(df, fn(df, sym, don_n, conf_on), atr, atr_sl, rr, RISK_USD,
                              allow_sell, name, None, flags, opts)
                for t in tr:
                    t["strat"] = sname
                res[sname] = tr
            return name, res, df["time"].iloc[-1], None, month_stats(df)
        except Exception as e:  # noqa: BLE001
            return name, {}, None, str(e)[:120], {}

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(work, [(k, PAIRS[k]) for k in coins]))

    by_strategy = {k: [] for k in names}
    errors, last_candle, market = [], None, {}
    for name, res, t, err, mm in results:
        market[name] = mm
        for k, v in res.items():
            by_strategy[k] += v
        if err:
            errors.append((name, err))
        elif last_candle is None or t > last_candle:
            last_candle = t
    if "Bitcoin" not in market:  # BTC مرجع لحالة السوق فقط (لا تُفتح عليه صفقات)
        try:
            market["Bitcoin"] = month_stats(load_symbol("BTCUSDT", interval, mins))
        except Exception:  # noqa: BLE001
            pass
    return by_strategy, errors, last_candle, market


# ───────────────────── العرض ─────────────────────
def money(v):
    if abs(v) < 0.005:
        return "$0.00"
    return f"{'+' if v > 0 else '-'}${abs(v):,.2f}"


def cls(v):
    return "pos" if v > 0.005 else "neg-t" if v < -0.005 else "zero"


def summarize(trades, now):
    T = pd.DataFrame(trades)
    r = {"T": T, "realized": 0.0, "floating": 0.0, "wins": 0, "losses": 0,
         "monthly": {m: 0.0 for m in range(1, now.month + 1)}}
    if T.empty:
        return r
    closed = T[T["status"] != "OPEN"]
    closed = closed[closed["exit"].dt.year == now.year]
    r["realized"] = float(closed["pnl"].sum())
    r["wins"] = int((closed["status"] == "TP").sum())
    r["losses"] = int((closed["status"] == "SL").sum())
    r["floating"] = float(T[T["status"] == "OPEN"]["pnl"].sum())
    for m, v in closed.groupby(closed["exit"].dt.month)["pnl"].sum().items():
        r["monthly"][int(m)] = float(v)
    r["monthly"][now.month] += r["floating"]  # العائمة تُحسب في الشهر الحالي
    return r


MIN_N = 20  # أقل عدد صفقات لإصدار حكم
DOW = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]


def verdict(n, net, net1, net2):
    if n < MIN_N:
        return "⚪", "عيّنة صغيرة"
    if net < 0 and net1 < 0 and net2 < 0:
        return "🚫", "استغنِ"
    if net < 0:
        return "⚠️", "راقب"
    return "✅", "أبقِ"


def group_rows(cl, key):
    rows = []
    for k, g in cl.groupby(key):
        w, l = int((g["status"] == "TP").sum()), int((g["status"] == "SL").sum())
        net = float(g["pnl"].sum())
        n1 = float(g[g["half"] == 1]["pnl"].sum())
        n2 = float(g[g["half"] == 2]["pnl"].sum())
        icon, label = verdict(len(g), net, n1, n2)
        rows.append({"key": str(k), "n": len(g), "wr": w / (w + l) * 100 if (w + l) else 0.0,
                     "net": net, "n1": n1, "n2": n2, "icon": icon, "label": label})
    rows.sort(key=lambda r: r["net"])
    return rows


def render_analysis(T, now, rr):
    st.markdown("## 🧹 العمليات التي يجب الاستغناء عنها")
    if T.empty:
        st.markdown('<div class="info">لا توجد صفقات كافية للتحليل.</div>', unsafe_allow_html=True)
        return
    cl = T[T["status"] != "OPEN"]
    cl = cl[cl["exit"].dt.year == now.year].copy()
    if cl.empty:
        st.markdown('<div class="info">لا توجد صفقات مغلقة بعد.</div>', unsafe_allow_html=True)
        return
    mid = cl["exit"].sort_values().iloc[len(cl) // 2]
    cl["half"] = np.where(cl["exit"] <= mid, 1, 2)
    hb = (cl["time"].dt.hour // 4) * 4
    dims = {
        "العملات": cl["name"],
        "ساعات الدخول (UTC)": hb.map(lambda x: f"{x:02d}:00–{(x + 4) % 24:02d}:00"),
        "أيام الأسبوع": cl["time"].dt.dayofweek.map(lambda x: DOW[x]),
        "الجهة": cl["side"].map({"BUY": "شراء", "SELL": "بيع"}),
    }
    n_all, net_all = len(cl), float(cl["pnl"].sum())
    n1_all = float(cl[cl["half"] == 1]["pnl"].sum())
    n2_all = float(cl[cl["half"] == 2]["pnl"].sum())
    icon, label = verdict(n_all, net_all, n1_all, n2_all)
    be_wr = 100 / (1 + rr)
    st.markdown(
        f'<div class="mrow"><span>{icon} الاستراتيجية بأكملها: <b>{label}</b><br>'
        f'<small>{n_all} صفقة — نقطة التعادل لنسبة النجاح {be_wr:.1f}% — '
        f'النصف الأول {money(n1_all)} / النصف الثاني {money(n2_all)}</small></span>'
        f'<b class="{cls(net_all)}">{money(net_all)}</b></div>', unsafe_allow_html=True)
    st.caption(f"الحكم 🚫 يتطلب {MIN_N} صفقة على الأقل وخسارة في **نصفي** السنة معًا. "
               "هذا تحليل على نفس البيانات، فقد يكون الاستغناء عنها صدفة؛ لا تعتمد عليه وحده.")

    all_rows = {t: group_rows(cl, k) for t, k in dims.items()}
    summary = ""
    for title, rows in all_rows.items():
        drop = [r for r in rows if r["icon"] == "🚫"]
        saving = -sum(r["net"] for r in drop)
        names = "، ".join(r["key"] for r in drop) or "لا شيء"
        extra = f' <small>(توفير {money(saving)})</small>' if drop else ""
        summary += f'<div class="mrow"><span>{title}</span><span>🚫 {names}{extra}</span></div>'
    st.markdown("**ملخص ما يُنصح بالاستغناء عنه:**", unsafe_allow_html=True)
    st.markdown(summary, unsafe_allow_html=True)

    for title, rows in all_rows.items():
        with st.expander(f"تفصيل: {title}"):
            html = "".join(
                f'<div class="mrow"><span>{r["icon"]} {r["key"]} — <b>{r["label"]}</b><br>'
                f'<small>{r["n"]} صفقة — نجاح {r["wr"]:.1f}% — '
                f'نصف 1: {money(r["n1"])} / نصف 2: {money(r["n2"])}</small></span>'
                f'<b class="{cls(r["net"])}">{money(r["net"])}</b></div>' for r in rows)
            st.markdown(html, unsafe_allow_html=True)


def max_concurrent(g, step):
    ev = [(t + step, 1) for t in g["time"]] + [(x, -1) for x in g["exit"]]
    ev.sort(key=lambda z: (z[0], z[1]))  # الإغلاق قبل الفتح عند التساوي
    cur = best = 0
    for _, d in ev:
        cur += d
        best = max(best, cur)
    return best


def render_diagnosis(T, now, mins, rr, monthly, market):
    st.markdown("## 🔍 تشخيص الأشهر الخاسرة")
    cl = T[T["status"] != "OPEN"] if not T.empty else T
    if cl.empty:
        st.markdown('<div class="info">لا توجد صفقات مغلقة للتشخيص.</div>', unsafe_allow_html=True)
        return
    cl = cl[cl["exit"].dt.year == now.year].copy()
    cl["m"] = cl["exit"].dt.month
    step, be_wr = pd.Timedelta(minutes=mins), 100 / (1 + rr)
    ref = market.get("Bitcoin") or (next((v for v in market.values() if v), {}))
    ers = {m: ref[m][1] for m in monthly if m in ref}
    lo = np.percentile(list(ers.values()), 33) if ers else None
    hi = np.percentile(list(ers.values()), 67) if ers else None

    def regime(m):
        if m not in ers:
            return "—"
        return "↔ عرضي" if ers[m] <= lo else "📈 اتجاهي" if ers[m] >= hi else "• متوسط"

    # نظرة عامة: كل الأشهر جنبًا إلى جنب
    rows = ""
    for m, v in monthly.items():
        btc = f'{ref[m][0]:+.1f}%' if m in ref else "—"
        rows += (f'<div class="mrow"><span>{AR_MONTHS[m - 1]}<br><small>BTC {btc} — {regime(m)}</small></span>'
                 f'<b class="{cls(v)}">{money(v)}</b></div>')
    st.markdown("**مقارنة كل الأشهر مع حالة السوق:**")
    st.markdown(rows, unsafe_allow_html=True)

    win_er = [ers[m] for m, v in monthly.items() if v > 0 and m in ers]
    lose_er = [ers[m] for m, v in monthly.items() if v < 0 and m in ers]
    if win_er and lose_er:
        a, b = float(np.mean(win_er)), float(np.mean(lose_er))
        msg = ("الأشهر الخاسرة أكثر عرضية من الرابحة، وهذا يدعم فرضية الاختراقات الكاذبة."
               if b < a * 0.85 else "لا يظهر ارتباط واضح بين خسارة الشهر وكونه عرضيًا.")
        st.caption(f"متوسط مؤشر الاتجاهية: الرابحة {a:.3f} مقابل الخاسرة {b:.3f}. {msg} "
                   "العيّنة صغيرة (بضعة أشهر)، فاعتبرها مؤشرًا لا دليلًا.")

    for m, v in monthly.items():
        if v >= 0:
            continue
        g = cl[cl["m"] == m]
        with st.expander(f"{AR_MONTHS[m - 1]} — {money(v)}"):
            if g.empty:
                st.markdown('<div class="info">الخسارة عائمة (صفقات ما زالت مفتوحة)، لا صفقات مغلقة بعد.</div>',
                            unsafe_allow_html=True)
                continue
            n = len(g)
            w, l = int((g["status"] == "TP").sum()), int((g["status"] == "SL").sum())
            wr = w / (w + l) * 100 if (w + l) else 0.0
            mc = max_concurrent(g, step)
            day = g.groupby(g["exit"].dt.date)["pnl"].sum()
            wd, wd_val = day.idxmin(), float(day.min())
            tot_loss = -float(g[g["pnl"] < 0]["pnl"].sum())
            share = (-wd_val / tot_loss) if tot_loss > 0 and wd_val < 0 else 0.0
            coins = g.groupby("name")["pnl"].sum().sort_values()
            worst = "، ".join(f"{k} ({money(x)})" for k, x in coins.head(3).items() if x < 0) or "—"

            info = [("الصفقات المغلقة", f"{n} (رابحة {w} / خاسرة {l})"),
                    ("نسبة النجاح", f"{wr:.1f}% (نقطة التعادل {be_wr:.1f}%)"),
                    ("أقصى صفقات مفتوحة معًا", str(mc)),
                    ("أسوأ يوم", f"{wd} ({money(wd_val)})"),
                    ("أكثر العملات خسارة", worst)]
            if m in ref:
                info.append(("BTC خلال الشهر", f"{ref[m][0]:+.1f}% — {regime(m)}"))
            st.markdown("".join(f'<div class="mrow"><span>{a}</span><b>{b}</b></div>' for a, b in info),
                        unsafe_allow_html=True)

            causes = []
            if n >= 10 and wr < be_wr:
                causes.append(f"نسبة النجاح {wr:.1f}% أقل من نقطة التعادل {be_wr:.1f}%.")
            if m in ers and ers[m] <= lo:
                causes.append("السوق كان عرضيًا (مؤشر الاتجاهية منخفض)، وهذا يناسب الاختراقات الكاذبة.")
            if m in ref and ref[m][0] <= -5:
                causes.append(f"BTC هبط {abs(ref[m][0]):.1f}% خلال الشهر.")
            if mc >= 5:
                causes.append(f"تداخلت {mc} صفقات معًا، فالعملات تتحرك معًا وتتضاعف الخسارة.")
            if share >= 0.3:
                causes.append(f"{share * 100:.0f}% من إجمالي الخسائر وقعت في يوم واحد ({wd}).")
            if not causes:
                causes.append("لا يظهر مؤشر واضح؛ الأرجح تذبذب عادي أو سلسلة خسائر متتالية.")
            st.markdown("**مؤشرات السبب (من بياناتك):**")
            st.markdown("".join(f"- {c}\n" for c in causes))


def scale_trades(trades, notional, amount):
    """النتائج الأساسية محسوبة بمخاطرة RISK_USD لكل صفقة (وحدات R).
    notional=False: المبلغ = المخاطرة (الخسارة عند الوقف = المبلغ).
    notional=True : المبلغ = رأس المال المستثمر، فالخسارة عند الوقف = المبلغ × مسافة الوقف %."""
    out = []
    for t in trades:
        r = t["pnl"] / RISK_USD
        k = amount * abs(t["entry"] - t["sl"]) / t["entry"] if notional else amount
        out.append({**t, "pnl": r * k})
    return out


def render_sizing(base_trades, now, mins):
    st.markdown("## 📐 صافي الربح حسب المبلغ المستثمر في كل صفقة")
    T = pd.DataFrame(base_trades)
    c = T[T["status"] != "OPEN"] if not T.empty else T
    c = c[c["exit"].dt.year == now.year] if not c.empty else c
    if c.empty:
        st.markdown('<div class="info">لا توجد صفقات مغلقة بعد.</div>', unsafe_allow_html=True)
        return
    r = c["pnl"] / RISK_USD                                    # نتيجة كل صفقة بوحدات R
    pct = (c["entry"] - c["sl"]).abs() / c["entry"]            # مسافة الوقف %
    fee = 0.002                                                # رسوم تقريبية: 0.1% دخول + 0.1% خروج
    n_tr = len(c)
    mc = max_concurrent(c, pd.Timedelta(minutes=mins))
    avg_pct = float(pct.mean())

    rows = ""
    for a in [10, 20, 50, 100]:
        net = float((r * pct).sum()) * a
        fees = n_tr * a * fee
        rows += (f'<div class="mrow"><span><b>${a} في كل صفقة</b><br>'
                 f'<small>{n_tr} صفقة — رسوم تقريبية ${fees:,.0f} — الصافي بعد الرسوم {money(net - fees)} — '
                 f'رأس المال اللازم لأقصى تزامن ({mc}): ${a * mc:,}</small></span>'
                 f'<b class="{cls(net)}">{money(net)}</b></div>')
    st.markdown(rows, unsafe_allow_html=True)
    st.caption(f"الأرقام الكبيرة = قبل الرسوم. متوسط مسافة الوقف {avg_pct * 100:.2f}%. "
               "للصفقات المغلقة بعد الفلاتر الحالية.")


def apply_dir(trades, ht_on):
    """HalfTrend: شراء فقط إذا كان صاعدًا، وبيع فقط إذا كان هابطًا."""
    if not ht_on:
        return trades
    return [t for t in trades
            if (t["side"] == "BUY" and t["ht_up"]) or (t["side"] == "SELL" and not t["ht_up"])]


def apply_max_per_coin(trades, n):
    """الحد الأقصى لعدد الصفقات المفتوحة معًا لكل عملة. الإشارة التي تأتي والعدد ممتلئ تُتجاهل.
    n = 0: بلا حد. n = 1: صفقة واحدة فقط لكل عملة في كل وقت."""
    if n <= 0 or not trades:
        return trades
    import heapq
    by_coin = {}
    for t in sorted(trades, key=lambda t: t["time"]):
        by_coin.setdefault(t["name"], []).append(t)
    taken = []
    for lst in by_coin.values():
        exits, forever = [], 0  # أوقات إغلاق الصفقات المقبولة / عدد التي ما زالت مفتوحة
        for t in lst:
            while exits and exits[0] <= t["time"]:
                heapq.heappop(exits)
            if forever + len(exits) >= n:
                continue
            taken.append(t)
            if t["status"] == "OPEN":
                forever += 1
            else:
                heapq.heappush(exits, t["exit"])
    taken.sort(key=lambda t: t["time"])
    return taken


def halves(trades, now):
    """نتائج نصفي السنة (يناير–يونيو / يوليو–ديسمبر) للصفقات المغلقة."""
    T = pd.DataFrame(trades)
    r = {"n": 0, "w": 0, "l": 0, "h1": 0.0, "h2": 0.0, "n1": 0, "n2": 0}
    if T.empty:
        return r
    c = T[T["status"] != "OPEN"]
    c = c[c["exit"].dt.year == now.year]
    for half, mask in ((1, c["exit"].dt.month <= 6), (2, c["exit"].dt.month > 6)):
        g = c[mask]
        r[f"h{half}"] = float(g["pnl"].sum())
        r[f"n{half}"] = len(g)
    r["n"] = len(c)
    r["w"], r["l"] = int((c["status"] == "TP").sum()), int((c["status"] == "SL").sum())
    return r


def render_filters(raw, now):
    st.markdown("## ⚖️ فلتر HalfTrend: معه وبدونه")
    base, h = halves(raw, now), halves(apply_dir(raw, True), now)
    rows = ""
    for label, x in (("بدون فلتر", base), ("HalfTrend", h)):
        wr = x["w"] / (x["w"] + x["l"]) * 100 if (x["w"] + x["l"]) else 0.0
        badge = ""
        if x is h:
            checks = []
            if base["n1"]:
                checks.append(h["h1"] > base["h1"])
            if base["n2"]:
                checks.append(h["h2"] > base["h2"])
            badge = ("✅ تحسّن في النصفين" if checks and all(checks) else
                     "❌ لم يتحسّن" if not any(checks) else "⚠️ تحسّن في نصف واحد")
        rows += (f'<div class="mrow"><span><b>{label}</b> {badge}<br>'
                 f'<small>{x["n"]} صفقة — نجاح {wr:.1f}% — يناير–يونيو {money(x["h1"])} / '
                 f'يوليو–ديسمبر {money(x["h2"])}</small></span>'
                 f'<b class="{cls(x["h1"] + x["h2"])}">{money(x["h1"] + x["h2"])}</b></div>')
    st.markdown(rows, unsafe_allow_html=True)
    st.caption("اعتمد الفلتر فقط إذا ظهرت ✅ في النصفين معًا. الفلتر يقلّل عدد الصفقات، فقد يحذف الرابحة مع الخاسرة.")


def render_compare(by_strategy, now):
    st.markdown("## 🧪 مقارنة الاستراتيجيات المفعّلة")
    rows = ""
    for k, tr in by_strategy.items():
        S = summarize(apply_max_per_coin(apply_dir(scale_trades(tr, SIZE_NOTIONAL, TRADE_USD), HT_ON), MAX_PER_COIN), now)
        tot, cnt = S["realized"] + S["floating"], S["wins"] + S["losses"]
        wr = S["wins"] / cnt * 100 if cnt else 0.0
        rows += (f'<div class="mrow"><span><b>{k}</b><br><small>{cnt} صفقة مغلقة — نجاح {wr:.1f}% — '
                 f'محققة {money(S["realized"])} / عائمة {money(S["floating"])}</small></span>'
                 f'<b class="{cls(tot)}">{money(tot)}</b></div>')
    st.markdown(rows, unsafe_allow_html=True)
    st.caption("الإجمالي أعلاه يدمج الاستراتيجيات المفعّلة مع إزالة الصفقات المتطابقة (نفس العملة والوقت).")


def render(interval, strategy, by_strategy, errors, last_candle, market):
    now = datetime.now(timezone.utc)
    mins = TIMEFRAMES[interval][1]

    seen, raw_base = set(), []
    for _tr in by_strategy.values():  # دمج الاستراتيجيات المفعّلة وإزالة التكرار (نفس العملة/الوقت/الجهة)
        for t in _tr:
            key = (t["name"], t["time"], t["side"])
            if key not in seen:
                seen.add(key)
                raw_base.append(t)
    raw = scale_trades(raw_base, SIZE_NOTIONAL, TRADE_USD)
    trades = apply_max_per_coin(apply_dir(raw, HT_ON), MAX_PER_COIN)
    S = summarize(trades, now)
    size_txt = (f"رأس مال ${TRADE_USD:,.0f} لكل صفقة" if SIZE_NOTIONAL
                else f"مخاطرة ${TRADE_USD:,.0f} لكل صفقة")
    T, monthly = S["T"], S["monthly"]
    wins, losses = S["wins"], S["losses"]
    total = S["realized"] + S["floating"]
    cnt = wins + losses
    rate = (wins / cnt * 100) if cnt else 0.0
    opens = int((T["status"] == "OPEN").sum()) if not T.empty else 0

    st.markdown(
        f"""
<div class="month-card {'neg' if total < 0 else ''}">
  <div class="t">📅 {strategy} — أداء سنة {now.year} — فريم {interval}<br><small>{size_txt}</small></div>
  <div class="big {cls(total)}"><span class="num">{money(total)}</span></div>
  <div class="stats">✅ رابحة: {wins} &nbsp;|&nbsp; ❌ خاسرة: {losses} &nbsp;|&nbsp;
    🎯 النسبة: <span class="num">{rate:.1f}%</span></div>
  <div class="sub">محققة: <span class="num">{money(S['realized'])}</span> &nbsp;|&nbsp;
    عائمة: <span class="num">{money(S['floating'])}</span> &nbsp;|&nbsp; 🔓 مفتوحة: {opens}</div>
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

    st.markdown("## 🚨 التوصيات الحالية")
    if last_candle is not None:
        st.caption(f"آخر شمعة مغلقة: {last_candle.strftime('%Y-%m-%d %H:%M')} UTC")

    fresh = T[T["fresh"]] if not T.empty else T
    if fresh is None or fresh.empty:
        st.markdown('<div class="info">لا توجد توصيات حالياً.</div>', unsafe_allow_html=True)
    else:
        for _, r in fresh.iterrows():
            buy = r["side"] == "BUY"
            pos = TRADE_USD if SIZE_NOTIONAL else TRADE_USD * r["entry"] / abs(r["entry"] - r["sl"])
            st.markdown(
                f"""
<div class="rec {'' if buy else 'sell'}">
  {'🟢 شراء' if buy else '🔴 بيع'} <b>{r['name']}</b> — {interval}<br>
  الدخول: <span class="num">{r['entry']:.6g}</span><br>
  وقف الخسارة: <span class="num">{r['sl']:.6g}</span><br>
  الهدف: <span class="num">{r['tp']:.6g}</span><br>
  💵 المبلغ المقترح للشراء: <span class="num">${pos:,.2f}</span>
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

    render_compare(by_strategy, now)
    render_sizing(raw_base, now, mins)
    render_filters(raw, now)
    render_analysis(T, now, RR)
    render_diagnosis(T, now, mins, RR, monthly, market)


tf = st.radio("الفريم", list(TIMEFRAMES), index=list(TIMEFRAMES).index("1h"),
              format_func=lambda k: TIMEFRAMES[k][0], horizontal=True, label_visibility="collapsed")
strategy = SELECTED[0] if len(SELECTED) == 1 else f"{len(SELECTED)} استراتيجيات"
for _k in SELECTED:
    st.caption(f"{_k}: " + STRATEGIES[_k][1].format(n=DON_N))
st.caption("ممنوع الدخول يومي الاثنين والسبت (UTC).")
if MAX_PER_COIN > 0:
    st.caption(f"🔒 لكل عملة: لا تُفتح صفقة جديدة إذا كان عدد المفتوحة {MAX_PER_COIN}، حتى تُغلق واحدة.")

with st.spinner("جاري جلب البيانات... (أول تشغيل قد يستغرق دقيقة، وبعدها يصبح سريعًا)"):
    by_strategy, errors, last_candle, market = compute(
        tf, TIMEFRAMES[tf][1], ATR_SL, RR, ALLOW_SELL, HT_AMP, SELECTED,
        ADX_ON, ADX_MIN, MA_ON, CONF_ON, VOL_ON, VOL_MULT, TRAIL_ON, TRAIL_X, DON_N, COINS)

render(tf, strategy, by_strategy, errors, last_candle, market)
