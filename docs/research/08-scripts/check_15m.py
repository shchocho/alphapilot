"""1시간봉 보간으로 잡은 '15분 뒤 가격'이 5분봉의 실제 15분 뒤 가격과 얼마나 다른가 (5분봉이 있는 최근 60일).

실제 15분 뒤 가격 = h시 10분에 시작하는 5분봉의 종가. 5분봉도 날마다 서버 시가에 맞춰 비율 조정한다.
야후 5분봉은 15:00 봉에서 끝나서 15시 결정(15:15 체결)은 뺀다.
"""
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import hourly_study as hs  # noqa: E402

hs.init()
m5 = pd.read_csv(HERE / "bars_5m.csv", dtype={"code": str})
m5["ts"] = pd.to_datetime(m5["ts"])
m5["d"] = m5.ts.dt.date
m5["hm"] = m5.ts.dt.strftime("%H:%M")
idx = m5.set_index(["code", "d", "hm"]).sort_index()

v1 = pd.read_csv(HERE / "trades_hourly.csv", dtype={"code": str})
v1["day"] = pd.to_datetime(v1.day).dt.date
v1 = v1[(v1.day >= min(m5.d)) & (v1.hour <= 14) & v1.f15_ret.notna()]
rows = []
for r in v1.itertuples():
    try:
        first = idx.loc[(r.code, r.day, "09:00")]
        exact = idx.loc[(r.code, r.day, f"{r.hour}:10")]
    except KeyError:
        continue
    k = float(hs.G["market"].stocks[r.code].open[hs.G["market"].stocks[r.code].index_of(r.day)]) / float(first.open)
    f = hs.fills(r.code, r.day, r.hour)
    if f is None:
        continue
    ex = float(exact.close) * k
    rows.append({"technique": r.technique, "hour": r.hour, "exact/f15": ex / f["f15"] - 1, "exact/f0": ex / f["f0"] - 1,
                 "f15_ret": float(r.f15_ret)})
df = pd.DataFrame(rows)
print("대조한 신호", len(df), "(기간", min(m5.d), "~", max(m5.d), ")")
g = df.groupby("technique")[["exact/f15", "exact/f0"]].agg(["mean", "median", "count"])
with pd.option_context("display.width", 200, "display.float_format", lambda x: f"{x:+.4f}"):
    print(g)
print("전체: 실제 15분 뒤 가격 / 보간 추정 − 1 = 평균", f"{df['exact/f15'].mean():+.4%}", "중앙", f"{df['exact/f15'].median():+.4%}",
      "| 절댓값 중앙", f"{df['exact/f15'].abs().median():.4%}")
print("바로 산 가격 대비 15분 뒤 실제 가격: 평균", f"{df['exact/f0'].mean():+.4%}", "(+면 15분 기다리는 동안 더 올라 비싸게 산다)")
print("15분 뒤 실제 가격으로 바꾼 추정 거래당 평균(서버 3기법 외 포함)",
      f"{(df.f15_ret - df['exact/f15']).mean():+.4%}", "vs 보간", f"{df.f15_ret.mean():+.4%}")
