"""ETF 추세 분산의 튼튼함 점검: 이평 길이, 확인 날짜, 자산 부분집합, 1주 단위·100만 원."""
import itertools, numpy as np
import etf as E
from etf import *
def run(f, **kw):
    d, e, tr, td = simulate(f, **kw); a, b, m, s = stats(d, e); h = int(np.searchsorted(d, 20210101))
    a1, _, m1, _ = stats(d[:h], e[:h]); a2, _, m2, _ = stats(d[h:], e[h:] / e[h - 1])
    return a, b, m, s, a1, m1, a2, m2, tr, td
def show(n, r): print(f"{n:<34} 누적 {r[0]*100:5.0f}% 연 {r[1]*100:5.1f}% MDD {r[2]*100:6.1f}% 샤프 {r[3]:4.2f} | 앞 {r[4]*100:4.0f}/{r[5]*100:4.0f} | 뒤 {r[6]*100:4.0f}/{r[7]*100:4.0f} | 거래 {r[8]}")
print("── 이평 길이(7자산 균등)");
for n in (100, 120, 150, 200, 250): show(f"{n}일선", run(sma(ALL, n)))
print("── 확인 날짜(월말에서 k거래일 뒤, 200일선)")
base = E.ME
for k in (0, 3, 6, 9, 12, 15, 18):
    E.ME = {m + k for m in base if m + k < T - 1}; show(f"월말+{k}일", run(sma(ALL)))
E.ME = set(range(4, T - 1, 5)); show("매주", run(sma(ALL)))
E.ME = set(range(T - 1)); show("매일", run(sma(ALL)))
E.ME = base
print("── 자산 부분집합(4개 이상, 200일선): 분포")
rows = []
for k in (4, 5, 6, 7):
    for sub in itertools.combinations(ALL, k): rows.append((sub, run(sma(sub))))
cagr = np.array([r[1] for _, r in rows]); mdd = np.array([r[2] for _, r in rows])
print(len(rows), "개: 연수익 최저/중앙/최고", *(f"{x*100:.1f}%" for x in (cagr.min(), np.median(cagr), cagr.max())), "MDD 최악/중앙", *(f"{x*100:.1f}%" for x in (mdd.min(), np.median(mdd))))
rows.sort(key=lambda r: r[1][1]); 
for s, r in rows[:3] + rows[-3:]: show("·".join(s), r)
print("── 순환 top3 같은 점검")
for look in (L4, L3, (21, 63, 126), (126,), (252,)): show(f"top3 {look}", run(rot(ALL, 3, look)))
for k in (0, 5, 10, 15):
    E.ME = {m + k for m in base if m + k < T - 1}; show(f"top3 월말+{k}일", run(rot(ALL, 3, L4)))
E.ME = base
print("── 추세 + 순환: 200일선 위인 것 가운데 모멘텀 상위 K, 자리마다 1/K")
def trend_top(slots, k, look=L4, n=200):
    def f(t):
        got = [(score(c, t, look), c) for x in slots if (c := pick(x, t)) and C[c][t] > np.nanmean(C[c][t - n + 1:t + 1])]
        got = sorted(((v, c) for v, c in got if v > 0), key=lambda r: -r[0])[:k]
        return {c: 1 / k for _, c in got}
    return f
for k in (2, 3, 4, 5): show(f"200일선 위 상위 {k}", run(trend_top(ALL, k)))
print("── 100만 원, 1주 단위")
for n, f in {"7자산 균등 200일선": sma(ALL), "순환 top3": rot(ALL, 3, L4), "200일선 위 상위 3": trend_top(ALL, 3), "200일선 위 상위 4": trend_top(ALL, 4)}.items():
    show(n + " 100만", run(f, whole=1_000_000)); show(n + " 3000만", run(f, whole=30_000_000))
