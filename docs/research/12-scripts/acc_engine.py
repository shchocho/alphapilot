"""'하락 적립'(깊이 빠질수록 더 사서 회복까지 보유)을 실제 엔진에 임시로 끼워 계좌 단위로 돌린다. 저장소 코드는 안 바꾼다.

신호: 코스피가 1년 고점보다 first 넘게 빠진 날. 노출 상한은 낙폭 단계별(ladder). 청산: 코스피가 고점 −recover 안으로 회복.
종목 고르기(sel): deep=52주 고가 대비 많이 빠진 순, value=거래대금 순, rs=상대강도 순.
"""
from __future__ import annotations

import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "06-scripts"))
from common import SERVER_LIMITS, load  # noqa: E402

import app.backtest.runner as runner  # noqa: E402
import app.engine.core as core  # noqa: E402
from app.backtest.metrics import max_drawdown  # noqa: E402
from app.core.market_rules import CostModel, round_up_tick  # noqa: E402
from app.core.models import Check, EntryPlan, TechniqueResult  # noqa: E402
from app.engine.core import EngineConfig  # noqa: E402
from app.risk.gate import GateStep  # noqa: E402
from app.techniques import registry  # noqa: E402

KEY, NAME = "acc", "하락 적립"
SERVER = ("vcp", "turtle", "volatility_breakout", "oversold_rebound")
V: dict | None = None
G: dict = {}
_orig = {"gate_buy": core.gate_buy, "evaluate_all": registry.evaluate_all, "mask": core.EntryPrefilter._mask, "exit_signals": core.exit_signals, "blend": core.blend}


def setup():
    if not G:
        market, regs = load()
        K = market.indexes["KOSPI"]
        kc = K.close.astype(float)
        hi = np.array([kc[max(0, t - 249): t + 1].max() for t in range(len(kc))])
        G.update(market=market, regs=regs, dd={d: kc[t] / hi[t] - 1 for t, d in enumerate(market.calendar)},
                 closed={r.day for r in regs if not r.allow_new_buys})
        registry.evaluate_all = evaluate_all
        core.EntryPrefilter._mask = staticmethod(_mask)
        core.exit_signals = exit_signals
        core.blend = blend
        core.gate_buy = gate_buy
        core.EXIT_RULE_LABELS["acc"] = "코스피가 회복함"
        registry.REGIME_FREE = (*registry.REGIME_FREE, KEY)
        registry.PLAN_PRIORITY = (*registry.PLAN_PRIORITY, KEY)
    return G["market"], G["regs"]


def cap_for(dd: float, ladder) -> float:
    return max([w for d, w in ladder if dd <= -d], default=0.0)


def evaluate_all(market, code, i, p=None):
    res = _orig["evaluate_all"](market, code, i, p) if p is not None else _orig["evaluate_all"](market, code, i)
    if V is None:
        return res
    feat = market.stocks[code]
    day = feat.day(i)
    dd = G["dd"].get(day, 0.0)
    cap = cap_for(dd, V["ladder"])
    if i < 252 or cap <= 0 or (V.get("closed_only") and day not in G["closed"]):
        return res
    c = float(feat.close[i])
    if V["sel"] == "deep":
        score = min(100.0, max(0.0, -(c / float(feat.f["hi252"][i]) - 1) * 100))
    elif V["sel"] == "value":
        score = min(100.0, np.log10(max(float(feat.f["value20"][i]), 1)) * 8)  # 100억=80, 1조=96
    else:
        rs = market.rs_pct.get(code)
        score = float(rs[i]) if rs is not None and not np.isnan(rs[i]) else 0.0
    plan = EntryPlan(entry_type="open", stop=round_up_tick(c * (1 - V["stop"])), reference_price=c, trail_mult=None,
                     max_hold_days=V.get("max_hold"), exit_rule="acc", regime_exempt_cap=cap, max_stop_pct=V["stop"] + 0.02,
                     risk_per_trade_pct=V["risk"])
    res[KEY] = TechniqueResult(KEY, NAME, True, score, [Check("dd", "코스피 고점 대비", round(dd * 100, 1), "", True)], "actionable", plan)
    return res


def _mask(market, code, feat, p, enabled):
    m = _orig["mask"](market, code, feat, p, enabled)
    if V is None:
        return m
    first = min(d for d, _ in V["ladder"])
    return m | np.array([G["dd"].get(feat.day(i), 0.0) <= -first for i in range(len(feat))], dtype=bool)


def exit_signals(pos, feat, i):
    if pos.exit_rule != "acc":
        return _orig["exit_signals"](pos, feat, i)
    return ["코스피가 회복함"] if G["dd"].get(feat.day(i), -1.0) > -V["recover"] else []


def blend(seats):
    x = _orig["blend"](seats)
    return max(x, 0.0) if V is not None and V.get("noseat") else x


