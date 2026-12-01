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
ATR_LEN = 14        # ATR بمتوسط بسيط (SMA)
RISK_USD = 100.0    # مخاطرة ثابتة لكل صفقة في الحساب الأساسي (وحدات R)
BLOCKED_WEEKDAYS = set()  # لا يوجد منع أيام
PART_TP1 = 0.5      # نسبة الكمية المغلقة عند الهدف الأول (والباقي إلى الهدف الثاني)
MAIN_LOOK = 100     # بحث القمة الرئيسية السابقة (شموع قبل القاع الأول)
MULTI_FRAMES = ["15m", "1h", "4h"]  # الفريمات الثلاثة

_NOW = datetime.now(timezone.utc)

TIMEFRAMES = {
    "5m": ("⏱ 5 دقائق", 5), "15m": ("⏱ 15 دقيقة", 15), "30m": ("⏱ 30 دقيقة", 30),
    "1h": ("⏱ 1 ساعة", 60), "4h": ("⏱ 4 ساعات", 240),
}

PAIRS = {
    "Ethereum": "ETHUSDT", "NEAR": "NEARUSDT", "Injective": "INJUSDT",
    "Chainlink": "LINKUSDT", "Hedera": "HBARUSDT",
}
BASES = ["https://data-api.binance.vision", "https://api.binance.com"]
AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
S1_NAME, S2_NAME = "القمتان (ارتداد من الدعم)", "القاعان (مع الاتجاه)"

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


