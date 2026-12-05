"""매시 정각(10~15시)의 후보를 미리 계산해 둔다. 계좌와 무관한 부분(오늘 봉을 넣은 기법 평가·좌석)만.

결과: candidates_hourly.pkl = {(t, h): [{code, results, seats, value20, close}]} (results는 '지금 사는' 계획이 있는 진입 기법만)
- 거래대금(20일 평균) 30억 원 이상, 사전 필터 통과, 그리고 어느 기법이든 '지금 사는(open)' 계획이 있는 종목만 남긴다.
  돌파 대기형 계획은 오늘 고가를 넣으면 기준가가 지금 가격보다 위라 장중에 '지금 사라'가 될 수 없다(저녁 계획으로 처리).
- 좌석의 국면은 전날 장 마감 국면이다(장중 결정이 알 수 있는 최신 국면).
"""
from __future__ import annotations

import math
import multiprocessing as mp
import pickle
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import hourly_study as hs  # noqa: E402

from app.committee.seats import build_seats  # noqa: E402
from app.engine.core import EntryPrefilter  # noqa: E402
from app.techniques import registry  # noqa: E402

MIN_VALUE20 = 3_000_000_000
OPEN_KEYS = ("vcp", "canslim_daily", "momentum_burst")  # '지금 사는(open)' 계획을 낼 수 있는 진입 기법


def work(t: int) -> list[tuple[tuple[int, int], list[dict]]]:
    market, regs = hs.G["market"], hs.G["regs"]
    day = market.calendar[t]
    if not regs[t - 1].allow_new_buys:  # 국면이 막힌 날은 장중 매수 자체가 없다
        return [((t, h), []) for h in hs.HOURS]
    out = []
    for h in hs.HOURS:
        pm = hs.partial_market(day, h)
        rows: list[dict] = []
        if pm is not None:
            pre = EntryPrefilter(pm, hs.P, OPEN_KEYS)
            for code, feat in pm.stocks.items():
                j = feat.index_of(day)
                if j is None:
                    continue
                v20 = float(feat.f["value20"][j])
                if math.isnan(v20) or v20 < MIN_VALUE20 or not pre.passes(code, j):
                    continue
                results = registry.evaluate_all(pm, code, j, hs.P)
                if not any(r.passed and r.plan is not None and r.plan.entry_type == "open" for r in results.values()):
                    continue
                seats = build_seats(pm, code, j, results, regs[t - 1])
                kept = {k: r for k, r in results.items() if k in registry.ENTRY_KEYS and r.passed and r.plan is not None and r.plan.entry_type == "open"}
                rows.append({"code": code, "results": kept, "seats": seats,
                             "value20": v20, "close": float(feat.close[j])})
        out.append(((t, h), rows))
    return out


def main() -> None:
    hs.init()
    cal = hs.G["market"].calendar
    days = [t for t, d in enumerate(cal) if hs.START <= d <= hs.END]
    cache: dict = {}
    with mp.Pool(4, initializer=hs.init) as pool:
        for n, part in enumerate(pool.imap_unordered(work, days, chunksize=4), 1):
            cache.update(part)
            if n % 50 == 0:
                print(n, "/", len(days), "일", flush=True)
    pickle.dump(cache, open(HERE / "candidates_hourly.pkl", "wb"))
    print("완료", len(cache), "시점, 후보", sum(len(v) for v in cache.values()), flush=True)


if __name__ == "__main__":
    main()
