import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import requests
import calendar
from datetime import datetime, timezone

st.set_page_config(page_title="ماسح نماذج الشموع", layout="centered")
st.markdown("<style>.main .block-container { direction: rtl; text-align: right; }</style>", unsafe_allow_html=True)

TRADE_AMOUNT = 100.0
FEE_RATE = 0.001
HISTORY_MONTHS = 12

PAT_NAMES = {1: "المطرقة", 2: "خط الاختراق", 3: "الجنود الثلاثة البيض"}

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


def send_alert(sig, tf):
    alert_key = f"{sig['coin']}_{sig['time']}_{sig['status']}_{sig['pattern']}"
    if alert_key in st.session_state.sent_alerts:
        return
    lines = [
        f"🚨 *توصية شراء ({tf})*",
        "",
        f"🪙 *العملة:* `{sig['coin']}`",
        f"🕯️ *النموذج:* {sig['pattern']}",
        f"📌 *الحالة:* {sig['status']}",
        f"🔵 *الدخول:* `{format_price(sig['entry'])}`",
        f"🟢 *الهدف (TP):* `{format_price(sig['tp'])}`",
        f"🔴 *وقف الخسارة (SL):* `{format_price(sig['sl'])}`",
    ]
    if send_telegram_msg("\n".join(lines)):
        st.session_state.sent_alerts.add(alert_key)


HALAL_COINS = {
    "BTC-USD": "Bitcoin", "ETH-USD": "Ethereum", "SOL-USD": "Solana",
    "AVAX-USD": "Avalanche", "NEAR-USD": "NEAR", "SUI20947-USD": "Sui",
    "APT21794-USD": "Aptos", "INJ-USD": "Injective", "SEI-USD": "Sei",
    "RENDER-USD": "Render", "ARB11841-USD": "Arbitrum",
    "DOT-USD": "Polkadot", "LINK-USD": "Chainlink", "ADA-USD": "Cardano",
    "HBAR-USD": "Hedera", "XLM-USD": "Stellar", "ZEC-USD": "Zcash",
    "XRP-USD": "XRP"
}

ARABIC_MONTHS = {
    1: "يناير", 2: "فبراير", 3: "مارس", 4: "أبريل",
    5: "مايو", 6: "يونيو", 7: "يوليو", 8: "أغسطس",
    9: "سبتمبر", 10: "أكتوبر", 11: "نوفمبر", 12: "ديسمبر"
}

st.markdown("<h2 style='text-align:center; margin-bottom:14px;'>🕯️ ماسح نماذج الشموع — العملات الحلال</h2>", unsafe_allow_html=True)

monthly_card_placeholder = st.empty()
weeks_grid_placeholder = st.empty()

with st.expander("⚙️ الإعدادات", expanded=False):
    timeframe = st.selectbox("الإطار الزمني:", ["5m", "15m", "30m", "1h", "4h"], index=3)

    st.markdown("**🕯️ نماذج الدخول (صاعدة)**")
    p1, p2, p3 = st.columns(3)
    with p1:
        use_hammer = st.checkbox("المطرقة", value=True)
    with p2:
        use_pierce = st.checkbox("خط الاختراق", value=True)
    with p3:
        use_soldiers = st.checkbox("الجنود الثلاثة", value=True)

    t1, t2 = st.columns(2)
    with t1:
        trend_n = st.number_input("طول الاتجاه السابق (شموع)", 2, 30, 5, 1)
    with t2:
        wick_x = st.number_input("الظل السفلي للمطرقة (× الجسم)", 1.0, 5.0, 2.0, 0.5)

    exit_bear = st.checkbox("الخروج عند نموذج هابط (مشنوق / غطاء سحابي / غربان)", value=True)

    st.markdown("**🛡️ إدارة الصفقة**")
    r1, r2, r3 = st.columns(3)
    with r1:
        atr_len = st.number_input("ATR Length", 2, 100, 15, 1)
    with r2:
        atr_mult = st.number_input("ATR Multiplier (SL)", 0.1, 10.0, 2.3, 0.1)
    with r3:
        rr_ratio = st.number_input("Risk-to-Reward (1:X)", 0.1, 10.0, 2.4, 0.1)

    b1, b2 = st.columns(2)
    with b1:
        use_be = st.checkbox("Breakeven (نقل SL للدخول)", value=True)
    with b2:
        be_trigger = st.number_input("تفعيل عند +R", 0.3, 3.0, 0.9, 0.1)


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


