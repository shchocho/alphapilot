"""과매도 반등의 진입 방식만 바꿔 실제 엔진(서버 4개 기법)으로 잰다. 엔진 코드는 이 프로세스 안에서만 바꾼다."""
import json
import sys
from datetime import date
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "09-scripts"))
import mr_engine as E  # 09-scripts의 실험 틀(load·window·WINDOWS만 쓴다)

E.MR_KEY = "oversold_rebound"
TECH = ("vcp", "turtle", "volatility_breakout", "oversold_rebound")
VARIANTS = ("저가−1% 지정가(지금)", "다음 날 시가", "종가−2% 지정가", "종가−3% 지정가")
STARTS = [None, date(2025, 8, 1)]
_M = None


def patch(variant: str) -> None:
    from app.core.market_rules import round_down_tick, round_up_tick
    from app.core.models import EntryPlan
    from app.techniques import oversold as O

    if variant == VARIANTS[0]:
        return
    base = O.oversold_rebound

    def wrapped(market, code, i, p):
        r = base(market, code, i, p)
        if r.plan is None:
            return r
        close = float(market.stocks[code].close[i])
        if variant == "다음 날 시가":
            ref, kind, trig = close, "open", None
        else:
            ref = round_down_tick(close * (0.98 if "2%" in variant else 0.97))
            kind, trig = "limit", ref
        r.plan = EntryPlan(entry_type=kind, trigger=trig, stop=round_up_tick(ref * (1 - p.stop_pct)), reference_price=float(ref),
                           trail_mult=None, max_hold_days=p.max_hold_days, exit_rule=O.EXIT_RULE,
                           regime_exempt_cap=p.exposure_floor, max_stop_pct=p.stop_pct + 0.01,
                           risk_per_trade_pct=p.risk_per_trade_pct)
        return r

    O.oversold_rebound = wrapped


def job(arg):
    global _M
    variant, start = arg
    patch(variant)
    from app.backtest import runner
    from app.core.market_rules import CostModel
    from app.engine.core import EngineConfig
    if _M is None:
        _M = E.load()
    market, regs = _M
    cfg = EngineConfig(limits=E.SERVER_LIMITS, costs=CostModel(), enabled_techniques=TECH, max_candidates=8)
    res = runner.run_backtest(market, regs, cfg, start=start, initial_cash=30_000_000)
    wins = {n: w for n, (d0, d1) in E.WINDOWS.items() if (w := E.window(res, max(d0, start) if start else d0, d1))}
    lo = date(2026, 11, 20)
    buys = [{"day": str(f.day), "code": f.code, "tech": f.technique, "px": f.price} for f in res.fills if f.side == "buy" and f.day >= lo]
    sells = [{"day": str(f.day), "code": f.code, "pnl": f.pnl, "pct": f.pnl_pct} for f in res.fills if f.side == "sell" and f.day >= lo]
    return {"variant": variant, "start": str(start or "2024-08-26"), "windows": wins, "buys": buys, "sells": sells}


if __name__ == "__main__":
    import multiprocessing as mp
    mp.set_start_method("spawn", force=True)
    out = []
    with Pool(4, maxtasksperchild=1) as pool:
        for r in pool.imap(job, [(v, s) for s in STARTS for v in VARIANTS]):
            out.append(r)
            w, c, z = r["windows"]["전체"], r["windows"].get("폭락기(10/1~12/4)", {}), r["windows"].get("11/20~12/4", {})
            print(f"{r['variant']:16s} {r['start']} 수익 {w['ret']:+6.1%} MDD {w['mdd']:+6.1%} 반등 {w['mr_trades']}건 평균 {w['mr_avg']:+.2%}"
                  f" | 폭락기 {c.get('ret', float('nan')):+.1%} | 11/20~12/4 {z.get('ret', float('nan')):+.1%} 매수 {len(r['buys'])}건 "
                  f"매도 {len(r['sells'])}건", flush=True)
    (Path(__file__).parent / "verify_entry.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
