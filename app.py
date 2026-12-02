import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Strategy Lab", page_icon="🧪", layout="centered")

# ───────────────────── ثوابت عامة ─────────────────────
_NOW = datetime.now(timezone.utc)
TIMEFRAMES = {
    "15m": ("⏱ 15 دقيقة", 15), "30m": ("⏱ 30 دقيقة", 30),
    "1h": ("⏱ 1 ساعة", 60), "4h": ("⏱ 4 ساعات", 240),
    "1d": ("⏱ 1 يوم", 1440),
}
PAIRS = {"NEAR": "NEARUSDT", "Injective": "INJUSDT", "Chainlink": "LINKUSDT"}
BASES = ["https://data-api.binance.vision", "https://api.binance.com"]
AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]
STRATEGY = "Smart DCA"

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

# ───────────────────── الإعدادات ─────────────────────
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


if show:
    st.markdown("**الدخول:**")
AMT = float(setting("مبلغ كل أمر ($):", "amt", 100.0, min_value=1.0, max_value=100000.0, step=10.0, format="%.2f"))
RSI_LEN = int(setting("فترة RSI:", "rsi_len", 14, min_value=2, max_value=50, step=1))
RSI_ENTRY = float(setting("الدخول الأول عند RSI أقل من:", "rsi_entry", 30.0, min_value=5.0, max_value=70.0, step=1.0, format="%.1f"))
if show:
    st.markdown("**أوامر التعزيز (Safety Orders):**")
SO_N = int(setting("عدد أوامر التعزيز:", "so_n", 2, min_value=0, max_value=10, step=1))
SO_STEP = float(setting("نسبة الهبوط لكل تعزيز % (الأول 3% والثاني 6%...):", "so_step", 3.0,
                        min_value=0.5, max_value=20.0, step=0.5, format="%.1f"))
SO_RSI_ON = setting_bool("شرط RSI للتعزيز (لا تعزيز أثناء السقوط الحر)", "so_rsi_on", True)
SO_RSI = float(setting("التعزيز فقط إذا RSI أقل من:", "so_rsi", 30.0, min_value=5.0, max_value=70.0, step=1.0, format="%.1f"))
if show:
    st.markdown("**الخروج:**")
TP = float(setting("هدف الربح الصافي % فوق متوسط الشراء:", "tp", 2.0, min_value=0.1, max_value=30.0, step=0.1, format="%.2f"))
FEE = float(setting("رسوم التداول % لكل جهة:", "fee", 0.1, min_value=0.0, max_value=1.0, step=0.01, format="%.3f"))
TRAIL_ON = setting_bool("تتبع الربح (Trailing Take Profit)", "trail_on", True)
TRAIL = float(setting("نسبة التتبع %:", "trail", 0.3, min_value=0.05, max_value=5.0, step=0.05, format="%.2f"))
SL_ON = setting_bool("تفعيل وقف الخسارة", "sl_on", False)
SL = float(setting("وقف الخسارة % من متوسط الدخول:", "sl", 8.0, min_value=1.0, max_value=50.0, step=0.5, format="%.1f"))

st.markdown("**العملات (فعّل واحدة أو أكثر):**")
_ccols = st.columns(3)
COINS = tuple(k for j, k in enumerate(PAIRS)
              if _ccols[j % 3].checkbox(k, value=True, key=f"c_{j}"))
if not COINS:
    st.markdown('<div class="info">فعّل عملة واحدة على الأقل.</div>', unsafe_allow_html=True)
    st.stop()