@st.cache_data(ttl=300)
def fetch_yf_data(ticker, tf):
    yf_int = "1h" if tf == "4h" else tf
    df = yf.download(ticker, period="45d", interval=yf_int, progress=False)
    if df is None or df.empty:
        return pd.DataFrame()
    df = normalize_df(df)
    if tf == "4h":
        df = df.resample('4h').agg({'Open': 'first', 'High': 'max', 'Low': 'min', 'Close': 'last', 'Volume': 'sum'}).dropna()
    df = df.reset_index()
    first_col = df.columns[0]
    df = df.rename(columns={first_col: 'Open_time'})
    return df


@st.cache_data(ttl=21600, show_spinner=False)
def fetch_yf_long(ticker):
    """بيانات 1h طويلة (حد Yahoo حوالي 730 يوم)"""
    df = yf.download(ticker, period="700d", interval="1h", progress=False)
    if df is None or df.empty:
        return pd.DataFrame()
    df = normalize_df(df)
    df = df.reset_index()
    first_col = df.columns[0]
    df = df.rename(columns={first_col: 'Open_time'})
    return df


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


def min_bars_for(cfg):
    return max(cfg['atr_len'], cfg['trend_n'] + 4) + 10


def add_patterns(df, cfg):
    """يحسب نماذج الشموع: PAT (نموذج الدخول 0-3) و BEAR (نموذج هابط للخروج) و ATR"""
    df = df.copy()
    O = df['Open'].astype(float)
    H = df['High'].astype(float)
    L = df['Low'].astype(float)
    C = df['Close'].astype(float)

    rng = H - L
    body = (C - O).abs()
    top = pd.concat([O, C], axis=1).max(axis=1)
    bottom = pd.concat([O, C], axis=1).min(axis=1)
    lower = bottom - L
    upper = H - top

    n = cfg['trend_n']
    down = C.shift(1) < C.shift(1 + n)
    up = C.shift(1) > C.shift(1 + n)

    # المطرقة / الرجل المشنوق (نفس الشكل، الاختلاف في الاتجاه السابق)
    hammer_shape = (
        (rng > 0)
        & (lower >= cfg['wick_x'] * body)
        & (lower >= 0.5 * rng)
        & (upper <= np.maximum(0.5 * body, 0.1 * rng))
    )

    O1, C1 = O.shift(1), C.shift(1)
    rng1, body1 = rng.shift(1), body.shift(1)
    mid1 = (O1 + C1) / 2.0

    # خط الاختراق / الغطاء السحابي الداكن
    piercing = (C1 < O1) & (body1 >= 0.4 * rng1) & (C > O) & (O <= C1) & (C > mid1) & (C < O1) & down
    cloud = (C1 > O1) & (body1 >= 0.4 * rng1) & (C < O) & (O >= C1) & (C < mid1) & (C > O1) & up

    # الجنود الثلاثة البيض / الغربان السوداء الثلاثة
    O2, C2 = O.shift(2), C.shift(2)
    strong = (rng > 0) & (body >= 0.6 * rng)
    all_strong = strong & strong.shift(1, fill_value=False) & strong.shift(2, fill_value=False)

    soldiers = (
        all_strong
        & (C > O) & (C1 > O1) & (C2 > O2)
        & (C > C1) & (C1 > C2)
        & (O > O1) & (O < C1) & (O1 > O2) & (O1 < C2)
        & (C.shift(3) < C.shift(3 + n))
    )
    crows = (
        all_strong
        & (C < O) & (C1 < O1) & (C2 < O2)
        & (C < C1) & (C1 < C2)
        & (O < O1) & (O > C1) & (O1 < O2) & (O1 > C2)
        & (C.shift(3) > C.shift(3 + n))
    )

    h_on = (hammer_shape & down & cfg['use_hammer']).values
    p_on = (piercing & cfg['use_pierce']).values
    s_on = (soldiers & cfg['use_soldiers']).values

    code = np.zeros(len(df), dtype=int)
    code = np.where(h_on, 1, code)
    code = np.where(p_on, 2, code)
    code = np.where(s_on, 3, code)

    hanging = hammer_shape & up
    df['PAT'] = code
    df['BEAR'] = (hanging | cloud | crows).values
    df['ATR'] = calc_atr(df, cfg['atr_len'])
    return df