S1_ON = setting_bool("تفعيل الاستراتيجية الأولى (نموذج القمتين - الشراء من القاع)", "s1_on", True)
S2_ON = setting_bool("تفعيل الاستراتيجية الثانية (نموذج القاعين - الشراء مع الاتجاه)", "s2_on", True)
MULTI_TF = setting_bool("العمل على 3 فريمات (15m + 1h + 4h) بدل الفريم الحالي", "multi_tf", False)
PIV_LEN = int(setting("طول القمة/القاع (شموع على كل جانب):", "piv_len", 3, min_value=1, max_value=10, step=1))
MAX_BARS = int(setting("أقصى مسافة بين القمتين/القاعين (شموع):", "max_bars", 100, min_value=10, max_value=500, step=10))
TOL_ATR = setting("هامش ملامسة الدعم (× ATR):", "tol_atr", 0.25, min_value=0.0, max_value=2.0, step=0.05, format="%.2f")
SL_BUF = setting("مسافة وقف الخسارة تحت الدعم (× ATR):", "sl_buf", 0.2, min_value=0.0, max_value=2.0, step=0.05, format="%.2f")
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
def atr_sma(df, n):
    pc = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"],
                    (df["high"] - pc).abs(),
                    (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(n).mean().bfill()


def pivot_events(series, k, kind):
    """قمم/قيعان مؤكَّدة بعد k شموع (بدون إعادة رسم). يعيد {فهرس التأكيد: فهرس القمة/القاع}."""
    n = len(series)
    roll = series.rolling(2 * k + 1, center=True)
    mask = (series == (roll.max() if kind == "high" else roll.min())).fillna(False).values
    return {int(p) + k: int(p) for p in np.flatnonzero(mask) if p + k < n}


# ───────────────────── الاستراتيجيات ─────────────────────
def strat_double_top(df, atr, k, tol, sl_buf, maxb):
    """الأولى: قمتان (الثانية أدنى) → دعم أفقي = أدنى قاع بين القمتين.
    الدخول: ملامسة الدعم + شمعة تأكيد صاعدة. TP1 = +2×طول شمعة القمة الأولى، TP2 = القمة الأولى."""
    h, l, o, c = (df[x].values for x in ("high", "low", "open", "close"))
    ev = pivot_events(df["high"], k, "high")
    last_ph, setup, sigs = None, None, []
    for i in range(len(c)):
        p = ev.get(i)
        if p is not None:
            if last_ph is not None and p - last_ph <= maxb and h[p] < h[last_ph]:
                setup = {"top": h[last_ph], "L": h[last_ph] - l[last_ph],
                         "sup": l[last_ph:p + 1].min(), "start": i}
            last_ph = p
        if setup is not None and i > setup["start"]:
            sup, a = setup["sup"], atr[i]
            if i - setup["start"] > maxb or h[i] > setup["top"] or c[i] < sup - sl_buf * a:
                setup = None
            elif l[i] <= sup + tol * a and c[i] > o[i] and c[i] > sup:
                e = float(c[i])
                sl = float(min(sup, l[i]) - sl_buf * a)
                tp2 = float(setup["top"])
                tp1 = float(min(e + 2 * setup["L"], tp2))
                if tp2 > e > sl:
                    sigs.append({"i": i, "entry": e, "sl": sl, "tp1": tp1, "tp2": tp2})
                    setup = None
    return sigs


def strat_double_bottom(df, atr, k, tol, sl_buf, maxb):
    """الثانية: قاعان (الثاني أعلى أو مساوٍ) → خط اتجاه صاعد.
    الدخول: عند تأكيد القاع الثاني بشمعة صاعدة فوق الخط. TP1 = +2×طول شمعة القاع الأول، TP2 = القمة الرئيسية السابقة."""
    h, l, o, c = (df[x].values for x in ("high", "low", "open", "close"))
    ev = pivot_events(df["low"], k, "low")
    last_pl, sigs = None, []
    for i in range(len(c)):
        p = ev.get(i)
        if p is None:
            continue
        p1 = last_pl
        last_pl = p
        if p1 is None or p - p1 > maxb or l[p] < l[p1] or p == p1:
            continue
        slope = (l[p] - l[p1]) / (p - p1)
        line_i = l[p] + slope * (i - p)
        if not (c[i] > o[i] and c[i] > line_i):
            continue
        e = float(c[i])
        sl = float(l[p] - sl_buf * atr[i])
        tp2 = float(h[max(0, p1 - MAIN_LOOK):p + 1].max())
        tp1 = float(min(e + 2 * (h[p1] - l[p1]), tp2))
        if tp2 > e > sl:
            sigs.append({"i": i, "entry": e, "sl": sl, "tp1": tp1, "tp2": tp2})
    return sigs


STRATEGIES = {S1_NAME: strat_double_top, S2_NAME: strat_double_bottom}


# ───────────────────── المحاكاة (شراء فقط) ─────────────────────
def _first(arr):
    return int(arr[0]) if arr.size else None


def resolve_long(lo, hi, e, sl, tp1, tp2):
    """نصف الكمية عند TP1 ثم الوقف إلى الدخول، والنصف الباقي إلى TP2.
    يعيد (الحالة, الربح بوحدات R, الفهرس) أو ("PART", r1, None) أو None."""
    risk = e - sl
    js = _first(np.flatnonzero(lo <= sl))
    j1 = _first(np.flatnonzero(hi >= tp1))
    if js is not None and (j1 is None or js <= j1):  # عند التزامن نعتبرها خسارة
        return "SL", -1.0, js
    if j1 is None:
        return None
    r1 = PART_TP1 * (tp1 - e) / risk
    jbe = _first(np.flatnonzero(lo[j1 + 1:] <= e))
    jbe = j1 + 1 + jbe if jbe is not None else None
    jt2 = _first(np.flatnonzero(hi[j1:] >= tp2))
    jt2 = j1 + jt2 if jt2 is not None else None
    if jt2 is not None and (jbe is None or jt2 < jbe):
        return "TP", r1 + (1 - PART_TP1) * (tp2 - e) / risk, jt2
    if jbe is not None:
        return "BE", r1, jbe
    return "PART", r1, None


def simulate(df, sigs, name, tf, strat):
    h, l, c = df["high"].values, df["low"].values, df["close"].values
    times = df["time"]
    n = len(df)
    step = times.iloc[1] - times.iloc[0] if n > 1 else pd.Timedelta(0)
    out = []
    for s in sigs:
        i, e, sl, tp1, tp2 = s["i"], s["entry"], s["sl"], s["tp1"], s["tp2"]
        if BLOCKED_WEEKDAYS and (times.iloc[i] + step).weekday() in BLOCKED_WEEKDAYS:
            continue
        risk = e - sl
        res = resolve_long(l[i + 1:], h[i + 1:], e, sl, tp1, tp2)
        tp1_hit = False
        if res is not None and res[0] in ("SL", "TP", "BE"):
            r, j = res[1], i + 1 + res[2]
            status = "TP" if r > 1e-9 else "SL" if r < -1e-9 else "BE"
            exit_time = times.iloc[j]
            tp1_hit = res[0] != "SL"
        else:
            realized = res[1] if res is not None else 0.0
            rem = (1 - PART_TP1) if res is not None else 1.0
            r = realized + rem * (c[-1] - e) / risk
            status, exit_time, tp1_hit = "OPEN", None, res is not None
        out.append({"name": name, "tf": tf, "strat": strat, "side": "BUY",
                    "time": times.iloc[i], "tin": times.iloc[i] + step, "entry": e,
                    "sl": sl, "tp1": tp1, "tp": tp2, "status": status, "exit": exit_time,
                    "pnl": RISK_USD * r, "fresh": i == n - 1, "tp1_hit": tp1_hit})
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
def compute(interval, mins, s1, s2, k, tol, sl_buf, maxb):
    """يحسب الاستراتيجيات المفعّلة لكل العملات بالتوازي. النتيجة تُخزَّن 10 دقائق."""
    active = [(nm, fn) for nm, fn, on in ((S1_NAME, strat_double_top, s1), (S2_NAME, strat_double_bottom, s2)) if on]

    def work(item):
        name, sym = item
        try:
            df = load_symbol(sym, interval, mins)
            atr = atr_sma(df, ATR_LEN).values
            tr = []
            for sname, fn in active:
                tr += simulate(df, fn(df, atr, k, tol, sl_buf, maxb), name, interval, sname)
            return name, tr, df["time"].iloc[-1], None, month_stats(df)
        except Exception as e:  # noqa: BLE001
            return name, [], None, str(e)[:120], {}

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(work, PAIRS.items()))

    trades, errors, last_candle, market = [], [], None, {}
    for name, tr, t, err, mm in results:
        market[name] = mm
        trades += tr
        if err:
            errors.append((name, err))
        elif last_candle is None or t > last_candle:
            last_candle = t
    if "Bitcoin" not in market:  # BTC مرجع لحالة السوق فقط
        try:
            market["Bitcoin"] = month_stats(load_symbol("BTCUSDT", interval, mins))
        except Exception:  # noqa: BLE001
            pass
    return trades, errors, last_candle, market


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


