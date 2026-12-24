"""엔진에 넣을 모양 그대로: 월말에 고른 K개를 자리마다 1/K씩 사고, 목록에서 빠질 때까지 그대로 들고 간다(비중 다시 맞추지 않음).
목록은 월말 종가로 정하고, 달 중에는 바뀌지 않는다. 비상 손절 -25%. 한 번에 통째로 사고판다."""
import sys
from etf import *
from combo import trend_top, line

def hold_sim(target, k, *, start=20160104, whole=0, stop=0.25, share=1.0):
    t0 = int(np.searchsorted(days, start)); cash = float(whole or 1.0); qty, avg, eq, tr, bd = {}, {}, [], 0, 0
    want = list(target(max(m for m in month_end if m <= t0 - 1)))
    for t in range(t0, T):
        bought = False
        px = lambda c: O[c][t] if not np.isnan(O[c][t]) else C[c][t]
        for c in [c for c in qty if c not in want]:
            p = px(c) * (1 - SLIP); g = (p - avg[c]) * qty[c]
            cash += p * qty[c] * (1 - FEE) - (0 if c in FREE else max(0.0, g) * TAX); del qty[c], avg[c]; tr += 1
        total = cash + sum(q * px(c) for c, q in qty.items())
        for c in want:
            if c in qty or c in stopped: continue
            p = px(c) * (1 + SLIP); d = min(total * share / k, cash / (1 + FEE)) / p
            if whole: d = np.floor(d + 1e-9)
            if d > 1e-9: qty[c], avg[c] = d, p; cash -= d * p * (1 + FEE); tr += 1; bought = True
        for c in list(qty):  # 비상 손절
            if C[c][t] <= avg[c] * (1 - stop):
                p = C[c][t] * (1 - SLIP); cash += p * qty[c] * (1 - FEE); del qty[c], avg[c]; stopped.add(c); tr += 1
        bd += bought
        eq.append(cash + sum(q * (C[c][t] if not np.isnan(C[c][t]) else avg[c]) for c, q in qty.items()))
        if t in MEs: want = list(target(t)); stopped.clear()
    return days[t0:], np.array(eq) / (whole or 1.0), tr, bd
stopped = set(); MEs = set(month_end.tolist())
def go(n, f, k, **kw):
    stopped.clear(); d, e, tr, bd = hold_sim(f, k, **kw); line(f"{n} (거래 {tr}, 매수일 {bd/len(d)*100:.1f}%)", d, e); return d, e
if __name__ == "__main__":
    for k in (2, 3, 4, 5): go(f"상위{k}", trend_top(ALL, k), k)
    go("7자산 균등", sma(ALL), 7)
    print("── 이평 길이·모멘텀 기간"); 
    for k in (3, 4):
        for n in (150, 250): go(f"상위{k} {n}일선", trend_top(ALL, k, n=n), k)
        for look in ((63, 126, 252), (21, 63, 126), (126,), (252,)): go(f"상위{k} {look}", trend_top(ALL, k, look=look), k)
    print("── 확인 날짜");
    base = set(MEs)
    for k in (3, 4):
        for s in (5, 10, 15):
            MEs.clear(); MEs.update(m + s for m in base if m + s < T - 1); go(f"상위{k} 월말+{s}일", trend_top(ALL, k), k)
    MEs.clear(); MEs.update(base)
    print("── 자산 하나씩 빼기 (상위3)")
    for out in ALL: go(f"{out} 빼고", trend_top(tuple(s for s in ALL if s != out), 3), 3)
    print("── 100만 원, 1주 단위"); 
    for k in (3, 4): go(f"상위{k} 100만", trend_top(ALL, k), k, whole=1_000_000); go(f"상위{k} 30만", trend_top(ALL, k), k, whole=300_000)