def run_backtest(df, cfg):
    """df جاهز (بعد add_patterns). يعيد (قائمة الصفقات المغلقة، الصفقة المفتوحة)
    كل صفقة: (سنة، شهر، يوم، ربح، نوع) حيث النوع 0 رابحة، 1 خاسرة، 2 تعادل"""
    n = len(df)
    min_bars = min_bars_for(cfg)
    if n < min_bars + 5:
        return [], None

    PAT = df['PAT'].values.copy()
    PAT[:min_bars] = 0
    ATR = df['ATR'].values
    BEAR = df['BEAR'].values

    Hl = df['High'].astype(float).values.tolist()
    Ll = df['Low'].astype(float).values.tolist()
    Cl = df['Close'].astype(float).values.tolist()
    yrs = df['Open_time'].dt.year.values.tolist()
    mos = df['Open_time'].dt.month.values.tolist()
    days = df['Open_time'].dt.day.values.tolist()

    fees = TRADE_AMOUNT * FEE_RATE * 2
    rr = cfg['rr']
    trades = []
    open_trade = None
    next_free = 0

    candidates = np.flatnonzero((PAT > 0) & ~np.isnan(ATR)).tolist()
    for idx in candidates:
        if idx < next_free:
            continue
        if idx >= n - 1:
            break
        entry = Cl[idx]
        sl_dist = float(ATR[idx]) * cfg['atr_mult']
        if sl_dist <= 0:
            continue
        sl = entry - sl_dist
        tp = entry + sl_dist * rr
        be_active = False
        closed = False

        for j in range(idx + 1, n - 1):
            kind = None
            pnl = 0.0
            if Ll[j] <= sl:
                if be_active:
                    kind = 2
                    pnl = -fees
                else:
                    kind = 1
                    pnl = -(TRADE_AMOUNT * (sl_dist / entry) + fees)
            elif Hl[j] >= tp:
                kind = 0
                pnl = TRADE_AMOUNT * ((tp - entry) / entry) - fees
            elif cfg['exit_bear'] and bool(BEAR[j]):
                pnl = TRADE_AMOUNT * ((Cl[j] - entry) / entry) - fees
                kind = 0 if pnl > 0 else 1
            elif cfg['use_be'] and (not be_active) and Hl[j] >= entry + sl_dist * cfg['be_trigger']:
                be_active = True
                sl = entry

            if kind is not None:
                trades.append((yrs[j], mos[j], days[j], pnl, kind))
                next_free = j + 1
                closed = True
                break

        if not closed:
            float_pnl = TRADE_AMOUNT * ((Cl[n - 1] - entry) / entry) - fees
            open_trade = (df['Open_time'].iloc[idx], float_pnl)
            break

    return trades, open_trade


