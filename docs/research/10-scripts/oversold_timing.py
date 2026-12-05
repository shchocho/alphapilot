"""과매도 반등 신호(일봉 RSI(3)<10, ATR% 순위≥50)의 '언제 살까'를 장중 데이터로 비교한다.

신호일 D 장 마감 → D+1에 산다. 청산은 엔진 규칙 그대로: 산 날 포함 종가가 전날보다 높으면 다음 날 시가, 최대 5일, 비상 손절 −20%.
진입 방식:
  limit    : D 저가 −1% 지정가(지금 엔진). D+1 저가가 닿으면 min(시가, 지정가)
  limit0   : D 저가 지정가(−1% 없이)
  open     : D+1 시가
  h10      : D+1 10:00 가격(1시간봉: 9시 봉 종가) / 5분봉 09:55 봉 종가
  dip_rev  : D+1 15분봉이 시가 −x% 아래로 갔다가 직전 칸 고가 위로 끝나면 다음 5분봉 시가(5분봉만)
  close    : D+1 종가(장 마감 동시호가)
5분봉(9/8~12/4)과 1시간봉(2.3년) 두 가지로 잰다. 순위 8자리·계좌 한도 없이 신호 전부.
"""
import pickle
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
HB = pickle.load(open(Path(__file__).parent.parent / "08-scripts" / "hourly_clean.pkl", "rb"))[0]  # {code: {date: array(7,5)}} 9~15시


def exit_from(f, e: int, entry: float, stop: float) -> tuple[float, str, int] | None:
    """e = 산 날 인덱스. 엔진 청산 규칙."""
    for t in range(e, min(e + 6, len(f.close))):
        if t > e and float(f.open[t]) <= stop:
            return float(f.open[t]), "stop", t
        if float(f.low[t]) <= stop and t > e:
            return stop, "stop", t
        if t - e >= 5:  # 최대 보유일
            return float(f.open[t]), "time", t
        if float(f.close[t]) > float(f.close[t - 1]):
            if t + 1 >= len(f.close):
                return None
            return float(f.open[t + 1]), "up_close", t + 1
    return None


def signals():
    for code, f in mk.stocks.items():
        r3, ar = f.f["rsi3"], f.f["atr_pct_rank"]
        for i in range(30, len(f.close) - 2):
            if not (r3[i] < 10 and ar[i] >= 50):
                continue
            v = f.f["value20"][i]
            if np.isnan(v) or v < T.G["limits"].min_avg_value:
                continue
            yield code, f, i


def entries_5m(code, f, i, dip=0.02):
    """D+1의 5분봉 기준 진입가들."""
    day1 = f.day(i + 1)
    dy = T.G["days"].get(day1, {}).get(code)
    if dy is None:
        return None
    lim = round_down_tick(float(f.low[i]) * 0.99)
    lim0 = round_down_tick(float(f.low[i]))
    o1, l1 = float(f.open[i + 1]), float(f.low[i + 1])
    out = {"open": o1, "close": float(f.close[i + 1])}
    out["limit"] = min(o1, lim) if l1 <= lim else None
    out["limit0"] = min(o1, lim0) if l1 <= lim0 else None
    j = T.SLOT5.index("09:55")
    out["h10"] = float(dy.a5[j, 3]) if not np.isnan(dy.a5[j, 3]) else None
    a, armed = dy.a15, False
    out["dip_rev"] = None
    for k in range(1, 22):
        if np.isnan(a[k, 3]):
            continue
        if a[k, 3] <= o1 * (1 - dip):
            armed = True
            continue
        if armed and a[k, 3] > a[k - 1, 1]:
            e = T.entry_after(dy, k)
            out["dip_rev"] = e[1] if e else None
            break
    return out


def entries_1h(code, f, i):
    hb = HB.get(code, {}).get(f.day(i + 1))
    if hb is None:
        return None
    lim = round_down_tick(float(f.low[i]) * 0.99)
    lim0 = round_down_tick(float(f.low[i]))
    o1, l1 = float(f.open[i + 1]), float(f.low[i + 1])
    return {"open": o1, "close": float(f.close[i + 1]), "limit": min(o1, lim) if l1 <= lim else None,
            "limit0": min(o1, lim0) if l1 <= lim0 else None, "h10": float(hb[0, 3]) if hb[0, 3] > 0 else None,
            "h14": float(hb[5, 3]) if hb[5, 3] > 0 else None}


rows = []
for code, f, i in signals():
    for src, fn in (("5분봉", entries_5m), ("1시간봉", entries_1h)):
        ent = fn(code, f, i)
        if ent is None:
            continue
        for how, px in ent.items():
            if px is None:
                rows.append({"src": src, "how": how, "code": code, "day": f.day(i + 1), "filled": False})
                continue
            ex = exit_from(f, i + 1, px, px * 0.8)
            if ex is None:
                continue
            rows.append({"src": src, "how": how, "code": code, "day": f.day(i + 1), "filled": True, "entry": px, "exit": ex[0],
                         "why": ex[1], "hold": ex[2] - (i + 1), "net": T.net_return(px, ex[0])})
df = pd.DataFrame(rows)
df.to_pickle(Path(__file__).parent / "oversold_timing.pkl")
W = {"9월~12/4(5분봉 기간)": (date(2026, 9, 8), date(2026, 12, 4)), "폭락기 10/1~11/19": (date(2026, 10, 1), date(2026, 11, 19)),
     "11/20~12/4": (date(2026, 11, 20), date(2026, 12, 4)), "2.3년": (date(2024, 8, 26), date(2026, 12, 4)),
     "24.08~25.08": (date(2024, 8, 26), date(2025, 8, 31)), "25.09~26.09": (date(2025, 9, 1), date(2026, 9, 30))}
for src in ("5분봉", "1시간봉"):
    print(f"\n===== {src}")
    x = df[df.src == src]
    for name, (a, b) in W.items():
        y = x[(x.day >= a) & (x.day <= b)]
        if y.empty:
            continue
        parts = []
        for how, g in y.groupby("how"):
            fl = g[g.filled]
            dm = fl.groupby("day").net.mean()
            t = dm.mean() / (dm.std(ddof=1) / np.sqrt(len(dm))) if len(dm) > 2 and dm.std(ddof=1) > 0 else np.nan
            parts.append(f"{how} {len(fl)}/{len(g)}건 {fl.net.mean():+.2%}(t{t:+.1f})")
        print(f"{name:22s} " + " | ".join(parts))
