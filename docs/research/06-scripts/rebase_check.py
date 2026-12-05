"""고친 뒤 확인: 터틀만 백테스트에서 낙폭 기준점을 다시 잡은 날과 그 뒤 자산 흐름."""
from common import SERVER_LIMITS, load
from app.backtest.runner import run_backtest
from app.core.market_rules import CostModel
from app.engine import core
from app.engine.core import EngineConfig

orig = core.evaluate_breakers
log = []


def spy(*a, **k):
    st = orig(*a, **k)
    if st.rebase_peak or st.halt_engine or any("중단" in r for r in st.reasons):
        log.append((a[1], round(a[2]), round(a[3]), st.rebase_peak, st.halt_engine, st.reasons[-1]))
    return st


core.evaluate_breakers = spy
market, regs = load()
res = run_backtest(market, regs, EngineConfig(limits=SERVER_LIMITS, costs=CostModel(), enabled_techniques=("turtle",), max_candidates=8),
                   initial_cash=30_000_000)
blocked = [x for x in log if not x[3]]
print("매수 중단으로 막힌 날:", len(blocked), "첫날", blocked[0][0] if blocked else None, "마지막", blocked[-1][0] if blocked else None)
for x in log:
    if x[3] or x[4]:
        print(x)
peak, worst = 0.0, (0.0, None)
for d, e in zip(res.dates, res.equity, strict=True):
    peak = max(peak, e)
    if e / peak - 1 < worst[0]:
        worst = (e / peak - 1, d)
print("최대 낙폭", worst)
rb = next((x[0] for x in log if x[3]), None)
if rb:
    k = res.dates.index(rb)
    print("기준점 다시 잡은 날 자산", round(res.equity[k]), "→ 이후 최저", round(min(res.equity[k:])), "→ 마지막", round(res.equity[-1]))
    buys = [f for f in res.fills if f.side == "buy" and f.day > rb]
    print("기준점 이후 매수", len(buys), "건, 첫 매수", buys[0].day if buys else None)