def analyze_coin(df, name, cfg, month_start):
    empty_wk = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}
    min_bars = min_bars_for(cfg)
    if len(df) < min_bars + 5:
        return 0, 0, 0, 0.0, 0.0, empty_wk, None

    df = add_patterns(df, cfg)
    rr = cfg['rr']

    # ----- التوصية الحالية -----
    live_sig = None
    for idx, status in [(-2, "مؤكدة (مغلقة)"), (-1, "قيد التشكّل")]:
        pos = len(df) + idx
        if pos < min_bars:
            continue
        code = int(df['PAT'].iloc[pos])
        atr = df['ATR'].iloc[pos]
        if code == 0 or pd.isna(atr):
            continue
        entry = float(df['Close'].iloc[pos])
        sl_dist = float(atr) * cfg['atr_mult']
        if sl_dist <= 0:
            continue
        live_sig = dict(
            coin=name, status=status, is_closed=(idx == -2),
            pattern=PAT_NAMES[code], entry=entry,
            sl=entry - sl_dist, tp=entry + sl_dist * rr,
            time=str(df['Open_time'].iloc[pos])
        )
        break

    # ----- الباكتست (الشهر الحالي) -----
    trades, open_trade = run_backtest(df, cfg)
    wins, losses, be_count = 0, 0, 0
    realized, floating = 0.0, 0.0
    wk_profits = dict(empty_wk)

    for (y, m, d, pnl, kind) in trades:
        if y != month_start.year or m != month_start.month:
            continue
        realized += pnl
        wk_idx = min(5, ((d - 1) // 7) + 1)
        wk_profits[wk_idx] += pnl
        if kind == 0:
            wins += 1
        elif kind == 1:
            losses += 1
        else:
            be_count += 1

    if open_trade is not None and open_trade[0] >= month_start:
        floating += open_trade[1]

    return wins, losses, be_count, realized, floating, wk_profits, live_sig


def history_backtest(df, cfg):
    """{(سنة، شهر): [صافي، رابحة، خاسرة، تعادل]} — الصفقة تُنسب لشهر إغلاقها"""
    if len(df) < min_bars_for(cfg) + 5:
        return {}
    df = add_patterns(df, cfg)
    trades, _ = run_backtest(df, cfg)
    results = {}
    for (y, m, d, pnl, kind) in trades:
        rec = results.setdefault((y, m), [0.0, 0, 0, 0])
        rec[0] += pnl
        rec[kind + 1] += 1
    return results


@st.cache_data(ttl=21600, show_spinner=False)
def monthly_history(cfg):
    """صافي الربح لكل شهر (فريم 1h فقط) مجمّعاً على كل العملات"""
    months = {}
    failed = []
    data_start = None
    for ticker, name in HALAL_COINS.items():
        try:
            df = fetch_yf_long(ticker)
            if df.empty:
                failed.append(name)
                continue
            first_t = df['Open_time'].iloc[0]
            if data_start is None or first_t < data_start:
                data_start = first_t
            res = history_backtest(df, cfg)
            for key, rec in res.items():
                tot = months.setdefault(key, [0.0, 0, 0, 0])
                for k in range(4):
                    tot[k] += rec[k]
        except Exception:
            failed.append(name)
            continue
    return months, failed, data_start


now_utc = datetime.now(timezone.utc)
month_start_utc = now_utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
_, days_in_month = calendar.monthrange(now_utc.year, now_utc.month)
month_name_ar = ARABIC_MONTHS[now_utc.month]

cfg = dict(
    atr_len=int(atr_len), atr_mult=float(atr_mult), rr=float(rr_ratio),
    use_hammer=use_hammer, use_pierce=use_pierce, use_soldiers=use_soldiers,
    trend_n=int(trend_n), wick_x=float(wick_x), exit_bear=exit_bear,
    use_be=use_be, be_trigger=float(be_trigger),
)

tot_w, tot_l, tot_be = 0, 0, 0
tot_realized, tot_floating = 0.0, 0.0
agg_weeks = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}
live_signals = []
failed_coins = []
coin_stats = []
last_candle_str = ""

with st.spinner("جاري تحديث البيانات..."):
    for ticker, name in HALAL_COINS.items():
        try:
            df_k = fetch_yf_data(ticker, timeframe)
            if df_k.empty:
                failed_coins.append(name)
                continue
            if not last_candle_str and len(df_k) >= 2:
                last_candle_str = df_k.iloc[-2]['Open_time'].strftime("%d-%m-%Y %H:%M UTC")

            w, l, be_c, r_prof, f_prof, w_profs, sig = analyze_coin(df_k, name, cfg, month_start_utc)
            tot_w += w
            tot_l += l
            tot_be += be_c
            tot_realized += r_prof
            tot_floating += f_prof
            for k in range(1, 6):
                agg_weeks[k] += w_profs[k]

            coin_stats.append(dict(
                name=name, w=w, l=l, be=be_c,
                real=r_prof, flt=f_prof, net=r_prof + f_prof
            ))

            if sig:
                live_signals.append(sig)
                send_alert(sig, timeframe)
        except Exception:
            failed_coins.append(name)
            continue

# ---------- بطاقة الشهر ----------
total_trades = tot_w + tot_l + tot_be
win_rate = (tot_w / total_trades * 100.0) if total_trades > 0 else 0.0
net_total = tot_realized + tot_floating
txt_col, bg_col, brd_col = get_style_colors(net_total)

active = []
if use_hammer:
    active.append("مطرقة")
if use_pierce:
    active.append("اختراق")
if use_soldiers:
    active.append("جنود")
if exit_bear:
    active.append("خروج هابط")
if use_be:
    active.append(f"BE {be_trigger}R")
filters_txt = " • ".join(active) if active else "—"

monthly_html = (
    f"<div style='background:{bg_col}; border:2px solid {brd_col}; border-radius:14px; padding:14px; text-align:center; margin-bottom:10px;'>"
    f"<div style='font-size:15px; color:#94a3b8;'>📅 أداء شهر {month_name_ar} {now_utc.year} — فريم {timeframe}</div>"
    f"<div style='font-size:32px; font-weight:bold; color:{txt_col}; margin:6px 0;'>{format_usd(net_total)}</div>"
    f"<div style='font-size:14px; color:#e2e8f0;'>✅ رابحة: {tot_w} &nbsp;|&nbsp; ❌ خاسرة: {tot_l} &nbsp;|&nbsp; ⚖️ تعادل: {tot_be} &nbsp;|&nbsp; 🎯 النسبة: {win_rate:.1f}%</div>"
    f"<div style='font-size:13px; color:#94a3b8; margin-top:4px;'>محققة: {format_usd(tot_realized)} &nbsp;|&nbsp; عائمة: {format_usd(tot_floating)}</div>"
    f"<div style='font-size:12px; color:#64748b; margin-top:4px;'>🕯️ {filters_txt}</div>"
    f"</div>"
)
monthly_card_placeholder.markdown(monthly_html, unsafe_allow_html=True)

# ---------- شبكة الأسابيع ----------
cells = ""
for k in range(1, 6):
    d_start = (k - 1) * 7 + 1
    d_end = days_in_month if k == 5 else min(k * 7, days_in_month)
    if d_start > days_in_month:
        continue
    t_c, b_c, br_c = get_style_colors(agg_weeks[k])
    cells += (
        f"<div style='flex:1; min-width:60px; background:{b_c}; border:1px solid {br_c}; border-radius:10px; padding:8px 4px; text-align:center;'>"
        f"<div style='font-size:11px; color:#94a3b8;'>أسبوع {k}</div>"
        f"<div style='font-size:10px; color:#64748b;'>{d_start}-{d_end}</div>"
        f"<div style='font-size:13px; font-weight:bold; color:{t_c};'>{format_usd(agg_weeks[k])}</div>"
        f"</div>"
    )
weeks_html = f"<div style='display:flex; gap:6px; flex-wrap:wrap; margin-bottom:14px;'>{cells}</div>"
weeks_grid_placeholder.markdown(weeks_html, unsafe_allow_html=True)

# ---------- التوصيات الحية ----------
st.markdown("### 🚨 التوصيات الحالية")
if last_candle_str:
    st.caption(f"آخر شمعة مغلقة: {last_candle_str}")

if live_signals:
    for s in live_signals:
        border = "#22c55e" if s['is_closed'] else "#f59e0b"
        st.markdown(
            f"<div style='background:rgba(148,163,184,0.08); border:2px solid {border}; border-radius:12px; padding:12px; margin-bottom:10px;'>"
            f"<div style='font-size:18px; font-weight:bold;'>🪙 {s['coin']} <span style='font-size:13px; color:#94a3b8;'>({s['status']})</span></div>"
            f"<div style='margin-top:6px;'>🕯️ النموذج: <b>{s['pattern']}</b></div>"
            f"<div>🔵 الدخول: <b>{format_price(s['entry'])}</b></div>"
            f"<div>🟢 الهدف (TP): <b>{format_price(s['tp'])}</b></div>"
            f"<div>🔴 وقف الخسارة (SL): <b>{format_price(s['sl'])}</b></div>"
            f"</div>",
            unsafe_allow_html=True
        )
else:
    st.info("لا توجد توصيات شراء حالياً.")


# ---------- تفصيل العملات ----------
def coin_row_html(c):
    t_c, b_c, br_c = get_style_colors(c['net'])
    return (
        f"<div style='display:flex; justify-content:space-between; align-items:center; "
        f"background:{b_c}; border:1px solid {br_c}; border-radius:10px; padding:8px 12px; margin-bottom:6px;'>"
        f"<div>"
        f"<div style='font-size:15px; font-weight:bold;'>🪙 {c['name']}</div>"
        f"<div style='font-size:12px; color:#94a3b8;'>✅ {c['w']} &nbsp; ❌ {c['l']} &nbsp; ⚖️ {c['be']}</div>"
        f"</div>"
        f"<div style='text-align:left;'>"
        f"<div style='font-size:16px; font-weight:bold; color:{t_c};'>{format_usd(c['net'])}</div>"
        f"<div style='font-size:11px; color:#64748b;'>محققة {format_usd(c['real'])} | عائمة {format_usd(c['flt'])}</div>"
        f"</div>"
        f"</div>"
    )


def render_group(title, coins):
    if not coins:
        return
    total = sum(c['net'] for c in coins)
    st.markdown(f"**{title} ({len(coins)}) — المجموع: {format_usd(total)}**")
    st.markdown("".join(coin_row_html(c) for c in coins), unsafe_allow_html=True)


st.markdown("### 📊 تفصيل العملات")
if coin_stats:
    winners = sorted([c for c in coin_stats if c['net'] > 0.004], key=lambda x: x['net'], reverse=True)
    losers = sorted([c for c in coin_stats if c['net'] < -0.004], key=lambda x: x['net'])
    neutral = [c for c in coin_stats if abs(c['net']) <= 0.004]

    render_group("🟢 العملات الرابحة", winners)
    render_group("🔴 العملات الخاسرة", losers)
    if neutral:
        st.caption("⚪ بدون صفقات أو متعادلة: " + "، ".join(c['name'] for c in neutral))
else:
    st.info("لا توجد بيانات لعرض التفصيل.")


# ---------- صافي الأشهر السابقة (1h فقط) ----------
def month_row_html(year, month, rec):
    net, w, l, be = rec
    t_c, b_c, br_c = get_style_colors(net)
    return (
        f"<div style='display:flex; justify-content:space-between; align-items:center; "
        f"background:{b_c}; border:1px solid {br_c}; border-radius:10px; padding:8px 12px; margin-bottom:6px;'>"
        f"<div>"
        f"<div style='font-size:15px; font-weight:bold;'>📅 {ARABIC_MONTHS[month]} {year}</div>"
        f"<div style='font-size:12px; color:#94a3b8;'>✅ {w} &nbsp; ❌ {l} &nbsp; ⚖️ {be}</div>"
        f"</div>"
        f"<div style='font-size:17px; font-weight:bold; color:{t_c};'>{format_usd(net)}</div>"
        f"</div>"
    )


st.markdown("### 🗓️ صافي الربح للأشهر السابقة (فريم 1h)")
st.caption("نفس الإعدادات الحالية، على فريم 1h دائماً. الصفقة تُنسب للشهر الذي أُغلقت فيه.")

with st.spinner("جاري حساب الأشهر السابقة..."):
    hist_months, hist_failed, hist_start = monthly_history(cfg)

now_key = (now_utc.year, now_utc.month)
hist_keys = []
for key in hist_months:
    if key >= now_key:
        continue
    m_start = datetime(key[0], key[1], 1, tzinfo=timezone.utc)
    if hist_start is not None and m_start < hist_start:
        continue
    hist_keys.append(key)

hist_keys = sorted(hist_keys, reverse=True)[:HISTORY_MONTHS]

if hist_keys:
    hist_total = sum(hist_months[k][0] for k in hist_keys)
    h_col, h_bg, h_brd = get_style_colors(hist_total)
    st.markdown(
        f"<div style='background:{h_bg}; border:2px solid {h_brd}; border-radius:12px; padding:10px; text-align:center; margin-bottom:10px;'>"
        f"<div style='font-size:13px; color:#94a3b8;'>مجموع {len(hist_keys)} شهر</div>"
        f"<div style='font-size:24px; font-weight:bold; color:{h_col};'>{format_usd(hist_total)}</div>"
        f"</div>",
        unsafe_allow_html=True
    )
    rows_html = "".join(month_row_html(k[0], k[1], hist_months[k]) for k in hist_keys)
    st.markdown(rows_html, unsafe_allow_html=True)
else:
    st.info("لا توجد بيانات كافية للأشهر السابقة.")

if hist_failed:
    st.caption("تعذّر جلب التاريخ الطويل لـ: " + "، ".join(hist_failed))

if failed_coins:
    st.warning("تعذّر جلب بيانات: " + "، ".join(failed_coins))