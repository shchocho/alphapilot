"""장기 연구용 일봉 받기: 지금 상장된 보통주 전부 + 2014-10 이후 상장폐지 종목 + 지수·ETF.
네이버 차트 한 번에 3,000봉(약 12년). 동시에 3개, 요청 사이 0.3초. 이미 받은 것은 건너뛴다."""
import json, re, sys, time, threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import httpx, numpy as np

OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
H = {"User-Agent": "Mozilla/5.0"}
ITEM = re.compile(r'<item data="(\d{8})\|([\d.]+)\|([\d.]+)\|([\d.]+)\|([\d.]+)\|(\d+)"')

def listing():
    f = OUT / "_listing.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    out = {}
    with httpx.Client(timeout=20, headers=H, follow_redirects=True) as c:
        for m in ("KOSPI", "KOSDAQ"):
            page = 1
            while True:
                d = c.get(f"https://m.stock.naver.com/api/stocks/marketValue/{m}", params={"page": page, "pageSize": 100}).json()
                for s in d["stocks"]:
                    code, name = s["itemCode"], s["stockName"]
                    if s.get("stockEndType") != "stock" or not re.fullmatch(r"\d{5}0", code) or "스팩" in name:
                        continue
                    out[code] = {"name": name, "market": m, "delisted": None, "cap": s.get("marketValue")}
                if page * 100 >= d["totalCount"] or not d["stocks"]:
                    break
                page += 1; time.sleep(0.3)
        n_listed = len(out)
        for page in range(1, 20):
            r = c.post("https://kind.krx.co.kr/investwarn/delcompany.do", data={
                "method": "searchDelCompanySub", "currentPageSize": "100", "pageIndex": str(page), "orderMode": "2", "orderStat": "D",
                "searchCodeType": "", "searchCorpName": "", "isurCd": "", "repIsuSrtCd": "", "forward": "delcompany_sub",
                "marketType": "", "searchType": "", "fromDate": "2014-10-01", "toDate": "2026-12-24"})
            rows = re.findall(r"alt='(코스닥|유가증권|코스피|코넥스)'>\s*<a[^>]*companysummary_open\('(\w{5})'\)[^>]*title='([^']*)'.*?<td class=\"txc\">(\d{4}-\d{2}-\d{2})</td>\s*<td>(.*?)</td>", r.text, re.S)
            alts = set(re.findall(r"icn_t_\w+\.gif' class='vmiddle legend' alt='([^']*)'", r.text))
            if page == 1:
                print("시장 표시:", alts, "첫 쪽 행", len(rows), flush=True)
            if not rows:
                break
            for market, short, name, day, why in rows:
                code = short + "0"
                if market == "코넥스" or "스팩" in name or code in out or not code.isdigit():
                    continue
                out[code] = {"name": name, "market": "KOSDAQ" if market == "코스닥" else "KOSPI", "delisted": day, "why": re.sub(r"<[^>]+>|\s+", " ", why).strip()}
            time.sleep(0.3)
    print("지금 상장", n_listed, "상장폐지", len(out) - n_listed, flush=True)
    f.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out

EXTRA = {"KOSPI": "코스피", "KOSDAQ": "코스닥", "069500": "KODEX 200", "229200": "KODEX 코스닥150", "133690": "TIGER 나스닥100",
         "360750": "TIGER S&P500", "143850": "TIGER S&P500선물(H)", "132030": "KODEX 골드선물(H)", "411060": "ACE 금현물", "148070": "국고채10년",
         "114260": "KODEX 국고채3년", "153130": "KODEX 단기채권", "261240": "KODEX 달러선물", "138230": "KOSEF 달러선물", "114800": "KODEX 인버스",
         "122630": "KODEX 레버리지", "252670": "KODEX 200선물인버스2X", "233740": "KODEX 코스닥150레버리지", "251340": "KODEX 코스닥150선물인버스",
         "091160": "KODEX 반도체", "091170": "KODEX 은행", "130680": "TIGER 원유선물(H)", "195930": "TIGER 유로스탁스50(합성H)", "241180": "TIGER 일본니케이225",
         "192090": "TIGER 차이나CSI300", "182480": "TIGER 미국MSCI리츠", "305720": "KODEX 2차전지산업", "244580": "KODEX 바이오", "379800": "KODEX S&P500", "304660": "KODEX 미국30년국채울트라선물(H)"}

lock = threading.Lock(); done = [0]; bad = []
def one(code):
    f = OUT / f"{code}.npy"
    if f.exists():
        return
    for attempt in range(3):
        try:
            r = CL.get("https://fchart.stock.naver.com/sise.nhn", params={"symbol": code, "timeframe": "day", "count": "3000", "requestType": "0"})
            r.raise_for_status()
            rows = ITEM.findall(r.text)
            a = np.array([[float(x) for x in row] for row in rows], dtype=np.float64).reshape(-1, 6)
            np.save(f, a)
            break
        except Exception as e:
            time.sleep(1 + attempt)
            if attempt == 2:
                with lock: bad.append((code, str(e)[:80]))
    with lock:
        done[0] += 1
        if done[0] % 200 == 0:
            print(done[0], "/", total, "초", round(time.time() - t0), "실패", len(bad), flush=True)
    time.sleep(0.3)

codes = list(EXTRA) + list(listing())
total = len(codes); t0 = time.time()
CL = httpx.Client(timeout=20, headers=H, limits=httpx.Limits(max_connections=3))
with ThreadPoolExecutor(3) as ex:
    list(ex.map(one, codes))
print("끝", total, "초", round(time.time() - t0), "실패", bad[:20], len(bad))
