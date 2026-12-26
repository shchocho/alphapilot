"""거래량 보정표와 네이버·야후 가격 일치율을 찍는다."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))  # -I로 돌려도 옆 파일을 찾게
import common13 as c  # noqa: E402

naver = c.raw()
names = {s.code: s.name for s in c.load_universe()}
ev = c.volume_events(naver)
print("비율이 큰 분할 기록", len(ev), "건 가운데 네이버 거래량을 고친 것", int((ev.factor != 1).sum()), "건")
for r in ev.itertuples():
    print(f"  {'고침 x' + format(r.factor, '<7.4g') if r.factor != 1 else '그대로       '} {r.code} {names[r.code]:<12s} {r.date.date()} 분할 비율 x{r.ratio:<7.4g} 야후÷네이버 단차 {r.step:6.2f}  네이버 거래량 단차 {r.jump:6.2f}")

yahoo = pd.read_csv(c.DATA / "yahoo_daily.csv", dtype={"code": str}, parse_dates=["date"])
m = naver.merge(yahoo, on=["code", "date"], suffixes=("_n", "_y"))
m = m[(m.close_n > 0) & (m.close_y > 0)]
dev = (m.close_n / m.close_y - 1).abs()
print("\n네이버·야후가 겹친 종목·날", len(m), "/ 네이버 종목 봉", int((~naver.code.isin(['KOSPI', 'KOSDAQ'])).sum()))
print("종가 차이: 중앙값", f"{dev.median():.4%}", "/ 1% 넘는 날", f"{(dev > 0.01).mean():.2%}", "/ 5% 넘는 날", f"{(dev > 0.05).mean():.2%}")
by = (dev > 0.05).groupby(m.code).mean().sort_values(ascending=False).head(12)
print("종가가 5% 넘게 다른 날이 많은 종목:", [(k, names[k], f"{v:.0%}") for k, v in by.items() if v > 0.02])
vq = (m.volume_y / m.volume_n).replace([np.inf, -np.inf], np.nan)[(m.volume_n > 0) & (m.volume_y > 0)]
print("거래량 비(야후÷네이버): 0.77~1.3 안", f"{((vq > 0.77) & (vq < 1.3)).mean():.1%}", "/ 같음(±1%)", f"{((vq > 0.99) & (vq < 1.01)).mean():.1%}")
