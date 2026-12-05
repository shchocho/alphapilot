"""지금 서버 설정(4개 기법)이 실제로 며칠씩 들고 있나. 2024-08-26부터 3천만 원."""
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "09-scripts"))
import mr_engine as E  # 09-scripts의 실험 틀

from app.backtest import runner
from app.core.market_rules import CostModel
from app.engine.core import EngineConfig

market, regs = E.load()
cal = {d: k for k, d in enumerate(market.calendar)}
cfg = EngineConfig(limits=E.SERVER_LIMITS, costs=CostModel(), enabled_techniques=("vcp", "turtle", "volatility_breakout", "oversold_rebound"),
                   max_candidates=8)
res = runner.run_backtest(market, regs, cfg, initial_cash=30_000_000)
open_buy, rows = {}, defaultdict(list)
for f in res.fills:
    if f.side == "buy":
        open_buy[f.code] = f
    elif f.code in open_buy:
        b = open_buy.pop(f.code)
        rows[b.technique].append((cal[f.day] - cal[b.day], f.pnl or 0.0, f.pnl_pct or 0.0))
tot = sum(p for xs in rows.values() for _, p, _ in xs)
print(f"전체 수익 {res.equity[-1] / res.equity[0] - 1:+.1%}, 실현 손익 합 {tot:,.0f}원")
for tech, xs in rows.items():
    h = np.array([x[0] for x in xs])
    pnl = sum(x[1] for x in xs)
    print(f"{tech:20s} {len(xs):3d}건 보유 평균 {h.mean():5.1f}일 중앙 {np.median(h):4.0f}일 최장 {h.max():3d}일 | "
          f"1일 이하 {np.mean(h <= 1):.0%} 20일 넘게 {np.mean(h > 20):.0%} | 거래당 {np.mean([x[2] for x in xs]):+.2%} 손익 몫 {pnl / tot:.0%}")
print("아직 보유 중:", [(b.code, b.technique, str(b.day)) for b in open_buy.values()])