def eff_rr(T, now):
    """نسبة متوسط الربح إلى متوسط الخسارة (لحساب نقطة التعادل)."""
    if T.empty:
        return 1.0
    c = T[T["status"] != "OPEN"]
    c = c[c["exit"].dt.year == now.year]
    w, l = c[c["pnl"] > 0]["pnl"], c[c["pnl"] < 0]["pnl"]
    return float(w.mean() / abs(l.mean())) if len(w) and len(l) else 1.0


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
        w, l = int((g["pnl"] > 0).sum()), int((g["pnl"] < 0).sum())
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
        "الاستراتيجية": cl["strat"],
        "الفريم": cl["tf"],
        "ساعات الدخول (UTC)": hb.map(lambda x: f"{x:02d}:00–{(x + 4) % 24:02d}:00"),
        "أيام الأسبوع": cl["time"].dt.dayofweek.map(lambda x: DOW[x]),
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


def max_concurrent(g):
    ev = [(t, 1) for t in g["tin"]] + [(x, -1) for x in g["exit"]]
    ev.sort(key=lambda z: (z[0], z[1]))  # الإغلاق قبل الفتح عند التساوي
    cur = best = 0
    for _, d in ev:
        cur += d
        best = max(best, cur)
    return best


def render_diagnosis(T, now, rr, monthly, market):
    st.markdown("## 🔍 تشخيص الأشهر الخاسرة")
    cl = T[T["status"] != "OPEN"] if not T.empty else T
    if cl.empty:
        st.markdown('<div class="info">لا توجد صفقات مغلقة للتشخيص.</div>', unsafe_allow_html=True)
        return
    cl = cl[cl["exit"].dt.year == now.year].copy()
    cl["m"] = cl["exit"].dt.month
    be_wr = 100 / (1 + rr)
    ref = market.get("Bitcoin") or (next((v for v in market.values() if v), {}))
    ers = {m: ref[m][1] for m in monthly if m in ref}
    lo = np.percentile(list(ers.values()), 33) if ers else None
    hi = np.percentile(list(ers.values()), 67) if ers else None

    def regime(m):
        if m not in ers:
            return "—"
        return "↔ عرضي" if ers[m] <= lo else "📈 اتجاهي" if ers[m] >= hi else "• متوسط"

    rows = ""
    for m, v in monthly.items():
        btc = f'{ref[m][0]:+.1f}%' if m in ref else "—"
        rows += (f'<div class="mrow"><span>{AR_MONTHS[m - 1]}<br><small>BTC {btc} — {regime(m)}</small></span>'
                 f'<b class="{cls(v)}">{money(v)}</b></div>')
    st.markdown("**مقارنة كل الأشهر مع حالة السوق:**")
    st.markdown(rows, unsafe_allow_html=True)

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
            w, l = int((g["pnl"] > 0).sum()), int((g["pnl"] < 0).sum())
            be = int((g["status"] == "BE").sum())
            wr = w / (w + l) * 100 if (w + l) else 0.0
            mc = max_concurrent(g)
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
            if m in ref and ref[m][0] <= -5:
                causes.append(f"BTC هبط {abs(ref[m][0]):.1f}% خلال الشهر (استراتيجيات شراء فقط).")
            if mc >= 5:
                causes.append(f"تداخلت {mc} صفقات معًا، فالعملات تتحرك معًا وتتضاعف الخسارة.")
            if share >= 0.3:
                causes.append(f"{share * 100:.0f}% من إجمالي الخسائر وقعت في يوم واحد ({wd}).")
            if n and be / n >= 0.25:
                causes.append(f"{be} صفقة أُغلقت بالتعادل بعد الهدف الأول.")
            if not causes:
                causes.append("لا يظهر مؤشر واضح؛ الأرجح تذبذب عادي أو سلسلة خسائر متتالية.")
            st.markdown("**مؤشرات السبب (من بياناتك):**")
            st.markdown("".join(f"- {c}\n" for c in causes))


