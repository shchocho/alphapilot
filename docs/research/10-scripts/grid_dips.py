"""내려갈 때 사는 장중 기법 변형을 한꺼번에 돌린다. 결과: grid_dips.csv(변형×구간), grid_dips_trades.pkl."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import dips as D
import itest as T

T.init()
D._index_init()

V = []
for hold in ("close", "next_open", "next_close"):
    for drop in (0.02, 0.03, 0.04, 0.05, 0.07):
        V.append((f"시가−{drop:.0%} 즉시 / {hold}", D.drop_from_open, dict(drop=drop, hold=hold)))
        V.append((f"시가−{drop:.0%} 반전확인 / {hold}", D.drop_from_open, dict(drop=drop, confirm=True, hold=hold)))
    for drop in (0.04, 0.06, 0.08, 0.10):
        V.append((f"전일−{drop:.0%} 즉시 / {hold}", D.drop_from_prev, dict(drop=drop, hold=hold)))
        V.append((f"전일−{drop:.0%} 반전확인 / {hold}", D.drop_from_prev, dict(drop=drop, confirm=True, hold=hold)))
    for th in (5, 10, 20):
        V.append((f"15분 RSI3<{th} / {hold}", D.rsi15, dict(n=3, th=th, hold=hold)))
        V.append((f"15분 RSI3<{th} +시가−2% / {hold}", D.rsi15, dict(n=3, th=th, min_drop=0.02, hold=hold)))
    for dist in (0.02, 0.03, 0.05):
        V.append((f"VWAP−{dist:.0%} / {hold}", D.below_vwap, dict(dist=dist, hold=hold)))
    for drop in (0.03, 0.05):
        V.append((f"투매(시가−{drop:.0%}, 거래량2배, 아래꼬리) / {hold}", D.capitulation, dict(drop=drop, hold=hold)))
    for gap in (0.02, 0.03, 0.05):
        V.append((f"갭−{gap:.0%} 시가 매수 / {hold}", D.gap_down, dict(gap=gap, at=-1, hold=hold)))
        V.append((f"갭−{gap:.0%} 09:15 매수 / {hold}", D.gap_down, dict(gap=gap, at=0, hold=hold)))
    for drop in (0.01, 0.02, 0.03):
        V.append((f"코스피 시가−{drop:.0%} 바스켓 / {hold}", D.market_dip, dict(drop=drop, hold=hold)))
# 그날 안의 목표·손절·VWAP 청산
for drop in (0.03, 0.05):
    V.append((f"시가−{drop:.0%} 반전확인 / 목표+2%·손절−3%", D.drop_from_open, dict(drop=drop, confirm=True, hold="close", target_pct=0.02, stop_pct=0.03)))
    V.append((f"시가−{drop:.0%} 반전확인 / VWAP 닿으면", D.drop_from_open, dict(drop=drop, confirm=True, hold="close", vwap=True)))
    V.append((f"시가−{drop:.0%} 즉시 / 목표+3%", D.drop_from_open, dict(drop=drop, hold="close", target_pct=0.03)))

rows, trades = [], {}
for label, rule, kw in V:
    tr = T.run(rule, **kw)
    trades[label] = tr
    if tr.empty:
        continue
    s = T.summarize(tr)
    for w, r in s.iterrows():
        rows.append({"변형": label, "구간": w, **r.to_dict()})
    a = s.loc["11/20~12/4"] if "11/20~12/4" in s.index else None
    w = s.loc["전체"]
    print(f"{label:42s} 전체 {int(w['건수']):5d}건 순 {w['순 평균']:+.2%} 승 {w['승률']:.0%} t {w['t']:+.1f} | "
          f"11/20~12/4 {int(a['건수']) if a is not None and a['건수'] == a['건수'] else 0:4d}건 순 {a['순 평균'] if a is not None else float('nan'):+.2%}", flush=True)
pd.DataFrame(rows).to_csv(Path(__file__).parent / "grid_dips.csv", index=False, encoding="utf-8-sig")
pd.to_pickle(trades, Path(__file__).parent / "grid_dips_trades.pkl")
