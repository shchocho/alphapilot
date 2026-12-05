"""야후 공개 차트에서 코스피 지수 일봉 전체 기간을 받는다. 결과: kospi_daily.csv"""
import csv, json, urllib.request, datetime as dt
url = "https://query1.finance.yahoo.com/v8/finance/chart/%5EKS11?interval=1d&period1=852076800&period2=1796000000&includePrePost=false"
req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
d = json.load(urllib.request.urlopen(req, timeout=30))["chart"]["result"][0]
q = d["indicators"]["quote"][0]
with open("kospi_daily.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["date", "open", "high", "low", "close"])
    n = 0
    for k, t in enumerate(d["timestamp"]):
        c = q["close"][k]
        if c:
            w.writerow([dt.datetime.fromtimestamp(t, dt.timezone(dt.timedelta(hours=9))).date(), q["open"][k], q["high"][k], q["low"][k], c]); n += 1
print("rows", n)
