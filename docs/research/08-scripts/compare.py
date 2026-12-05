"""지금 방식(실험 2의 trades.csv) 대 제안 방식(trades_hourly.csv) 비교.

지금 방식은 1시간봉이 있는 종목·날(진입일 기준)만 남겨 같은 범위로 맞춘다.
"""
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
BT = HERE.parent / "06-scripts"
NAME = {"vcp": "VCP", "canslim_daily": "CANSLIM", "momentum_burst": "모멘텀버스트", "turtle": "터틀", "volatility_breakout": "변동성돌파"}
SERVER = ("vcp", "turtle", "volatility_breakout")

hb, _ = pickle.load(open(HERE / "hourly_clean.pkl", "rb"))
bars = pd.read_csv(BT / "bars.csv", dtype={"code": str}, usecols=["code", "date"])
cal = sorted(pd.to_datetime(bars[bars.code == "KOSPI"].date).dt.date)
nxt = {d: cal[k + 1] for k, d in enumerate(cal[:-1])}

v0 = pd.read_csv(BT / "trades.csv", dtype={"code": str})
v0 = v0[v0.filled == 1].copy()
v0["day"] = pd.to_datetime(v0.signal_day).dt.date.map(nxt)
v0 = v0[v0.day.notna()]
v0 = v0[[d in hb.get(c, {}) for c, d in zip(v0.code, v0.day, strict=True)]]
v0["ret"] = v0.ret.astype(float)

v1 = pd.read_csv(HERE / "trades_hourly.csv", dtype={"code": str})
v1["day"] = pd.to_datetime(v1.day).dt.date
period = (min(v1.day), max(v1.day))
v0 = v0[(v0.day >= period[0]) & (v0.day <= period[1])]


def stats(r: pd.Series, days: pd.Series, hold: pd.Series) -> dict:
    r = r.dropna().astype(float)
    if r.empty:
        return {"거래": 0}
    win, loss = r[r > 0].sum(), -r[r < 0].sum()
    return {"거래": len(r), "평균": r.mean(), "중앙": r.median(), "승률": (r > 0).mean(), "PF": win / loss if loss > 0 else np.nan,
            "보유": pd.to_numeric(hold, errors="coerce").mean(), "산 날": days.nunique()}


def table(mask0, mask1, title: str) -> None:
    print(f"\n== {title}")
    rows = []
    for key in NAME:
        a = v0[mask0 & (v0.technique == key)]
        b = v1[mask1 & (v1.technique == key)]
        rows.append({"기법": NAME[key], "방식": "지금(다음날)", **stats(a.ret, a.day, a.hold)})
        for f, label in (("f0", "매시+바로"), ("f15", "매시+15분"), ("f60", "매시+60분")):
            ok = b[f"{f}_ret"].notna() & (b[f"{f}_ret"] != "")
            rows.append({"기법": NAME[key], "방식": label, **stats(b.loc[ok, f"{f}_ret"], b.loc[ok, "day"], b.loc[ok, f"{f}_hold"])})
    df = pd.DataFrame(rows)
    with pd.option_context("display.width", 200, "display.float_format", lambda x: f"{x:.3f}"):
        print(df.to_string(index=False))


all0, all1 = pd.Series(True, index=v0.index), pd.Series(True, index=v1.index)
print("기간", period, "거래일", sum(period[0] <= d <= period[1] for d in cal))
table(all0, all1, "전체")
table(v0.allow == 1, v1.allow == 1, "국면 허용일")
table(v0.allow == 0, v1.allow == 0, "국면 금지일")
for y in (2024, 2025, 2026):
    table(pd.Series([d.year == y for d in v0.day], index=v0.index), pd.Series([d.year == y for d in v1.day], index=v1.index), f"{y}년")
crash = pd.Timestamp("2026-10-01").date()
table(v0.day >= crash, v1.day >= crash, "폭락기(26.10~)")

print("\n== 제안 방식: 산 시각 분포(서버 3기법, 15분 뒤 체결)")
s1 = v1[v1.technique.isin(SERVER) & v1.f15_ret.notna()]
print(s1.groupby(["technique", "hour"]).size().unstack(fill_value=0).rename(index=NAME))
print("\n== 시각별 거래당 평균(15분 뒤 체결, 서버 3기법)")
print(s1.groupby(["technique", "hour"]).f15_ret.mean().unstack().rename(index=NAME).round(4))

days = [d for d in cal if period[0] <= d <= period[1]]
for label, df, col in (("지금(다음날)", v0[v0.technique.isin(SERVER)], "day"), ("매시+15분", s1, "day")):
    print(f"신호가 체결된 날 비율(서버 3기법, 종목 수 한도 없음) {label}: {df[col].nunique()}/{len(days)} = {df[col].nunique() / len(days):.0%}")
