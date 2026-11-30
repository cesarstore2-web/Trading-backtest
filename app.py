import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import import os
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

PAIRS = {
    "Bitcoin": "BTCUSDT", "Ethereum": "ETHUSDT", "Solana": "SOLUSDT",
    "NEAR": "NEARUSDT", "Injective": "INJUSDT", "Celestia": "TIAUSDT",
    "Arbitrum": "ARBUSDT", "Chainlink": "LINKUSDT", "Cardano": "ADAUSDT",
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


ATR_SL = setting("ATR SL:", "atr_sl", 2.8, min_value=0.1, max_value=10.0, step=0.1, format="%.2f")
RR = setting("R : R :", "rr", 5.9, min_value=0.1, max_value=10.0, step=0.1, format="%.2f")
ALLOW_SELL = setting_bool("تفعيل صفقات SELL (بيع على المكشوف)", "allow_sell", False)
TREND_FILTER = setting_bool("تفعيل فلتر الاتجاه (شراء فوق EMA فقط، وبيع تحتها)", "trend_filter", True)
TREND_EMA = int(setting("طول EMA لفلتر الاتجاه:", "trend_ema", 200, min_value=5, max_value=1000, step=5))
BE_ON = setting_bool("تفعيل Breakeven (نقل الوقف إلى سعر الدخول)", "be_on", True)
BE_R = setting("تفعيل Breakeven عند ربح (R):", "be_r", 1.3, min_value=0.1, max_value=10.0, step=0.1, format="%.1f")
BE_TRIGGER = BE_R if BE_ON else 0.0
SIZE_NOTIONAL = setting_bool("المبلغ = رأس المال المستثمر في الصفقة (بدل المخاطرة عند الوقف)", "size_notional", True)
TRADE_USD = float(setting("المبلغ لكل صفقة ($):", "trade_usd", 100.0, min_value=1.0, max_value=100000.0, step=10.0))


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


# ───────────────────── الاستراتيجيات (كل واحدة مستقلة) ─────────────────────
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


def resolve(lo, hi, buy, e, sl, tp, trig, risk_usd, rr):
    """يحدد نتيجة الصفقة داخل نافذة الشموع (lo, hi). يعيد (الحالة, الربح, الفهرس) أو None إن لم تُحسم."""
    js = _first(np.flatnonzero(lo <= sl) if buy else np.flatnonzero(hi >= sl))
    jt = _first(np.flatnonzero(hi >= tp) if buy else np.flatnonzero(lo <= tp))
    jb = None
    if trig is not None:
        jb = _first(np.flatnonzero(hi >= trig) if buy else np.flatnonzero(lo <= trig))
    if jb is not None and (js is None or jb < js):
        nl, nh = lo[jb + 1:], hi[jb + 1:]
        jbe = _first(np.flatnonzero(nl <= e) if buy else np.flatnonzero(nh >= e))
        jbe = jbe + jb + 1 if jbe is not None else None
        if jt is not None and (jbe is None or jt < jbe):
            return "TP", risk_usd * rr, jt
        if jbe is not None:
            return "BE", 0.0, jbe
        return None
    if js is not None or jt is not None:
        win = jt is not None and (js is None or jt < js)  # عند التزامن نعتبرها خسارة
        return ("TP", risk_usd * rr, jt) if win else ("SL", -risk_usd, js)
    return None


def simulate(df, sigs, atr, sl_mult, rr, risk_usd, allow_sell, name, trend=None, be_r=0.0):
    """مخاطرة ثابتة risk_usd لكل صفقة.
    be_r > 0: عند بلوغ السعر ربح be_r×R يُنقل الوقف إلى سعر الدخول (من الشمعة التالية)،
    فإن عاد السعر إليه تُغلق الصفقة بالتعادل (BE) بربح 0."""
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
        trig = None
        if be_r and be_r < rr:
            trig = e + risk * be_r if buy else e - risk * be_r
        lo_all, hi_all = l[i + 1:], h[i + 1:]
        w, res = 1500, None
        while True:  # نافذة بحث تتسع تدريجيًا (أسرع بكثير على الفريمات الصغيرة)
            res = resolve(lo_all[:w], hi_all[:w], buy, e, sl, tp, trig, risk_usd, rr)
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
                    "pnl": pnl, "fresh": i == n - 1})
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
            return name, res, df["time"].iloc[-1], None, month_stats(df)
        except Exception as e:  # noqa: BLE001
            return name, {}, None, str(e)[:120], {}

    with ThreadPoolExecutor(max_workers=6) as ex:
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
            be = int((g["status"] == "BE").sum())
            wr = w / (w + l) * 100 if (w + l) else 0.0
            mc = max_concurrent(g, step)
            day = g.groupby(g["exit"].dt.date)["pnl"].sum()
            wd, wd_val = day.idxmin(), float(day.min())
            tot_loss = -float(g[g["pnl"] < 0]["pnl"].sum())
            share = (-wd_val / tot_loss) if tot_loss > 0 and wd_val < 0 else 0.0
            coins = g.groupby("name")["pnl"].sum().sort_values()
            worst = "، ".join(f"{k} ({money(x)})" for k, x in coins.head(3).items() if x < 0) or "—"

            info = [("الصفقات المغلقة", f"{n} (رابحة {w} / خاسرة {l} / تعادل {be})"),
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
            if n and be / n >= 0.25:
                causes.append(f"{be} صفقة أُغلقت بالتعادل (Breakeven) فقلّلت الأرباح.")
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


def render(interval, strategy, by_strategy, errors, last_candle, market):
    now = datetime.now(timezone.utc)
    mins = TIMEFRAMES[interval][1]
    step = pd.Timedelta(minutes=mins)

    raw_base = by_strategy[strategy]
    raw = scale_trades(raw_base, SIZE_NOTIONAL, TRADE_USD)
    trades = raw
    S = summarize(trades, now)
    size_txt = (f"رأس مال ${TRADE_USD:,.0f} لكل صفقة" if SIZE_NOTIONAL
                else f"مخاطرة ${TRADE_USD:,.0f} لكل صفقة")
    T, monthly = S["T"], S["monthly"]
    wins, losses, be = S["wins"], S["losses"], S["be"]
    total = S["realized"] + S["floating"]
    cnt = wins + losses
    rate = (wins / cnt * 100) if cnt else 0.0
    be_txt = f" &nbsp;|&nbsp; ➖ تعادل: {be}" if be else ""

    st.markdown(
        f"""
<div class="month-card {'neg' if total < 0 else ''}">
  <div class="t">📅 {strategy} — أداء سنة {now.year} — فريم {interval}<br><small>{size_txt}</small></div>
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

    render_sizing(raw_base, now, mins)
    render_analysis(T, now, RR)
    render_diagnosis(T, now, TIMEFRAMES[interval][1], RR, monthly, market)


tf = st.radio("الفريم", list(TIMEFRAMES), index=list(TIMEFRAMES).index("1h"),
              format_func=lambda k: TIMEFRAMES[k][0], horizontal=True, label_visibility="collapsed")
strategy = "Donchian Breakout 20"
st.caption(STRATEGIES[strategy][1] + " — ممنوع الدخول يومي الاثنين والسبت (UTC).")

with st.spinner("جاري جلب البيانات... (أول تشغيل قد يستغرق دقيقة، وبعدها يصبح سريعًا)"):
    by_strategy, errors, last_candle, market = compute(
        tf, TIMEFRAMES[tf][1], ATR_SL, RR, ALLOW_SELL, TREND_FILTER, TREND_EMA, BE_TRIGGER)

render(tf, strategy, by_strategy, errors, last_candle, market)
, timezone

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

PAIRS = {
    "Bitcoin": "BTCUSDT", "Ethereum": "ETHUSDT", "Solana": "SOLUSDT",
    "NEAR": "NEARUSDT", "Sui": "SUIUSDT", "Injective": "INJUSDT",
    "Sei": "SEIUSDT", "Celestia": "TIAUSDT",
    "Arbitrum": "ARBUSDT", "Chainlink": "LINKUSDT", "Cardano": "ADAUSDT",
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


ATR_SL = setting("ATR SL:", "atr_sl", 2.8, min_value=0.1, max_value=10.0, step=0.1, format="%.2f")
RR = setting("R : R :", "rr", 5.9, min_value=0.1, max_value=10.0, step=0.1, format="%.2f")
ALLOW_SELL = setting_bool("تفعيل صفقات SELL (بيع على المكشوف)", "allow_sell", False)
TREND_FILTER = setting_bool("تفعيل فلتر الاتجاه (شراء فوق EMA فقط، وبيع تحتها)", "trend_filter", True)
TREND_EMA = int(setting("طول EMA لفلتر الاتجاه:", "trend_ema", 200, min_value=5, max_value=1000, step=5))
BE_ON = setting_bool("تفعيل Breakeven (نقل الوقف إلى سعر الدخول)", "be_on", True)
BE_R = setting("تفعيل Breakeven عند ربح (R):", "be_r", 1.3, min_value=0.1, max_value=10.0, step=0.1, format="%.1f")
BE_TRIGGER = BE_R if BE_ON else 0.0
ADX_ON = setting_bool("فلتر ADX: لا دخول إلا إذا كان الاتجاه قويًا (ADX ≥ الحد)", "adx_on", False)
ADX_MIN = float(setting("حد ADX الأدنى:", "adx_min", 25.0, min_value=5.0, max_value=60.0, step=1.0))
SIZE_NOTIONAL = setting_bool("المبلغ = رأس المال المستثمر في الصفقة (بدل المخاطرة عند الوقف)", "size_notional", True)
TRADE_USD = float(setting("المبلغ لكل صفقة ($):", "trade_usd", 100.0, min_value=1.0, max_value=100000.0, step=10.0))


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


def adx(df, n=14):
    """ADX (Wilder): قوة الاتجاه بغضّ النظر عن اتجاهه. أقل من 20 = سوق عرضي غالبًا."""
    h, l, c = df["high"], df["low"], df["close"]
    up, dn = h.diff(), -l.diff()
    plus = pd.Series(np.where((up > dn) & (up > 0), up, 0.0), index=df.index)
    minus = pd.Series(np.where((dn > up) & (dn > 0), dn, 0.0), index=df.index)
    pc = c.shift(1)
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    a = 1 / n
    atr = tr.ewm(alpha=a, adjust=False).mean()
    pdi = 100 * plus.ewm(alpha=a, adjust=False).mean() / atr
    mdi = 100 * minus.ewm(alpha=a, adjust=False).mean() / atr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return dx.ewm(alpha=a, adjust=False).mean()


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


# ───────────────────── الاستراتيجيات (كل واحدة مستقلة) ─────────────────────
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


def resolve(lo, hi, buy, e, sl, tp, trig, risk_usd, rr):
    """يحدد نتيجة الصفقة داخل نافذة الشموع (lo, hi). يعيد (الحالة, الربح, الفهرس) أو None إن لم تُحسم."""
    js = _first(np.flatnonzero(lo <= sl) if buy else np.flatnonzero(hi >= sl))
    jt = _first(np.flatnonzero(hi >= tp) if buy else np.flatnonzero(lo <= tp))
    jb = None
    if trig is not None:
        jb = _first(np.flatnonzero(hi >= trig) if buy else np.flatnonzero(lo <= trig))
    if jb is not None and (js is None or jb < js):
        nl, nh = lo[jb + 1:], hi[jb + 1:]
        jbe = _first(np.flatnonzero(nl <= e) if buy else np.flatnonzero(nh >= e))
        jbe = jbe + jb + 1 if jbe is not None else None
        if jt is not None and (jbe is None or jt < jbe):
            return "TP", risk_usd * rr, jt
        if jbe is not None:
            return "BE", 0.0, jbe
        return None
    if js is not None or jt is not None:
        win = jt is not None and (js is None or jt < js)  # عند التزامن نعتبرها خسارة
        return ("TP", risk_usd * rr, jt) if win else ("SL", -risk_usd, js)
    return None


def simulate(df, sigs, atr, sl_mult, rr, risk_usd, allow_sell, name, trend=None, be_r=0.0, adx_arr=None):
    """مخاطرة ثابتة risk_usd لكل صفقة.
    be_r > 0: عند بلوغ السعر ربح be_r×R يُنقل الوقف إلى سعر الدخول (من الشمعة التالية)،
    فإن عاد السعر إليه تُغلق الصفقة بالتعادل (BE) بربح 0."""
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
        trig = None
        if be_r and be_r < rr:
            trig = e + risk * be_r if buy else e - risk * be_r
        lo_all, hi_all = l[i + 1:], h[i + 1:]
        w, res = 1500, None
        while True:  # نافذة بحث تتسع تدريجيًا (أسرع بكثير على الفريمات الصغيرة)
            res = resolve(lo_all[:w], hi_all[:w], buy, e, sl, tp, trig, risk_usd, rr)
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
                    "adx": float("nan") if adx_arr is None else float(adx_arr[i])})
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
def compute(interval, mins, atr_sl, rr, allow_sell, trend_filter, trend_ema, be_r):
    """يحسب كل الاستراتيجيات لكل العملات بالتوازي. النتيجة تُخزَّن 10 دقائق."""
    def work(item):
        name, sym = item
        try:
            df = load_symbol(sym, interval, mins)
            atr = atr_sma(df, ATR_LEN)
            adx_v = adx(df).values
            trend = ema(df["close"], trend_ema) if trend_filter else None
            res = {}
            for sname, (fn, _) in STRATEGIES.items():
                res[sname] = simulate(df, fn(df), atr, atr_sl, rr, RISK_USD, allow_sell, name, trend, be_r, adx_v)
            return name, res, df["time"].iloc[-1], None, month_stats(df)
        except Exception as e:  # noqa: BLE001
            return name, {}, None, str(e)[:120], {}

    with ThreadPoolExecutor(max_workers=6) as ex:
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
            be = int((g["status"] == "BE").sum())
            wr = w / (w + l) * 100 if (w + l) else 0.0
            mc = max_concurrent(g, step)
            day = g.groupby(g["exit"].dt.date)["pnl"].sum()
            wd, wd_val = day.idxmin(), float(day.min())
            tot_loss = -float(g[g["pnl"] < 0]["pnl"].sum())
            share = (-wd_val / tot_loss) if tot_loss > 0 and wd_val < 0 else 0.0
            coins = g.groupby("name")["pnl"].sum().sort_values()
            worst = "، ".join(f"{k} ({money(x)})" for k, x in coins.head(3).items() if x < 0) or "—"

            info = [("الصفقات المغلقة", f"{n} (رابحة {w} / خاسرة {l} / تعادل {be})"),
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
            if n and be / n >= 0.25:
                causes.append(f"{be} صفقة أُغلقت بالتعادل (Breakeven) فقلّلت الأرباح.")
            if not causes:
                causes.append("لا يظهر مؤشر واضح؛ الأرجح تذبذب عادي أو سلسلة خسائر متتالية.")
            st.markdown("**مؤشرات السبب (من بياناتك):**")
            st.markdown("".join(f"- {c}\n" for c in causes))


def apply_adx(trades, lo):
    """يُبقي الصفقات التي كان ADX عند دخولها ≥ lo."""
    return [t for t in trades if np.isfinite(t["adx"]) and t["adx"] >= lo]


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


def render_compare(raw, now, mins):
    st.markdown("## ⚖️ مقارنة فلتر ADX: قبل وبعد (نصفا السنة)")
    variants = [("بدون فلتر", raw)] + [(f"ADX ≥ {v}", apply_adx(raw, v)) for v in (20, 25, 30)]
    base = halves(raw, now)
    rows = ""
    for i, (label, tr) in enumerate(variants):
        h = halves(tr, now)
        wr = h["w"] / (h["w"] + h["l"]) * 100 if (h["w"] + h["l"]) else 0.0
        badge = ""
        if i:
            checks = []
            if base["n1"]:
                checks.append(h["h1"] > base["h1"])
            if base["n2"]:
                checks.append(h["h2"] > base["h2"])
            badge = ("✅ تحسّن في النصفين" if checks and all(checks) else
                     "❌ لم يتحسّن" if not any(checks) else "⚠️ تحسّن في نصف واحد")
        rows += (f'<div class="mrow"><span><b>{label}</b> {badge}<br>'
                 f'<small>{h["n"]} صفقة — نجاح {wr:.1f}% — يناير–يونيو {money(h["h1"])} / '
                 f'يوليو–ديسمبر {money(h["h2"])}</small></span>'
                 f'<b class="{cls(h["h1"] + h["h2"])}">{money(h["h1"] + h["h2"])}</b></div>')
    st.markdown(rows, unsafe_allow_html=True)
    st.caption("القاعدة: اعتمد الفلتر فقط إذا تحسّنت النتيجة في النصفين معًا (✅). "
               "الأرقام للصفقات المغلقة فقط، وتُقارَن بالحالة بدون فلاتر.")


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


def render(interval, strategy, by_strategy, errors, last_candle, market):
    now = datetime.now(timezone.utc)
    mins = TIMEFRAMES[interval][1]
    step = pd.Timedelta(minutes=mins)

    def filtered(tr):
        return apply_adx(tr, ADX_MIN) if ADX_ON else tr

    raw_base = by_strategy[strategy]
    raw = scale_trades(raw_base, SIZE_NOTIONAL, TRADE_USD)
    trades = filtered(raw)
    S = summarize(trades, now)
    size_txt = (f"رأس مال ${TRADE_USD:,.0f} لكل صفقة" if SIZE_NOTIONAL
                else f"مخاطرة ${TRADE_USD:,.0f} لكل صفقة")
    T, monthly = S["T"], S["monthly"]
    wins, losses, be = S["wins"], S["losses"], S["be"]
    total = S["realized"] + S["floating"]
    cnt = wins + losses
    rate = (wins / cnt * 100) if cnt else 0.0
    be_txt = f" &nbsp;|&nbsp; ➖ تعادل: {be}" if be else ""

    st.markdown(
        f"""
<div class="month-card {'neg' if total < 0 else ''}">
  <div class="t">📅 {strategy} — أداء سنة {now.year} — فريم {interval}<br><small>{size_txt}</small></div>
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

    render_sizing(filtered(raw_base), now, mins)
    render_compare(raw, now, mins)
    render_analysis(T, now, RR)
    render_diagnosis(T, now, TIMEFRAMES[interval][1], RR, monthly, market)


tf = st.radio("الفريم", list(TIMEFRAMES), index=list(TIMEFRAMES).index("1h"),
              format_func=lambda k: TIMEFRAMES[k][0], horizontal=True, label_visibility="collapsed")
strategy = "Donchian Breakout 20"
st.caption(STRATEGIES[strategy][1] + " — ممنوع الدخول يومي الاثنين والسبت (UTC).")

with st.spinner("جاري جلب البيانات... (أول تشغيل قد يستغرق دقيقة، وبعدها يصبح سريعًا)"):
    by_strategy, errors, last_candle, market = compute(
        tf, TIMEFRAMES[tf][1], ATR_SL, RR, ALLOW_SELL, TREND_FILTER, TREND_EMA, BE_TRIGGER)

render(tf, strategy, by_strategy, errors, last_candle, market)
