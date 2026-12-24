"""ETF 추세 분산과 종목 엔진을 같이 돌릴 때. 종목 엔진은 해마다 새 계좌로 돈 결과를 이어 붙였다."""
import json, numpy as np
from pathlib import Path
from etf import *
def trend_top(slots, k, look=L4, n=200):
    def f(t):
        got = [(score(c, t, look), c) for x in slots if (c := pick(x, t)) and C[c][t] > np.nanmean(C[c][t - n + 1:t + 1])]
        got = sorted(((v, c) for v, c in got if v > 0), key=lambda r: -r[0])[:k]
        return {c: 1 / k for _, c in got}
    return f
def engine(name, pre="y"):
    ds, es, base = [], [], 1.0
    for y in range(2016, 2027):
        v = json.loads(Path(f"../data/years/{pre}{y}.json").read_text(encoding="utf-8"))["variants"][name]
        ds += [int(d.replace("-", "")) for d in v["dates"]]; es += [base * x for x in v["curve"]]; base = es[-1]
    return np.array(ds), np.array(es)
def line(n, d, e):
    h = int(np.searchsorted(d, 20210101)); a, b, m, s = stats(d, e); a1, _, m1, _ = stats(d[:h], e[:h]); a2, _, m2, _ = stats(d[h:], e[h:] / e[h - 1]); yy = by_year(d, e)
    print(f"{n:<40} 누적 {a*100:5.0f}% 연 {b*100:5.1f}% MDD {m*100:6.1f}% 샤프 {s:4.2f} | 앞 {a1*100:4.0f}/{m1*100:4.0f} | 뒤 {a2*100:4.0f}/{m2*100:4.0f} |", " ".join(f"{yy[y]*100:4.0f}" for y in yy))
if __name__ == "__main__":
    eng = {n: engine(n) for n in ("지금(5기법)", "변동성돌파 뺌", "과매도 종가-3%", "둘 다", "과매도만", "과매도만 종가-3%", "터틀만", "VCP만")}
    d0 = eng["지금(5기법)"][0]
    cores = {}
    for n, f in {"7자산 200일선": sma(ALL), "200일선 위 상위3": trend_top(ALL, 3), "200일선 위 상위4": trend_top(ALL, 4)}.items():
        d, e, _, _ = simulate(f); cores[n] = (d, e)
        assert list(d) == list(d0), (len(d), len(d0))
    kd = cube[ix["KOSPI"], 3]; t0 = int(np.searchsorted(days, 20160104)); line("코스피", days[t0:], kd[t0:] / kd[t0 - 1])
    for n, (d, e) in eng.items(): line("종목 " + n, d, e)
    for n, (d, e) in cores.items(): line("ETF " + n, d, e)
    r = lambda e: np.concatenate([[e[0] - 1], np.diff(e) / e[:-1]])
    for cn, (d, ce) in cores.items():
        for en in ("지금(5기법)", "과매도만 종가-3%"):
            print(f"  상관 {cn} × {en}: {np.corrcoef(r(ce), r(eng[en][1]))[0, 1]:.2f}")
            for w in (0.6, 0.7, 0.8):
                line(f"ETF {w*100:.0f}% {cn} + {en}", d, np.cumprod(1 + w * r(ce) + (1 - w) * r(eng[en][1])))
