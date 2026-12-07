"""엔진에 넣은 하락 적립(crash_accumulate)을 패치 없이 그대로 돌려 본다: 서버 기법 4개만 / 하락 적립을 더했을 때."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "06-scripts"))
from common import SERVER_LIMITS, load  # noqa: E402

import app.backtest.runner as runner  # noqa: E402
from app.backtest import metrics  # noqa: E402
from app.core.market_rules import CostModel  # noqa: E402
from app.engine.core import EngineConfig  # noqa: E402

BASE = ("vcp", "turtle", "volatility_breakout", "oversold_rebound")
ACC = "crash_accumulate"
market, regs = load()
last = {code: float(s.close[-1]) for code, s in market.stocks.items()}

for start in (date(2024, 8, 26), date(2025, 8, 1), date(2026, 11, 19), date(2026, 12, 1)):
    print(f"\n== 시작 {start} ==")
    for label, tech in (("기법 4개", BASE), ("+하락 적립", (*BASE, ACC))):
        cfg = EngineConfig(limits=SERVER_LIMITS, costs=CostModel(), enabled_techniques=tech, max_candidates=8)
        res = runner.run_backtest(market, regs, cfg, start=start, initial_cash=30_000_000)
        buys = [f for f in res.fills if f.side == "buy"]
        mdd = metrics.max_drawdown(res.dates, res.equity)
        print(f"{label:8s} 수익 {res.equity[-1] / 3e7 - 1:+6.1%}  MDD {min(metrics.drawdown_series(res.equity)):+6.1%}  "
              f"매수한 날 {len({f.day for f in buys})}/{len(res.dates)}일  매수 {len(buys)}건  중단 {res.halted_on}")
        acc = [f for f in res.fills if f.technique == ACC]
        if not acc:
            continue
        held: dict[str, list] = {}
        realized = 0
        for f in acc:
            if f.side == "buy":
                held[f.code] = [f.name, f.qty, f.price, f.day]
            else:
                realized += f.pnl or 0
                held.pop(f.code, None)
        sells = [f for f in acc if f.side == "sell"]
        cost = sum(q * p for _, q, p, _ in held.values())
        value = sum(q * last[c] for c, (_, q, _, _) in held.items())
        print(f"   적립 매수 {sum(f.side == 'buy' for f in acc)}건, 매도 {len(sells)}건(실현 {realized:+,}원, 사유 {sorted({f.reason for f in sells})})")
        print(f"   지금 보유 {len(held)}종목: 산 값 {cost:,.0f}원 → 평가 {value:,.0f}원 ({(value / cost - 1) if cost else 0:+.1%})")
        for c, (name, q, p, d) in held.items():
            print(f"     {d} {name} {q}주 × {p:,}원 → {last[c]:,.0f}원 ({last[c] / p - 1:+.1%})")
        print("   12/1~12/4 체결:", [(f.day.isoformat(), f.side, f.name, f.technique) for f in res.fills if f.day >= date(2026, 12, 1)] or "없음")
        peak_n = max((sum(1 for g in acc if g.side == "buy" and g.day <= f.day) - sum(1 for g in acc if g.side == "sell" and g.day <= f.day)) for f in acc)
        print(f"   적립 동시 보유 최대 {peak_n}종목, 적립 매수일 {sorted({f.day.isoformat() for f in acc if f.side == 'buy'})[:12]}")
