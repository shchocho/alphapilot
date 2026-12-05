"""기준선·투매 반전·갭 하락 확인 반등. 결과: grid_events.csv, grid_events_trades.pkl"""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import events as E
import itest as T

T.init()
V = [
    ("기준선 09:05 매수→종가", E.baseline, dict(hold="close")),
    ("기준선 09:05 매수→다음 날 시가", E.baseline, dict(hold="next_open")),
    ("기준선 14:30 매수→다음 날 시가", E.baseline, dict(at="14:30", hold="next_open")),
]
for drop, mult in ((0.04, 8.0), (0.03, 6.0), (0.05, 8.0), (0.04, 5.0)):
    tag = f"투매 −{drop:.0%}·{mult:.0f}배"
    V += [
        (f"{tag} 30분", E.capitulation, dict(drop=drop, mult=mult, exit_after=6)),
        (f"{tag} 60분", E.capitulation, dict(drop=drop, mult=mult, exit_after=12)),
        (f"{tag} 종가", E.capitulation, dict(drop=drop, mult=mult, hold="close")),
        (f"{tag} 다음 날 시가", E.capitulation, dict(drop=drop, mult=mult, hold="next_open")),
        (f"{tag} 반 되돌림 목표·60분", E.capitulation, dict(drop=drop, mult=mult, exit_after=12, target_frac=0.5)),
        (f"{tag} 반 되돌림·손절·종가", E.capitulation, dict(drop=drop, mult=mult, hold="close", target_frac=0.5, stop_atr=0.5)),
        (f"{tag} 확인형 60분", E.capitulation, dict(drop=drop, mult=mult, confirm=True, exit_after=12)),
        (f"{tag} 확인형 종가", E.capitulation, dict(drop=drop, mult=mult, confirm=True, hold="close")),
        (f"{tag} 종목만(코스피 뺌) 60분", E.capitulation, dict(drop=drop, mult=mult, rel=True, exit_after=12)),
        (f"{tag} 종목만 다음 날 시가", E.capitulation, dict(drop=drop, mult=mult, rel=True, hold="next_open")),
    ]
for lo, hi in ((-0.05, -0.015), (-0.08, -0.02), (-0.05, -0.01)):
    tag = f"갭 {lo:.1%}~{hi:.1%}"
    V += [
        (f"{tag} 확인 반등 / 반 되돌림", E.gap_confirm, dict(lo=lo, hi=hi)),
        (f"{tag} 확인 반등 / 전일 종가 목표", E.gap_confirm, dict(lo=lo, hi=hi, target="prev")),
        (f"{tag} 확인 반등 / 종가", E.gap_confirm, dict(lo=lo, hi=hi, target=None, stop_pct=None)),
        (f"{tag} 확인 반등 / 다음 날 시가", E.gap_confirm, dict(lo=lo, hi=hi, target=None, stop_pct=None, hold="next_open")),
    ]

rows, trades = [], {}
for label, rule, kw in V:
    tr = T.run(rule, **kw)
    trades[label] = tr
    if tr.empty:
        print(label, "거래 없음", flush=True)
        continue
    s = T.summarize(tr)
    for w, r in s.iterrows():
        rows.append({"변형": label, "구간": w, **r.to_dict()})
    g = lambda w, c: s.loc[w, c] if w in s.index and c in s.columns else float("nan")  # noqa: E731
    print(f"{label:34s} 전체 {int(g('전체', '건수')):5d}건/{int(g('전체', '거래일')) if g('전체', '거래일') == g('전체', '거래일') else 0}일 "
          f"순 {g('전체', '순 평균'):+.2%} 날짜t {g('전체', '날짜 t'):+.1f} | 9월 {g('9월', '순 평균'):+.2%} 10월 {g('10월', '순 평균'):+.2%} "
          f"11초 {g('11/1~11/19', '순 평균'):+.2%} | 11/20~12/4 {int(g('11/20~12/4', '건수')) if g('11/20~12/4', '건수') == g('11/20~12/4', '건수') else 0}건 "
          f"순 {g('11/20~12/4', '순 평균'):+.2%}", flush=True)
pd.DataFrame(rows).to_csv(Path(__file__).parent / "grid_events.csv", index=False, encoding="utf-8-sig")
pd.to_pickle(trades, Path(__file__).parent / "grid_events_trades.pkl")
