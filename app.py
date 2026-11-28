import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
import requests
import calendar
from datetime import datetime, timezone

st.set_page_config(page_title="ماسح ضغط الشراء والدعوم", layout="centered")
st.markdown("<style>.main .block-container { direction: rtl; text-align: right; }</style>", unsafe_allow_html=True)

TRADE_AMOUNT = 100.0
FEE_RATE = 0.001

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


HALAL_COINS = {
    "BTC-USD": "Bitcoin", "ETH-USD": "Ethereum", "SOL-USD": "Solana",
    "AVAX-USD": "Avalanche", "NEAR-USD": "NEAR", "SUI20947-USD": "Sui",
    "APT21794-USD": "Aptos", "INJ-USD": "Injective", "SEI-USD": "Sei",
    "TIA22861-USD": "Celestia", "RENDER-USD": "Render", "ARB11841-USD": "Arbitrum",
    "DOT-USD": "Polkadot", "LINK-USD": "Chainlink", "ADA-USD": "Cardano",
    "HBAR-USD": "Hedera"
}

ARABIC_MONTHS = {
    1: "يناير", 2: "فبراير", 3: "مارس", 4: "أبريل",
    5: "مايو", 6: "يونيو", 7: "يوليو", 8: "أغسطس",
    9: "سبتمبر", 10: "أكتوبر", 11: "نوفمبر", 12: "ديسمبر"
}

# ---------- القيم الافتراضية (نفس إعداداتك الرابحة، والفلاتر مطفأة) ----------
timeframe = "1h"
min_buy_ratio = 80
zone_lookback = 100
atr_len = 13
atr_mult = 2.3
rr_ratio = 2.3
vol_mult = 0.8

use_trend = False
trend_len = 200
use_btc = False
btc_len = 50
use_be = False
be_trigger = 1.0
use_bigc = False
bigc_x = 1.5
use_cool = False
cool_bars = 8

st.markdown("<h2 style='text-align:center; margin-bottom:14px;'>📈 ماسح ضغط الشراء والدعوم — العملات الحلال</h2>", unsafe_allow_html=True)

monthly_card_placeholder = st.empty()
weeks_grid_placeholder = st.empty()

with st.expander("⚙️ الإعدادات", expanded=False):
    timeframe = st.selectbox("الإطار الزمني:", ["5m", "15m", "30m", "1h", "4h"], index=3)
    c1, c2 = st.columns(2)
    with c1:
        min_buy_ratio = st.number_input("نسبة سيطرة الشراء (%):", 51, 95, 80, 1)
    with c2:
        zone_lookback = st.number_input("نطاق البحث عن الدعوم:", 15, 200, 100, 5)
    r1, r2, r3 = st.columns(3)
    with r1:
        atr_len = st.number_input("ATR Length", 2, 100, 13, 1)
    with r2:
        atr_mult = st.number_input("ATR Multiplier (SL)", 0.1, 10.0, 2.3, 0.1)
    with r3:
        rr_ratio = st.number_input("Risk-to-Reward (1:X)", 0.1, 10.0, 2.3, 0.1)

    st.markdown("**🛡️ فلاتر تقليل الخسارة**")
    vol_mult = st.number_input("معامل الحجم (× المتوسط)", 0.5, 3.0, 0.8, 0.1)

    f1, f2 = st.columns(2)
    with f1:
        use_trend = st.checkbox("فلتر الاتجاه (فوق EMA)", value=False)
    with f2:
        trend_len = st.number_input("طول EMA الاتجاه", 20, 400, 200, 10)

    f3, f4 = st.columns(2)
    with f3:
        use_btc = st.checkbox("فلتر BTC (فوق EMA)", value=False)
    with f4:
        btc_len = st.number_input("طول EMA للبيتكوين", 10, 200, 50, 5)

    f5, f6 = st.columns(2)
    with f5:
        use_be = st.checkbox("Breakeven (نقل SL للدخول)", value=False)
    with f6:
        be_trigger = st.number_input("تفعيل عند +R", 0.3, 3.0, 1.0, 0.1)

    f7, f8 = st.columns(2)
    with f7:
        use_bigc = st.checkbox("تجاهل الشمعة الكبيرة", value=False)
    with f8:
        bigc_x = st.number_input("أقصى مدى (× ATR)", 0.5, 5.0, 1.5, 0.1)

    f9, f10 = st.columns(2)
    with f9:
        use_cool = st.checkbox("فترة تهدئة بعد SL", value=False)
    with f10:
        cool_bars = st.number_input("عدد الشموع", 1, 48, 8, 1)


