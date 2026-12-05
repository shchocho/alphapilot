"""야후 1시간봉을 서버 일봉에 맞춘다. 결과: hourly_clean.pkl = ({code: {date: array(7, 5)}}, {code: {date: 거래량 배율}}).

array는 9~15시 × 시가·고가·저가·종가·거래량(야후 그대로, 15시 봉은 0).

- 가격: 날마다 서버 시가 / 야후 9시 시가 비율을 곱한다(가격 수정 방식 차이 보정). 서버 고가·저가 범위로 자른다.
  비율을 곱한 뒤에도 고가·저가가 서버와 1% 넘게 어긋나면 그날은 버린다.
- 15시 봉(15:00~15:30)은 야후에 거의 없어서 늘 새로 만든다: 시가 = 14시 봉 종가, 종가 = 서버 종가.
- 거래량 배율: 직전 20거래일의 (서버 하루 거래량 / 야후 9~14시 거래량 합) 중앙값(그날 값은 쓰지 않는다).
  야후에는 마지막 30분이 없으므로, 하루 예상 거래량 = (야후 누적 ÷ 그 시각까지 보통 쌓이는 비율) × 배율.
"""
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
h = pd.read_csv(HERE / "bars_60m.csv", dtype={"code": str})
h["ts"] = pd.to_datetime(h["ts"])
h["d"] = h.ts.dt.normalize()
h["hr"] = h.ts.dt.hour
h = h[h.hr.between(9, 14)]
d = pd.read_csv(HERE.parent / "06-scripts" / "bars.csv", dtype={"code": str})
d["date"] = pd.to_datetime(d["date"])

out: dict = {}
factors: dict = {}
kept = dropped = 0
for code, g in h.groupby("code"):
    daily = d[d.code == code].set_index("date").sort_index()
    if daily.empty:
        continue
    yv = g.groupby("d").volume.sum()
    ratio = (daily.volume / yv.reindex(daily.index)).replace([np.inf, -np.inf], np.nan)
    vf = ratio.rolling(20, min_periods=5).median().shift(1).fillna(1 / 0.844)
    days: dict = {}
    fac: dict = {}
    for day, x in g.groupby("d"):
        if day not in daily.index:
            continue
        row = daily.loc[day]
        x = x.set_index("hr").sort_index()
        if 9 not in x.index or x.loc[9, "open"] <= 0:
            dropped += 1
            continue
        k = float(row.open) / float(x.loc[9, "open"])
        arr = np.full((7, 5), np.nan)
        for hr in range(9, 15):
            if hr in x.index:
                b = x.loc[hr]
                arr[hr - 9] = [b.open * k, b.high * k, b.low * k, b.close * k, b.volume]
        # 빈 시간 봉은 앞 봉 종가로 채운다(거래 없음)
        for r in range(1, 6):
            if np.isnan(arr[r, 0]):
                c = arr[r - 1, 3]
                arr[r] = [c, c, c, c, 0.0]
        if np.isnan(arr[:6]).any():
            dropped += 1
            continue
        hi, lo = float(row.high), float(row.low)
        if arr[:6, 1].max() > hi * 1.01 or arr[:6, 2].min() < lo * 0.99:
            dropped += 1
            continue
        arr[:6, :4] = np.clip(arr[:6, :4], lo, hi)
        o15, c15 = arr[5, 3], float(row.close)
        arr[6] = [o15, max(o15, c15), min(o15, c15), c15, 0.0]
        days[day.date()] = arr
        fac[day.date()] = float(vf.get(day, 1 / 0.844))
        kept += 1
    out[code] = days
    factors[code] = fac
pickle.dump((out, factors), open(HERE / "hourly_clean.pkl", "wb"))
print("종목", len(out), "쓴 날", kept, "버린 날", dropped)
