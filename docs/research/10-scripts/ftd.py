"""오닐의 '팔로스루 데이'(FTD)로 바닥을 미리 알 수 있었나. 코스피 일봉.

랠리 시도: 직전 20일 최저 종가를 찍은 뒤 첫 상승일이 1일째. 종가가 그 저점을 깨면 시도 실패.
FTD: 4일째 이후, 코스피 +1.5% 이상, 거래량이 전날보다 많음. FTD 다음 날 시가에 산다고 보고 1·5·10일 뒤 종가 수익을 본다.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import itest as T

T.init()
mk = T.G["market"]
k = mk.indexes["KOSPI"]
cal = mk.calendar
c, o, v = k.close, k.open, k.volume
low_i, day_n, ftds = None, 0, []
for t in range(21, len(cal) - 1):
    if c[t] <= c[t - 20 : t].min():
        low_i, day_n = t, 0
        continue
    if low_i is None:
        continue
    if c[t] < c[low_i]:
        low_i, day_n = t, 0
        continue
    if day_n == 0 and c[t] > c[t - 1]:
        day_n = 1
    elif day_n > 0:
        day_n += 1
    if day_n >= 4 and c[t] / c[t - 1] - 1 >= 0.015 and v[t] > v[t - 1]:
        ftds.append(t)
        low_i, day_n = None, 0
rows = []
for t in ftds:
    r = {h: (c[min(t + h, len(c) - 1)] / o[t + 1] - 1) if t + 1 < len(c) else np.nan for h in (1, 5, 10)}
    rows.append(r)
    if cal[t].year == 2026 and cal[t].month >= 9 or len(ftds) < 40:
        print(cal[t], f"{c[t] / c[t - 1] - 1:+.2%}", " ".join(f"{h}일 {r[h]:+.2%}" for h in (1, 5, 10)))
print(f"FTD {len(ftds)}번 (2023-08~2026-12)")
for h in (1, 5, 10):
    x = np.array([r[h] for r in rows if not np.isnan(r[h])])
    print(f"  {h}일 뒤 평균 {x.mean():+.2%} 중앙 {np.median(x):+.2%} 플러스 {np.mean(x > 0):.0%}")
