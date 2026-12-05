"""'코스피가 크게 빠진 날, 더 크게 빠진 종목을 장 막판에 사서 다음 날 판다'를 깊게 본다.

진입 두 가지:
  일봉: 그날 종가(장 마감 동시호가)
  1시간봉: 15시 판단(14시 봉 종가 기준으로 코스피·종목 하락률을 보고), 그 가격에 산다(15:00~15:20 연속매매)
청산: next_open / next_close / close2. 비용 왕복 약 0.33%. 날짜로 묶은 t도 본다(같은 날 신호가 몰린다).
"""
import pickle
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import itest as T

T.init()
mk, regs = T.G["market"], T.G["regs"]
HB = pickle.load(open(Path(__file__).parent.parent / "08-scripts" / "hourly_clean.pkl", "rb"))[0]
cal = mk.calendar
print("일봉 시작", cal[0], "1시간봉 시작", min(HB["KOSPI"]))
K = mk.indexes["KOSPI"]
kret = {cal[t]: float(K.close[t] / K.close[t - 1] - 1) for t in range(1, len(cal))}
kprev = {cal[t]: float(K.close[t - 1]) for t in range(1, len(cal))}
W = {"24.08~25.08": (date(2024, 8, 26), date(2025, 8, 31)), "25.09~26.08": (date(2025, 9, 1), date(2026, 8, 31)),
     "26.09": (date(2026, 9, 1), date(2026, 9, 30)), "폭락기 10/1~11/19": (date(2026, 10, 1), date(2026, 11, 19)),
     "11/20~12/4": (date(2026, 11, 20), date(2026, 12, 4))}
START = date(2024, 8, 26)

rows = []
for code, f in mk.stocks.items():
    hb = HB.get(code, {})
    for i in range(21, len(f.close) - 2):
        day = f.day(i)
        if day < START or not T.liquid(code, i):
            continue
        pc = float(f.close[i - 1])
        ex = {"next_open": float(f.open[i + 1]), "next_close": float(f.close[i + 1]), "close2": float(f.close[i + 2])}
        r = regs.get(T.G["prev_day"].get(day))
        base = {"code": code, "day": day, "regime": bool(r and r.allow_new_buys)}
        # 일봉: 종가 기준
        rows.append({**base, "src": "종가", "k": kret.get(day, 0), "s": float(f.close[i]) / pc - 1, "px": float(f.close[i]), **ex})
        # 1시간봉: 15시(14시 봉 종가) 기준
        a, ka = hb.get(day), HB["KOSPI"].get(day)
        if a is not None and ka is not None and day in kprev:
            rows.append({**base, "src": "15시", "k": float(ka[5, 3]) / kprev[day] - 1, "s": float(a[5, 3]) / pc - 1, "px": float(a[5, 3]), **ex})
df = pd.DataFrame(rows)
df.to_pickle(Path(__file__).parent / "panic_rows.pkl")


def stat(x, e):
    if x.empty:
        return "    0건"
    net = x.apply(lambda r: T.net_return(r.px, r[e]), axis=1)
    dm = net.groupby(x.day).mean()
    t = dm.mean() / (dm.std(ddof=1) / np.sqrt(len(dm))) if len(dm) > 2 and dm.std(ddof=1) > 0 else np.nan
    return f"{len(x):5d}건/{len(dm):3d}일 {net.mean():+.2%} 날평균 {dm.mean():+.2%} t{t:+.1f} 승{(net > 0).mean():.0%}"


for src in ("종가", "15시"):
    for kd in (0.015, 0.02, 0.03):
        for sd in (0.06, 0.08, 0.10):
            x = df[(df.src == src) & (df.k <= -kd) & (df.s <= -sd)]
            for e in ("next_open", "next_close", "close2"):
                wins = []
                for w, (a, b) in W.items():
                    y = x[(x.day >= a) & (x.day <= b)]
                    wins.append(f"{T.net_return(1, 1) * 0 + (y.apply(lambda r: T.net_return(r.px, r[e]), axis=1).mean() if len(y) else np.nan):+.2%}({len(y)})")
                print(f"{src} 코스피−{kd:.1%} 종목−{sd:.0%} {e:10s} {stat(x, e)} | " + " ".join(wins), flush=True)
