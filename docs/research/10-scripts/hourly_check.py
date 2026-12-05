"""11/20~12/4에 번 장중 '하락 매수' 규칙을 1시간봉 3년으로 다시 잰다. 결과: hourly_check.csv

1시간봉 칸 h(0..5 = 9~14시 봉)가 끝난 시각에 판단하고 그 봉 종가에 산다(다음 봉 시가와 거의 같다).
청산: close(그날 서버 종가) / next_open / next_close / close2(2일 뒤 종가). 비용은 itest.net_return(왕복 약 0.33%).
5분봉 결과와 같은 이름을 쓴다. 15분 RSI는 1시간봉 RSI(3)으로 바꿨다(근사).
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
KO = HB["KOSPI"]
EXITS = ("close", "next_open", "next_close", "close2")
W = {"24.08~25.08": (date(2024, 8, 26), date(2025, 8, 31)), "25.09~26.08": (date(2025, 9, 1), date(2026, 8, 31)),
     "26.09": (date(2026, 9, 1), date(2026, 9, 30)), "폭락기 10/1~11/19": (date(2026, 10, 1), date(2026, 11, 19)),
     "11/20~12/4": (date(2026, 11, 20), date(2026, 12, 4))}
ALL = (date(2024, 8, 26), date(2026, 12, 4))


def rsi3(closes: np.ndarray) -> float:
    d = np.diff(closes[-4:])
    up, dn = d[d > 0].sum(), -d[d < 0].sum()
    return 100.0 if dn == 0 else 100 - 100 / (1 + up / dn)


def kospi_first_drop(day, x):
    a = KO.get(day)
    if a is None:
        return None
    for h in range(6):
        if a[h, 3] <= a[0, 0] * (1 - x):
            return h
    return None


rows = []
for code, days in HB.items():
    f = mk.stocks.get(code)
    if f is None:
        continue
    prev_closes = None
    for day in sorted(days):
        a = days[day]
        i = f.index_of(day)
        closes_today = a[:6, 3]
        hist, prev_closes = prev_closes, closes_today
        if i is None or i < 21 or i + 2 >= len(f.close) or not (ALL[0] <= day <= ALL[1]) or not T.liquid(code, i):
            continue
        o = float(f.open[i])
        ex = {"close": float(f.close[i]), "next_open": float(f.open[i + 1]), "next_close": float(f.close[i + 1]),
              "close2": float(f.close[i + 2])}
        sig = {}
        for x in (0.02, 0.03, 0.05, 0.07):
            h = next((h for h in range(6) if a[h, 3] <= o * (1 - x)), None)
            if h is not None:
                sig[f"시가−{x:.0%}"] = h
            if a[5, 3] <= o * (1 - x):
                sig[f"15시에 시가−{x:.0%}"] = 5
        tp, vol = (a[:6, 1] + a[:6, 2] + a[:6, 3]) / 3, a[:6, 4]
        for x in (0.02, 0.03):
            for h in range(6):
                v = vol[: h + 1].sum()
                if v > 0 and a[h, 3] <= (tp[: h + 1] * vol[: h + 1]).sum() / v * (1 - x):
                    sig[f"VWAP−{x:.0%}"] = h
                    break
        if hist is not None:
            for h in range(6):
                seq = np.concatenate([hist, closes_today[: h + 1]])
                if rsi3(seq) < 10 and a[h, 3] <= o * 0.98:
                    sig["1시간 RSI3<10 +시가−2%"] = h
                    break
        for x in (0.01, 0.02, 0.03):
            h = kospi_first_drop(day, x)
            if h is not None:
                sig[f"코스피 시가−{x:.0%} 바스켓"] = h
        r = regs.get(T.G["prev_day"].get(day))
        for name, h in sig.items():
            px = float(a[h, 3])
            for e in EXITS:
                rows.append({"rule": name, "exit": e, "code": code, "day": day, "h": h, "net": T.net_return(px, ex[e]),
                             "regime": bool(r and r.allow_new_buys)})

df = pd.DataFrame(rows)


def stat(x):
    if x.empty:
        return 0, 0, np.nan, np.nan
    dm = x.groupby("day").net.mean()
    t = dm.mean() / (dm.std(ddof=1) / np.sqrt(len(dm))) if len(dm) > 2 and dm.std(ddof=1) > 0 else np.nan
    return len(x), len(dm), x.net.mean(), t


out = []
for (rule, e), g in df.groupby(["rule", "exit"]):
    row = {"규칙": rule, "청산": e}
    n, d, m, t = stat(g)
    row.update({"전체 건수": n, "전체 날": d, "전체 순": m, "전체 날짜t": t})
    n, d, m, t = stat(g[~g.regime])
    row.update({"국면 막힘 건수": n, "국면 막힘 순": m, "국면 막힘 t": t})
    for w, (a0, b0) in W.items():
        n, d, m, t = stat(g[(g.day >= a0) & (g.day <= b0)])
        row.update({f"{w} 건수": n, f"{w} 순": m})
    out.append(row)
res = pd.DataFrame(out)
res.to_csv(Path(__file__).parent / "hourly_check.csv", index=False, encoding="utf-8-sig")
for _, r in res.iterrows():
    win = sum(1 for w in W if r[f"{w} 순"] > 0)
    print(f"{r['규칙']:22s} {r['청산']:10s} 전체 {r['전체 건수']:5d}건/{r['전체 날']:3d}일 {r['전체 순']:+.2%} t{r['전체 날짜t']:+.1f} "
          f"| 막힘 {r['국면 막힘 순']:+.2%} | " + " ".join(f"{r[f'{w} 순']:+.2%}" for w in W) + f" | 플러스 구간 {win}/5")
