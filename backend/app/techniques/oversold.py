"""과매도 반등: 변동성이 큰 종목이 단기 과매도일 때, 하루 더 빠지면 지정가로 사서 첫 상승 마감에 판다.

근거와 검증: docs/research/09-bear-swing-meanrev-check.md
- 다음 날 시가에 바로 사는 RSI(2) 반등은 엔진 안에서 거래당 +0.06%였다. 저가 아래 지정가로 하루 더 빠질 때만 사면 +1.09%.
- 가까운 손절(−7.5%)은 반등 전에 털려 성과를 망친다. 그래서 손절은 −20% 비상용으로 멀리 두고, 위험 2.5%로 비중을 맞춘다.
- 이익은 대부분 상승장 속 눌림에서 나왔다. 약세장에서는 본전 근처라 국면 관문 대신 작은 노출 한도(30%)로 다룬다.
"""

from __future__ import annotations

import math

from app.core.market_rules import round_down_tick, round_up_tick
from app.core.models import Check, EntryPlan, TechniqueResult
from app.indicators.features import Market
from app.techniques.params import OversoldParams

OVERSOLD_KEY = "oversold_rebound"
EXIT_RULE = "close_above_prev_close"


def oversold_rebound(market: Market, code: str, i: int, p: OversoldParams) -> TechniqueResult:
    name = "과매도 반등"
    feat = market.stocks[code]
    f = feat.f
    rsi3 = float(f["rsi3"][i])
    atr_rank = float(f["atr_pct_rank"][i]) if "atr_pct_rank" in f else math.nan
    if i < 30 or math.isnan(rsi3) or math.isnan(atr_rank):
        return TechniqueResult(OVERSOLD_KEY, name, False, 0.0, state="insufficient", notes=["일봉이 부족합니다"])

    oversold = rsi3 < p.max_rsi3
    volatile = atr_rank >= p.min_atr_rank
    checks = [
        Check("rsi3", "RSI(3)", round(rsi3, 1), f"< {p.max_rsi3:g}", oversold),
        Check("atr_rank", "변동성 순위(ATR20 ÷ 종가)", round(atr_rank), f"≥ {p.min_atr_rank:g} (상위 절반)", volatile),
    ]
    passed = oversold and volatile
    plan = None
    if passed:
        limit = round_down_tick(float(feat.low[i]) * (1 - p.below_low))
        plan = EntryPlan(
            entry_type="limit", trigger=limit, stop=round_up_tick(limit * (1 - p.stop_pct)), reference_price=float(limit),
            trail_mult=None, max_hold_days=p.max_hold_days, exit_rule=EXIT_RULE,
            regime_exempt_cap=p.exposure_floor, max_stop_pct=p.stop_pct + 0.01, risk_per_trade_pct=p.risk_per_trade_pct,
        )
    return TechniqueResult(OVERSOLD_KEY, name, passed, max(0.0, 100.0 - rsi3), checks, "actionable" if passed else "none", plan)
