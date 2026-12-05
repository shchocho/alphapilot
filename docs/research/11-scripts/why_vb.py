"""변동성 돌파를 빼면 왜 나빠지나: 구간별 기법별 거래 수·손익."""
import sys
from collections import defaultdict
from datetime import date
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import verify_horizon as V  # 같은 폴더
import mr_engine as E  # verify_horizon이 09-scripts 경로를 넣는다


def job(label):
    from app.backtest import runner
    from app.core.market_rules import CostModel
    from app.engine.core import EngineConfig
    market, regs = E.load()
    cfg = EngineConfig(limits=E.SERVER_LIMITS, costs=CostModel(), enabled_techniques=V.SETS[label], max_candidates=8)
    res = runner.run_backtest(market, regs, cfg, initial_cash=30_000_000)
    out = defaultdict(lambda: [0, 0.0])
    P = {"상승기": (date(2024, 8, 26), date(2026, 9, 30)), "폭락·반등": (date(2026, 10, 1), date(2026, 12, 4))}
    for f in res.fills:
        if f.side != "sell":
            continue
        p = next(k for k, (a, b) in P.items() if a <= f.day <= b)
        out[(p, f.technique)][0] += 1
        out[(p, f.technique)][1] += f.pnl or 0
    held = [(code, pos.technique, str(pos.entry_day) if hasattr(pos, "entry_day") else "") for code, pos in res.final_portfolio.positions.items()] if hasattr(res, "final_portfolio") else []
    return label, dict(out), held


if __name__ == "__main__":
    with Pool(2) as pool:
        for label, out, held in pool.imap(job, list(V.SETS)):
            print(label)
            for (p, t), (n, pnl) in sorted(out.items()):
                print(f"   {p:6s} {t:20s} {n:3d}건 손익 {pnl / 1e4:+8,.0f}만 원")
