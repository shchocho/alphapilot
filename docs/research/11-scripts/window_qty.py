"""11/19 새 계좌에서 11/20~12/4 매수의 수량·금액 확인(변동성 돌파 있음·없음, 지금 엔진)."""
import sys
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "09-scripts"))
import mr_engine as E  # 09-scripts의 실험 틀
from app.backtest import runner
from app.core.market_rules import CostModel
from app.engine.core import EngineConfig

market, regs = E.load()
for label, techs in (("있음", ("vcp", "turtle", "volatility_breakout", "oversold_rebound")), ("없음", ("vcp", "turtle", "oversold_rebound"))):
    cfg = EngineConfig(limits=E.SERVER_LIMITS, costs=CostModel(), enabled_techniques=techs, max_candidates=8)
    res = runner.run_backtest(market, regs, cfg, start=date(2026, 11, 19), initial_cash=30_000_000)
    print(f"변동성 돌파 {label}: 체결 {len(res.fills)}건")
    for f in res.fills:
        print(f"  {f.day} {f.side:4s} {f.name} {f.technique} {f.qty}주 x {f.price:,.0f} = {f.qty * f.price / 1e4:,.0f}만 pnl {(f.pnl or 0) / 1e4:+.1f}만")