def calc_atr(df, length):
    hl = df['High'] - df['Low']
    hc = (df['High'] - df['Close'].shift()).abs()
    lc = (df['Low'] - df['Close'].shift()).abs()
    tr = pd.concat([hl, hc, lc], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / length, adjust=False).mean()


@st.cache_data(ttl=300)
def fetch_yf_data(ticker, tf):
    yf_int = "1h" if tf == "4h" else tf
    df = yf.download(ticker, period="45d", interval=yf_int, progress=False)
    if df is None or df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    if df.index.tz is None:
        df.index = df.index.tz_localize('UTC')
    else:
        df.index = df.index.tz_convert('UTC')
    if tf == "4h":
        df = df.resample('4h').agg({'Open': 'first', 'High': 'max', 'Low': 'min', 'Close': 'last', 'Volume': 'sum'}).dropna()
    df = df.reset_index()
    first_col = df.columns[0]
    df = df.rename(columns={first_col: 'Open_time'})
    return df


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


def prepare(df, btc_df, cfg):
    df = df.copy()
    df['ATR'] = calc_atr(df, cfg['atr_len'])
    df['Vol_MA'] = df['Volume'].rolling(window=10).mean()
    df['EMA_T'] = df['Close'].ewm(span=cfg['trend_len'], adjust=False).mean()

    df['BTC_bull'] = 1.0
    if btc_df is not None and not btc_df.empty:
        b = btc_df.copy()
        b['E'] = b['Close'].ewm(span=cfg['btc_len'], adjust=False).mean()
        s = (b['Close'] > b['E']).astype(float)
        s.index = b['Open_time']
        s = s[~s.index.duplicated(keep='last')]
        df['BTC_bull'] = df['Open_time'].map(s).fillna(1.0)
    return df


def check_signal(df, pos, cfg):
    """يفحص شمعة واحدة (موضعها pos) ويعيد بيانات الإشارة أو None"""
    lookback = cfg['lookback']
    if pos < lookback or pos >= len(df):
        return None
    row = df.iloc[pos]
    if pd.isna(row['ATR']) or pd.isna(row['Vol_MA']):
        return None

    o, h, l, c, v = float(row['Open']), float(row['High']), float(row['Low']), float(row['Close']), float(row['Volume'])
    atr = float(row['ATR'])
    c_range = h - l
    buy_ratio = ((c - l) / c_range * 100.0) if (c_range > 0 and v > 0) else 50.0

    if not (c > o and buy_ratio >= cfg['buy_req'] and v >= float(row['Vol_MA']) * cfg['vol_mult']):
        return None

    sup = float(np.min(df.iloc[pos - lookback: pos]['Low'].values))
    if not (l <= sup * 1.005 and c >= sup):
        return None

    sl_dist = atr * cfg['atr_mult']
    if sl_dist <= 0:
        return None

    # ----- الفلاتر -----
    if cfg['use_trend'] and c < float(row['EMA_T']):
        return None
    if cfg['use_btc'] and float(row['BTC_bull']) < 0.5:
        return None
    if cfg['use_bigc'] and c_range > cfg['bigc_x'] * atr:
        return None

    return dict(buy_ratio=round(buy_ratio, 1), entry=c, sl_dist=sl_dist, time=str(row['Open_time']))


