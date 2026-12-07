"""하락 적립을 켰을 때 다른 기법의 매매가 어떻게 달라지는지: 두 실행의 체결을 견준다."""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "06-scripts"))
from common import SERVER_LIMITS, load  # noqa: E402

import app.backtest.runner as runner  # noqa: E402
from app.core.market_rules import CostModel  # noqa: E402
from app.engine.core import EngineConfig  # noqa: E402

BASE = ("vcp", "turtle", "volatility_breakout", "oversold_rebound")
market, regs = load()
runs = {}
for label, tech in (("base", BASE), ("acc", (*BASE, "crash_accumulate"))):
    cfg = EngineConfig(limits=SERVER_LIMITS, costs=CostModel(), enabled_techniques=tech, max_candidates=8)
    runs[label] = runner.run_backtest(market, regs, cfg, start=date(2024, 8, 26), initial_cash=30_000_000)
b, a = runs["base"], runs["acc"]
first = min(f.day for f in a.fills if f.technique == "crash_accumulate")
print("첫 적립 매수일", first)
for d, eb, ea in zip(b.dates, b.equity, a.equity):
    if d >= first and (d.day <= 3 or d == b.dates[-1]):
        print(f"  {d} 기준 {eb:,.0f} 적립 {ea:,.0f} 차이 {ea - eb:+,.0f}")
key = lambda f: (f.day, f.code, f.side)
kb = {key(f): f for f in b.fills if f.day >= first}
ka = {key(f): f for f in a.fills if f.day >= first and f.technique != "crash_accumulate"}
print("\n기준에만 있는 체결:")
for k in sorted(set(kb) - set(ka)):
    f = kb[k]
    print(f"  {f.day} {f.side} {f.name} {f.qty}주 {f.technique} {f.reason} pnl={f.pnl}")
print("\n적립 쪽에만 있는 체결(적립 제외):")
for k in sorted(set(ka) - set(kb)):
    f = ka[k]
    print(f"  {f.day} {f.side} {f.name} {f.qty}주 {f.technique} {f.reason} pnl={f.pnl}")
print("\n같은 체결인데 수량이 다른 것:")
for k in sorted(set(ka) & set(kb)):
    if ka[k].qty != kb[k].qty:
        print(f"  {k[0]} {k[2]} {kb[k].name} 기준 {kb[k].qty}주 → 적립 {ka[k].qty}주 pnl {kb[k].pnl} → {ka[k].pnl}")
only = {(k[0].isoformat(), k[1]) for k in set(kb) - set(ka) if k[2] == "buy"}
print("\n적립 실행에서 그 매수가 빠진 사유:")
for x in a.rejected:
    if x["day"] >= first.isoformat() and any(x.get("code") == c for d, c in only):
        print("  ", x["day"], x.get("name"), x["stage"], x["reason"][:90])
