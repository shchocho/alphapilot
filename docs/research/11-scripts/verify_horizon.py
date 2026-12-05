"""단기 기법(변동성 돌파)을 빼면 계좌가 어떤가. 실제 엔진, 현금 3천만 원, 시작일 4개."""
import sys
from datetime import date
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "09-scripts"))
import mr_engine as E  # 09-scripts의 실험 틀

E.MR_KEY = "oversold_rebound"
SETS = {"지금 서버(4개)": ("vcp", "turtle", "volatility_breakout", "oversold_rebound"),
        "변동성 돌파 뺌": ("vcp", "turtle", "oversold_rebound")}
STARTS = [None, date(2024, 12, 2), date(2025, 4, 1), date(2025, 8, 1)]
_M = None


def job(arg):
    global _M
    label, start = arg
    from app.backtest import runner
    from app.core.market_rules import CostModel
    from app.engine.core import EngineConfig
    if _M is None:
        _M = E.load()
    market, regs = _M
    cfg = EngineConfig(limits=E.SERVER_LIMITS, costs=CostModel(), enabled_techniques=SETS[label], max_candidates=8)
    res = runner.run_backtest(market, regs, cfg, start=start, initial_cash=30_000_000)
    w = E.window(res, start or date(2024, 8, 26), date(2026, 12, 4))
    c = E.window(res, date(2026, 10, 1), date(2026, 12, 4))
    vb = [f for f in res.fills if f.side == "sell" and f.technique == "volatility_breakout"]
    return label, str(start or "2024-08-26"), w, c, len(vb)


if __name__ == "__main__":
    with Pool(4) as pool:
        for label, start, w, c, nvb in pool.imap(job, [(l, s) for s in STARTS for l in SETS]):
            print(f"{label:14s} {start} 수익 {w['ret']:+6.1%} MDD {w['mdd']:+6.1%} 매수한 날 {w['buy_days'] / w['days']:.0%} PF {w['pf']:.2f} "
                  f"| 폭락기 {c['ret']:+.1%} | 변동성 돌파 {nvb}건", flush=True)
