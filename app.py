import streamlit as st
import pandas as pd
import numpy as np
import requests

st.set_page_config(page_title="ماسح توصيات باينانس - 1H", layout="centered")

# جلب بيانات تيليجرام من Streamlit Secrets
TELEGRAM_BOT_TOKEN = st.secrets.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = st.secrets.get("TELEGRAM_CHAT_ID", "686708451")

if "sent_alerts" not in st.session_state:
    st.session_state.sent_alerts = set()

def send_telegram_msg(text):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    url = f"https://telegram.org{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": text, "parse_mode": "Markdown"}
    try:
        r = requests.post(url, json=payload, timeout=10)
        return r.status_code == 200
    except Exception:
        return False

# عملات باينانس الـ 16
BINANCE_PAIRS = [
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "AVAXUSDT",
    "NEARUSDT", "SUIUSDT", "APTUSDT", "INJUSDT",
    "SEIUSDT", "TIAUSDT", "RENDERUSDT", "ARBUSDT",
    "DOTUSDT", "LINKUSDT", "ADAUSDT", "HBARUSDT"
]

# إعدادات الاستراتيجية الثابتة
TIMEFRAME = "1h"
MIN_BUY_RATIO = 80.0
ZONE_LOOKBACK = 100
ATR_LEN = 13
ATR_MULT = 2.3
RR_RATIO = 2.3

# رأس الصفحة وزر التحديث
col_title, col_btn = st.columns([3, 1])
with col_title:
    st.markdown("## 🎯 توصيات باينانس (1H)")
with col_btn:
    if st.button("🔄 تحديث"):
        st.cache_data.clear()
        st.rerun()

st.caption("العملات: 16 | الفريم: 1 ساعة | ضغط الشراء ≥ 80% عند الدعم")

def calc_atr(df, length):
    hl = df['High'] - df['Low']
    hc = (df['High'] - df['Close'].shift()).abs()
    lc = (df['Low'] - df['Close'].shift()).abs()
    tr = pd.concat([hl, hc, lc], axis=1).max(axis=1)
    return tr.ewm(alpha=1.0 / length, adjust=False).mean()

@st.cache_data(ttl=120)
def fetch_binance_klines(symbol):
    url = "https://binance.com"
    params = {"symbol": symbol, "interval": TIMEFRAME, "limit": 150}
    try:
        r = requests.get(url, params=params, timeout=10)
        data = r.json()
        if not isinstance(data, list) or len(data) == 0:
            return pd.DataFrame()
        df = pd.DataFrame(data, columns=[
            'Open_time', 'Open', 'High', 'Low', 'Close', 'Volume',
            'Close_time', 'QAV', 'Trades', 'TBBAV', 'TBQAV', 'Ignore'
        ])
        for col in ['Open', 'High', 'Low', 'Close', 'Volume']:
            df[col] = df[col].astype(float)
        df['Open_time'] = pd.to_datetime(df['Open_time'], unit='ms')
        return df
    except Exception:
        return pd.DataFrame()

def check_signal(df, symbol):
    if len(df) < ZONE_LOOKBACK + 5:
        return None
    df = df.copy()
    df['ATR'] = calc_atr(df, ATR_LEN)
    df['Vol_MA'] = df['Volume'].rolling(window=10).mean()

    # فحص آخر شمعة مغلقة (-2) والشمعة الحالية (-1)
    for idx, status in [(-2, "مؤكدة (شمعة مغلقة)"), (-1, "قيد التشكّل (حالية)")]:
        row = df.iloc[idx]
        if pd.isna(row['ATR']) or pd.isna(row['Vol_MA']):
            continue

        high_p, low_p, close_p, open_p, vol = row['High'], row['Low'], row['Close'], row['Open'], row['Volume']
        c_range = high_p - low_p
        buy_ratio = ((close_p - low_p) / c_range * 100.0) if (c_range > 0 and vol > 0) else 50.0

        # شروط الدخول
        cond_bullish = close_p > open_p
        cond_buy_press = buy_ratio >= MIN_BUY_RATIO
        cond_volume = vol >= (row['Vol_MA'] * 0.8)

        if cond_bullish and cond_buy_press and cond_volume:
            end_pos = len(df) + idx
            window_lows = df.iloc[end_pos - ZONE_LOOKBACK : end_pos]['Low'].values
            support = np.min(window_lows)
            tolerance = support * 0.005

            if (low_p <= (support + tolerance)) and (close_p >= support):
                sl_dist = row['ATR'] * ATR_MULT
                if sl_dist > 0:
                    entry = close_p
                    sl = entry - sl_dist
                    tp = entry + (sl_dist * RR_RATIO)
                    coin_name = symbol.replace("USDT", "/USDT")
                    return {
                        "coin": coin_name,
                        "status": status,
                        "is_closed": (idx == -2),
                        "buy_ratio": round(buy_ratio, 1),
                        "entry": entry,
                        "sl": sl,
                        "tp": tp,
                        "time": str(row['Open_time'])
                    }
    return None

