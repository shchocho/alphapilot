"""손실 회로차단기. 계좌 수준에서 신규 매수를 막거나 사이즈를 줄이거나 엔진을 세운다.

판단에 필요한 데이터가 불완전하면 막는 쪽으로 간다(fail-closed).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from app.risk.limits import RiskLimits

# 낙폭이 신규 중단 이상인데 다 팔고 이만큼 거래일이 지나면 고점 기준을 지금 자산으로 다시 잡는다.
# 현금만 들고 있으면 자산이 움직이지 않아 낙폭이 스스로 줄 수 없기 때문이다(그대로 두면 영원히 못 산다).
DRAWDOWN_COOLOFF_DAYS = 10


@dataclass(slots=True)
class BreakerState:
    new_buys_blocked: bool = False
    halt_engine: bool = False
    size_multiplier: float = 1.0
    rebase_peak: bool = False  # True면 호출한 쪽이 고점 자산을 지금 자산으로 바꿔 저장한다
    reasons: list[str] = field(default_factory=list)
    daily_pct: float = 0.0
    weekly_pct: float = 0.0
    monthly_pct: float = 0.0
    drawdown_pct: float = 0.0

    def to_dict(self) -> dict:
        return {
            "new_buys_blocked": self.new_buys_blocked, "halt_engine": self.halt_engine,
            "size_multiplier": self.size_multiplier, "rebase_peak": self.rebase_peak, "reasons": list(self.reasons),
            "daily_pct": round(self.daily_pct, 5), "weekly_pct": round(self.weekly_pct, 5),
            "monthly_pct": round(self.monthly_pct, 5), "drawdown_pct": round(self.drawdown_pct, 5),
        }


def _base_before(history: list[tuple[date, float]], today: date, same_period) -> float | None:
    """today가 속한 기간(주·월)이 시작되기 직전의 마지막 자산."""
    base = None
    for day, equity in history:
        if day >= today or same_period(day):
            continue
        base = equity
    return base


ETF_EXIT = "etf_trend"  # ETF를 판 기록의 사유. 손절이 이어졌는지 볼 때는 건너뛰고, 다 판 날을 셀 때는 센다


def evaluate_breakers(
    history: list[tuple[date, float]],
    today: date,
    equity: float,
    peak_equity: float,
    recent_exit_reasons: list[tuple[date, str, float]],
    limits: RiskLimits,
    *,
    data_complete: bool = True,
    previous_trading_day: date | None = None,
    holding: bool = True,
) -> BreakerState:
    """history: 과거 일별 자산(오름차순, today 제외 가능). recent_exit_reasons: 최근 청산 (날짜, 사유, 손익) 오름차순.

    holding: 지금 보유 종목이 있는지. 모르면 True(고점 기준을 다시 잡지 않는 쪽)로 둔다.
    """
    state = BreakerState()
    if not data_complete:
        state.new_buys_blocked = True
        state.reasons.append("일봉이 덜 들어와 새로 사지 않습니다")

    past = [(d, e) for d, e in history if d < today]
    if past and past[-1][1] > 0:
        state.daily_pct = equity / past[-1][1] - 1
    week = today.isocalendar()[:2]
    week_base = _base_before(history, today, lambda d: d.isocalendar()[:2] == week)
    if week_base:
        state.weekly_pct = equity / week_base - 1
    month_base = _base_before(history, today, lambda d: (d.year, d.month) == (today.year, today.month))
    if month_base:
        state.monthly_pct = equity / month_base - 1
    if peak_equity > 0:
        state.drawdown_pct = min(0.0, equity / peak_equity - 1)

    for label, value, limit in (
        ("하루", state.daily_pct, limits.daily_loss_limit_pct),
        ("한 주", state.weekly_pct, limits.weekly_loss_limit_pct),
        ("한 달", state.monthly_pct, limits.monthly_loss_limit_pct),
    ):
        if value <= -limit:
            state.new_buys_blocked = True
            state.reasons.append(f"{label} 손실 {-value * 100:.1f}%가 한도 {limit * 100:g}%에 닿아 새로 사지 않습니다")

    dd = -state.drawdown_pct
    if dd >= limits.drawdown_block_pct and not holding and recent_exit_reasons:
        last_exit = recent_exit_reasons[-1][0]
        flat_days = sum(1 for d, _ in history if last_exit < d < today) + (1 if today > last_exit else 0)
        if flat_days >= DRAWDOWN_COOLOFF_DAYS:
            state.rebase_peak = True
            state.drawdown_pct = 0.0
            state.reasons.append(f"고점 대비 −{dd * 100:.1f}%였지만 다 팔고 {flat_days}거래일이 지나 낙폭 기준점을 지금 자산으로 다시 잡습니다")
            dd = 0.0
    if dd >= limits.drawdown_halt_pct:
        state.halt_engine = True
        state.new_buys_blocked = True
        state.size_multiplier = 0.0
        state.reasons.append(f"고점 대비 −{dd * 100:.1f}%: 엔진을 정지합니다")
    elif dd >= limits.drawdown_block_pct:
        state.new_buys_blocked = True
        state.size_multiplier = 0.0
        state.reasons.append(f"고점 대비 −{dd * 100:.1f}%: 신규 매수를 중단합니다")
    elif dd >= limits.drawdown_half_pct:
        state.size_multiplier = 0.5
        state.reasons.append(f"고점 대비 −{dd * 100:.1f}%: 주문 크기를 절반으로 줄입니다")
    elif dd >= limits.drawdown_reduce_pct:
        state.size_multiplier = 0.75
        state.reasons.append(f"고점 대비 −{dd * 100:.1f}%: 주문 크기를 75%로 줄입니다")

    n = limits.consecutive_stops_pause
    tail = [e for e in recent_exit_reasons if e[1] != ETF_EXIT][-n:]
    if len(tail) == n and all(reason in ("stop", "trail_stop") and pnl < 0 for _, reason, pnl in tail):
        last_day = tail[-1][0]
        if last_day == today or (previous_trading_day is not None and last_day == previous_trading_day):
            state.new_buys_blocked = True
            state.reasons.append(f"손절이 {n}번 이어져 하루 동안 신규 매수를 쉽니다")
    return state
