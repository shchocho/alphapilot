"""야후 공개 차트에서 종목별 일봉 종가·거래량을 받는다(네이버 일봉을 맞대어 보는 두 번째 출처). 결과: backend/data/research/yahoo_daily.csv

야후 거래량은 분할 뒤 주식 수 기준으로 고쳐져 있다. 네이버 거래량이 어느 분할에서 안 고쳐졌는지 가려내는 데만 쓴다.
보내는 것은 종목코드뿐이다.
"""
import csv
import datetime as dt
import json
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))
from app.data.universe import load_universe  # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
OUT = ROOT / "backend" / "data" / "research" / "yahoo_daily.csv"


def get(sym: str) -> dict:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval=1d&period1=1410000000&period2=1800000000&includePrePost=false"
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


fails, n = [], 0
with open(OUT, "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["code", "date", "close", "volume"])
    for s in load_universe():
        sym = s.code + (".KQ" if s.market == "KOSDAQ" else ".KS")
        try:
            d = get(sym)
        except Exception as exc:
            fails.append((s.code, str(exc)[:60]))
            continue
        q = d["indicators"]["quote"][0]
        for k, t in enumerate(d.get("timestamp") or []):
            c, v = q["close"][k], q["volume"][k]
            if c is None:
                continue
            w.writerow([s.code, dt.datetime.fromtimestamp(t, KST).date().isoformat(), round(c, 2), v or 0])
            n += 1
        time.sleep(0.3)
print("행", n, "실패", len(fails), fails[:10])