PARAMS = (AMT, RSI_LEN, RSI_ENTRY, SO_N, SO_STEP, SO_RSI_ON, SO_RSI, TP, FEE, TRAIL_ON, TRAIL, SL_ON, SL)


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
    """يحمّل الشموع من 1 يناير، يحفظها على القرص ويجلب الجديد فقط."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, f"{symbol}_{interval}_{_NOW.year}_v3.pkl")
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


def rsi_wilder(close, n):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(100.0).values


# ───────────────────── المحاكاة: Smart DCA ─────────────────────
def simulate_dca(df, name, p):
    """دخول أول عند RSI < مستوى، أوامر تعزيز عند الهبوط، خروج عند ربح صافٍ فوق المتوسط (مع تتبع)، ووقف اختياري.
    صفقة واحدة فقط مفتوحة لكل عملة. الأولوية داخل الشمعة: تعزيز ← وقف خسارة ← هدف (الأسوأ أولًا)."""
    (amt, rsi_len, rsi_entry, so_n, so_step, so_rsi_on, so_rsi, tp, fee, trail_on, trail, sl_on, sl) = p
    o, h, l, c = (df[k].values for k in ("open", "high", "low", "close"))
    times, n = df["time"], len(df)
    rsi = rsi_wilder(df["close"], rsi_len)
    f = 1 - fee / 100
    out, pos = [], None

    def close_trade(j, price, status_hint=None):
        nonlocal pos
        pnl = pos["qty"] * price * f - pos["inv"]
        status = status_hint or ("TP" if pnl > 0 else "SL")
        out.append({"name": name, "side": "BUY", "time": times.iloc[pos["i"]], "entry": pos["entry"],
                    "avg": pos["inv"] / pos["qty"], "so": pos["so"], "inv": pos["inv"],
                    "tp": pos["tp"], "sl": pos["slp"], "status": status, "exit": times.iloc[j],
                    "pnl": pnl, "fresh": False})
        pos = None

    for j in range(n):
        if pos is None:
            if j >= rsi_len and rsi[j] < rsi_entry:
                pos = {"i": j, "entry": c[j], "qty": amt * f / c[j], "inv": amt, "so": 0,
                       "peak": None, "tp": np.nan, "slp": np.nan}
                pos["tp"] = pos["inv"] * (1 + tp / 100) / (pos["qty"] * f)
            continue

        # 1) أوامر التعزيز
        while pos["peak"] is None and pos["so"] < so_n:
            lvl = pos["entry"] * (1 - so_step / 100 * (pos["so"] + 1))
            if l[j] <= lvl and (not so_rsi_on or rsi[j - 1] < so_rsi):
                price = min(lvl, o[j])
                pos["qty"] += amt * f / price
                pos["inv"] += amt
                pos["so"] += 1
            else:
                break
        pos["tp"] = pos["inv"] * (1 + tp / 100) / (pos["qty"] * f)
        avg = pos["inv"] / pos["qty"]
        pos["slp"] = avg * (1 - sl / 100) if sl_on else np.nan

        # 2) التتبع بعد بلوغ الهدف
        if pos["peak"] is not None:
            stop = max(pos["tp"], pos["peak"] * (1 - trail / 100))
            if l[j] <= stop:
                close_trade(j, min(stop, o[j]))
            else:
                pos["peak"] = max(pos["peak"], h[j])
            continue

        # 3) وقف الخسارة
        if sl_on and l[j] <= pos["slp"]:
            close_trade(j, min(pos["slp"], o[j]), "SL")
            continue

        # 4) الهدف
        if h[j] >= pos["tp"]:
            if trail_on:
                pos["peak"] = h[j]
            else:
                close_trade(j, max(pos["tp"], o[j]) if o[j] > pos["tp"] else pos["tp"], "TP")

    if pos is not None:
        pnl = pos["qty"] * c[-1] * f - pos["inv"]
        out.append({"name": name, "side": "BUY", "time": times.iloc[pos["i"]], "entry": pos["entry"],
                    "avg": pos["inv"] / pos["qty"], "so": pos["so"], "inv": pos["inv"],
                    "tp": pos["tp"], "sl": pos["slp"], "status": "OPEN", "exit": pd.NaT,
                    "pnl": pnl, "fresh": pos["i"] == n - 1})
    return out


def month_stats(df):
    """تغير السعر % ومؤشر الاتجاهية ER لكل شهر."""
    d = df[df["time"].dt.year == _NOW.year]
    out = {}
    for m, g in d.groupby(d["time"].dt.month):
        c, o = g["close"].values, g["open"].values
        path = float(np.abs(np.diff(c)).sum())
        out[int(m)] = (float((c[-1] / o[0] - 1) * 100), abs(c[-1] - c[0]) / path if path > 0 else 0.0)
    return out


@st.cache_data(ttl=600, show_spinner=False)
def compute(interval, mins, params, coins):
    def work(item):
        name, sym = item
        try:
            df = load_symbol(sym, interval, mins)
            return name, simulate_dca(df, name, params), df["time"].iloc[-1], None, month_stats(df)
        except Exception as e:  # noqa: BLE001
            return name, [], None, str(e)[:120], {}

    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(work, [(k, PAIRS[k]) for k in coins]))

    trades, errors, last_candle, market = [], [], None, {}
    for name, tr, t, err, mm in results:
        market[name] = mm
        trades += tr
        if err:
            errors.append((name, err))
        elif last_candle is None or t > last_candle:
            last_candle = t
    if "Bitcoin" not in market:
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
    r["monthly"][now.month] += r["floating"]
    return r


MIN_N = 20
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
        n1, n2 = float(g[g["half"] == 1]["pnl"].sum()), float(g[g["half"] == 2]["pnl"].sum())
        icon, label = verdict(len(g), net, n1, n2)
        rows.append({"key": str(k), "n": len(g), "wr": w / (w + l) * 100 if (w + l) else 0.0,
                     "net": net, "n1": n1, "n2": n2, "icon": icon, "label": label})
    rows.sort(key=lambda r: r["net"])
    return rows


def render_analysis(T, now):
    st.markdown("## 🧹 العمليات التي يجب الاستغناء عنها")
    cl = T[T["status"] != "OPEN"] if not T.empty else T
    if cl.empty:
        st.markdown('<div class="info">لا توجد صفقات مغلقة بعد.</div>', unsafe_allow_html=True)
        return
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
        "عدد التعزيزات": cl["so"].map(lambda x: f"{x} تعزيز"),
    }
    n_all, net_all = len(cl), float(cl["pnl"].sum())
    n1 = float(cl[cl["half"] == 1]["pnl"].sum())
    n2 = float(cl[cl["half"] == 2]["pnl"].sum())
    icon, label = verdict(n_all, net_all, n1, n2)
    st.markdown(
        f'<div class="mrow"><span>{icon} الاستراتيجية بأكملها: <b>{label}</b><br>'
        f'<small>{n_all} صفقة — النصف الأول {money(n1)} / النصف الثاني {money(n2)}</small></span>'
        f'<b class="{cls(net_all)}">{money(net_all)}</b></div>', unsafe_allow_html=True)
    st.caption(f"الحكم 🚫 يتطلب {MIN_N} صفقة على الأقل وخسارة في **نصفي** السنة معًا. "
               "تحليل على نفس البيانات؛ لا تعتمد عليه وحده.")

    all_rows = {t: group_rows(cl, k) for t, k in dims.items()}
    summary = ""
    for title, rows in all_rows.items():
        drop = [r for r in rows if r["icon"] == "🚫"]
        saving = -sum(r["net"] for r in drop)
        names = "، ".join(r["key"] for r in drop) or "لا شيء"
        extra = f' <small>(توفير {money(saving)})</small>' if drop else ""
        summary += f'<div class="mrow"><span>{title}</span><span>🚫 {names}{extra}</span></div>'
    st.markdown("**ملخص ما يُنصح بالاستغناء عنه:**")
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
    ev.sort(key=lambda z: (z[0], z[1]))
    cur = best = 0
    for _, d in ev:
        cur += d
        best = max(best, cur)
    return best


def render_capital(T, now, mins):
    st.markdown("## 💰 رأس المال والتعزيزات")
    cl = T[T["status"] != "OPEN"] if not T.empty else T
    if cl.empty:
        st.markdown('<div class="info">لا توجد صفقات مغلقة بعد.</div>', unsafe_allow_html=True)
        return
    cl = cl[cl["exit"].dt.year == now.year]
    if cl.empty:
        return
    mc = max_concurrent(cl, pd.Timedelta(minutes=mins))
    per_coin = AMT * (1 + SO_N)
    n_so = cl["so"].value_counts().sort_index()
    rows = [("متوسط رأس المال لكل صفقة", f"${cl['inv'].mean():,.2f}"),
            ("أقصى رأس مال لعملة واحدة", f"${per_coin:,.0f}"),
            ("أقصى صفقات مفتوحة معًا", str(mc)),
            ("أقصى رأس مال لازم (تقريبًا)", f"${per_coin * mc:,.0f}"),
            ("الصفقات حسب عدد التعزيزات", " | ".join(f"{k}: {v}" for k, v in n_so.items()))]
    st.markdown("".join(f'<div class="mrow"><span>{a}</span><b>{b}</b></div>' for a, b in rows),
                unsafe_allow_html=True)


def render_diagnosis(T, now, mins, monthly, market):
    st.markdown("## 🔍 تشخيص الأشهر الخاسرة")
    cl = T[T["status"] != "OPEN"] if not T.empty else T
    if cl.empty:
        st.markdown('<div class="info">لا توجد صفقات مغلقة للتشخيص.</div>', unsafe_allow_html=True)
        return
    cl = cl[cl["exit"].dt.year == now.year].copy()
    cl["m"] = cl["exit"].dt.month
    step = pd.Timedelta(minutes=mins)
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
                st.markdown('<div class="info">الخسارة عائمة (صفقات ما زالت مفتوحة).</div>', unsafe_allow_html=True)
                continue
            n = len(g)
            w, l = int((g["status"] == "TP").sum()), int((g["status"] == "SL").sum())
            mc = max_concurrent(g, step)
            day = g.groupby(g["exit"].dt.date)["pnl"].sum()
            wd, wd_val = day.idxmin(), float(day.min())
            coins = g.groupby("name")["pnl"].sum().sort_values()
            worst = "، ".join(f"{k} ({money(x)})" for k, x in coins.head(3).items() if x < 0) or "—"
            info = [("الصفقات المغلقة", f"{n} (رابحة {w} / خاسرة {l})"),
                    ("أقصى صفقات مفتوحة معًا", str(mc)),
                    ("أسوأ يوم", f"{wd} ({money(wd_val)})"),
                    ("أكثر العملات خسارة", worst)]
            if m in ref:
                info.append(("BTC خلال الشهر", f"{ref[m][0]:+.1f}% — {regime(m)}"))
            st.markdown("".join(f'<div class="mrow"><span>{a}</span><b>{b}</b></div>' for a, b in info),
                        unsafe_allow_html=True)
            causes = []
            if l:
                causes.append(f"{l} صفقة أُغلقت بوقف الخسارة (الخسارة الواحدة تمحو عدة أرباح صغيرة).")
            if m in ref and ref[m][0] <= -5:
                causes.append(f"BTC هبط {abs(ref[m][0]):.1f}% خلال الشهر، فاستُنفدت أوامر التعزيز.")
            if mc >= 4:
                causes.append(f"تداخلت {mc} صفقات معًا، فالعملات تتحرك معًا وتتضاعف الخسارة.")
            if not causes:
                causes.append("لا يظهر مؤشر واضح؛ الأرجح تذبذب عادي.")
            st.markdown("**مؤشرات السبب:**")
            st.markdown("".join(f"- {c}\n" for c in causes))


def render(interval, trades, errors, last_candle, market):
    now = datetime.now(timezone.utc)
    mins = TIMEFRAMES[interval][1]
    S = summarize(trades, now)
    T, monthly = S["T"], S["monthly"]
    wins, losses = S["wins"], S["losses"]
    total = S["realized"] + S["floating"]
    cnt = wins + losses
    rate = (wins / cnt * 100) if cnt else 0.0
    opens = int((T["status"] == "OPEN").sum()) if not T.empty else 0

    st.markdown(
        f"""
