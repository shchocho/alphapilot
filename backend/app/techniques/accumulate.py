"""하락 적립: 코스피가 1년 고점보다 깊이 빠질수록 거래대금이 큰 종목을 조금씩 더 사서, 코스피가 회복할 때까지 들고 있는다.

근거와 검증: docs/research/12-crash-accumulate-hold-check.md
- 코스피 30년: 깊이에 따라 나눠 사서 회복까지 들면 12번 중 11번 이익이었다(평균 약 1년 보유, 중간에 투입 금액의 −41%까지).
- 국면이 풀리자마자 팔면 30년 합계가 0 근처다. 이익은 오래 들 때만 나왔다. 그래서 가까운 손절도 보유일 한도도 없다.
- 4종목 자리·열린 위험 한도를 함께 쓰면 추세 매매를 밀어내 성적이 크게 나빠졌다. 그래서 자기 예산(own_budget_pct)만 쓴다.
- 종목 고르기로 지수를 이긴다는 근거는 없다. 지수에 가깝게 거래대금이 큰 종목부터 산다.
"""

from __future__ import annotations

import math
from datetime import date

import numpy as np

from app.core.market_rules import round_up_tick
from app.core.models import Check, EntryPlan, TechniqueResult
from app.indicators import core as ind
from app.indicators.features import Market
from app.techniques.params import AccumulateParams

ACCUMULATE_KEY = "crash_accumulate"
EXIT_RULE = "index_recovered"
NAME = "하락 적립"


def index_drawdown(market: Market, p: AccumulateParams) -> np.ndarray:
    """코스피 봉마다 1년 고점(종가) 대비 낙폭. 각 값은 그날 종가까지만 쓴다."""
    close = market.indexes["KOSPI"].close.astype(float)
    return close / ind.rolling_max(close, p.lookback, min_periods=1) - 1.0


def drawdown_on(market: Market, day: date, p: AccumulateParams) -> float:
    idx = market.indexes["KOSPI"]
    t = idx.index_of(day)
    if t is None:
        return math.nan
    return float(idx.close[t]) / float(idx.close[max(0, t - p.lookback + 1) : t + 1].max()) - 1.0


def budget_for(drawdown: float, p: AccumulateParams) -> float:
    """낙폭이 깊을수록 커지는 적립 예산(자기자본 대비). 첫 단계에 못 미치면 0."""
    return max((budget for depth, budget in p.ladder if drawdown <= -depth), default=0.0)


def recovered(market: Market, day: date, p: AccumulateParams) -> bool:
    """코스피가 1년 고점 근처로 돌아왔는가(적립 종목을 파는 조건)."""
    return drawdown_on(market, day, p) > -p.recover


def deep_days(market: Market, dates: np.ndarray, p: AccumulateParams) -> np.ndarray:
    """종목 봉 날짜마다 그날 적립 신호가 나는지(사전 필터용)."""
    idx = market.indexes["KOSPI"]
    deep = index_drawdown(market, p) <= -min(depth for depth, _ in p.ladder)
    pos = np.minimum(np.searchsorted(idx.dates, dates), len(idx.dates) - 1)
    return deep[pos] & (idx.dates[pos] == dates)


def crash_accumulate(market: Market, code: str, i: int, p: AccumulateParams) -> TechniqueResult:
    feat = market.stocks[code]
    drawdown = drawdown_on(market, feat.day(i), p)
    budget = 0.0 if math.isnan(drawdown) else budget_for(drawdown, p)
    first = min(depth for depth, _ in p.ladder)
    checks = [Check("index_drawdown", "코스피 1년 고점 대비", None if math.isnan(drawdown) else round(drawdown * 100, 1),
                    f"≤ −{first * 100:g}%", budget > 0)]
    if budget <= 0:
        return TechniqueResult(ACCUMULATE_KEY, NAME, False, 0.0, checks)
    value20 = float(feat.f["value20"][i])
    # 거래대금 30억 원 = 0점, 1조 원 = 약 84점. 지수에 가깝게 큰 종목부터 고른다
    score = 0.0 if math.isnan(value20) or value20 <= 0 else min(100.0, max(0.0, (math.log10(value20) - 9.5) / 3.0 * 100.0))
    close = float(feat.close[i])
    plan = EntryPlan(
        entry_type="open", stop=round_up_tick(close * (1 - p.stop_pct)), reference_price=close, trail_mult=None,
        exit_rule=EXIT_RULE, own_budget_pct=budget, max_stop_pct=p.stop_pct + 0.01, risk_per_trade_pct=p.risk_per_trade_pct,
    )
    return TechniqueResult(ACCUMULATE_KEY, NAME, True, score, checks, "actionable", plan)
