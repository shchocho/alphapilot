"""과매도 반등의 '우연한 거름'(국면이 막힌 날에도 못 사는 돌파 신호가 후보 8자리를 채움)을 정해진 규칙으로 바꾸면?

변형(미리 정함, 결과 보고 고르지 않음):
  지금           : 엔진 그대로(우연한 거름)
  거름 없음       : 국면이 막힌 날 못 사는 후보는 순위에서 뺀다(반등 후보끼리 점수순)
  + 하루 1종목    : 거름 없음 + 막힌 날 반등 매수 후보는 하루 1개
  + 좌석 평균≥0   : 거름 없음 + 막힌 날 반등 후보는 좌석 평균이 0 이상만
  + 노출 15%     : 거름 없음 + 막힌 날 반등 노출 한도 30% → 15%
기법 묶음 두 가지(변동성 돌파 있음·없음)로 돌린다. 좋은 규칙이면 두 묶음 결과가 비슷해야 한다.
"""
import inspect
import json
import sys
from dataclasses import replace
from datetime import date
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "09-scripts"))
import mr_engine as E  # 09-scripts의 실험 틀

E.MR_KEY = "oversold_rebound"
SETS = {"변동성 돌파 있음": ("vcp", "turtle", "volatility_breakout", "oversold_rebound"),
        "변동성 돌파 없음": ("vcp", "turtle", "oversold_rebound")}
VARIANTS = ("지금", "거름 없음", "+ 하루 1종목", "+ 좌석 평균≥0", "+ 노출 15%")
W0, W1 = date(2026, 11, 20), date(2026, 12, 4)
_M = None


def patch(variant: str) -> None:
    import app.backtest.runner as runner
    import app.engine.core as core
    if variant == "지금":
        return
    src = inspect.getsource(core.prepare_cycle)
    reps = [("primary = registry.best_plan(results, regime_free) or primary", "primary = registry.best_plan(results, regime_free) or None")]
    if variant == "+ 하루 1종목":
        reps.append(("in found[: cfg.max_candidates]:", "in found[: (cfg.max_candidates if regime.allow_new_buys else 1)]:"))
    if variant == "+ 좌석 평균≥0":
        old = "        seats = build_seats(market, code, i, results, regime)\n        rank = 0.6"
        reps.append((old, old.replace("        rank = 0.6", "        if not regime.allow_new_buys and blend(seats) < 0:\n            continue\n        rank = 0.6")))
    for a, b in reps:
        assert src.count(a) == 1, a
        src = src.replace(a, b)
    exec(compile(src, core.__file__, "exec"), core.__dict__)
    runner.prepare_cycle = core.prepare_cycle


def job(arg):
    global _M
    variant, label, start = arg
    patch(variant)
    from app.backtest import runner
    from app.core.market_rules import CostModel
    from app.engine.core import EngineConfig
    from app.techniques.params import DEFAULT_PARAMS
    if _M is None:
        _M = E.load()
    market, regs = _M
    params = DEFAULT_PARAMS
    if variant == "+ 노출 15%":
        params = replace(DEFAULT_PARAMS, oversold=replace(DEFAULT_PARAMS.oversold, exposure_floor=0.15))
    cfg = EngineConfig(limits=E.SERVER_LIMITS, costs=CostModel(), enabled_techniques=SETS[label], max_candidates=8, params=params)
    res = runner.run_backtest(market, regs, cfg, start=start, initial_cash=30_000_000)
    sells = [f for f in res.fills if f.side == "sell"]
    realized = sum(f.pnl or 0 for f in sells)
    P = {"상승기": (date(2024, 8, 26), date(2026, 9, 30)), "폭락": (date(2026, 10, 1), date(2026, 11, 19)), "반등": (W0, W1)}
    mr = {p: [sum(1 for f in sells if f.technique == "oversold_rebound" and a <= f.day <= b),
              sum(f.pnl or 0 for f in sells if f.technique == "oversold_rebound" and a <= f.day <= b)] for p, (a, b) in P.items()}
    last = {code: float(f.close[-1]) for code, f in market.stocks.items()}
    sold = {}
    for f in sells:
        sold.setdefault(f.code, []).append(f)
    win = []
    for b in (f for f in res.fills if f.side == "buy" and W0 <= f.day <= W1):
        s = next((x for x in sold.get(b.code, []) if x.day >= b.day), None)
        win.append({"day": str(b.day), "name": b.name, "tech": b.technique, "px": b.price,
                    "out": f"{s.day:%m/%d} 매도 {s.pnl_pct:+.1%}" if s else f"보유 중 {last[b.code] / b.price - 1:+.1%}"})
    return {"variant": variant, "set": label, "start": str(start), "ret": res.equity[-1] / res.equity[0] - 1,
            "mdd": E.window(res, start, W1)["mdd"] if E.window(res, start, W1) else 0.0,
            "realized": realized, "unreal": res.equity[-1] - res.equity[0] - realized, "mr": mr, "win": win}


if __name__ == "__main__":
    import multiprocessing as mp
    mp.set_start_method("spawn", force=True)
    jobs = [(v, l, s) for s in (date(2024, 8, 26), date(2025, 8, 1), date(2026, 11, 19)) for l in SETS for v in VARIANTS]
    out = []
    with Pool(4, maxtasksperchild=1) as pool:
        for r in pool.imap(job, jobs):
            out.append(r)
            m = r["mr"]
            print(f"{r['start']} {r['set']} {r['variant']:10s} 수익 {r['ret']:+6.1%} MDD {r['mdd']:+6.1%} 실현 {r['realized'] / 1e4:+7,.0f}만 평가 {r['unreal'] / 1e4:+6,.0f}만"
                  f" | 반등 상승기 {m['상승기'][0]}건 {m['상승기'][1] / 1e4:+.0f}만 폭락 {m['폭락'][0]}건 {m['폭락'][1] / 1e4:+.0f}만 반등구간 {m['반등'][0]}건 {m['반등'][1] / 1e4:+.0f}만"
                  f" | 11/20~12/4 매수 {len(r['win'])}건", flush=True)
            for w in r["win"]:
                print(f"      {w['day'][5:]} {w['name']} ({w['tech']}) {w['px']:,.0f}원 → {w['out']}", flush=True)
    (Path(__file__).parent / "filter_rules.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
