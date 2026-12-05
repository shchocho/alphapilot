"""야후 공개 차트에서 유니버스 종목의 1시간봉(약 3년)·5분봉(60일)을 받는다. 결과: bars_60m.csv, bars_5m.csv (KST)."""
import csv, json, sys, time, urllib.request, datetime as dt
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))  # 저장소의 backend
from app.data.universe import load_universe

KST = dt.timezone(dt.timedelta(hours=9))
def get(sym, interval, rng):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?interval={interval}&range={rng}&includePrePost=false"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)["chart"]["result"][0]
        except Exception as e:  # 잠깐 막히면 쉬었다 다시
            last = e; time.sleep(3 * (attempt + 1))
    raise last

symbols = [(s.code, s.code + (".KQ" if s.market == "KOSDAQ" else ".KS")) for s in load_universe()] + [("KOSPI", "^KS11"), ("KOSDAQ", "^KQ11")]
for interval, rng, out in (("60m", "730d", "bars_60m.csv"), ("5m", "60d", "bars_5m.csv")):
    fails = []
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["code", "ts", "open", "high", "low", "close", "volume"])
        for code, sym in symbols:
            try:
                d = get(sym, interval, rng)
            except Exception as e:
                fails.append((code, sym, str(e)[:60])); continue
            q = d["indicators"]["quote"][0]
            for k, t in enumerate(d.get("timestamp") or []):
                o, h, l, c, v = (q[x][k] for x in ("open", "high", "low", "close", "volume"))
                if None in (o, h, l, c):
                    continue
                w.writerow([code, dt.datetime.fromtimestamp(t, KST).strftime("%Y-%m-%d %H:%M"), o, h, l, c, v or 0])
            time.sleep(0.4)
    print(interval, "완료, 실패", len(fails), fails[:5], flush=True)