def format_price(p):
    return f"{p:.4f}" if p < 10 else f"{p:.2f}"

signals = []
with st.spinner("جاري مسح عملات باينانس..."):
    for sym in BINANCE_PAIRS:
        df_k = fetch_binance_klines(sym)
        if not df_k.empty:
            sig = check_signal(df_k, sym)
            if sig:
                signals.append(sig)
                # إرسال تنبيه تيليجرام مرة واحدة فقط لكل إشارة
                alert_key = f"{sig['coin']}_{sig['time']}_{sig['status']}"
                if alert_key not in st.session_state.sent_alerts:
                    msg = (
                        f"🚨 *توصية شراء باينانس (1H)*\n\n"
                        f"🪙 *العملة:* `{sig['coin']}`\n"
                        f"📌 *الحالة:* {sig['status']}\n"
                        f"💪 *ضغط الشراء:* {sig['buy_ratio']}%\n"
                        f"🔵 *الدخول:* `{format_price(sig['entry'])}`\n"
                        f"🟢 *الهدف (TP):* `{format_price(sig['tp'])}`\n"
                        f"🔴 *وقف الخسارة (SL):* `{format_price(sig['sl'])}`"
                    )
                    if send_telegram_msg(msg):
                        st.session_state.sent_alerts.add(alert_key)

# --- عرض التوصيات ببطاقات ملونة وخط عريض ---
if signals:
    for s in signals:
        badge_bg = "#16a34a" if s["is_closed"] else "#d97706"
        border_col = "#22c55e" if s["is_closed"] else "#f59e0b"
        
        st.markdown(
            f"""
            <div style="border:2px solid {border_col}; border-radius:14px; padding:16px; margin-bottom:16px; background-color:rgba(255,255,255,0.03);">
                <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px;">
                    <span style="font-size:24px; font-weight:900; color:#f8fafc;">🪙 {s['coin']}</span>
                    <span style="background-color:{badge_bg}; color:white; padding:4px 10px; border-radius:8px; font-size:13px; font-weight:bold;">{s['status']}</span>
                </div>
                <div style="font-size:14px; color:#94a3b8; margin-bottom:12px; font-weight:bold;">
                    💪 ضغط الشراء: <span style="color:#38bdf8;">{s['buy_ratio']}%</span>
                </div>
                <div style="display:grid; grid-template-columns: 1fr 1fr 1fr; gap:8px; text-align:center;">
                    <div style="background-color:rgba(59,130,246,0.15); border:1px solid #3b82f6; border-radius:10px; padding:10px;">
                        <div style="font-size:13px; color:#93c5fd; font-weight:bold;">🔵 الدخول</div>
                        <div style="font-size:19px; font-weight:900; color:#60a5fa; direction:ltr;">{format_price(s['entry'])}</div>
                    </div>
                    <div style="background-color:rgba(34,197,94,0.15); border:1px solid #22c55e; border-radius:10px; padding:10px;">
                        <div style="font-size:13px; color:#86efac; font-weight:bold;">🟢 الهدف TP</div>
                        <div style="font-size:19px; font-weight:900; color:#4ade80; direction:ltr;">{format_price(s['tp'])}</div>
                    </div>
                    <div style="background-color:rgba(239,68,68,0.15); border:1px solid #ef4444; border-radius:10px; padding:10px;">
                        <div style="font-size:13px; color:#fca5a5; font-weight:bold;">🔴 الوقف SL</div>
                        <div style="font-size:19px; font-weight:900; color:#f87171; direction:ltr;">{format_price(s['sl'])}</div>
                    </div>
                </div>
            </div>
            """,
            unsafe_allow_html=True
        )
else:
    st.markdown(
        """
        <div style="border:1px dashed #64748b; border-radius:12px; padding:24px; text-align:center; color:#94a3b8; font-size:17px; font-weight:bold;">
            ⏳ لا توجد توصيات مطابقة للشروط حالياً على فريم الساعة.
        </div>
        """,
        unsafe_allow_html=True
    )
