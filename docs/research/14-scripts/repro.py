"""측정 틀 점검: 연구 12의 수치(서버 설정 기법 4개, 2024-08-26 시작, 3천만 원: +59.8% / MDD −13.9% / 매수한 날 71/553일)를
새로 받은 네이버 일봉으로 다시 낸다. 그때와 같은 구간(2023-08-14 ~ 2026-12-04)만 잘라 쓰고 거래량은 고치지 않는다."""
import sys
import time
from datetime import date
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))  # -I로 돌려도 옆 파일을 찾게
import common13 as c  # noqa: E402

import app.backtest.runner as runner  # noqa: E402
from app.backtest import metrics  # noqa: E402
from app.core.market_rules import CostModel  # noqa: E402
from app.engine.core import EngineConfig  # noqa: E402

t0 = time.time()
market, regs = c.load(start=date(2023, 8, 14), end=date(2026, 12, 4), fix_volume=False)
print(f"시장 만들기 {time.time() - t0:.1f}초, 달력 {market.calendar[0]} ~ {market.calendar[-1]} ({len(market.calendar)}일), 종목 {len(market.stocks)}")
k = market.indexes["KOSPI"]
i0 = k.index_of(date(2024, 8, 26))
print(f"코스피 {float(k.close[i0]):,.2f} → {float(k.close[-1]):,.2f} ({float(k.close[-1]) / float(k.close[i0]) - 1:+.1%})  [문서: 2,698.01 → 5,241.55, +94.3%]")
for label, tech, want in (("기법 4개", c.SERVER_TECH, "+59.8% / −13.9% / 71/553일"), ("+하락 적립", (*c.SERVER_TECH, "crash_accumulate"), "+48.1%")):
    t1 = time.time()
    cfg = EngineConfig(limits=c.SERVER_LIMITS, costs=CostModel(), enabled_techniques=tech, max_candidates=8)
    res = runner.run_backtest(market, regs, cfg, start=date(2024, 8, 26), initial_cash=30_000_000)
    buys = [f for f in res.fills if f.side == "buy"]
    print(f"{label:8s} 수익 {res.equity[-1] / 3e7 - 1:+6.1%}  MDD {min(metrics.drawdown_series(res.equity)):+6.1%}  "
          f"매수한 날 {len({f.day for f in buys})}/{len(res.dates)}일  매수 {len(buys)}건  중단 {res.halted_on}  ({time.time() - t1:.1f}초)   [문서: {want}]")