def scale_trades(trades, notional, amount):
    """النتائج الأساسية بمخاطرة RISK_USD لكل صفقة (وحدات R).
    notional=True: المبلغ = رأس المال المستثمر، فالخسارة عند الوقف = المبلغ × مسافة الوقف %."""
    out = []
    for t in trades:
        r = t["pnl"] / RISK_USD
        k = amount * abs(t["entry"] - t["sl"]) / t["entry"] if notional else amount
        out.append({**t, "pnl": r * k})
    return out


def render_sizing(base_trades, now):
    st.markdown("## 📐 صافي الربح حسب المبلغ المستثمر في كل صفقة")
    T = pd.DataFrame(base_trades)
    c = T[T["status"] != "OPEN"] if not T.empty else T
    c = c[c["exit"].dt.year == now.year] if not c.empty else c
    if c.empty:
        st.markdown('<div class="info">لا توجد صفقات مغلقة بعد.</div>', unsafe_allow_html=True)
        return
    r = c["pnl"] / RISK_USD
    pct = (c["entry"] - c["sl"]).abs() / c["entry"]
    fee = 0.002  # رسوم تقريبية: 0.1% دخول + 0.1% خروج
    n_tr = len(c)
    mc = max_concurrent(c)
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
    st.caption(f"الأرقام الكبيرة = قبل الرسوم. متوسط مسافة الوقف {avg_pct * 100:.2f}%.")