<div class="month-card {'neg' if total < 0 else ''}">
  <div class="t">📅 {STRATEGY} — أداء سنة {now.year} — فريم {interval}<br><small>${AMT:,.0f} لكل أمر</small></div>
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
    for m, v in list(monthly.items())[-4:]:
        c = "g" if v > 0.005 else "r" if v < -0.005 else ""
        boxes += (f'<div class="wk {c}"><div class="a">{AR_MONTHS[m - 1]}</div>'
                  f'<div class="b">{now.year}</div>'
                  f'<div class="c {cls(v)}"><span class="num">{money(v)}</span></div></div>')
    st.markdown(f'<div class="weeks">{boxes}</div>', unsafe_allow_html=True)

    st.markdown("#### 📆 الربح الصافي لكل شهر")
    st.markdown("".join(
        f'<div class="mrow"><span>{AR_MONTHS[m - 1]}</span><b class="{cls(v)}">{money(v)}</b></div>'
        for m, v in monthly.items()), unsafe_allow_html=True)

    st.markdown("## 🚨 التوصيات الحالية")
    if last_candle is not None:
        st.caption(f"آخر شمعة مغلقة: {last_candle.strftime('%Y-%m-%d %H:%M')} UTC")
    fresh = T[T["fresh"]] if not T.empty else T
    if fresh is None or fresh.empty:
        st.markdown('<div class="info">لا توجد توصيات حالياً.</div>', unsafe_allow_html=True)
    else:
        for _, r in fresh.iterrows():
            e = r["entry"]
            sos = "".join(
                f'تعزيز {k}: <span class="num">{e * (1 - SO_STEP / 100 * k):.6g}</span> '
                f'(${AMT:,.0f}{" — بشرط RSI < " + format(SO_RSI, "g") if SO_RSI_ON else ""})<br>'
                for k in range(1, SO_N + 1))
            sl_txt = f'وقف الخسارة: <span class="num">{e * (1 - SL / 100):.6g}</span><br>' if SL_ON else ""
            st.markdown(
                f"""
<div class="rec">
  🟢 شراء <b>{r['name']}</b> — {interval}<br>
  الدخول: <span class="num">{e:.6g}</span> — 💵 <span class="num">${AMT:,.2f}</span><br>
  {sos}الهدف (صافٍ {TP:g}%{' + تتبع ' + format(TRAIL, 'g') + '%' if TRAIL_ON else ''}): <span class="num">{r['tp']:.6g}</span><br>
  {sl_txt}
</div>""",
                unsafe_allow_html=True,
            )

    for name, reason in errors:
        st.markdown(f'<div class="warn">تعذّر جلب بيانات: {name}</div>', unsafe_allow_html=True)
        st.caption(reason)

    if not T.empty and (T["status"] == "OPEN").any():
        with st.expander("📂 الصفقات المفتوحة"):
            o = T[T["status"] == "OPEN"][["name", "time", "entry", "avg", "so", "tp", "pnl"]].copy()
            o["time"] = o["time"].dt.strftime("%m-%d %H:%M")
            o["pnl"] = o["pnl"].round(2)
            st.dataframe(o, use_container_width=True, hide_index=True)

    render_capital(T, now, mins)
    render_analysis(T, now)
    render_diagnosis(T, now, mins, monthly, market)


tf = st.radio("الفريم", list(TIMEFRAMES), index=list(TIMEFRAMES).index("1h"),
              format_func=lambda k: TIMEFRAMES[k][0], horizontal=True, label_visibility="collapsed")
st.caption(f"{STRATEGY}: دخول عند RSI < {RSI_ENTRY:g}، حتى {SO_N} أوامر تعزيز كل {SO_STEP:g}% هبوطًا، "
           f"بيع عند ربح صافٍ {TP:g}% فوق المتوسط. صفقة واحدة لكل عملة.")

with st.spinner("جاري جلب البيانات... (أول تشغيل قد يستغرق دقيقة، وبعدها يصبح سريعًا)"):
    trades, errors, last_candle, market = compute(tf, TIMEFRAMES[tf][1], PARAMS, COINS)

render(tf, trades, errors, last_candle, market)
