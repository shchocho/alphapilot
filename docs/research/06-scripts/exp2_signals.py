"""실험 2: 기법 신호를 '국면 관문 없이' 하나씩 따로 사고팔면 어땠나 (엔진과 같은 체결·청산 규칙).

포트폴리오 한도(종목 수·노출·현금)는 빼고, 신호 하나당 거래 하나로 본다. 결과는 trades.csv.
"""
from __future__ import annotations

import csv
import math
from datetime import date

import numpy as np

from common import HERE, load
from app.core.market_rules import CostModel
from app.core.models import Intent, Portfolio
from app.engine.core import EntryPrefilter, exit_signals
from app.engine.sim import end_of_day, execute_day
from app.techniques import registry
from app.techniques.params import DEFAULT_PARAMS

MAX_DAYS = 60  # 이 안에 안 끝나면 그날 종가로 정리(평가용)
MIN_VALUE20 = 3_000_000_000
COSTS = CostModel()

market, regs = load()
cal = market.calendar
pos_of = {d: i for i, d in enumerate(cal)}
prefilter = EntryPrefilter(market, DEFAULT_PARAMS, registry.ENTRY_KEYS)


def simulate(code: str, t: int, plan, key: str) -> dict | None:
    """t일 장 마감 뒤 계획 → t+1일부터 엔진 규칙대로 체결. 반환: 거래 한 건(미체결이면 None)."""
    feat = market.stocks[code]
    info = market.info[code]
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
                entered = (day, f.price)
            else:
                return {"entry_day": entered[0], "exit_day": day, "ret": f.pnl_pct, "reason": f.reason, "hold": f.hold_days}
        if entered is None:
            return None  # 다음 날 진입 못 함(돌파 미달·추격 한도)
        intents = []
        p = pf.positions.get(code)
        if p is not None and i is not None and exit_signals(p, feat, i):
            intents = [Intent(id="s", chain_id="x", created_on=day, trade_date=cal[s + 1] if s + 1 < len(cal) else day,
                              code=code, name=info.name, side="sell", qty=p.qty, source="rule_exit")]
    p = pf.positions.get(code)
    if p is None or entered is None:
        return None
    last = float(feat.close[feat.last_index_on_or_before(cal[min(len(cal) - 1, t + MAX_DAYS)])])
    ret = (last * (1 - COSTS.sell_tax_rate - COSTS.slippage_rate)) / p.avg_price - 1
    return {"entry_day": entered[0], "exit_day": None, "ret": ret, "reason": "open", "hold": p.days_held}


rows = []
start = 252
for t in range(start, len(cal) - 1):
    day = cal[t]
    r = regs[t]
    for code, feat in market.stocks.items():
        i = feat.index_of(day)
        if i is None or not prefilter.passes(code, i):
            continue
        v20 = float(feat.f["value20"][i])
        if math.isnan(v20) or v20 < MIN_VALUE20:
            continue
        results = registry.evaluate_all(market, code, i, DEFAULT_PARAMS)
        for key in registry.ENTRY_KEYS:
            res = results[key]
            if not (res.passed and res.plan is not None):
                continue
            tr = simulate(code, t, res.plan, key)
            rows.append({
                "signal_day": day.isoformat(), "code": code, "name": market.info[code].name, "technique": key,
                "score": round(res.score, 1), "allow": int(r.allow_new_buys), "regime_score": round(r.score, 1),
                "filled": int(tr is not None), "ret": round(tr["ret"], 5) if tr else "", "reason": tr["reason"] if tr else "",
                "hold": tr["hold"] if tr else "", "risk_pct": round(res.plan.risk_pct, 4),
            })
    if t % 50 == 0:
        print(day, len(rows), flush=True)

with open(HERE / "trades.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
print("signals", len(rows))