def render(frames, trades_base, errors, last_candle, market):
    now = datetime.now(timezone.utc)
    raw = scale_trades(trades_base, SIZE_NOTIONAL, TRADE_USD)
    S = summarize(raw, now)
    size_txt = (f"رأس مال ${TRADE_USD:,.0f} لكل صفقة" if SIZE_NOTIONAL
                else f"مخاطرة ${TRADE_USD:,.0f} لكل صفقة")
    T, monthly = S["T"], S["monthly"]
    wins, losses, be = S["wins"], S["losses"], S["be"]
    total = S["realized"] + S["floating"]
    cnt = wins + losses
    rate = (wins / cnt * 100) if cnt else 0.0
    be_txt = f" &nbsp;|&nbsp; ➖ تعادل: {be}" if be else ""
    names = " + ".join(n for n, on in ((S1_NAME, S1_ON), (S2_NAME, S2_ON)) if on) or "—"

    st.markdown(
        f"""
<div class="month-card {'neg' if total < 0 else ''}">
  <div class="t">📅 {names} — أداء سنة {now.year} — فريم {' / '.join(frames)}<br><small>{size_txt}</small></div>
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
    for m, v in list(monthly.items())[-4:]:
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
            pos = TRADE_USD if SIZE_NOTIONAL else TRADE_USD * r["entry"] / abs(r["entry"] - r["sl"])
            st.markdown(
                f"""
<div class="rec">
  🟢 شراء <b>{r['name']}</b> — {r['tf']} — {r['strat']}<br>
  الدخول: <span class="num">{r['entry']:.6g}</span><br>
  وقف الخسارة: <span class="num">{r['sl']:.6g}</span><br>
  الهدف الأول: <span class="num">{r['tp1']:.6g}</span> &nbsp;|&nbsp;
  الهدف الثاني: <span class="num">{r['tp']:.6g}</span><br>
  💵 المبلغ المقترح للشراء: <span class="num">${pos:,.2f}</span>
</div>""",
                unsafe_allow_html=True,
            )

    for name, reason in errors:
        st.markdown(f'<div class="warn">تعذّر جلب بيانات: {name}</div>', unsafe_allow_html=True)
        st.caption(reason)

    if not T.empty and (T["status"] == "OPEN").any():
        with st.expander("📂 الصفقات المفتوحة"):
            o = T[T["status"] == "OPEN"][["name", "tf", "strat", "time", "entry", "sl", "tp1", "tp", "pnl"]].copy()
            o["time"] = o["time"].dt.strftime("%m-%d %H:%M")
            o["pnl"] = o["pnl"].round(2)
            st.dataframe(o, use_container_width=True, hide_index=True)

    rr = eff_rr(T, now)
    render_sizing(trades_base, now)
    render_analysis(T, now, rr)
    render_diagnosis(T, now, rr, monthly, market)


tf = st.radio("الفريم", list(TIMEFRAMES), index=list(TIMEFRAMES).index("1h"),
              format_func=lambda k: TIMEFRAMES[k][0], horizontal=True, label_visibility="collapsed")
frames = MULTI_FRAMES if MULTI_TF else [tf]
st.caption("شراء فقط (Spot) — الأولى: ارتداد من دعم بين قمتين هابطتين. الثانية: قاعان صاعدان على خط اتجاه. "
           "TP1 = 2× طول شمعة القمة/القاع الأول (نصف الكمية ثم الوقف إلى الدخول)، TP2 = القمة المرجعية."
           + (" — وضع 3 فريمات: 15m + 1h + 4h." if MULTI_TF else ""))

if not (S1_ON or S2_ON):
    st.markdown('<div class="warn">فعّل استراتيجية واحدة على الأقل من الإعدادات.</div>', unsafe_allow_html=True)
else:
    with st.spinner("جاري جلب البيانات... (أول تشغيل قد يستغرق دقيقة، وبعدها يصبح سريعًا)"):
        all_trades, all_errors, last_candle, market = [], [], None, {}
        for f in frames:
            tr, er, lc, mk = compute(f, TIMEFRAMES[f][1], S1_ON, S2_ON, PIV_LEN, TOL_ATR, SL_BUF, MAX_BARS)
            all_trades += tr
            all_errors += [(f"{n} ({f})", e) for n, e in er]
            if lc is not None and (last_candle is None or lc > last_candle):
                last_candle = lc
            market = market or mk
    render(frames, all_trades, all_errors, last_candle, market)
