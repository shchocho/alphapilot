"""기법 신호를 하나씩 따로 사고팔면 어땠나, 12년치 (06-scripts/exp2_signals.py의 12년판).

국면 관문과 계좌 한도(종목 수·노출·현금)는 빼고, 신호 하나당 거래 하나로 본다. 체결·청산은 엔진 규칙 그대로다.
기법이 말하는 보유 기간이 맞는지 보려고, 산 뒤 h일을 그냥 들고 있었을 때의 수익(f0~f60)과 같은 기간 유니버스 평균(u0~u60),
그리고 그날 위원회 좌석(관점) 값도 함께 적는다. 결과: backend/data/research/signals13.csv
하락 적립은 여기서 뺀다(코스피가 회복할 때까지 드는 기법이라 60일 틀에 안 맞는다. 계좌 단위 실행의 체결로 본다).
"""
from __future__ import annotations

import csv
import math
import sys
import time
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))  # -I로 돌려도 옆 파일을 찾게
import common13 as c  # noqa: E402

import numpy as np  # noqa: E402

from app.committee import rules_committee  # noqa: E402
from app.committee.seats import SEAT_WEIGHTS, blend, build_seats  # noqa: E402
from app.core.market_rules import CostModel  # noqa: E402
from app.core.models import Intent, Portfolio  # noqa: E402
from app.engine.core import EntryPrefilter, exit_signals  # noqa: E402
from app.engine.sim import end_of_day, execute_day  # noqa: E402
from app.techniques import registry  # noqa: E402
from app.techniques.params import DEFAULT_PARAMS  # noqa: E402

MAX_DAYS = 60  # 이 안에 안 끝나면 그날 종가로 정리(평가용)
MIN_VALUE20 = 3_000_000_000
HORIZONS = (0, 1, 3, 5, 10, 20, 60)
KEYS = registry.DEFAULT_ENTRY_KEYS
COSTS = CostModel()
SEATS = tuple(SEAT_WEIGHTS)
G: dict = {}


def init() -> None:
    market, regs = c.load()
    cal = market.calendar
    # 유니버스 평균(그날 봉이 있는 종목의 종가 수익률 평균을 이어 붙인 지수)
    wide = np.full((len(cal), len(market.stocks)), np.nan)
    pos = {d: i for i, d in enumerate(cal)}
    for j, feat in enumerate(market.stocks.values()):
        rows = [pos[d.astype("M8[D]").astype(object)] for d in feat.dates]
        wide[rows, j] = feat.close
    ret = wide[1:] / wide[:-1] - 1
    daily = np.nanmean(np.where(np.isfinite(ret), ret, np.nan), axis=1)
    uni = np.concatenate([[1.0], np.cumprod(1 + np.nan_to_num(daily))])
    G.update(market=market, regs=regs, cal=cal, uni=uni, prefilter=EntryPrefilter(market, DEFAULT_PARAMS, KEYS))


def simulate(code: str, t: int, plan, key: str) -> dict | None:
    """t일 장 마감 뒤 계획 → t+1일부터 엔진 규칙대로 체결. 반환: 거래 한 건(미체결이면 None)."""
    market, cal = G["market"], G["cal"]
    feat, info = market.stocks[code], market.info[code]
    pf = Portfolio(cash=10**12, peak_equity=10**12)
    intents = [Intent(
        id="x", chain_id="x", created_on=cal[t], trade_date=cal[t + 1], code=code, name=info.name, side="buy", qty=100,
        entry_type=plan.entry_type, technique=key, est_price=plan.reference_price, trigger=plan.trigger,
        chase_limit=plan.chase_limit, vb_k=plan.vb_k, vb_range=plan.vb_range, stop=plan.stop, target=plan.target,
        trail_mult=plan.trail_mult, exit_on_next_open=plan.exit_on_next_open, max_hold_days=plan.max_hold_days,
        exit_rule=plan.exit_rule, sector=info.sector,
    )]
    entered = None
    for s in range(t + 1, min(len(cal), t + 1 + MAX_DAYS)):
        day = cal[s]
        i = feat.index_of(day)
        bars = {code: feat.bar(i)} if i is not None else {}
        res = execute_day(day, pf, intents, bars, COSTS)
        end_of_day(day, pf, bars)
        for f in res.fills:
            if f.side == "buy":
                entered = (s, i, f.price)
            else:
                return {"entry": entered, "exit_s": s, "ret": f.pnl_pct, "reason": f.reason, "hold": f.hold_days}
        if entered is None:
            return None  # 다음 날 진입 못 함(돌파 미달·추격 한도·지정가 미달)
        intents = []
        p = pf.positions.get(code)
        if p is not None and i is not None and exit_signals(p, feat, i):
            intents = [Intent(id="s", chain_id="x", created_on=day, trade_date=cal[s + 1] if s + 1 < len(cal) else day,
                              code=code, name=info.name, side="sell", qty=p.qty, source="rule_exit")]
    p = pf.positions.get(code)
    if p is None or entered is None:
        return None
    s_last = min(len(cal) - 1, t + MAX_DAYS)
    last = float(feat.close[feat.last_index_on_or_before(cal[s_last])])
    ret = (last * (1 - COSTS.sell_tax_rate - COSTS.slippage_rate)) / p.avg_price - 1
    return {"entry": entered, "exit_s": s_last, "ret": ret, "reason": "open", "hold": p.days_held}


