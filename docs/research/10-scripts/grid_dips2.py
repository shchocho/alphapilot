"""2차: 종목만 과하게 빠질 때·시장 반등 확인·장 막판 매수. 결과: grid_dips2.csv"""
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
    for rel in (0.02, 0.03, 0.04, 0.06):
        V.append((f"코스피보다 −{rel:.0%} / {hold}", D.relative_dip, dict(rel=rel, hold=hold)))
        V.append((f"코스피보다 −{rel:.0%} 반전확인 / {hold}", D.relative_dip, dict(rel=rel, confirm=True, hold=hold)))
        V.append((f"코스피보다 −{rel:.0%}, 코스피 −1% 넘게 빠지면 안 삼 / {hold}", D.relative_dip, dict(rel=rel, mkt_floor=0.01, hold=hold)))
        V.append((f"코스피보다 −{rel:.0%}, 코스피 반등 칸 / {hold}", D.relative_dip, dict(rel=rel, mkt_turn=True, hold=hold)))
    for drop in (0.02, 0.03, 0.05):
        for md in (0.005, 0.01, 0.02):
            V.append((f"종목 시가−{drop:.0%}, 코스피 −{md:.1%} 뒤 반등 / {hold}", D.dip_on_market_turn, dict(drop=drop, mkt_drop=md, hold=hold)))
for hold in ("next_open", "next_close"):
    for drop in (0.02, 0.03, 0.05, 0.07):
        V.append((f"14:30에 시가−{drop:.0%} / {hold}", D.late_dip, dict(drop=drop, hold=hold)))

rows = []
for label, rule, kw in V:
    tr = T.run(rule, **kw)
    if tr.empty:
        print(label, "거래 없음")
        continue
    s = T.summarize(tr)
    for w, r in s.iterrows():
        rows.append({"변형": label, "구간": w, **r.to_dict()})
    a, w = s.loc["11/20~12/4"], s.loc["전체"]
    print(f"{label:46s} 전체 {int(w['건수']):5d}건 순 {w['순 평균']:+.2%} t {w['t']:+.1f} | 9월 {s.loc['9월', '순 평균']:+.2%} 10월 {s.loc['10월', '순 평균']:+.2%} "
          f"11초 {s.loc['11/1~11/19', '순 평균']:+.2%} | 11/20~12/4 {int(a['건수']) if a['건수'] == a['건수'] else 0:4d}건 순 {a['순 평균']:+.2%}", flush=True)
pd.DataFrame(rows).to_csv(Path(__file__).parent / "grid_dips2.csv", index=False, encoding="utf-8-sig")
