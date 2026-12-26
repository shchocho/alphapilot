"""네이버 공개 일봉을 받을 수 있는 만큼(3,000봉, 약 12년) 받는다. 결과: backend/data/research/naver_daily.csv

앱이 쓰는 NaverProvider를 그대로 부른다. 키움증권은 부르지 않는다.
주의: 네이버 일봉은 가격만 수정주가이고 거래량은 그날의 원래 주식 수다(액면분할 전 거래량이 작게 나온다). 보정은 common13.py.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))

import pandas as pd  # noqa: E402

from app.data.naver import NaverProvider  # noqa: E402
from app.data.provider import INDEX_CODES  # noqa: E402
from app.data.universe import load_universe  # noqa: E402

OUT = ROOT / "backend" / "data" / "research"
OUT.mkdir(parents=True, exist_ok=True)
provider = NaverProvider()
frames, fails = [], []
codes = [*INDEX_CODES, *(s.code for s in load_universe())]
for n, code in enumerate(codes, 1):
    try:
        df = provider.daily_bars(code, 3000)
    except Exception as exc:  # 한 종목이 막혀도 나머지는 받는다
        fails.append((code, str(exc)[:80]))
        continue
    if df.empty:
        fails.append((code, "빈 응답"))
        continue
    frames.append(df.reset_index().assign(code=code))
    if n % 25 == 0:
        print(n, "/", len(codes), flush=True)
out = pd.concat(frames)[["code", "date", "open", "high", "low", "close", "volume"]]
out.to_csv(OUT / "naver_daily.csv", index=False, date_format="%Y-%m-%d")
print("종목", out["code"].nunique(), "행", len(out), "기간", out["date"].min().date(), "~", out["date"].max().date(), "실패", fails)