def work(span: tuple[int, int]) -> list[dict]:
    market, regs, cal, uni, prefilter = G["market"], G["regs"], G["cal"], G["uni"], G["prefilter"]
    rows = []
    for t in range(*span):
        day, r = cal[t], regs[t]
        for code, feat in market.stocks.items():
            i = feat.index_of(day)
            if i is None or not prefilter.passes(code, i):
                continue
            v20 = float(feat.f["value20"][i])
            if math.isnan(v20) or v20 < MIN_VALUE20:
                continue
            results = registry.evaluate_all(market, code, i, DEFAULT_PARAMS)
            hits = [k for k in KEYS if results[k].passed and results[k].plan is not None]
            if not hits:
                continue
            seats = build_seats(market, code, i, results, r)
            sv = {s.seat: (float("nan") if s.abstained else round(s.value, 3)) for s in seats}
            would_buy = rules_committee.decide_entry(code, "", seats, "").action == "BUY"
            for key in hits:
                res = results[key]
                tr = simulate(code, t, res.plan, key)
                row = {
                    "signal_day": day.isoformat(), "code": code, "technique": key, "score": round(res.score, 1),
                    "allow": int(r.allow_new_buys), "regime_score": round(r.score, 1), "blend": round(blend(seats), 3),
                    "would_buy": int(would_buy), **{f"seat_{s}": sv.get(s, float("nan")) for s in SEATS},
                    "risk_pct": round(res.plan.risk_pct, 4), "filled": int(tr is not None),
                    "ret": "", "reason": "", "hold": "", "uni_ret": "", **{f"f{h}": "" for h in HORIZONS}, **{f"u{h}": "" for h in HORIZONS},
                }
                if tr is not None:
                    s_e, i_e, price = tr["entry"]
                    row.update(ret=round(tr["ret"], 5), reason=tr["reason"], hold=tr["hold"],
                               uni_ret=round(uni[tr["exit_s"]] / uni[s_e - 1] - 1, 5))
                    for h in HORIZONS:
                        if i_e + h < len(feat.close) and s_e + h < len(uni):
                            row[f"f{h}"] = round(float(feat.close[i_e + h]) / price - 1, 5)
                            row[f"u{h}"] = round(uni[s_e + h] / uni[s_e - 1] - 1, 5)
                rows.append(row)
    return rows


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    t0 = time.time()
    init()
    n = len(G["cal"])
    lo = int(sys.argv[1]) if len(sys.argv) > 1 else 252
    hi = int(sys.argv[2]) if len(sys.argv) > 2 else n - 1
    step = 40
    spans = [(a, min(a + step, hi)) for a in range(lo, hi, step)]
    print(f"달력 {G['cal'][lo]} ~ {G['cal'][hi - 1]} ({hi - lo}일), 묶음 {len(spans)}개", flush=True)
    out = c.DATA / (sys.argv[3] if len(sys.argv) > 3 else "signals13.csv")
    rows: list[dict] = []
    with Pool(7, initializer=init) as pool:
        for k, part in enumerate(pool.imap(work, spans), 1):
            rows.extend(part)
            if k % 10 == 0:
                print(f"  {k}/{len(spans)} 묶음, 신호 {len(rows)}, {time.time() - t0:.0f}초", flush=True)
    with open(out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("신호", len(rows), "체결", sum(r["filled"] for r in rows), f"{time.time() - t0:.0f}초")
