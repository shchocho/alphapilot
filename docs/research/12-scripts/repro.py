"""12/1~12/4에 왜 안 샀나: 지금 엔진·서버 설정 그대로 돌려 날짜별 국면과 신호·탈락 사유를 본다."""
import sys
from collections import Counter
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "06-scripts"))
from common import SERVER_LIMITS, load  # noqa: E402

import app.backtest.runner as runner  # noqa: E402
from app.core.market_rules import CostModel  # noqa: E402
from app.engine.core import EngineConfig  # noqa: E402

TECH = ("vcp", "turtle", "volatility_breakout", "oversold_rebound")
market, regs = load()
K = market.indexes["KOSPI"]
print("날짜       코스피   등락   국면 점수 매수허용 노출상한 주기        50일선이격 200일선위 고점대비")
hi = None
for t, d in enumerate(market.calendar):
    if d < date(2026, 11, 16):
        continue
    r = regs[t]
    hi250 = float(K.close[max(0, t - 249): t + 1].max())
    print(f"{d} {K.close[t]:8.0f} {K.close[t] / K.close[t - 1] - 1:+6.1%} {r.label} {r.score:5.1f} {str(r.allow_new_buys):5s} {r.exposure_cap:6.2f}  {r.cycle:13s} {r.index_distance:+7.1%} {r.breadth_above200:6.0%} {K.close[t] / hi250 - 1:+7.1%}")

for start in (date(2024, 8, 26), date(2026, 11, 19)):
    cfg = EngineConfig(limits=SERVER_LIMITS, costs=CostModel(), enabled_techniques=TECH, max_candidates=8)
    res = runner.run_backtest(market, regs, cfg, start=start, initial_cash=30_000_000)
    buys = [f for f in res.fills if f.side == "buy"]
    days = len(res.dates)
    print(f"\n시작 {start}: 수익 {res.equity[-1] / 3e7 - 1:+.1%} 매수한 날 {len({f.day for f in buys})}/{days}일")
    print(" 11/20~12/4 체결:", [(f.day.isoformat(), f.side, f.name, f.technique) for f in res.fills if f.day >= date(2026, 11, 20)] or "없음")
    rej = [x for x in res.rejected if x["day"] >= "2026-11-30"]
    for d in sorted({x["day"] for x in rej}):
        c = Counter((x["stage"], x["reason"].split(":")[-1].strip()[:60]) for x in rej if x["day"] == d)
        print(" ", d, dict(c.most_common(4)))
