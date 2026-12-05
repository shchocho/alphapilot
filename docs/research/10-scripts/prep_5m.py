"""야후 5분봉을 서버 일봉에 맞춘다(prep_hourly.py와 같은 방식). 결과: m5_clean.pkl = {code: {date: array(73, 5)}}.

- 봉 73개: 09:00~15:00 시작 5분봉. 빈 봉은 NaN(거래 없음). 열: 시가·고가·저가·종가·거래량.
- 가격: 날마다 서버 시가 / 야후 9시 시가 비율을 곱하고 서버 고가·저가 범위로 자른다.
  비율을 곱한 뒤에도 그날 5분봉 고가·저가가 서버와 1% 넘게 어긋나면 그날은 버린다.
- 15:05~15:30(장 마감 동시호가 포함)은 야후에 없다. 장 마감 가격이 필요하면 서버 종가를 쓴다.
"""
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
SLOTS = [f"{h:02d}:{m:02d}" for h in range(9, 16) for m in range(0, 60, 5) if (h, m) <= (15, 0)]
m = pd.read_csv(HERE / "bars_5m.csv", dtype={"code": str})
m["ts"] = pd.to_datetime(m["ts"])
m["d"] = m.ts.dt.normalize()
m["hm"] = m.ts.dt.strftime("%H:%M")
m = m[m.hm.isin(SLOTS)]
d = pd.read_csv(HERE.parent / "06-scripts" / "bars.csv", dtype={"code": str})
d["date"] = pd.to_datetime(d["date"])
pos = {s: k for k, s in enumerate(SLOTS)}

out: dict = {}
kept = dropped = 0
for code, g in m.groupby("code"):
    daily = d[d.code == code].set_index("date").sort_index()
    days = {}
    for day, x in g.groupby("d"):
        if day not in daily.index:
            continue
        row = daily.loc[day]
        first = x[x.hm == "09:00"]
        if first.empty or not first.open.iloc[0] > 0:
            dropped += 1
            continue
        k = float(row.open) / float(first.open.iloc[0])
        arr = np.full((len(SLOTS), 5), np.nan)
        for r in x.itertuples():
            arr[pos[r.hm]] = (r.open * k, r.high * k, r.low * k, r.close * k, r.volume)
        hi, lo = np.nanmax(arr[:, 1]), np.nanmin(arr[:, 2])
        if hi > float(row.high) * 1.01 or lo < float(row.low) * 0.99:
            dropped += 1
            continue
        arr[:, :4] = np.clip(arr[:, :4], float(row.low), float(row.high))
        days[day.date()] = arr
        kept += 1
    out[code] = days
pickle.dump(out, open(HERE / "m5_clean.pkl", "wb"))
print("kept", kept, "dropped", dropped, "codes", len(out))