def gate_buy(decision, plan, info, ctx, limits):
    """exempt: 적립 종목은 자기 예산(낙폭 단계별 상한)만 쓰고, 4종목 자리·열린 위험 한도는 다른 기법과 따로 센다. 현금 한도는 함께 쓴다."""
    if V is None or not V.get("exempt"):
        return _orig["gate_buy"](decision, plan, info, ctx, limits)
    acc = [(c, p) for c, p in ctx.positions.items() if p.exit_rule == "acc"]
    if plan.exit_rule != "acc":
        risk = sum(max(0.0, ctx.prices.get(c, p.avg_price) - p.stop) * p.qty for c, p in acc)
        limits = limits.model_copy(update={"max_positions": limits.max_positions + len(acc), "max_heat_pct": limits.max_heat_pct + risk / ctx.equity})
        return _orig["gate_buy"](decision, plan, info, ctx, limits)
    held = sum(p.qty * ctx.prices.get(c, p.avg_price) for c, p in acc)
    room = ctx.equity * plan.regime_exempt_cap - held - ctx.pending_value  # 적립 예산의 남은 자리
    res = _orig["gate_buy"](decision, replace(plan, regime_exempt_cap=1.0), info, ctx, limits.model_copy(update={"max_positions": 99, "max_heat_pct": 9.0}))
    if res.approved:
        allowed = int(room // plan.reference_price)
        if allowed < 1:
            res.approved, res.qty = False, 0
            res.steps.append(GateStep("acc_budget", "block", "적립 예산이 찼습니다", 0))
        elif allowed < res.qty:
            res.qty, res.order_value = allowed, int(allowed * plan.reference_price)
            res.risk_amount = int(allowed * (plan.reference_price - (res.stop or plan.stop)))
    return res


def run(job):
    global V
    label, variant, start = job
    market, regs = setup()
    V = variant
    tech = SERVER + ((KEY,) if variant else ())
    cfg = EngineConfig(limits=SERVER_LIMITS, costs=CostModel(), enabled_techniques=tech, max_candidates=8)
    res = runner.run_backtest(market, regs, cfg, start=start, initial_cash=30_000_000)
    buys = [f for f in res.fills if f.side == "buy"]
    acc_sells = [f for f in res.fills if f.side == "sell" and f.technique == KEY]
    acc_buys = [f for f in buys if f.technique == KEY]
    last = {c: float(ft.close[-1]) for c, ft in market.stocks.items()}
    sold = {(f.code) for f in acc_sells}
    # 아직 들고 있는 적립 종목의 평가손익
    held = {}
    for f in acc_buys:
        held[f.code] = held.get(f.code, 0) + f.qty
    for f in acc_sells:
        held[f.code] = held.get(f.code, 0) - f.qty
    cost = {f.code: f.price for f in acc_buys}
    unreal = sum(q * (last[c] - cost[c]) for c, q in held.items() if q > 0)
    k0 = next(k for k, d in enumerate(res.dates) if d >= date(2026, 10, 1)) - 1 if res.dates[0] < date(2026, 10, 1) else 0
    return {
        "label": label, "start": start, "ret": res.equity[-1] / 3e7 - 1, "mdd": max_drawdown(res.dates, res.equity)["pct"],
        "buy_days": len({f.day for f in buys}) / len(res.dates), "crash": res.equity[-1] / res.equity[k0] - 1,
        "acc_buys": len(acc_buys), "acc_real": sum(f.pnl or 0 for f in acc_sells), "acc_unreal": unreal,
        "acc_stops": sum(1 for f in acc_sells if "stop" in (f.reason or "")), "halted": res.halted_on,
        "win": [(f.day.isoformat(), f.name, f.technique, f.qty * f.price // 10000) for f in buys if f.day >= date(2026, 11, 20)],
        "acc_trades": [(f.day.isoformat(), f.side, f.name, round(f.price), f.reason, None if f.pnl_pct is None else round(f.pnl_pct, 3))
                       for f in res.fills if f.technique == KEY],
    }


def show(r, detail=False):
    print(f"{r['label']:34s} {r['start']} 수익 {r['ret']:+6.1%} MDD {r['mdd']:+6.1%} 매수한 날 {r['buy_days']:4.0%} 10/1~ {r['crash']:+6.1%}"
          f" | 적립 매수 {r['acc_buys']:2d}건 손절 {r['acc_stops']} 실현 {r['acc_real'] / 1e4:+5.0f}만 평가 {r['acc_unreal'] / 1e4:+5.0f}만"
          f" | 11/20~ 매수 {len(r['win'])}건" + (f" 중단 {r['halted']}" if r["halted"] else ""), flush=True)
    if detail:
        for t in r["acc_trades"]:
            print("    ", t)
        print("     11/20~ 매수:", r["win"])
