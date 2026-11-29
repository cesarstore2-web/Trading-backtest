import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import requests
from datetime import datetime, timezone

st.set_page_config(page_title="ماسح التنبؤ بالذكاء الاصطناعي", layout="centered")
st.markdown("<style>.main .block-container { direction: rtl; text-align: right; }</style>", unsafe_allow_html=True)

try:
    import lightgbm as lgb
except Exception:
    lgb = None

TRADE_AMOUNT = 100.0
FEE_RATE = 0.001
CANDLES = 720
TEST_FRACTION = 0.2
SL_ATR = 1.0
TP_ATR = 1.5

try:
    TELEGRAM_BOT_TOKEN = st.secrets.get("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID = st.secrets.get("TELEGRAM_CHAT_ID", "686708451")
except Exception:
    TELEGRAM_BOT_TOKEN = ""
    TELEGRAM_CHAT_ID = "686708451"

if "sent_alerts" not in st.session_state:
    st.session_state.sent_alerts = set()


def send_telegram_msg(text):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = dict(chat_id=TELEGRAM_CHAT_ID, text=text, parse_mode="Markdown")
    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception:
        return False


def format_price(p):
    return f"{p:.4f}" if p < 10 else f"{p:.2f}"


def format_usd(val):
    if val > 0.004:
        return f"+${val:.2f}"
    if val < -0.004:
        return f"-${abs(val):.2f}"
    return "$0.00"


def get_style_colors(val, neutral_bg="rgba(148, 163, 184, 0.10)", neutral_brd="#475569"):
    if val > 0.004:
        return "#22c55e", "rgba(34, 197, 94, 0.14)", "#16a34a"
    if val < -0.004:
        return "#ef4444", "rgba(239, 68, 68, 0.14)", "#991b1b"
    return "#e2e8f0", neutral_bg, neutral_brd


def send_alert(sig):
    alert_key = f"{sig['coin']}_{sig['time']}_{sig['direction']}"
    if alert_key in st.session_state.sent_alerts:
        return
    icon = "🟢" if sig['direction'] == "LONG" else "🔴"
    lines = [
        f"🚨 *توصية {icon} {sig['direction']} (4H)*",
        "",
        f"🪙 *الزوج:* `{sig['coin']}`",
        f"🤖 *الثقة:* {sig['conf']:.1f}%",
        f"🎯 *دقة النموذج التاريخية:* {sig['acc']:.1f}%",
        f"🔵 *الدخول:* `{format_price(sig['entry'])}`",
        f"🟢 *الهدف (TP):* `{format_price(sig['tp'])}`",
        f"🔴 *وقف الخسارة (SL):* `{format_price(sig['sl'])}`",
    ]
    if send_telegram_msg("\n".join(lines)):
        st.session_state.sent_alerts.add(alert_key)


# الأصول المستهدفة: عملة -> (زوج Binance، رمز Yahoo الاحتياطي)
ASSETS = {
    "BTC": ("BTCUSDT", "BTC-USD"),
    "ETH": ("ETHUSDT", "ETH-USD"),
    "SOL": ("SOLUSDT", "SOL-USD"),
    "XRP": ("XRPUSDT", "XRP-USD"),
    "ADA": ("ADAUSDT", "ADA-USD"),
    "XLM": ("XLMUSDT", "XLM-USD"),
    "HBAR": ("HBARUSDT", "HBAR-USD"),
    "LTC": ("LTCUSDT", "LTC-USD"),
    "ZEC": ("ZECUSDT", "ZEC-USD"),
}

st.markdown("<h2 style='text-align:center; margin-bottom:14px;'>🤖 ماسح التنبؤ بالذكاء الاصطناعي — فريم 4H</h2>", unsafe_allow_html=True)

if lgb is None:
    st.error("مكتبة lightgbm غير مثبتة. أضف السطر  lightgbm  إلى ملف requirements.txt ثم أعد تشغيل التطبيق.")
    st.stop()

summary_placeholder = st.empty()

with st.expander("⚙️ الإعدادات", expanded=False):
    min_conf = st.slider("الحد الأدنى لنسبة الثقة (%)", 50, 90, 55, 1)
    min_acc = st.slider("الحد الأدنى للدقة التاريخية (%)", 50, 80, 52, 1)
    allow_short = st.checkbox("تضمين توصيات البيع SHORT", value=True)


def calc_atr(df, length):
    hl = df['High'] - df['Low']
    hc = (df['High'] - df['Close'].shift()).abs()
    lc = (df['Low'] - df['Close'].shift()).abs()
    tr = pd.concat([hl, hc, lc], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / length, adjust=False).mean()


def normalize_df(df):
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    if df.index.tz is None:
        df.index = df.index.tz_localize('UTC')
    else:
        df.index = df.index.tz_convert('UTC')
    return df


def load_4h_binance(symbol):
    """شموع 4H من واجهة Binance العامة (آخر CANDLES شمعة مغلقة)"""
    url = "https://data-api.binance.vision/api/v3/klines"
    r = requests.get(url, params=dict(symbol=symbol, interval="4h", limit=CANDLES + 1), timeout=15)
    if r.status_code != 200:
        return None
    data = r.json()
    if not isinstance(data, list) or len(data) < 100:
        return None

    df = pd.DataFrame(data).iloc[:, :7]
    df.columns = ['Open_time', 'Open', 'High', 'Low', 'Close', 'Volume', 'Close_time']
    for col in ['Open', 'High', 'Low', 'Close', 'Volume']:
        df[col] = df[col].astype(float)

    now_ms = datetime.now(timezone.utc).timestamp() * 1000.0
    if float(df['Close_time'].iloc[-1]) > now_ms:
        df = df.iloc[:-1]

    df['Open_time'] = pd.to_datetime(df['Open_time'], unit='ms', utc=True)
    df = df.tail(CANDLES).reset_index(drop=True)
    return df[['Open_time', 'Open', 'High', 'Low', 'Close', 'Volume']]


def load_4h_yahoo(ticker):
    """بديل: شموع 1h من Yahoo تُجمَّع إلى 4H"""
    raw = yf.download(ticker, period="150d", interval="1h", progress=False)
    if raw is None or raw.empty:
        return None
    raw = normalize_df(raw)
    df4 = raw.resample('4h').agg({'Open': 'first', 'High': 'max', 'Low': 'min', 'Close': 'last', 'Volume': 'sum'}).dropna()

    now = datetime.now(timezone.utc)
    if len(df4) > 0 and df4.index[-1] + pd.Timedelta(hours=4) > now:
        df4 = df4.iloc[:-1]

    df4 = df4.tail(CANDLES).reset_index()
    df4 = df4.rename(columns={df4.columns[0]: 'Open_time'})
    return df4[['Open_time', 'Open', 'High', 'Low', 'Close', 'Volume']]


def load_4h(symbol, yahoo_ticker):
    try:
        df = load_4h_binance(symbol)
        if df is not None and len(df) >= 200:
            return df, "Binance"
    except Exception:
        pass
    try:
        df = load_4h_yahoo(yahoo_ticker)
        if df is not None and len(df) >= 200:
            return df, "Yahoo"
    except Exception:
        pass
    return None, ""


def build_features(df):
    C = df['Close'].astype(float)
    f = pd.DataFrame(index=df.index)

    # الزخم السعري
    f['ret1'] = C.pct_change(1)
    f['ret3'] = C.pct_change(3)
    f['ret6'] = C.pct_change(6)

    # الاتجاه العام
    f['sma10_r'] = C.rolling(10).mean() / C
    f['sma30_r'] = C.rolling(30).mean() / C

    # RSI 14
    delta = C.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1.0 / 14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1.0 / 14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100.0 - 100.0 / (1.0 + rs)
    rsi[avg_loss == 0] = 100.0
    f['rsi14'] = rsi

    # التقلب
    atr = calc_atr(df, 14)
    f['atr14'] = atr
    f['atr_rel'] = atr / C
    return f, atr


LGB_PARAMS = dict(
    objective='binary', learning_rate=0.05, num_leaves=15, max_depth=4,
    min_data_in_leaf=20, feature_fraction=0.8, bagging_fraction=0.8,
    bagging_freq=1, seed=42, verbose=-1, num_threads=1,
)
LGB_ROUNDS = 150


@st.cache_data(ttl=900, show_spinner=False)
def train_coin(symbol, yahoo_ticker):
    """يسحب آخر 720 شمعة 4H، يدرّب النموذج (80/20) ويعيد الدقة والتنبؤات"""
    df4, source = load_4h(symbol, yahoo_ticker)
    if df4 is None:
        return None
    df4 = df4.reset_index(drop=True)

    feats, atr = build_features(df4)
    df4['ATR'] = atr

    C = df4['Close'].astype(float)
    y = (C.shift(-1) > C).astype(int)
    valid = feats.notna().all(axis=1)
    labeled = valid & C.shift(-1).notna()

    X_all = feats[labeled]
    y_all = y[labeled]
    n_lab = len(X_all)
    if n_lab < 150:
        return None

    split = int(n_lab * (1.0 - TEST_FRACTION))
    X_train, y_train = X_all.iloc[:split], y_all.iloc[:split]
    X_test, y_test = X_all.iloc[split:], y_all.iloc[split:]

    # نموذج التقييم (تدريب 80%)
    m_eval = lgb.train(LGB_PARAMS, lgb.Dataset(X_train, label=y_train), num_boost_round=LGB_ROUNDS)
    p_test = m_eval.predict(X_test)
    acc = float(((p_test >= 0.5).astype(int) == y_test.values).mean())

    # النموذج النهائي (كل البيانات) للتنبؤ بالشمعة الحالية
    m_final = lgb.train(LGB_PARAMS, lgb.Dataset(X_all, label=y_all), num_boost_round=LGB_ROUNDS)
    p_live = None
    if bool(valid.iloc[-1]):
        p_live = float(m_final.predict(feats.iloc[[-1]])[0])

    test_pos = np.flatnonzero(labeled.values)[split:]

    return dict(
        df=df4[['Open_time', 'Open', 'High', 'Low', 'Close', 'ATR']],
        acc=acc, test_pos=test_pos, p_test=p_test, p_live=p_live,
        last_time=str(df4['Open_time'].iloc[-1]),
        last_close=float(C.iloc[-1]), last_atr=float(df4['ATR'].iloc[-1]),
        n_test=len(X_test), source=source,
    )


def direction_and_conf(p_up):
    if p_up >= 0.5:
        return "LONG", p_up * 100.0
    return "SHORT", (1.0 - p_up) * 100.0


def simulate_test(res, min_conf, allow_short):
    """يحاكي الصفقات على الـ20% الأخيرة (خارج العينة): صفقة واحدة مفتوحة في كل مرة"""
    df = res['df']
    H = df['High'].astype(float).values.tolist()
    L = df['Low'].astype(float).values.tolist()
    C = df['Close'].astype(float).values.tolist()
    ATR = df['ATR'].values.tolist()
    n = len(df)
    fees = TRADE_AMOUNT * FEE_RATE * 2

    wins, losses = 0, 0
    realized, floating = 0.0, 0.0
    next_free = 0

    for k, i in enumerate(res['test_pos'].tolist()):
        if i < next_free:
            continue
        p_up = float(res['p_test'][k])
        direction, conf = direction_and_conf(p_up)
        if conf < min_conf:
            continue
        if direction == "SHORT" and not allow_short:
            continue
        a = ATR[i]
        if a is None or np.isnan(a) or a <= 0:
            continue

        entry = C[i]
        sl_dist = SL_ATR * a
        tp_dist = TP_ATR * a
        long_side = (direction == "LONG")
        sl = entry - sl_dist if long_side else entry + sl_dist
        tp = entry + tp_dist if long_side else entry - tp_dist

        closed = False
        for j in range(i + 1, n):
            if long_side:
                hit_sl = L[j] <= sl
                hit_tp = H[j] >= tp
            else:
                hit_sl = H[j] >= sl
                hit_tp = L[j] <= tp
            if hit_sl:
                realized -= TRADE_AMOUNT * (sl_dist / entry) + fees
                losses += 1
                next_free = j + 1
                closed = True
                break
            if hit_tp:
                realized += TRADE_AMOUNT * (tp_dist / entry) - fees
                wins += 1
                next_free = j + 1
                closed = True
                break

        if not closed:
            move = (C[n - 1] - entry) / entry
            if not long_side:
                move = -move
            floating += TRADE_AMOUNT * move - fees
            break

    return wins, losses, realized, floating


# ---------- التحليل ----------
coin_rows = []
live_signals = []
failed_coins = []
sources_used = set()
tot_w, tot_l = 0, 0
tot_real, tot_float = 0.0, 0.0
n_included = 0
test_candles = 0

with st.spinner("جاري تدريب النماذج وتحديث البيانات..."):
    for base, (symbol, yahoo_ticker) in ASSETS.items():
        name = f"{base}/USDT"
        try:
            res = train_coin(symbol, yahoo_ticker)
            if res is None:
                failed_coins.append(name)
                continue

            sources_used.add(res['source'])
            acc_pct = res['acc'] * 100.0
            test_candles = max(test_candles, res['n_test'])
            included = acc_pct >= min_acc

            w, l, real, flt = 0, 0, 0.0, 0.0
            if included:
                w, l, real, flt = simulate_test(res, float(min_conf), allow_short)
                n_included += 1
                tot_w += w
                tot_l += l
                tot_real += real
                tot_float += flt

            direction, conf = (None, 0.0)
            if res['p_live'] is not None:
                direction, conf = direction_and_conf(res['p_live'])

            coin_rows.append(dict(
                name=name, acc=acc_pct, direction=direction, conf=conf,
                w=w, l=l, net=real + flt, included=included, source=res['source'],
            ))

            passes = (
                direction is not None and included and conf >= min_conf
                and (direction == "LONG" or allow_short)
            )
            if passes:
                entry = res['last_close']
                sl_dist = SL_ATR * res['last_atr']
                tp_dist = TP_ATR * res['last_atr']
                if direction == "LONG":
                    sl, tp = entry - sl_dist, entry + tp_dist
                else:
                    sl, tp = entry + sl_dist, entry - tp_dist
                sig = dict(
                    coin=name, direction=direction, conf=conf, acc=acc_pct,
                    entry=entry, sl=sl, tp=tp, time=res['last_time'],
                )
                live_signals.append(sig)
                send_alert(sig)
        except Exception:
            failed_coins.append(name)
            continue

# ---------- بطاقة نتيجة الاختبار ----------
total_trades = tot_w + tot_l
win_rate = (tot_w / total_trades * 100.0) if total_trades > 0 else 0.0
net_total = tot_real + tot_float
txt_col, bg_col, brd_col = get_style_colors(net_total)
test_days = test_candles * 4 / 24.0

summary_html = (
    f"<div style='background:{bg_col}; border:2px solid {brd_col}; border-radius:14px; padding:14px; text-align:center; margin-bottom:10px;'>"
    f"<div style='font-size:15px; color:#94a3b8;'>🧪 نتيجة الاختبار (آخر 20% ≈ {test_days:.0f} يوماً، خارج العينة)</div>"
    f"<div style='font-size:32px; font-weight:bold; color:{txt_col}; margin:6px 0;'>{format_usd(net_total)}</div>"
    f"<div style='font-size:14px; color:#e2e8f0;'>✅ رابحة: {tot_w} &nbsp;|&nbsp; ❌ خاسرة: {tot_l} &nbsp;|&nbsp; 🎯 النسبة: {win_rate:.1f}%</div>"
    f"<div style='font-size:13px; color:#94a3b8; margin-top:4px;'>محققة: {format_usd(tot_real)} &nbsp;|&nbsp; عائمة: {format_usd(tot_float)}</div>"
    f"<div style='font-size:12px; color:#64748b; margin-top:4px;'>🤖 LightGBM • ثقة ≥ {min_conf}% • دقة ≥ {min_acc}% • {n_included} من {len(ASSETS)} عملات</div>"
    f"</div>"
)
summary_placeholder.markdown(summary_html, unsafe_allow_html=True)

# ---------- التوصيات الحالية ----------
st.markdown("### 🚨 التوصيات الحالية")
if live_signals:
    st.caption(f"مبنية على آخر شمعة 4H مغلقة: {live_signals[0]['time'][:16]} UTC")
    for s in sorted(live_signals, key=lambda x: x['conf'], reverse=True):
        is_long = s['direction'] == "LONG"
        border = "#22c55e" if is_long else "#ef4444"
        icon = "🟢" if is_long else "🔴"
        st.markdown(
            f"<div style='background:rgba(148,163,184,0.08); border:2px solid {border}; border-radius:12px; padding:12px; margin-bottom:10px;'>"
            f"<div style='font-size:18px; font-weight:bold;'>🪙 {s['coin']} <span style='font-size:14px;'>{icon} {s['direction']}</span></div>"
            f"<div style='margin-top:6px;'>🤖 الثقة: <b>{s['conf']:.1f}%</b> &nbsp;|&nbsp; 🎯 الدقة التاريخية: <b>{s['acc']:.1f}%</b></div>"
            f"<div>🔵 الدخول: <b>{format_price(s['entry'])}</b></div>"
            f"<div>🟢 الهدف (TP): <b>{format_price(s['tp'])}</b></div>"
            f"<div>🔴 وقف الخسارة (SL): <b>{format_price(s['sl'])}</b></div>"
            f"</div>",
            unsafe_allow_html=True
        )
else:
    st.info("لا توجد فرص تتجاوز حدود الثقة والدقة حالياً.")


# ---------- تفصيل العملات ----------
def coin_row_html(c):
    if c['included']:
        t_c, b_c, br_c = get_style_colors(c['net'])
        net_txt = format_usd(c['net'])
        trades_txt = f"✅ {c['w']} &nbsp; ❌ {c['l']}"
    else:
        t_c, b_c, br_c = "#94a3b8", "rgba(148,163,184,0.06)", "#334155"
        net_txt = "مستبعدة"
        trades_txt = "دقة أقل من الحد"

    if c['direction'] is None:
        pred_txt = "—"
    else:
        icon = "🟢" if c['direction'] == "LONG" else "🔴"
        pred_txt = f"{icon} {c['direction']} {c['conf']:.0f}%"

    return (
        f"<div style='display:flex; justify-content:space-between; align-items:center; "
        f"background:{b_c}; border:1px solid {br_c}; border-radius:10px; padding:8px 12px; margin-bottom:6px;'>"
        f"<div>"
        f"<div style='font-size:15px; font-weight:bold;'>🪙 {c['name']}</div>"
        f"<div style='font-size:12px; color:#94a3b8;'>🎯 دقة {c['acc']:.1f}% &nbsp;|&nbsp; 🔮 {pred_txt}</div>"
        f"</div>"
        f"<div style='text-align:left;'>"
        f"<div style='font-size:16px; font-weight:bold; color:{t_c};'>{net_txt}</div>"
        f"<div style='font-size:11px; color:#64748b;'>{trades_txt}</div>"
        f"</div>"
        f"</div>"
    )


st.markdown("### 📊 تفصيل العملات")
st.caption("الدقة = دقة النموذج على الـ20% الأخيرة. الصافي = محاكاة الاختبار بنفس الإعدادات. 🔮 = تنبؤ الشمعة الحالية.")
if coin_rows:
    inc = sorted([c for c in coin_rows if c['included']], key=lambda x: x['net'], reverse=True)
    exc = sorted([c for c in coin_rows if not c['included']], key=lambda x: x['acc'], reverse=True)
    st.markdown("".join(coin_row_html(c) for c in inc + exc), unsafe_allow_html=True)
else:
    st.info("لا توجد بيانات لعرض التفصيل.")

if sources_used:
    labels = []
    if "Binance" in sources_used:
        labels.append("Binance (أزواج USDT)")
    if "Yahoo" in sources_used:
        labels.append("Yahoo (سعر بالدولار ≈ USDT)")
    st.caption("مصدر البيانات: " + " + ".join(labels))

if failed_coins:
    st.warning("تعذّر جلب بيانات أو تدريب نموذج: " + "، ".join(failed_coins))