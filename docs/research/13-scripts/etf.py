"""ETF 순환(듀얼 모멘텀)·추세 필터. 월말 종가로 고르고 다음 거래일 시가에 바꾼다. 비용·세금 포함.

미리 정한 변형만 돌린다. 국내주식형(069500·229200)은 매매차익 비과세, 나머지는 이익에 15.4%.
"""
import numpy as np, sys
from pathlib import Path
z = np.load("../data/panel.npz"); days = z["days"]; codes = [str(c) for c in z["codes"]]; cube = z["cube"]
ix = {c: i for i, c in enumerate(codes)}
O = {c: cube[ix[c], 0].astype(float) for c in ix if c in ("069500","229200","133690","143850","360750","132030","411060","148070","261240","122630","KOSPI")}
C = {c: cube[ix[c], 3].astype(float) for c in O}
T = len(days); FEE, SLIP, TAX = 0.00015, 0.0005, 0.154
FREE = {"069500", "229200", "122630"}
month_end = np.array([t for t in range(T - 1) if days[t] // 100 != days[t + 1] // 100])

def roc(c, t, n):
    a = C[c]
    return a[t] / a[t - n] - 1 if t >= n and not np.isnan(a[t]) and not np.isnan(a[t - n]) else np.nan

def score(c, t, look):
    v = [roc(c, t, n) for n in look]
    return np.nan if any(np.isnan(v)) else float(np.mean(v))

SLOTS = {"한국": ("069500",), "코스닥": ("229200",), "나스닥": ("133690",), "S&P": ("360750", "143850"), "금": ("411060", "132030"), "국채": ("148070",), "달러": ("261240",)}

def pick(slot, t):  # 새 상품은 1년 치 봉이 쌓인 뒤부터
    for c in SLOTS[slot]:
        if t >= 252 and not np.isnan(C[c][t]) and not np.isnan(C[c][t - 252]): return c
    return None

def simulate(target, cash=1.0, start=20160104, end=99999999, whole=0):
    """target(t) → {코드: 비중}. 월말마다 부르고 다음 거래일 시가에 맞춘다. whole>0이면 시작 자금 whole원으로 1주 단위로만 산다."""
    t0 = int(np.searchsorted(days, start)); t1 = min(T, int(np.searchsorted(days, end, side="right")))
    if whole: cash = float(whole)
    qty, avg, eq, trades, trade_days = {}, {}, [], 0, 0
    pend = target(t0 - 1)
    for t in range(t0, t1):
        if pend is not None:
            px = {c: O[c][t] if not np.isnan(O[c][t]) else C[c][t] for c in set(qty) | set(pend)}
            val = cash + sum(q * px[c] for c, q in qty.items()); did = 0
            for c in list(qty):  # 줄이기
                want = val * pend.get(c, 0) / px[c]
                if whole: want = np.floor(want)
                if qty[c] - want > (0 if want == 0 else max(qty[c] * 0.1, 1 if whole else 0)) - 1e-12 and qty[c] > want:
                    d = qty[c] - want; p = px[c] * (1 - SLIP); gain = (p - avg[c]) * d
                    cash += p * d * (1 - FEE) - (0 if c in FREE else max(0.0, gain) * TAX); qty[c] = want; did += 1
                    if want <= 1e-12: del qty[c], avg[c]
            for c, w in pend.items():  # 늘리기
                p = px[c] * (1 + SLIP); want = val * w / p; have = qty.get(c, 0.0); d = min(want - have, cash / (p * (1 + FEE)))
                if whole: d = np.floor(d + 1e-9)
                if d > max(have * 0.1, 1e-12):
                    avg[c] = (avg.get(c, 0) * have + p * d) / (have + d); qty[c] = have + d; cash -= p * d * (1 + FEE); did += 1
            trades += did; trade_days += did > 0; pend = None
        eq.append(cash + sum(q * (C[c][t] if not np.isnan(C[c][t]) else avg[c]) for c, q in qty.items()))
        if t in ME: pend = target(t)
    return days[t0:t1], np.array(eq) / (whole or 1.0), trades, trade_days
ME = set(month_end.tolist())

def rot(slots, k, look, floor="국채"):
    def f(t):
        s = sorted(((score(c, t, look), c) for x in slots if (c := pick(x, t))), key=lambda r: -np.nan_to_num(r[0], nan=-9))
        good = [c for v, c in s[:k] if v > 0]
        out = {c: 1 / k for c in good}
        rest = 1 - sum(out.values())
        b = pick(floor, t) if floor else None
        if rest > 1e-9 and b and score(b, t, look) > 0: out[b] = out.get(b, 0) + rest
        return out
    return f

def sma(slots, n=200):
    def f(t):
        got = [c for x in slots if (c := pick(x, t))]
        return {c: 1 / len(got) for c in got if C[c][t] > np.nanmean(C[c][t - n + 1:t + 1])}
    return f
hold = lambda c: (lambda t: {c: 1.0})

def stats(d, e):
    y = (len(e)) / 246; dd = e / np.maximum.accumulate(e) - 1
    r = np.diff(e) / e[:-1]
    return e[-1] - 1, e[-1] ** (1 / y) - 1, dd.min(), r.mean() / r.std() * 246 ** .5
def by_year(d, e):
    out = {}; prev = 1.0
    for y in range(2016, 2027):
        m = np.where(d // 10000 == y)[0]
        if len(m): out[y] = e[m[-1]] / prev - 1; prev = e[m[-1]]
    return out
ALL = ("한국", "코스닥", "나스닥", "S&P", "금", "국채", "달러")
L4, L3 = (21, 63, 126, 252), (63, 126, 252)
V = {
    "KODEX200 보유": hold("069500"), "나스닥100 보유": hold("133690"), "S&P500(H) 보유": hold("143850"),
    "KODEX200 200일선": sma(("한국",)), "나스닥 200일선": sma(("나스닥",)),
    "4자산 균등 200일선": sma(("한국", "S&P", "금", "국채")), "7자산 균등 200일선": sma(ALL),
    "순환 top1 (1·3·6·12월)": rot(ALL, 1, L4), "순환 top2": rot(ALL, 2, L4), "순환 top3": rot(ALL, 3, L4),
    "순환 top1 (3·6·12월)": rot(ALL, 1, L3), "순환 top2 (3·6·12월)": rot(ALL, 2, L3), "순환 top3 (3·6·12월)": rot(ALL, 3, L3),
    "한국·나스닥·S&P·금 top1": rot(("한국", "나스닥", "S&P", "금"), 1, L4), "한국·나스닥·S&P·금 top2": rot(("한국", "나스닥", "S&P", "금"), 2, L4),
}
if __name__ == "__main__":
    print(f"{'':<26} 누적%   연%   MDD%  샤프 | 16-20% MDD | 21-26% MDD | 거래 |", " ".join(f"{y%100:>5}" for y in range(2016, 2027)))
    for n, f in V.items():
        d, e, tr, td = simulate(f)
        a, b, m, s = stats(d, e); h = int(np.searchsorted(d, 20210101))
        a1, _, m1, _ = stats(d[:h], e[:h]); a2, _, m2, _ = stats(d[h:], e[h:] / e[h - 1])
        yy = by_year(d, e)
        print(f"{n:<26} {a*100:6.0f} {b*100:5.1f} {m*100:6.1f} {s:5.2f} | {a1*100:5.0f} {m1*100:5.0f} | {a2*100:5.0f} {m2*100:5.0f} | {tr:4d} |", " ".join(f"{yy[y]*100:5.0f}" for y in yy))
