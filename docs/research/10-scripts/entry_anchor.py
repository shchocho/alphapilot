"""과매도 신호의 지정가 기준을 바꾸면 체결 수와 거래당 수익이 어떻게 변하나(일봉만, 계좌 한도 없음)."""
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import itest as T
from app.core.market_rules import round_down_tick

T.init()
mk = T.G["market"]


def exit_from(f, e):
    for t in range(e, min(e + 6, len(f.close))):
        if t - e >= 5:
            return float(f.open[t])
        if t > e and f.close[t] > f.close[t - 1] or t == e and f.close[t] > f.close[t - 1]:
            return float(f.open[t + 1]) if t + 1 < len(f.close) else None
    return None


V = {"저가−1%(지금)": lambda f, i: f.low[i] * 0.99, "저가": lambda f, i: f.low[i], "종가−2%": lambda f, i: f.close[i] * 0.98,
     "종가−3%": lambda f, i: f.close[i] * 0.97, "종가−4%": lambda f, i: f.close[i] * 0.96, "시가": None}
rows = []
for code, f in mk.stocks.items():
    for i in range(30, len(f.close) - 2):
        if not (f.f["rsi3"][i] < 10 and f.f["atr_pct_rank"][i] >= 50):
            continue
        v = f.f["value20"][i]
        if np.isnan(v) or v < T.G["limits"].min_avg_value:
            continue
        o1, l1 = float(f.open[i + 1]), float(f.low[i + 1])
        for name, fn in V.items():
            if fn is None:
                px = o1
            else:
                lim = round_down_tick(float(fn(f, i)))
                px = min(o1, lim) if l1 <= lim else None
            x = exit_from(f, i + 1) if px else None
            rows.append({"v": name, "day": f.day(i + 1), "filled": px is not None and x is not None,
                         "net": T.net_return(px, x) if px and x else np.nan})
df = pd.DataFrame(rows)
W = {"2.3년": (date(2024, 8, 26), date(2026, 12, 4)), "24.08~25.08": (date(2024, 8, 26), date(2025, 8, 31)),
     "25.09~26.09": (date(2025, 9, 1), date(2026, 9, 30)), "폭락기 10/1~11/19": (date(2026, 10, 1), date(2026, 11, 19)),
     "11/20~12/4": (date(2026, 11, 20), date(2026, 12, 4))}
for name in V:
    x = df[df.v == name]
    parts = []
    for w, (a, b) in W.items():
        y = x[(x.day >= a) & (x.day <= b)]
        fl = y[y.filled]
        dm = fl.groupby("day").net.mean()
        t = dm.mean() / (dm.std(ddof=1) / np.sqrt(len(dm))) if len(dm) > 2 else np.nan
        parts.append(f"{w} {len(fl)}/{len(y)} {fl.net.mean():+.2%} 합{fl.net.sum():+.0%} t{t:+.1f}")
    print(f"{name:10s} " + " | ".join(parts))