def analyze_coin(df, btc_df, name, cfg, month_start):
    min_bars = max(cfg['lookback'], cfg['atr_len']) + 5
    empty_wk = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}
    if len(df) < min_bars:
        return 0, 0, 0, 0.0, 0.0, empty_wk, None

    df = prepare(df, btc_df, cfg)
    rr = cfg['rr']

    # ----- التوصية الحالية -----
    live_sig = None
    for idx, status in [(-2, "مؤكدة (مغلقة)"), (-1, "قيد التشكّل")]:
        pos = len(df) + idx
        sg = check_signal(df, pos, cfg)
        if sg:
            live_sig = dict(
                coin=name, status=status, is_closed=(idx == -2),
                buy_ratio=sg['buy_ratio'], entry=sg['entry'],
                sl=sg['entry'] - sg['sl_dist'],
                tp=sg['entry'] + sg['sl_dist'] * rr,
                time=sg['time']
            )
            break

    # ----- الباكتست -----
    wins, losses, be_count = 0, 0, 0
    realized_profit, floating_profit = 0.0, 0.0
    wk_profits = dict(empty_wk)
    fees = TRADE_AMOUNT * FEE_RATE * 2

    month_indices = df.index[df['Open_time'] >= month_start].tolist()
    if len(month_indices) == 0:
        return 0, 0, 0, 0.0, 0.0, wk_profits, live_sig

    start_i = max(min_bars, int(month_indices[0]))
    total_len = len(df)
    last_close_price = float(df.iloc[-1]['Close'])

    i = start_i
    while i < total_len - 1:
        sg = check_signal(df, i, cfg)
        if sg:
            entry = sg['entry']
            sl_dist = sg['sl_dist']
            sl = entry - sl_dist
            tp = entry + sl_dist * rr
            be_active = False
            closed = False

            for j in range(i + 1, total_len - 1):
                fut = df.iloc[j]
                wk_idx = min(5, ((int(fut['Open_time'].day) - 1) // 7) + 1)

                # الأولوية للوقف (تقدير متحفظ داخل نفس الشمعة)
                if float(fut['Low']) <= sl:
                    if be_active:
                        pnl = -fees
                        be_count += 1
                    else:
                        pnl = -(TRADE_AMOUNT * (sl_dist / entry) + fees)
                        losses += 1
                    realized_profit += pnl
                    wk_profits[wk_idx] += pnl
                    closed = True
                    i = j + (cfg['cool_bars'] if (cfg['use_cool'] and not be_active) else 0)
                    break

                if float(fut['High']) >= tp:
                    pnl = TRADE_AMOUNT * ((tp - entry) / entry) - fees
                    wins += 1
                    realized_profit += pnl
                    wk_profits[wk_idx] += pnl
                    closed = True
                    i = j
                    break

                if cfg['use_be'] and (not be_active) and float(fut['High']) >= entry + sl_dist * cfg['be_trigger']:
                    be_active = True
                    sl = entry

            if not closed:
                floating_profit += TRADE_AMOUNT * ((last_close_price - entry) / entry) - fees
                break
        i += 1

    return wins, losses, be_count, realized_profit, floating_profit, wk_profits, live_sig


now_utc = datetime.now(timezone.utc)
month_start_utc = now_utc.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
_, days_in_month = calendar.monthrange(now_utc.year, now_utc.month)
month_name_ar = ARABIC_MONTHS[now_utc.month]

cfg = dict(
    buy_req=int(min_buy_ratio), lookback=int(zone_lookback), atr_len=int(atr_len),
    atr_mult=float(atr_mult), rr=float(rr_ratio), vol_mult=float(vol_mult),
    use_trend=use_trend, trend_len=int(trend_len),
    use_btc=use_btc, btc_len=int(btc_len),
    use_be=use_be, be_trigger=float(be_trigger),
    use_bigc=use_bigc, bigc_x=float(bigc_x),
    use_cool=use_cool, cool_bars=int(cool_bars),
)

tot_w, tot_l, tot_be = 0, 0, 0
tot_realized, tot_floating = 0.0, 0.0
agg_weeks = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.0}
live_signals = []
failed_coins = []
last_candle_str = ""

with st.spinner("جاري تحديث البيانات..."):
    try:
        btc_data = fetch_yf_data("BTC-USD", timeframe)
    except Exception:
        btc_data = pd.DataFrame()

    for ticker, name in HALAL_COINS.items():
        try:
            df_k = fetch_yf_data(ticker, timeframe)
            if df_k.empty:
                failed_coins.append(name)
                continue
            if not last_candle_str and len(df_k) >= 2:
                last_candle_str = df_k.iloc[-2]['Open_time'].strftime("%d-%m-%Y %H:%M UTC")

            w, l, be_c, r_prof, f_prof, w_profs, sig = analyze_coin(df_k, btc_data, name, cfg, month_start_utc)
            tot_w += w
            tot_l += l
            tot_be += be_c
            tot_realized += r_prof
            tot_floating += f_prof
            for k in range(1, 6):
                agg_weeks[k] += w_profs[k]

            if sig:
                live_signals.append(sig)
                alert_key = f"{sig['coin']}_{sig['time']}_{sig['status']}"
                if alert_key not in st.session_state.sent_alerts:
                    msg = (
                        f"🚨 *توصية شراء ({timeframe})*\n\n"
                        f"🪙 *العملة:* `{sig['coin']}`\n"
                        f"📌 *الحالة:* {sig['status']}\n"
                        f"💪 *ضغط الشراء:* {sig['buy_ratio']}%\n"
                        f"🔵 *الدخول:* `{format_price(sig['entry'])}`\n"
                        f"🟢 *الهدف (TP):* `{format_price(sig['tp'])}`\n"
                        f"🔴 *وقف الخسارة (SL):* `{format_price(sig['sl'])}`"
                    )
                    if send_telegram_msg(msg):
                        st.session_state.sent_alerts.add(alert_key)
        except Exception:
            failed_coins.append(name)
            continue

# ---------- بطاقة الشهر ----------
total_trades = tot_w + tot_l + tot_be
win_rate = (tot_w / total_trades * 100.0) if total_trades > 0 else 0.0
net_total = tot_realized + tot_floating
txt_col, bg_col, brd_col = get_style_colors(net_total)

active = []
if use_trend: active.append(f"EMA{int(trend_len)}")
if use_btc: active.append(f"BTC EMA{int(btc_len)}")
if use_be: active.append(f"BE {be_trigger}R")
if use_bigc: active.append(f"شمعة ≤{bigc_x}ATR")
if use_cool: active.append(f"تهدئة {int(cool_bars)}")
if vol_mult != 0.8: active.append(f"حجم ×{vol_mult}")
filters_txt = " • ".join(active) if active else "بدون فلاتر"

monthly_html = (
    f"<div style='background:{bg_col}; border:2px solid {brd_col}; border-radius:14px; padding:14px; text-align:center; margin-bottom:10px;'>"
    f"<div style='font-size:15px; color:#94a3b8;'>📅 أداء شهر {month_name_ar} {now_utc.year} — فريم {timeframe}</div>"
    f"<div style='font-size:32px; font-weight:bold; color:{txt_col}; margin:6px 0;'>{format_usd(net_total)}</div>"
    f"<div style='font-size:14px; color:#e2e8f0;'>✅ رابحة: {tot_w} &nbsp;|&nbsp; ❌ خاسرة: {tot_l} &nbsp;|&nbsp; ⚖️ تعادل: {tot_be} &nbsp;|&nbsp; 🎯 النسبة: {win_rate:.1f}%</div>"
    f"<div style='font-size:13px; color:#94a3b8; margin-top:4px;'>محققة: {format_usd(tot_realized)} &nbsp;|&nbsp; عائمة: {format_usd(tot_floating)}</div>"
    f"<div style='font-size:12px; color:#64748b; margin-top:4px;'>🛡️ {filters_txt}</div>"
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
            f"<div style='margin-top:6px;'>💪 ضغط الشراء: <b>{s['buy_ratio']}%</b></div>"
            f"<div>🔵 الدخول: <b>{format_price(s['entry'])}</b></div>"
            f"<div>🟢 الهدف (TP): <b>{format_price(s['tp'])}</b></div>"
            f"<div>🔴 وقف الخسارة (SL): <b>{format_price(s['sl'])}</b></div>"
            f"</div>",
            unsafe_allow_html=True
        )
else:
    st.info("لا توجد توصيات شراء حالياً.")

if failed_coins:
    st.warning("تعذّر جلب بيانات: " + "، ".join(failed_coins))