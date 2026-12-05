"""덮어쓰기 없이 실제 엔진(oversold_rebound 기법)으로 실험 숫자를 다시 잰다(5-1절). 사용: python verify_real.py"""
import json
import sys
from datetime import date
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import mr_engine as E  # window()·WINDOWS만 쓴다. install()을 부르지 않으므로 엔진은 그대로다

E.MR_KEY = "oversold_rebound"
SERVER = ("vcp", "turtle", "volatility_breakout")
STARTS = [None, date(2024, 12, 2), date(2025, 4, 1), date(2025, 8, 1)]
JOBS = [(lbl, tech, s) for lbl, tech in (("기준(서버 3개)", SERVER), ("서버+과매도 반등", (*SERVER, "oversold_rebound"))) for s in STARTS]
JOBS.append(("[단독] 과매도 반등", ("oversold_rebound",), None))
_M = None


def job(arg):
    global _M
    label, tech, start = arg
    from app.backtest import runner
    from app.core.market_rules import CostModel
    from app.engine.core import EngineConfig
    if _M is None:
        _M = E.load()
    market, regs = _M
    cfg = EngineConfig(limits=E.SERVER_LIMITS, costs=CostModel(), enabled_techniques=tech, max_candidates=8)
    res = runner.run_backtest(market, regs, cfg, start=start, initial_cash=30_000_000)
    wins = {}
    for name, (d0, d1) in E.WINDOWS.items():
        w = E.window(res, max(d0, start) if start else d0, d1)
        if w:
            wins[name] = w
    return {"label": label, "start": str(start or "2024-08-26"), "windows": wins, "sec": round(res.elapsed_sec),
            "halted_on": res.halted_on.isoformat() if res.halted_on else None}


if __name__ == "__main__":
    out = []
    with Pool(4) as pool:
        for r in pool.imap(job, JOBS):
            out.append(r)
            w = r["windows"]["전체"]
            c = r["windows"].get("폭락기(10/1~12/4)", {})
            print(f"{r['label']:16s} {r['start']} 수익 {w['ret']:+6.1%} MDD {w['mdd']:+6.1%} 매수일 {w['buy_days']/w['days']:.0%} PF {w['pf']:.2f}"
                  f" | 반등 {w['mr_trades']}건 승률 {w['mr_win']:.0%} 평균 {w['mr_avg']:+.2%}"
                  f" | 폭락기 {c.get('ret', float('nan')):+.1%} ({r['sec']}초)", flush=True)
    (Path(__file__).parent / "verify_real.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
