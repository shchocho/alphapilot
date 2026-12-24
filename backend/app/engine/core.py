"""엔진 코어: 장 마감 뒤 사이클(보유 점검 → 후보 발굴 → 위원회 → 리스크 게이트 → 다음 거래일 주문 계획).

DB도 네트워크도 모르는 순수 로직이다. 시뮬레이션·백테스트·키움 모드가 같은 함수를 쓴다.
세 단계로 나뉜다.
  1) prepare_cycle  : 규칙으로 계산할 수 있는 모든 것(국면, 회로차단기, 청산 규칙, 후보와 주문 범위)
  2) (판단)          : 규칙 위원회 또는 AI 위원회가 후보·보유 종목마다 결론을 낸다
  3) finalize_cycle : 결론을 리스크 게이트에 통과시켜 주문 계획으로 만든다
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

import numpy as np

from app.committee import rules_committee
from app.committee.deliberation import EntryContext, HoldingContext
from app.committee.seats import blend, build_seats
from app.core.market_rules import CostModel
from app.core.models import (
    CONVICTION_LABEL,
    Decision,
    EntryPlan,
    Intent,
    Portfolio,
    Position,
    Signal,
    StockInfo,
    TechniqueResult,
)
from app.indicators.features import Features, Market
from app.regime.regime import RegimeState
from app.risk.breakers import BreakerState, evaluate_breakers
from app.risk.gate import GateContext, GateResult, gate_buy, gate_sell
from app.risk.limits import CONVICTION_MULTIPLIER, RiskLimits
from app.techniques import accumulate, etf_trend, momentum, oversold, registry
from app.techniques.params import DEFAULT_PARAMS, TechniqueParams

REVIEW_BLEND_BELOW = 0.15  # 보유 종목: 좌석 종합이 이 값보다 낮으면 재심의
REVIEW_LOSS_BELOW = -0.04  # 보유 종목: 평가손익이 이 값보다 낮으면 재심의
EXIT_RULE_LABELS = {"close_below_sma50": "종가가 50일선 아래로 내려감", "close_below_low10": "10일 저가를 이탈함",
                    "close_above_prev_close": "종가가 전날보다 높게 마감함", accumulate.EXIT_RULE: "코스피가 1년 고점 근처로 회복함"}
ENTRY_KIND_LABEL = {"open": "시가 매수", "trigger": "돌파 매수", "vb": "변동성 돌파 매수", "limit": "지정가 매수"}


@dataclass(slots=True)
class EngineConfig:
    limits: RiskLimits = field(default_factory=RiskLimits)
    costs: CostModel = field(default_factory=CostModel)
    params: TechniqueParams = DEFAULT_PARAMS
    enabled_techniques: tuple[str, ...] = registry.DEFAULT_ENTRY_KEYS
    max_candidates: int = 8
    review_holdings: bool = True
    etf_share: float = 0.0  # ETF 추세 분산이 쓰는 몫(0~1). 나머지를 종목 기법이 쓴다. ETF 일봉이 없으면 쓰지 않는다


@dataclass(slots=True)
class Event:
    """원장에 남길 한 줄."""

    kind: str
    summary: str
    code: str | None = None
    name: str | None = None
    chain_id: str = ""
    qty: int | None = None
    amount: int | None = None
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class Candidate:
    info: StockInfo
    chain_id: str
    rank_score: float
    close: float
    techniques: dict[str, TechniqueResult]
    primary: TechniqueResult
    seats: list[Signal]
    plan: EntryPlan
    max_qty: dict[str, int]
    avg_value20: float
    context: EntryContext


@dataclass(slots=True)
class Holding:
    info: StockInfo
    position: Position
    close: float
    pnl_pct: float
    seats: list[Signal]
    techniques: dict[str, TechniqueResult]
    exit_signals: list[str]
    needs_review: bool
    context: HoldingContext


@dataclass(slots=True)
class CycleDraft:
    day: date
    next_day: date
    regime: RegimeState
    breaker: BreakerState
    equity: float
    prices: dict[str, float]
    candidates: list[Candidate]
    holdings: list[Holding]
    ranked_out: list[tuple[StockInfo, str, float]]  # 신호는 있었지만 심의 대상에서 밀린 종목 (종목, 기법, 점수)
    precheck_blocked: list[tuple[StockInfo, str, str]]  # 게이트 사전 점검에서 막힌 종목 (종목, 기법, 사유)
    scanned: int = 0
    signalled: int = 0
    etf_share: float = 0.0  # 이날 실제로 ETF 몫으로 떼어 둔 비율
    etf_orders: list[Intent] = field(default_factory=list)
    etf_events: list[Event] = field(default_factory=list)


@dataclass(slots=True)
class DecisionRecord:
    """판단 한 건의 전체 기록(화면·원장·DB 저장용)."""

    id: str
    chain_id: str
    as_of: date
    info: StockInfo
    kind: str
    decision: Decision
    seats: list[Signal]
    techniques: dict[str, TechniqueResult]
    plan: EntryPlan | None = None
    max_qty: dict[str, int] = field(default_factory=dict)
    gate: GateResult | None = None
    transcript: dict[str, Any] | None = None
    intent_id: str | None = None
    close: float = 0.0
    technique: str = ""  # 근거 기법 이름(진입) 또는 진입 때 쓴 기법(보유)

    def to_body(self) -> dict[str, Any]:
        return {
            "technique": self.technique,
            "seats": [s.to_dict() for s in self.seats],
            "techniques": [t.to_dict() for t in self.techniques.values()],
            "plan": self.plan.to_dict() if self.plan else None,
            "max_qty": self.max_qty,
            "final": self.decision.to_dict(),
            "gate": self.gate.to_dict() if self.gate else None,
            "transcript": self.transcript,
            "intent_id": self.intent_id,
            "close": self.close,
            "sector": self.info.sector,
            "market": self.info.market,
        }


@dataclass(slots=True)
class CycleResult:
    day: date
    next_day: date
    regime: RegimeState
    breaker: BreakerState
    records: list[DecisionRecord] = field(default_factory=list)
    intents: list[Intent] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)


class EntryPrefilter:
    """기법이 통과할 가능성이 있는 (종목, 날짜)만 골라내는 값싼 사전 필터.

    각 기법의 '필요조건'만 벡터 연산으로 계산한다. 필터를 통과해도 기법 본 평가에서 떨어질 수 있고,
    필터에서 떨어진 종목은 본 평가에서도 반드시 떨어진다(누락 없음).
    """

    def __init__(self, market: Market, params: TechniqueParams, enabled: tuple[str, ...]) -> None:
        self._masks: dict[str, np.ndarray] = {}
        for code, feat in market.stocks.items():
            self._masks[code] = self._mask(market, code, feat, params, enabled)

    def passes(self, code: str, i: int) -> bool:
        mask = self._masks.get(code)
        return bool(mask is not None and i < len(mask) and mask[i])

    @staticmethod
    def _mask(market: Market, code: str, feat: Features, p: TechniqueParams, enabled: tuple[str, ...]) -> np.ndarray:
        f = feat.f
        c, v = feat.close, feat.volume
        rs = market.rs_pct.get(code)
        rs = rs if rs is not None else np.full(len(feat), np.nan)
        mask = np.zeros(len(feat), dtype=bool)
        with np.errstate(invalid="ignore", divide="ignore"):
            if "vcp" in enabled:
                mask |= (f["vol10"] / f["vol50"]) <= p.vcp.max_dryup
            if momentum.CANSLIM_KEY in enabled:
                mask |= (c >= f["hi252"] * (1 - p.canslim.near_high)) & (rs >= p.canslim.min_rs)
            if momentum.BURST_KEY in enabled:
                prev_v = np.concatenate([[np.inf], v[:-1]])
                mask |= (f["ret1"] >= p.burst.min_gain) & (v > prev_v) & (v >= p.burst.min_volume)
            if momentum.TURTLE_KEY in enabled:
                mask |= (f["hi20"] - c) <= p.turtle.near_n * f["atr20"]
            if momentum.VOLBREAK_KEY in enabled:
                rng = f["range"] / c
                mask |= (c > f["sma20"]) & (c > f["sma50"]) & (rng >= p.volbreak.min_range_pct) & (rng <= p.volbreak.max_range_pct) & (rs >= p.volbreak.min_rs)
            if oversold.OVERSOLD_KEY in enabled:
                mask |= f["rsi3"] < p.oversold.max_rsi3
            if accumulate.ACCUMULATE_KEY in enabled:
                mask |= accumulate.deep_days(market, feat.dates, p.accumulate)
        return mask


def exit_signals(pos: Position, feat: Features, i: int) -> list[str]:
    """기법의 청산 규칙이 충족됐는지. 충족되면 AI 판단 없이 다음 거래일 시가에 판다."""
    c = float(feat.close[i])
    out: list[str] = []
    if pos.exit_rule == "close_below_sma50":
        sma50 = float(feat.f["sma50"][i])
        if not np.isnan(sma50) and c < sma50:
            out.append(EXIT_RULE_LABELS["close_below_sma50"])
    elif pos.exit_rule == "close_below_low10":
        low10 = float(feat.f["lo10"][i])
        if not np.isnan(low10) and c < low10:
            out.append(EXIT_RULE_LABELS["close_below_low10"])
    elif pos.exit_rule == "close_above_prev_close":
        if i > 0 and c > float(feat.close[i - 1]):
            out.append(EXIT_RULE_LABELS["close_above_prev_close"])
    return out


def _gate_context(portfolio: Portfolio, prices: dict[str, float], equity: float, regime: RegimeState, breaker: BreakerState,
                  cfg: EngineConfig, avg_value20: float, pending: _Pending, orders_today: int) -> GateContext:
    return GateContext(
        equity=equity, cash=float(portfolio.cash), positions=portfolio.positions, prices=prices,
        exposure_cap=regime.exposure_cap, allow_new_buys=regime.allow_new_buys, breaker=breaker, costs=cfg.costs,
        avg_value20=avg_value20, pending_value=pending.value, pending_risk=pending.risk,
        pending_codes=frozenset(pending.codes), pending_by_sector=dict(pending.by_sector), orders_today=orders_today,
        own_book=frozenset(c for c, p in portfolio.positions.items() if p.technique in registry.OWN_BUDGET) | frozenset(pending.own_codes),
        pending_own_value=pending.own_value,
    )


@dataclass(slots=True)
class _Pending:
    value: float = 0.0
    risk: float = 0.0
    codes: set[str] = field(default_factory=set)
    by_sector: dict[str, float] = field(default_factory=dict)
    own_codes: set[str] = field(default_factory=set)  # 자기 예산 기법의 계획: 열린 위험 한도에 넣지 않는다
    own_value: float = 0.0

    def add(self, info: StockInfo, gate: GateResult, own: bool = False) -> None:
        self.value += gate.order_value
        if own:
            self.own_codes.add(info.code)
            self.own_value += gate.order_value
        else:
            self.risk += gate.risk_amount
        self.codes.add(info.code)
        self.by_sector[info.sector] = self.by_sector.get(info.sector, 0.0) + gate.order_value


def _affordable(plan: EntryPlan | None, equity: float, breaker: BreakerState, limits: RiskLimits) -> bool:
    """한 주라도 한도 안에서 살 수 있는지(가장 높은 확신 기준). 못 사는 후보가 심의 자리를 채워 살 수 있는 후보를 밀어내지 않게 먼저 거른다."""
    if plan is None or breaker.size_multiplier <= 0:
        return True  # 크기가 0인 날은 게이트가 까닭을 적는다
    risk = plan.risk_per_trade_pct if plan.risk_per_trade_pct is not None else limits.risk_per_trade_pct
    top = max(CONVICTION_MULTIPLIER.values())
    return (plan.reference_price <= equity * min(limits.max_position_pct, limits.max_order_value_pct)
            and plan.reference_price - plan.stop <= equity * risk * top * breaker.size_multiplier)


def _portfolio_note(portfolio: Portfolio, prices: dict[str, float], equity: float, info: StockInfo, limits: RiskLimits) -> dict[str, Any]:
    sector_value = sum(p.qty * prices.get(c, p.avg_price) for c, p in portfolio.positions.items() if p.sector == info.sector)
    return {
        "현금 비중(%)": round(portfolio.cash / equity * 100, 1) if equity > 0 else 0,
        "보유 종목 수": f"{len(portfolio.positions)} / 최대 {limits.max_positions}",
        "같은 업종 비중(%)": round(sector_value / equity * 100, 1) if equity > 0 else 0,
        "종목당 한도(%)": round(limits.max_position_pct * 100),
    }


def _etf_core(day: date, next_day: date, market: Market, portfolio: Portfolio, prices: dict[str, float], equity: float, cfg: EngineConfig,
              breaker: BreakerState, pending_codes: frozenset[str], gap: str) -> tuple[list[Intent], list[Event], float]:
    """ETF 추세 분산의 다음 거래일 주문. 반환: (주문 계획, 원장 줄, 떼어 둔 몫). 낙폭에 따른 주문 크기 축소는 종목 기법에만 쓴다.

    gap: 순위를 다 매길 수 없는 까닭(일봉을 받지 못한 ETF). 있으면 새로 사지 않고, 몫은 비워 둔다.
    """
    blocked = (breaker.reasons[0] if breaker.reasons else "손실 한도에 닿았습니다") if breaker.new_buys_blocked else ""
    orders, table, fresh = etf_trend.orders(day, next_day, market, portfolio, prices, equity, cfg.etf_share, buys_blocked=blocked or gap, pending_codes=pending_codes)
    events = [Event("breaker", f"{etf_trend.NAME}은 새로 사지 않습니다: {gap}. 다음 장 마감 뒤에 다시 받습니다")] if gap else []
    if not table and not any(p.technique == etf_trend.ETF_KEY for p in portfolio.positions.values()):
        return orders, events, cfg.etf_share if gap else 0.0  # ETF를 쓰지 않으면 계좌 전부를 종목 기법이 쓴다
    if fresh and cfg.etf_share > 0:
        picked = " · ".join(s.name for s in sorted((s for s in table if s.rank), key=lambda s: s.rank or 0))
        events.append(Event("decision", f"{etf_trend.NAME} 월말 점검: {picked or '오르는 ETF가 없어 모두 현금으로 둡니다'}",
                            payload={"etfs": [{"code": s.code, "name": s.name, "rank": s.rank, "above": round(s.above, 4), "momentum": round(s.momentum, 4)} for s in table]}))
    for it in orders:
        events.append(Event("intent", f"{etf_trend.NAME} · 다음 거래일 시가 {'매수' if it.side == 'buy' else '매도'} 계획 · {it.reason}",
                            it.code, it.name, it.chain_id, qty=it.qty, amount=int(it.qty * it.est_price)))
    if blocked and fresh:
        events.append(Event("breaker", f"{etf_trend.NAME}도 쉽니다: {blocked}"))
    return orders, events, cfg.etf_share


def prepare_cycle(
    day: date,
    next_day: date,
    market: Market,
    regime: RegimeState,
    portfolio: Portfolio,
    cfg: EngineConfig,
    *,
    equity_history: list[tuple[date, float]],
    recent_exits: list[tuple[date, str, float]],
    prefilter: EntryPrefilter | None = None,
    pending_codes: frozenset[str] = frozenset(),
    data_complete: bool = True,
    etf_gap: str = "",
    previous_day: date | None = None,
    orders_today: int = 0,
) -> CycleDraft:
    prices = {code: float(feat.close[i]) for code, feat in market.stocks.items() if (i := feat.last_index_on_or_before(day)) is not None}
    equity = portfolio.equity(prices)
    breaker = evaluate_breakers(equity_history, day, equity, max(portfolio.peak_equity, equity), recent_exits, cfg.limits,
                                data_complete=data_complete, previous_trading_day=previous_day, holding=bool(portfolio.positions))

    # ETF 몫과 종목 몫을 나눈다. 손실 한도(breaker)는 계좌 전체로 재고, 여기부터 아래는 종목 몫만 본다
    etf_orders, etf_events, share = _etf_core(day, next_day, market, portfolio, prices, equity, cfg, breaker, pending_codes, etf_gap)
    account_equity = equity
    portfolio, equity = etf_trend.stock_book(portfolio, prices, equity, share)

    # 보유 종목 점검
    holdings: list[Holding] = []
    for code, pos in portfolio.positions.items():
        feat = market.stocks.get(code)
        info = market.info.get(code) or StockInfo(code, pos.name, "KOSPI", pos.sector)
        i = feat.index_of(day) if feat is not None else None
        if feat is None or i is None or pos.exit_on_next_open:
            continue
        results = registry.evaluate_all(market, code, i, cfg.params)
        seats = build_seats(market, code, i, results, regime)
        close = float(feat.close[i])
        pnl_pct = close / pos.avg_price - 1 if pos.avg_price > 0 else 0.0
        signals = exit_signals(pos, feat, i)
        if pos.exit_rule == accumulate.EXIT_RULE and accumulate.recovered(market, day, cfg.params.accumulate):
            signals.append(EXIT_RULE_LABELS[accumulate.EXIT_RULE])
        # 국면과 따로 움직이는 기법(과매도 반등)은 좌석 점검으로 팔지 않는다: 떨어질 때 산 종목이라 늘 약세로 보인다
        needs_review = (cfg.review_holdings and not signals and pos.technique not in registry.REGIME_FREE
                        and (blend(seats) < REVIEW_BLEND_BELOW or pnl_pct <= REVIEW_LOSS_BELOW))
        context = HoldingContext(info=info, as_of=day, close=close, position=pos, seats=seats, regime=regime, pnl_pct=pnl_pct,
                                 techniques=results, portfolio=_portfolio_note(portfolio, prices, equity, info, cfg.limits))
        holdings.append(Holding(info, pos, close, pnl_pct, seats, results, signals, needs_review, context))

    # 후보 발굴
    scanned = signalled = 0
    found: list[tuple[float, StockInfo, int, dict[str, TechniqueResult], TechniqueResult, list[Signal]]] = []
    # 국면이 매수를 막은 날: 국면과 따로 움직이는 기법만 살 수 있으니 그 계획을 쓴다.
    # 못 사는 신호는 후보 자리를 차지하지 않고, 반등 후보는 좌석 평균이 0 이상일 때만 낸다. 못 사는 신호가 자리를 채워
    # 반등 후보를 밀어내던 우연한 거름을 정해진 규칙으로 바꿨다(docs/research/11 7절: 시작일 4개, 변동성 돌파 유무 모두 같거나 나음)
    # 후보 순서는 평소대로 점수순이다. 반등 후보를 앞에 두면 4종목 자리와 위험 한도를 돌파 기법보다 먼저 써서 성적이 나빠졌다(docs/research/09 5-1)
    # 자기 예산 기법(하락 적립)은 후보 자리도 따로 쓴다: 다른 기법 신호가 없는 종목 가운데 예산이 허락하는 수만큼만 고른다
    own_keys = tuple(k for k in cfg.enabled_techniques if k in registry.OWN_BUDGET)
    shared_keys = tuple(k for k in cfg.enabled_techniques if k not in registry.OWN_BUDGET)
    regime_free = tuple(k for k in shared_keys if k in registry.REGIME_FREE)
    own_found: list[tuple[float, StockInfo, int, dict[str, TechniqueResult], TechniqueResult]] = []
    closed = not regime.allow_new_buys
    skipped: list[tuple[float, StockInfo, str, str]] = []  # 국면이 막은 날 후보로 내지 않은 신호 (점수, 종목, 기법, 사유)
    for code, feat in market.stocks.items() if equity > 0 else ():  # ETF 몫이 100%면 종목에 쓸 돈이 없다
        if code in portfolio.positions or code in pending_codes or market.info[code].market == "ETF":
            continue
        i = feat.index_of(day)
        if i is None:
            continue
        scanned += 1
        value20 = float(feat.f["value20"][i])
        if np.isnan(value20) or value20 < cfg.limits.min_avg_value:
            continue
        if prefilter is not None and not prefilter.passes(code, i):
            continue
        results = registry.evaluate_all(market, code, i, cfg.params)
        primary = registry.best_plan(results, shared_keys)
        if primary is not None:
            signalled += 1
            if closed and primary.key not in registry.REGIME_FREE:
                free = registry.best_plan(results, regime_free)
                if free is None:
                    skipped.append((primary.score, market.info[code], primary.name, "시장 국면이 신규 매수를 허용하지 않습니다"))
                primary = free
        if primary is not None:
            seats = build_seats(market, code, i, results, regime)
            if closed and (score := blend(seats)) < 0:
                skipped.append((primary.score, market.info[code], primary.name, f"시장이 약한 날은 위원 의견 평균이 0 이상이어야 삽니다 (지금 {score:+.2f})"))
                primary = None
            else:
                rank = 0.6 * primary.score + 0.4 * (blend(seats) + 1.0) * 50.0
                found.append((rank, market.info[code], i, results, primary, seats))
        if primary is None and (mine := registry.best_plan(results, own_keys)) is not None:
            own_found.append((mine.score, market.info[code], i, results, mine))
    found.sort(key=lambda row: (-row[0], row[1].code))
    too_big = [row for row in found if not _affordable(row[4].plan, equity, breaker, cfg.limits)]
    found = [row for row in found if _affordable(row[4].plan, equity, breaker, cfg.limits)]
    chosen = found[: cfg.max_candidates]
    if own_found:
        own_found.sort(key=lambda row: (-row[0], row[1].code))
        plan = own_found[0][4].plan  # 같은 날은 종목이 달라도 예산과 종목당 크기(자기자본 대비)가 같다
        assert plan is not None and plan.own_budget_pct is not None and plan.risk_per_trade_pct is not None
        spent = sum(p.qty * p.avg_price for p in portfolio.positions.values() if p.technique in registry.OWN_BUDGET)
        size = equity * plan.risk_per_trade_pct / plan.risk_pct
        fits = int((equity * plan.own_budget_pct - spent) / size + 0.5)  # 반 종목 넘게 남아야 한 종목을 산다(관문과 같은 기준)
        if fits < 1:
            _, info, _, _, mine = own_found[0]
            skipped.append((mine.score, info, mine.name, f"{mine.name} 예산 {plan.own_budget_pct * 100:g}%를 다 썼습니다"))
        for _, info, i, results, mine in own_found[: max(0, fits)]:
            signalled += 1
            chosen.append((mine.score, info, i, results, mine, build_seats(market, info.code, i, results, regime)))

    candidates: list[Candidate] = []
    blocked: list[tuple[StockInfo, str, str]] = []
    pending = _Pending(codes=set(pending_codes))
    for rank, info, i, results, primary, seats in chosen:
        feat = market.stocks[info.code]
        plan = primary.plan
        assert plan is not None
        value20 = float(feat.f["value20"][i])
        gate_ctx = _gate_context(portfolio, prices, equity, regime, breaker, cfg, value20, pending, orders_today)
        max_qty: dict[str, int] = {}
        why = ""
        for conviction in ("low", "medium", "high", "very_high"):
            probe = Decision(info.code, info.name, "entry", "BUY", conviction)  # type: ignore[arg-type]
            gate = gate_buy(probe, plan, info, gate_ctx, cfg.limits)
            max_qty[conviction] = gate.qty
            if not gate.approved:  # 모두 막히면 확신이 가장 높을 때도 남는 까닭을 적는다
                why = next((s.detail for s in gate.steps if s.outcome == "block"), "수량 0")
        if max(max_qty.values()) < 1:
            blocked.append((info, primary.name, why))
            continue
        close = float(feat.close[i])
        context = EntryContext(info=info, as_of=day, close=close, techniques=results, primary=primary, seats=seats, regime=regime,
                               plan=plan, max_qty=max_qty, portfolio=_portfolio_note(portfolio, prices, equity, info, cfg.limits))
        candidates.append(Candidate(info, f"{day:%y%m%d}-{info.code}", rank, close, results, primary, seats, plan, max_qty, value20, context))

    # 기록이 넘치지 않게 점수 높은 것만 남긴다(하락장에는 하루 80종목도 걸린다)
    skipped.sort(key=lambda row: (-row[0], row[1].code))
    blocked += [(info, name, why) for _, info, name, why in skipped[: cfg.max_candidates]]
    blocked += [(info, primary.name, f"한 주({primary.plan.reference_price:,.0f}원)만 사도 종목당 비중이나 거래당 위험 한도를 넘습니다")
                for _, info, _, _, primary, _ in too_big[: cfg.max_candidates] if primary.plan is not None]
    ranked_out = [(info, primary.name, primary.score) for _, info, _, _, primary, _ in found[cfg.max_candidates :]]
    return CycleDraft(day=day, next_day=next_day, regime=regime, breaker=breaker, equity=account_equity, prices=prices,
                      candidates=candidates, holdings=holdings, ranked_out=ranked_out, precheck_blocked=blocked,
                      scanned=scanned, signalled=signalled, etf_share=share, etf_orders=etf_orders, etf_events=etf_events)


def rules_entry(cand: Candidate) -> Decision:
    """규칙 위원회의 신규 매수 결론. 국면과 따로 움직이는 기법은 좌석 투표 없이 기법 신호로 정한다."""
    if cand.primary.key in registry.OWN_BUDGET:
        return rules_committee.decide_regime_free_entry(
            cand.info.code, cand.info.name, cand.seats, cand.primary.name, note="위원 의견을 보지 않고 자기 예산 안에서만",
            invalidation="코스피가 1년 고점 근처로 회복하면 다음 날 시가 청산, 그때까지 보유(비상 손절만)")
    if cand.primary.key in registry.REGIME_FREE:
        return rules_committee.decide_regime_free_entry(cand.info.code, cand.info.name, cand.seats, cand.primary.name)
    return rules_committee.decide_entry(cand.info.code, cand.info.name, cand.seats, cand.primary.name)


def rules_decisions(draft: CycleDraft) -> tuple[dict[str, tuple[Decision, dict | None]], dict[str, tuple[Decision, dict | None]]]:
    """규칙 위원회로 모든 후보·보유 종목의 결론을 낸다. 반환: (후보 결론, 보유 결론) — 키는 종목코드."""
    entries = {c.info.code: (rules_entry(c), None) for c in draft.candidates}
    holds = {
        h.info.code: (rules_committee.decide_holding(h.info.code, h.info.name, h.seats, []), None)
        for h in draft.holdings
        if h.needs_review
    }
    return entries, holds


def _intent_from_plan(cand: Candidate, draft: CycleDraft, qty: int, stop: int, decision: Decision) -> Intent:
    plan = cand.plan
    return Intent(
        id=f"{cand.chain_id}-b", chain_id=cand.chain_id, created_on=draft.day, trade_date=draft.next_day,
        code=cand.info.code, name=cand.info.name, side="buy", qty=qty, entry_type=plan.entry_type, status="approved",
        source="committee", technique=cand.primary.key, reason=decision.thesis, est_price=plan.reference_price,
        trigger=plan.trigger, chase_limit=plan.chase_limit, vb_k=plan.vb_k, vb_range=plan.vb_range, stop=stop,
        target=plan.target, trail_mult=plan.trail_mult, exit_on_next_open=plan.exit_on_next_open,
        max_hold_days=plan.max_hold_days, exit_rule=plan.exit_rule, conviction=decision.conviction, sector=cand.info.sector,
    )


def _branch_event(ev: list[Event], transcript: dict | None, info: StockInfo, chain: str) -> None:
    branch = (transcript or {}).get("branch")
    if branch:
        ev.append(Event("decision", f"AI 분기 판단 · {branch['reason']} → {branch['outcome']}", info.code, info.name, chain,
                        payload={"adopted": branch["adopted"]}))


def _votes_text(votes: dict[str, int]) -> str:
    return f"위원 의견 긍정 {votes.get('bullish', 0)} · 부정 {votes.get('bearish', 0)} · 중립 {votes.get('neutral', 0)}"


def finalize_cycle(
    draft: CycleDraft,
    entry_decisions: dict[str, tuple[Decision, dict | None]],
    holding_decisions: dict[str, tuple[Decision, dict | None]],
    portfolio: Portfolio,
    cfg: EngineConfig,
    *,
    pending_codes: frozenset[str] = frozenset(),
    orders_today: int = 0,
) -> CycleResult:
    result = CycleResult(day=draft.day, next_day=draft.next_day, regime=draft.regime, breaker=draft.breaker)
    ev = result.events
    if draft.breaker.reasons:
        ev.append(Event("breaker", " / ".join(draft.breaker.reasons), payload=draft.breaker.to_dict()))
    result.intents.extend(draft.etf_orders)
    ev.extend(draft.etf_events)
    portfolio, equity = etf_trend.stock_book(portfolio, draft.prices, draft.equity, draft.etf_share)  # 여기부터는 종목 몫만 본다

    # 보유 종목: 청산 규칙(자동) → 위원회 매도 판단
    for h in draft.holdings:
        chain = h.position.chain_id or f"{draft.day:%y%m%d}-{h.info.code}"
        if h.exit_signals:
            decision = Decision(h.info.code, h.info.name, "holding", "SELL", "high", thesis="청산 규칙 충족: " + ", ".join(h.exit_signals), source="rules")
            intent = Intent(id=f"{draft.day:%y%m%d}-{h.info.code}-s", chain_id=chain, created_on=draft.day, trade_date=draft.next_day,
                            code=h.info.code, name=h.info.name, side="sell", qty=h.position.qty, status="approved", source="rule_exit",
                            technique=h.position.technique, reason=decision.thesis, est_price=h.close, sector=h.info.sector)
            result.intents.append(intent)
            result.records.append(DecisionRecord(f"{draft.day:%y%m%d}-{h.info.code}-h", chain, draft.day, h.info, "holding", decision,
                                                 h.seats, h.techniques, intent_id=intent.id, close=h.close, technique=h.position.technique))
            ev.append(Event("intent", f"청산 규칙 충족({', '.join(h.exit_signals)}) → 다음 거래일 시가 매도", h.info.code, h.info.name, chain,
                            qty=h.position.qty, payload={"source": "rule_exit"}))
            continue
        if h.info.code not in holding_decisions:
            continue
        decision, transcript = holding_decisions[h.info.code]
        record = DecisionRecord(f"{draft.day:%y%m%d}-{h.info.code}-h", chain, draft.day, h.info, "holding", decision, h.seats,
                                h.techniques, transcript=transcript, close=h.close, technique=h.position.technique)
        result.records.append(record)
        _branch_event(ev, transcript, h.info, chain)
        if decision.status != "ok":
            ev.append(Event("decision", f"보유 재심의 보류: {decision.status_detail} (보유 유지, 보호 청산은 계속 작동)", h.info.code, h.info.name, chain))
            continue
        if decision.action == "SELL":
            gate = gate_sell(decision, portfolio.positions.get(h.info.code))
            record.gate = gate
            if gate.approved:
                intent = Intent(id=f"{draft.day:%y%m%d}-{h.info.code}-s", chain_id=chain, created_on=draft.day, trade_date=draft.next_day,
                                code=h.info.code, name=h.info.name, side="sell", qty=gate.qty, status="approved", source="committee",
                                technique=h.position.technique, reason=decision.thesis, est_price=h.close, conviction=decision.conviction,
                                sector=h.info.sector)
                record.intent_id = intent.id
                result.intents.append(intent)
                ev.append(Event("decision", f"매도 판단 · {decision.thesis}", h.info.code, h.info.name, chain, qty=gate.qty))
        else:
            ev.append(Event("decision", f"보유 유지 · {decision.thesis}", h.info.code, h.info.name, chain))

    # 신규 후보: 순위대로 게이트를 통과시키며 누적 한도를 쓴다
    pending = _Pending(codes=set(pending_codes))
    buy_count = 0
    for cand in draft.candidates:
        decision, transcript = entry_decisions.get(cand.info.code, (None, None))
        if decision is None:
            continue
        record = DecisionRecord(f"{cand.chain_id}-e", cand.chain_id, draft.day, cand.info, "entry", decision, cand.seats, cand.techniques,
                                plan=cand.plan, max_qty=cand.max_qty, transcript=transcript, close=cand.close, technique=cand.primary.key)
        result.records.append(record)
        _branch_event(ev, transcript, cand.info, cand.chain_id)
        label = CONVICTION_LABEL[decision.conviction]
        if decision.status != "ok":
            ev.append(Event("decision", f"판단 보류: {decision.status_detail} → 매수하지 않음", cand.info.code, cand.info.name, cand.chain_id))
            continue
        if decision.action != "BUY":
            ev.append(Event("decision", f"매수 보류 · {cand.primary.name} · {_votes_text(decision.votes)} · {decision.thesis}",
                            cand.info.code, cand.info.name, cand.chain_id))
            continue
        gate_ctx = _gate_context(portfolio, draft.prices, equity, draft.regime, draft.breaker, cfg, cand.avg_value20, pending,
                                 orders_today + buy_count)
        gate = gate_buy(decision, cand.plan, cand.info, gate_ctx, cfg.limits)
        record.gate = gate
        ev.append(Event("decision", f"매수 판단 · {cand.primary.name} · 확신 {label} · {_votes_text(decision.votes)}",
                        cand.info.code, cand.info.name, cand.chain_id, payload={"source": decision.source}))
        if not gate.approved:
            ev.append(Event("gate_block", gate.summary(), cand.info.code, cand.info.name, cand.chain_id, payload={"blocked_by": gate.blocked_by}))
            continue
        if gate.reduced_by:
            ev.append(Event("gate_reduce", f"{gate.summary()} ({', '.join(s.detail for s in gate.steps if s.outcome == 'reduce')})",
                            cand.info.code, cand.info.name, cand.chain_id, qty=gate.qty))
        intent = _intent_from_plan(cand, draft, gate.qty, gate.stop or cand.plan.stop, decision)
        record.intent_id = intent.id
        result.intents.append(intent)
        pending.add(cand.info, gate, own=cand.plan.own_budget_pct is not None)
        buy_count += 1
        ev.append(Event("intent", f"다음 거래일 {ENTRY_KIND_LABEL[cand.plan.entry_type]} 계획 · 손절 {intent.stop:,}원",
                        cand.info.code, cand.info.name, cand.chain_id, qty=gate.qty, amount=gate.order_value))

    for info, technique, why in draft.precheck_blocked:
        ev.append(Event("precheck", f"{technique} 신호였지만 심의 전에 제외: {why}", info.code, info.name, f"{draft.day:%y%m%d}-{info.code}"))
    for info, technique, score in draft.ranked_out[:10]:
        ev.append(Event("screen_out", f"{technique} 신호(점수 {score:.0f})였지만 심의 순위 밖", info.code, info.name, f"{draft.day:%y%m%d}-{info.code}"))

    buys = sum(1 for it in result.intents if it.side == "buy")
    sells = sum(1 for it in result.intents if it.side == "sell")
    etf_buys = sum(1 for it in draft.etf_orders if it.side == "buy")
    etf_note = f" · ETF 매수안 {etf_buys} · ETF 매도안 {len(draft.etf_orders) - etf_buys}" if draft.etf_orders else ""
    ev.append(Event(
        "cycle",
        f"장후 심의 · 신호 {draft.signalled}종목 → 심의 {len(draft.candidates)} → 매수안 {buys - etf_buys} · "
        f"매도안 {sells - len(draft.etf_orders) + etf_buys}{etf_note} · 국면 {draft.regime.label}",
        payload={"scanned": draft.scanned, "signalled": draft.signalled, "candidates": len(draft.candidates), "buys": buys,
                 "sells": sells, "regime": draft.regime.label, "regime_score": round(draft.regime.score),
                 "exposure_cap": round(draft.regime.exposure_cap, 3)},
    ))
    return result
