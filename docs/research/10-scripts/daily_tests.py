"""일봉 2.3년으로 보는 '크게 빠진 날 종가에 사서 다음 날 판다' 계열. 결과: daily_tests.csv

진입은 그날 종가(장 마감 동시호가에 넣는다고 본다). 청산은 다음 날 시가·종가 또는 2일 뒤 종가.
"""
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import itest as T

T.init()
mk = T.G["market"]
regs = T.G["regs"]
cal = mk.calendar
k = mk.indexes["KOSPI"]
kret = {cal[t]: float(k.close[t] / k.close[t - 1] - 1) for t in range(1, len(cal))}
kgap = {cal[t]: float(k.open[t] / k.close[t - 1] - 1) for t in range(1, len(cal))}
W = {"전체": (date(2024, 8, 26), date(2026, 12, 4)), "24.08~25.08": (date(2024, 8, 26), date(2025, 8, 31)),
     "25.09~26.09": (date(2025, 9, 1), date(2026, 9, 30)), "폭락기 10/1~11/19": (date(2026, 10, 1), date(2026, 11, 19)),
     "11/20~12/4": (date(2026, 11, 20), date(2026, 12, 4))}


def trades_for(mkt_drop=None, stock_drop=None, exit_="next_open", entry="close", gap=None, regime=None):
    out = []
    for code, f in mk.stocks.items():
        c, o = f.close, f.open
        for i in range(21, len(f) - 2):
            day = f.day(i)
            if day < W["전체"][0]:
                continue
            v = f.f["value20"][i - 1]
            if np.isnan(v) or v < T.G["limits"].min_avg_value:
                continue
            if mkt_drop is not None and not kret.get(day, 0) <= -mkt_drop:
                continue
            if gap is not None and not kgap.get(day, 0) <= -gap:
                continue
            if stock_drop is not None and not c[i] / c[i - 1] - 1 <= -stock_drop:
                continue
            r = regs.get(day)
            if regime is not None and r is not None and r.allow_new_buys != regime:
                continue
            buy = float(c[i]) if entry == "close" else float(o[i])
            sell = {"next_open": o[i + 1], "next_close": c[i + 1], "close2": c[i + 2], "same_close": c[i]}[exit_]
            out.append({"code": code, "day": day, "gross": float(sell) / buy - 1, "net": T.net_return(buy, float(sell))})
    return pd.DataFrame(out)


def summ(tr):
    rows = {}
    for name, (a, b) in W.items():
        x = tr[(tr.day >= a) & (tr.day <= b)] if not tr.empty else tr
        if x.empty:
            rows[name] = {"건수": 0}
            continue
        dm = x.groupby("day").net.mean()
        rows[name] = {"건수": len(x), "날": len(dm), "순 평균": x.net.mean(), "날짜 평균": dm.mean(),
                      "날짜 t": dm.mean() / (dm.std(ddof=1) / np.sqrt(len(dm))) if len(dm) > 2 else np.nan, "승률": (x.net > 0).mean()}
    return pd.DataFrame(rows).T


V = [("모든 날 종가→다음 날 시가(기준선)", dict(exit_="next_open")), ("모든 날 시가→종가(기준선)", dict(entry="open", exit_="same_close"))]
for md in (0.015, 0.02, 0.03, 0.04):
    for ex in ("next_open", "next_close", "close2"):
        V.append((f"코스피 −{md:.1%} 날 종가 매수 → {ex}", dict(mkt_drop=md, exit_=ex)))
for sd in (0.05, 0.08):
    for ex in ("next_open", "next_close"):
        V.append((f"종목 −{sd:.0%} 날 종가 → {ex}", dict(stock_drop=sd, exit_=ex)))
        V.append((f"종목 −{sd:.0%} & 코스피 −2% 날 종가 → {ex}", dict(stock_drop=sd, mkt_drop=0.02, exit_=ex)))
for g in (0.01, 0.02, 0.03):
    V.append((f"코스피 갭 −{g:.0%} 날 시가 매수 → 종가", dict(gap=g, entry="open", exit_="same_close")))
for md in (0.02, 0.03):
    V.append((f"코스피 −{md:.0%}·국면 막힘 날 종가 → 다음 날 시가", dict(mkt_drop=md, regime=False, exit_="next_open")))
    V.append((f"코스피 −{md:.0%}·국면 열림 날 종가 → 다음 날 시가", dict(mkt_drop=md, regime=True, exit_="next_open")))

rows = []
for label, kw in V:
    tr = trades_for(**kw)
    s = summ(tr)
    for w, r in s.iterrows():
        rows.append({"변형": label, "구간": w, **r.to_dict()})
    g = lambda w, c: s.loc[w, c] if w in s.index and c in s.columns else float("nan")  # noqa: E731
    print(f"{label:36s} 전체 {int(g('전체', '건수')):6d}건/{int(g('전체', '날')) if g('전체', '날') == g('전체', '날') else 0:3d}일 "
          f"순 {g('전체', '순 평균'):+.2%} 날짜t {g('전체', '날짜 t'):+.1f} | 앞 {g('24.08~25.08', '날짜 평균'):+.2%} 뒤 {g('25.09~26.09', '날짜 평균'):+.2%} "
          f"폭락 {g('폭락기 10/1~11/19', '날짜 평균'):+.2%} | 11/20~12/4 {int(g('11/20~12/4', '건수')) if g('11/20~12/4', '건수') == g('11/20~12/4', '건수') else 0}건 "
          f"{int(g('11/20~12/4', '날')) if g('11/20~12/4', '날') == g('11/20~12/4', '날') else 0}일 순 {g('11/20~12/4', '순 평균'):+.2%}", flush=True)
pd.DataFrame(rows).to_csv(Path(__file__).parent / "daily_tests.csv", index=False, encoding="utf-8-sig")
