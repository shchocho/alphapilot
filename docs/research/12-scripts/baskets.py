"""하락 사다리의 '무엇을 살까': 코스피 낙폭이 5%p 단계를 처음 넘은 날, 고르는 규칙별 4종목을 다음 날 시가에 사서 들고 있는다.

청산: 코스피가 1년 고점 −10% 안으로 회복한 날 종가, 없으면 자료 끝(12/4) 종가. 비용 왕복 0.33%. 코스피(같은 기간)와 비교.
"""
import sys
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "06-scripts"))
from common import SERVER_LIMITS, load  # noqa: E402

market, regs = load()
cal = market.calendar
K = market.indexes["KOSPI"]
kc = K.close.astype(float)
n = len(cal)
hi = np.array([kc[max(0, t - 249): t + 1].max() for t in range(n)])
dd = kc / hi - 1
print("지표 키:", sorted(next(iter(market.stocks.values())).f.keys()))
COST = 0.0033


def pick(t, rule, k=4):
    day = cal[t]
    rows = []
    for code, f in market.stocks.items():
        i = f.index_of(day)
        if i is None or i < 252 or f.index_of(cal[t + 1]) is None:
            continue
        v = float(f.f["value20"][i])
        if np.isnan(v) or v < SERVER_LIMITS.min_avg_value:
            continue
        rs = float(market.rs_pct[code][i]) if code in market.rs_pct else np.nan
        c = float(f.close[i])
        from_hi = c / float(f.f["hi252"][i]) - 1
        s200 = float(f.f["sma200"][i]) if "sma200" in f.f else np.nan
        rows.append((code, v, rs, from_hi, c / s200 - 1 if s200 == s200 else np.nan))
    if rule == "거래대금 상위":
        rows.sort(key=lambda r: -r[1])
    elif rule == "상대강도 상위":
        rows = [r for r in rows if r[2] == r[2]]
        rows.sort(key=lambda r: -r[2])
    elif rule == "많이 빠진 종목":
        rows.sort(key=lambda r: r[3])
    elif rule == "덜 빠진 종목":
        rows.sort(key=lambda r: -r[3])
    elif rule == "200일선 위 + 거래대금":
        rows = [r for r in rows if r[4] == r[4] and r[4] > 0]
        rows.sort(key=lambda r: -r[1])
    elif rule == "전 종목":
        k = len(rows)
    return [r[0] for r in rows[:k]]


# 사건: 낙폭이 −15%부터 5%p 단계를 처음 넘은 날(−10% 안으로 회복하면 초기화)
events, level = [], 0
for t in range(252, n - 1):
    if dd[t] > -0.10:
        level = 0
    step = int(-dd[t] // 0.05)  # 3 = −15%, 4 = −20% …
    if step >= 3 and step > level:
        level = step
        events.append((t, step * 5))
RULES = ("전 종목", "거래대금 상위", "200일선 위 + 거래대금", "상대강도 상위", "덜 빠진 종목", "많이 빠진 종목")
print(f"\n{'산 날(다음 날 시가)':22s} 단계  코스피  " + "  ".join(f"{r:>10s}" for r in RULES) + "   청산")
tot = {r: [] for r in RULES}
for t, lvl in events:
    t_out = next((j for j in range(t + 1, n) if dd[j] > -0.10), n - 1)
    kret = kc[t_out] / float(K.open[t + 1]) - 1
    line = f"{cal[t + 1]} (신호 {cal[t]:%m/%d}) −{lvl}% {kret:+7.1%}  "
    for r in RULES:
        rs = []
        lows = []
        for code in pick(t, r):
            f = market.stocks[code]
            i0, i1 = f.index_of(cal[t + 1]), f.last_index_on_or_before(cal[t_out])
            px = float(f.open[i0])
            rs.append(float(f.close[i1]) / px * (1 - COST) - 1)
            lows.append(float(f.low[i0: i1 + 1].min()) / px - 1)
        x = float(np.mean(rs))
        tot[r].append((x - kret, x, float(np.mean(lows))))
        line += f"{x:+7.1%}({np.mean(lows):+.0%}) "
    print(line + f" {cal[t_out]}{' 보유중' if t_out == n - 1 and dd[t_out] <= -0.10 else ''}")
print("\n평균(코스피 초과 / 수익 / 중간 최저):")
for r in RULES:
    a = np.array(tot[r])
    print(f"  {r:18s} 초과 {a[:, 0].mean():+6.1%}  수익 {a[:, 1].mean():+6.1%}  중간 최저 {a[:, 2].mean():+6.1%}  코스피 이긴 사건 {(a[:, 0] > 0).mean():.0%}")
