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
BLOCKED_WEEKDAYS = {0, 5}  # منع الدخول يوم الاثنين (0) والسبت (5) بتوقيت UTC
ONE_TRADE_PER_COIN = False  # False = دخول كل الإشارات حتى لو كانت صفقة سابقة مفتوحة

_NOW = datetime.now(timezone.utc)
HISTORY_DAYS = (_NOW - datetime(_NOW.year, 1, 1, tzinfo=timezone.utc)).days + 16  # من 1 يناير + إحماء

TIMEFRAMES = {
    "5m": ("⏱ 5 دقائق", 5), "15m": ("⏱ 15 دقيقة", 15), "30m": ("⏱ 30 دقيقة", 30),
    "1h": ("⏱ 1 ساعة", 60), "4h": ("⏱ 4 ساعات", 240),
}

# العملات الحلال المعتمدة (13 عملة بعد حذف الخاسرة) — أضف أو احذف من هنا فقط
PAIRS = {
    "Bitcoin": "BTCUSDT", "Ethereum": "ETHUSDT", "Solana": "SOLUSDT", "Avalanche": "AVAXUSDT",
    "Chainlink": "LINKUSDT", "NEAR": "NEARUSDT", "VeChain": "VETUSDT", "Hedera": "HBARUSDT",
    "Arbitrum": "ARBUSDT", "The Graph": "GRTUSDT", "Celestia": "TIAUSDT", "Injective": "INJUSDT",
    "Sei": "SEIUSDT",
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


ATR_SL = setting("ATR SL:", "atr_sl", 9.0, min_value=0.1, max_value=10.0, step=0.1, format="%.2f")
RR = setting("R : R :", "rr", 6.8, min_value=0.1, max_value=10.0, step=0.1, format="%.2f")
ALLOW_SELL = setting_bool("تفعيل صفقات SELL (بيع على المكشوف)", "allow_sell", False)
HT_ON = setting_bool("فلتر HalfTrend: شراء فقط إذا كان HalfTrend صاعدًا", "ht_on", True)
HT_AMP = int(setting("Amplitude لـ HalfTrend:", "ht_amp", 2, min_value=1, max_value=50, step=1))
LR_LEN = int(setting("قناة الانحدار الخطي — الطول (عدد الشموع):", "lr_len", 100,
                     min_value=10, max_value=1000, step=10))
LR_MULT = setting("قناة الانحدار الخطي — مضاعف الانحراف المعياري:", "lr_mult", 2.0,
                  min_value=0.5, max_value=5.0, step=0.1, format="%.1f")
LR_CAP = setting_bool("قناة الانحدار الخطي: منع الشراء فوق الحد العلوي للقناة", "lr_cap", False)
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


def load_symbol(symbol, interval, mins):
    """يحمّل الشموع من 1 يناير. يحفظها على القرص ويجلب فقط الجديد في المرات التالية."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, f"{symbol}_{interval}_{_NOW.year}_v3.pkl")  # v3: يتضمن الحجم وحجم الشراء العدواني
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
    return df[["time", "open", "high", "low", "close", "vol", "tb"]]


# ───────────────────── مؤشرات مساعدة ─────────────────────
def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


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


def linreg_flags(df, length, mult, cap):
    """قناة الانحدار الخطي (Linear Regression Channel) محسوبة متحركة على الإغلاق.
    الخط الأوسط = قيمة الانحدار الخطي عند الشمعة الحالية، والحدّان = ± mult × الانحراف المعياري للبواقي.
    شراء: ميل القناة صاعد والإغلاق فوق الخط الأوسط (وإن فُعّل cap: وليس فوق الحد العلوي).
    بيع: العكس."""
    y = df["close"].values.astype(float)
    n, L = len(y), int(length)
    none = np.zeros(n, bool)
    if L < 5 or n <= L:
        return none, none.copy()
    x = np.arange(L, dtype=float)
    sxy = np.full(n, np.nan)
    sxy[L - 1:] = np.convolve(y, x[::-1], mode="valid")  # Σ k·y لكل نافذة
    s = pd.Series(y)
    mean_y = s.rolling(L).mean().values
    var_y = (s ** 2).rolling(L).mean().values - mean_y ** 2
    mean_x, var_x = (L - 1) / 2, (L * L - 1) / 12
    slope = (sxy / L - mean_x * mean_y) / var_x
    mid = mean_y + slope * mean_x
    std = np.sqrt(np.maximum(var_y - slope ** 2 * var_x, 0.0))
    upper, lower = mid + mult * std, mid - mult * std
    with np.errstate(invalid="ignore"):
        buy = (slope > 0) & (y > mid)
        sell = (slope < 0) & (y < mid)
        if cap:
            buy &= y <= upper
            sell &= y >= lower
    return buy, sell


def atr_sma(df, n):
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"],
                    (df["high"] - pc).abs(),
                    (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean().bfill()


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


# ───────────────────── الاستراتيجيات ─────────────────────
def strat_donchian(df, n=20):
    c = df["close"]
    hh = df["high"].rolling(n).max().shift(1)
    ll = df["low"].rolling(n).min().shift(1)
    buy = (c > hh) & (c.shift(1) <= hh.shift(1))
    sell = (c < ll) & (c.shift(1) >= ll.shift(1))
    return to_signals(df, buy, sell)


STRATEGIES = {
    "Donchian Breakout 20": (strat_donchian,
                             "شراء عند إغلاق فوق أعلى قمة لآخر 20 شمعة (اختراق)، وبيع عند الإغلاق تحت أدنى قاع."),
}


# ───────────────────── المحاكاة ─────────────────────
def _first(arr):
    return int(arr[0]) if arr.size else None


def resolve(lo, hi, buy, sl, tp, risk_usd, rr):
    """يحدد نتيجة الصفقة داخل نافذة الشموع (lo, hi). يعيد (الحالة, الربح, الفهرس) أو None إن لم تُحسم."""
    js = _first(np.flatnonzero(lo <= sl) if buy else np.flatnonzero(hi >= sl))
    jt = _first(np.flatnonzero(hi >= tp) if buy else np.flatnonzero(lo <= tp))
    if js is not None or jt is not None:
        win = jt is not None and (js is None or jt < js)  # عند التزامن نعتبرها خسارة
        return ("TP", risk_usd * rr, jt) if win else ("SL", -risk_usd, js)
    return None


def simulate(df, sigs, atr, sl_mult, rr, risk_usd, allow_sell, name, trend=None, flags=None, strat=""):
    """مخاطرة ثابتة risk_usd لكل صفقة. الوقف = ATR × sl_mult والهدف = المخاطرة × rr."""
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
        risk = atr.iloc[i] * sl_mult
        if not np.isfinite(risk) or risk <= 0:
            continue
        buy = s["side"] == "BUY"
        sl = e - risk if buy else e + risk
        tp = e + risk * rr if buy else e - risk * rr
        lo_all, hi_all = l[i + 1:], h[i + 1:]
        w, res = 1500, None
        while True:  # نافذة بحث تتسع تدريجيًا (أسرع بكثير على الفريمات الصغيرة)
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
        lr_ok = True if flags is None else bool(flags["lr_buy" if buy else "lr_sell"][i])
        out.append({"name": name, "strat": strat, "side": s["side"], "time": s["time"], "entry": e,
                    "sl": sl, "tp": tp, "status": status, "exit": exit_time,
                    "pnl": pnl, "fresh": i == n - 1,
                    "ht_up": True if flags is None else bool(flags["ht"][i]),
                    "lr_ok": lr_ok})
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
def compute(interval, mins, atr_sl, rr, allow_sell, ht_amp, lr_len, lr_mult, lr_cap, names):
    """يحسب كل الاستراتيجيات لكل العملات بالتوازي. النتيجة تُخزَّن 10 دقائق."""
    def work(item):
        name, sym = item
        try:
            df = load_symbol(sym, interval, mins)
            atr = atr_sma(df, ATR_LEN)
            lb, ls = linreg_flags(df, lr_len, lr_mult, lr_cap)
            flags = {"ht": halftrend_dir(df, ht_amp) == 0, "lr_buy": lb, "lr_sell": ls}
            res = {}
            for sname, (fn, _) in STRATEGIES.items():
                res[sname] = simulate(df, fn(df), atr, atr_sl, rr, RISK_USD, allow_sell, name,
                                      None, flags, sname)
            return name, res, df["time"].iloc[-1], None, month_stats(df)
        except Exception as e:  # noqa: BLE001
            return name, {}, None, str(e)[:120], {}

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(work, PAIRS.items()))

    by_strategy = {k: [] for k in STRATEGIES}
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
        with st.expander(f"تفصيل: {title