"""같은 신호를 길게 들고 있으면 어떤가. 결과는 화면 출력.

B. 과매도 신호(RSI(3)<10, 변동성 상위 절반): 엔진 청산(첫 상승 마감) vs 20·60·120거래일 보유. 같은 날 코스피를 산 것과 비교(초과).
C. 하락 구간 매수: 코스피가 1년 고점보다 15%/25% 넘게 빠진 날 거래대금 30억 이상 전 종목을 종가에 사서 20·60·120일 보유.
"""
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "10-scripts"))
import itest as T  # 10-scripts의 검증 틀
from app.core.market_rules import round_down_tick

T.init()
mk = T.G["market"]
K = mk.indexes["KOSPI"]
kc = {d: float(K.close[t]) for t, d in enumerate(mk.calendar)}
kix = {d: t for t, d in enumerate(mk.calendar)}
H = (20, 60, 120)
END = mk.calendar[-1]


def k_ret(d0, t1_day):
    return kc[t1_day] / kc[d0] - 1


def engine_exit(f, e):
    for t in range(e, min(e + 6, len(f.close))):
        if t - e >= 5:
            return t, float(f.open[t])
        if f.close[t] > f.close[t - 1]:
            return (t + 1, float(f.open[t + 1])) if t + 1 < len(f.close) else (None, None)
    return None, None


rows = []
for code, f in mk.stocks.items():
    for i in range(30, len(f.close) - 2):
        if not (f.f["rsi3"][i] < 10 and f.f["atr_pct_rank"][i] >= 50):
            continue
        v = f.f["value20"][i]
        if np.isnan(v) or v < T.G["limits"].min_avg_value or f.day(i) < date(2024, 8, 26):
            continue
        lim = round_down_tick(float(f.low[i]) * 0.99)
        if f.low[i + 1] > lim:
            continue
        e, px = i + 1, min(float(f.open[i + 1]), lim)
        r = {"day": f.day(e)}
        t, sx = engine_exit(f, e)
        if t is not None:
            r["엔진 청산"] = T.net_return(px, sx)
            r["엔진 청산_k"] = r["엔진 청산"] - (kc[f.day(t)] / kc[f.day(e)] - 1)
            r["엔진 청산_일"] = t - e
        for h in H:
            if e + h < len(f.close):
                r[f"{h}일"] = T.net_return(px, float(f.close[e + h]))
                r[f"{h}일_k"] = r[f"{h}일"] - (kc[f.day(e + h)] / kc[f.day(e)] - 1)
                lo = float(np.min(f.low[e : e + h + 1]))
                r[f"{h}일_최저"] = lo / px - 1
        rows.append(r)
B = pd.DataFrame(rows)
W = {"2.3년": (date(2024, 8, 26), END), "24.08~25.08": (date(2024, 8, 26), date(2025, 8, 31)),
     "25.09~26.09": (date(2025, 9, 1), date(2026, 9, 30)), "폭락기 10/1~": (date(2026, 10, 1), END)}
print("B. 과매도 신호(저가 −1% 지정가 체결분)")
for w, (a, b) in W.items():
    x = B[(B.day >= a) & (B.day <= b)]
    parts = [f"엔진 청산(평균 {x['엔진 청산_일'].mean():.1f}일) {x['엔진 청산'].mean():+.2%} 초과 {x['엔진 청산_k'].mean():+.2%}"]
    for h in H:
        y = x.dropna(subset=[f"{h}일"])
        if len(y):
            parts.append(f"{h}일 {len(y)}건 {y[f'{h}일'].mean():+.2%} 초과 {y[f'{h}일_k'].mean():+.2%} 승{(y[f'{h}일'] > 0).mean():.0%} 중간최저 {y[f'{h}일_최저'].median():+.1%}")
    print(f"  {w:12s} {len(x)}건 | " + " | ".join(parts))

print("\nC. 코스피가 1년 고점보다 크게 빠진 날 전 종목 매수(종가) → N일 뒤 종가")
kser = pd.Series(kc)
dd = kser / kser.rolling(250, min_periods=120).max() - 1
for th in (0.0, 0.15, 0.25):
    days = [d for d in dd.index if d >= date(2024, 1, 2) and (dd[d] <= -th if th else True)]
    out = {h: [] for h in H}
    kout = {h: [] for h in H}
    for d in days:
        t = kix[d]
        for h in H:
            if t + h >= len(mk.calendar):
                continue
            d1 = mk.calendar[t + h]
            kout[h].append(kc[d1] / kc[d] - 1)
            rs = []
            for code, f in mk.stocks.items():
                i = f.index_of(d)
                j = f.index_of(d1)
                if i is None or j is None or np.isnan(f.f["value20"][i]) or f.f["value20"][i] < T.G["limits"].min_avg_value:
                    continue
                rs.append(T.net_return(float(f.close[i]), float(f.close[j])))
            if rs:
                out[h].append(np.mean(rs))
    label = "모든 날(기준)" if not th else f"고점 −{th:.0%} 넘게 빠진 날"
    print(f"  {label:18s} 날 {len(days)}일 | " + " | ".join(
        f"{h}일: 종목 {np.mean(out[h]):+.1%} 코스피 {np.mean(kout[h]):+.1%} ({len(out[h])}일)" if out[h] else f"{h}일: 아직 모름" for h in H))
