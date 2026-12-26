"""2026년 11월 1일 ~ 12월 8일에 엔진이 사고판 것이 있는지 본다(규칙 위원회, 일봉 규칙).

서버와 같은 길이의 일봉(2023-08-14부터)으로 국면을 계산한다. 거래량은 고치지 않는다(서버가 보는 값 그대로).
계좌 상태에 따라 달라지므로 '계속 돌던 계좌'(2024-08-26·2025-08-01 시작)와 '11월에 새로 연 계좌'를 따로 본다.
"""
import sys
from datetime import date
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))  # -I로 돌려도 옆 파일을 찾게
import common13 as c  # noqa: E402

import app.backtest.runner as runner  # noqa: E402
from app.core.market_rules import CostModel  # noqa: E402
from app.engine.core import EngineConfig  # noqa: E402
from app.risk.limits import RiskLimits  # noqa: E402
from app.techniques import registry  # noqa: E402

FROM = date(2026, 11, 1)
market, regs = c.load(start=date(2023, 8, 14), fix_volume=False)
cal = market.calendar
days = [i for i, d in enumerate(cal) if d >= FROM]
k = market.indexes["KOSPI"]
print(f"기간 {cal[days[0]]} ~ {cal[-1]} ({len(days)}거래일). 코스피 {float(k.close[days[0] - 1]):,.0f} → {float(k.close[-1]):,.0f} ({float(k.close[-1]) / float(k.close[days[0] - 1]) - 1:+.1%})")
print("국면이 신규 매수를 허용한 날:", sum(regs[i].allow_new_buys for i in days), "/", len(days))
print("날짜별 국면 점수:", " ".join(f"{cal[i].strftime('%m-%d')}:{regs[i].score:.0f}{'o' if regs[i].allow_new_buys else 'x'}" for i in days))

CONFIGS = (
    ("서버 설정(기법 4개, 4종목)", c.SERVER_LIMITS, c.SERVER_TECH),
    ("서버 설정 + 하락 적립", c.SERVER_LIMITS, (*c.SERVER_TECH, "crash_accumulate")),
    ("기본 설정(기법 6개, 8종목)", RiskLimits(), registry.DEFAULT_ENTRY_KEYS),
)
for label, limits, tech in CONFIGS:
    for start in (date(2024, 8, 26), date(2025, 8, 1), date(2026, 11, 2)):
        cfg = EngineConfig(limits=limits, costs=CostModel(), enabled_techniques=tech, max_candidates=8)
        res = runner.run_backtest(market, regs, cfg, start=start, initial_cash=30_000_000)
        fills = [f for f in res.fills if f.day >= FROM]
        buys, sells = [f for f in fills if f.side == "buy"], [f for f in fills if f.side == "sell"]
        i0 = next(i for i, d in enumerate(res.dates) if d >= FROM)
        base = res.equity[i0 - 1] if i0 > 0 else 30_000_000
        print(f"\n== {label} · 시작 {start} == 11월 이후 매수 {len(buys)}건, 매도 {len(sells)}건, 이 기간 계좌 {res.equity[-1] / base - 1:+.1%}, 지금 보유 {len(res.holdings)}종목")
        for f in fills:
            pnl = f" 손익 {f.pnl:+,}원({f.pnl_pct:+.1%})" if f.side == "sell" and f.pnl is not None else ""
            print(f"   {f.day} {'매수' if f.side == 'buy' else '매도'} {f.name} {f.qty}주 × {f.price:,.0f}원 [{f.technique}] {f.reason or ''}{pnl}")
        for h in res.holdings:
            print(f"   보유: {h['name']} {h['qty']}주 [{h['technique']}] {h['opened_on']} 매수 {h['avg_price']:,.0f} → {h['price']:,.0f}원 ({h['pnl_pct']:+.1%})")
