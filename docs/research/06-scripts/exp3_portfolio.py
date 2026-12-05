"""실험 3: 앱의 백테스트(run_backtest)로 서버 설정 그대로 vs 국면 관문 변형을 비교한다."""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from datetime import date

from common import HERE, SERVER_LIMITS, load
from app.backtest.metrics import max_drawdown
from app.backtest.runner import run_backtest
from app.core.market_rules import CostModel
from app.engine.core import EngineConfig
from app.techniques import registry

SERVER_TECH = ("vcp", "turtle", "volatility_breakout")

market, regs = load()


def gate(mode: str):
    if mode == "as_is":
        return regs
    if mode == "off":  # 국면 무시: 늘 허용, 노출 100%
        return [replace(r, allow_new_buys=True, exposure_cap=1.0) for r in regs]
    if mode == "soft":  # 늘 허용하되 국면 점수가 정한 노출 상한(약세장 10~35%)만큼만
        return [replace(r, allow_new_buys=True, exposure_cap=max(r.exposure_cap, 0.10)) for r in regs]
    raise ValueError(mode)


def window(res, d0: date, d1: date):
    ix = [k for k, d in enumerate(res.dates) if d0 <= d <= d1]
    if not ix:
        return None
    eq = [res.equity[k] for k in ix]
    bm = [res.benchmark[k] for k in ix]
    sells = [f for f in res.fills if f.side == "sell" and d0 <= f.day <= d1]
    buys = [f for f in res.fills if f.side == "buy" and d0 <= f.day <= d1]
    wins = [f for f in sells if (f.pnl or 0) > 0]
    gross_win = sum(f.pnl for f in sells if (f.pnl or 0) > 0)
    gross_loss = -sum(f.pnl for f in sells if (f.pnl or 0) < 0)
    trade_days = len({f.day for f in buys})
    return {
        "ret": eq[-1] / eq[0] - 1, "kospi": bm[-1] / bm[0] - 1,
        "mdd": max_drawdown([res.dates[k] for k in ix], eq)["pct"],
        "buys": len(buys), "buy_days": trade_days, "days": len(ix),
        "win": len(wins) / len(sells) if sells else float("nan"),
        "pf": gross_win / gross_loss if gross_loss > 0 else float("nan"),
        "avg_exposure": sum(res.exposure[k] for k in ix) / len(ix),
    }


WINDOWS = {
    "전체(24.08~26.12)": (date(2024, 8, 26), date(2026, 12, 4)),
    "2025년": (date(2025, 1, 1), date(2025, 12, 31)),
    "26년 1~9월": (date(2026, 1, 1), date(2026, 9, 30)),
    "폭락기(26.10~12)": (date(2026, 10, 1), date(2026, 12, 4)),
}

configs = [
    ("서버설정(3기법)", SERVER_TECH),
    ("5기법 전체", registry.ENTRY_KEYS),
    ("변동성돌파만", ("volatility_breakout",)),
    ("터틀만", ("turtle",)),
]
modes = sys.argv[1:] or ["as_is", "off", "soft"]
out = []
for label, tech in configs:
    for mode in modes:
        cfg = EngineConfig(limits=SERVER_LIMITS, costs=CostModel(), enabled_techniques=tuple(tech), max_candidates=8)
        res = run_backtest(market, gate(mode), cfg, initial_cash=30_000_000)
        for wname, (d0, d1) in WINDOWS.items():
            w = window(res, d0, d1)
            if w:
                out.append({"config": label, "mode": mode, "window": wname, **w})
                print(f"{label:14s} {mode:6s} {wname:16s} 수익 {w['ret']:+7.1%} 코스피 {w['kospi']:+7.1%} MDD {w['mdd']:+6.1%} "
                      f"매수 {w['buys']:4d}건/{w['buy_days']:3d}일 (거래일 {w['days']}) 승률 {w['win']:.0%} PF {w['pf']:.2f} 평균노출 {w['avg_exposure']:.0%}",
                      flush=True)
        print(f"  ({res.elapsed_sec:.0f}s, 정지일 {res.halted_on})", flush=True)
(HERE / f"portfolio_{'_'.join(modes)}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
