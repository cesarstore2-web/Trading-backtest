def wma(s, n):
    w = np.arange(1, n + 1)
    return s.rolling(n).apply(lambda x: np.dot(x, w) / w.sum(), raw=True)


def htf_state(df, sym, interval, mins, fast, slow, kind):
    """True حيث المتوسط السريع فوق البطيء على فريم أعلى (آخر شمعة مغلقة فقط)."""
    h = load_symbol(sym, interval, mins, warm_days=90)
    f = ema(h["close"], fast)
    s = ema(h["close"], slow) if kind == "ema" else wma(h["close"], slow)
    st_ = pd.DataFrame({"avail": h["time"] + pd.Timedelta(minutes=mins),
                        "up": ((f > s) & s.notna()).values})
    step = df["time"].iloc[1] - df["time"].iloc[0]
    left = pd.DataFrame({"t": df["time"] + step})
    m = pd.merge_asof(left, st_, left_on="t", right_on="avail", direction="backward")
    return m["up"].fillna(False).astype(bool).values