"""야후 공개 차트에서 액면분할·무상증자 같은 주식 수 변경 기록만 받는다. 결과: backend/data/research/splits.csv

네이버 거래량을 분할 뒤 주식 수 기준으로 맞추는 데 쓴다. 보내는 것은 종목코드뿐이다.
"""
import csv
import datetime as dt
import json
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))
from app.data.universe import load_universe  # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
OUT = ROOT / "backend" / "data" / "research" / "splits.csv"


def get(sym: str) -> dict:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=3mo&period1=1388534400&period2=1800000000&events=split"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    last: Exception | None = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)["chart"]["result"][0]
        except Exception as exc:  # 잠깐 막히면 쉬었다 다시
            last = exc
            time.sleep(3 * (attempt + 1))
    raise last


rows, fails = [], []
for s in load_universe():
    sym = s.code + (".KQ" if s.market == "KOSDAQ" else ".KS")
    try:
        d = get(sym)
    except Exception as exc:
        fails.append((s.code, str(exc)[:60]))
        continue
    for ev in (d.get("events") or {}).get("splits", {}).values():
        day = dt.datetime.fromtimestamp(ev["date"], KST).date()
        rows.append([s.code, s.name, day.isoformat(), ev["numerator"], ev["denominator"]])
    time.sleep(0.3)
rows.sort(key=lambda r: (r[0], r[2]))
with open(OUT, "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["code", "name", "date", "numerator", "denominator"])
    w.writerows(rows)
print("기록", len(rows), "건, 종목", len({r[0] for r in rows}), "개, 실패", len(fails), fails[:10])
