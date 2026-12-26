"""받은 일봉 점검: 기간·종목 수, 분할 기록과 네이버 거래량의 단차가 맞는지, 기록에 없는 단차가 있는지."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
DATA = Path(__file__).resolve().parents[3] / "backend" / "data" / "research"
df = pd.read_csv(DATA / "naver_daily.csv", dtype={"code": str}, parse_dates=["date"])
sp = pd.read_csv(DATA / "splits.csv", dtype={"code": str}, parse_dates=["date"])

g = df.groupby("code")
first = g["date"].min()
n = g.size()
kospi = df[df.code == "KOSPI"].set_index("date")
print("코스피 봉", len(kospi), kospi.index.min().date(), "~", kospi.index.max().date())
print("마지막 3일 코스피 종가", kospi["close"].tail(3).round(2).to_dict())
stocks = [c for c in n.index if c not in ("KOSPI", "KOSDAQ")]
print("종목", len(stocks), "/ 3000봉 꽉 찬 종목", int((n[stocks] >= 3000).sum()))
for y in (2015, 2017, 2019, 2021, 2023, 2025):
    print(f"  {y}-01-01 이전에 봉이 시작된 종목: {int((first[stocks] < f'{y}-01-01').sum())}")
print("0 거래량 봉", int((df.volume == 0).sum()), "/ 종가<=0", int((df.close <= 0).sum()), "/ 고가<저가", int((df.high < df.low).sum()))

print("\n== 분할 기록과 네이버 거래량 단차 (비율 = 뒤 20일 중앙값 ÷ 앞 20일 중앙값) ==")
bad = 0
for r in sp.itertuples():
    b = df[df.code == r.code].set_index("date").sort_index()
    ratio = r.numerator / r.denominator
    pre = b.loc[: r.date - pd.Timedelta(days=1), "volume"]
    post = b.loc[r.date :, "volume"]
    pre, post = pre[pre > 0].tail(20), post[post > 0].head(20)
    if len(pre) < 5 or len(post) < 5:
        print(f"  {r.code} {r.name} {r.date.date()} x{ratio:g}: 봉 부족(앞 {len(pre)}, 뒤 {len(post)})")
        continue
    jump = post.median() / pre.median()
    # 가격은 수정주가라 이어져야 한다
    pc = b.loc[: r.date - pd.Timedelta(days=1), "close"].iloc[-1]
    nc = b.loc[r.date :, "close"].iloc[0]
    ok = 0.4 < jump / ratio < 2.5
    bad += not ok
    print(f"  {'OK ' if ok else '?? '}{r.code} {r.name} {r.date.date()} x{ratio:<7.4g} 거래량 단차 {jump:6.2f}배  가격 {pc:,.0f}→{nc:,.0f} ({nc / pc - 1:+.1%})")
print("안 맞는 기록", bad, "/", len(sp))

print("\n== 기록에 없는 큰 거래량 단차 후보 (앞뒤 60일 중앙값 5배 이상, 그날 가격 변화 ±15% 안) ==")
cand = []
for code in stocks:
    b = df[df.code == code].set_index("date").sort_index()
    v = b["volume"].replace(0, np.nan)
    pre = v.shift(1).rolling(60, min_periods=30).median()
    post = v[::-1].rolling(60, min_periods=30).median()[::-1]
    jump = post / pre
    days = jump[(jump >= 5) | (jump <= 0.2)]
    if days.empty:
        continue
    # 단차가 가장 큰 날 하나만
    d = (np.log(days).abs()).idxmax()
    known = ((sp.code == code) & ((sp.date - d).abs() <= pd.Timedelta(days=45))).any()
    if not known:
        cand.append((code, d.date(), round(float(jump[d]), 1)))
print(len(cand), cand[:40])
