"""규칙 위원회(결정론). 좌석 의견을 가중 평균해 결론을 낸다.

백테스트의 판단 주체이고, AI 키가 없는 시뮬레이션에서 사용자가 명시적으로 고를 수 있다.
같은 입력에는 항상 같은 결론이 나온다.
"""

from __future__ import annotations

from app.committee.seats import RISK_VETO, blend, seat, votes
from app.core.models import Conviction, Decision, Signal

BUY_THRESHOLD = 0.25
SELL_THRESHOLD = -0.25


def conviction_for(score: float) -> Conviction:
    if score >= 0.60:
        return "very_high"
    if score >= 0.45:
        return "high"
    if score >= 0.30:
        return "medium"
    if score >= BUY_THRESHOLD:
        return "low"
    return "very_low"


def _sentence(seats: list[Signal], stance: str, limit: int = 3) -> str:
    picked = sorted((s for s in seats if s.stance == stance), key=lambda s: abs(s.value) * s.confidence, reverse=True)
    return " · ".join(f"{s.label}: {s.summary}" for s in picked[:limit])


def safety_hold(seats: list[Signal]) -> str | None:
    """좌석 종합과 상관없이 매수를 막는 안전 규칙(리스크 거부권, 약세장). 해당하면 그 사유, 아니면 None."""
    risk = seat(seats, "risk")
    regime = seat(seats, "regime")
    if risk is not None and not risk.abstained and risk.value <= RISK_VETO:
        return f"리스크 위원이 막았습니다: {risk.summary}"
    if regime is not None and regime.value < 0.0:
        return f"시장 국면이 약해 새로 사지 않습니다: {regime.summary}"
    return None


def decide_entry(code: str, name: str, seats: list[Signal], technique_name: str) -> Decision:
    score = blend(seats)
    tally = votes(seats)
    dissent = _sentence(seats, "bearish")
    blocked = safety_hold(seats)
    if blocked is not None:
        return Decision(code, name, "entry", "HOLD", conviction_for(score), thesis=blocked, dissent=dissent, source="rules", votes=tally)
    if score >= BUY_THRESHOLD:
        return Decision(
            code, name, "entry", "BUY", conviction_for(score),
            thesis=f"{technique_name} 신호. " + _sentence(seats, "bullish"),
            key_risks=[s.summary for s in seats if s.stance == "bearish"][:3],
            invalidation="손절가 이탈 또는 기법의 청산 규칙 충족",
            dissent=dissent, source="rules", votes=tally,
        )
    return Decision(code, name, "entry", "HOLD", conviction_for(score),
                    thesis=f"위원 의견 평균 {score:+.2f}가 매수 기준 {BUY_THRESHOLD:+.2f}보다 낮습니다",
                    dissent=dissent, source="rules", votes=tally)


def decide_regime_free_entry(
    code: str, name: str, seats: list[Signal], technique_name: str, *,
    note: str = "시장이 약한 날은 위원 의견 평균 0 이상만",
    invalidation: str = "종가가 전날보다 오르면 다음 날 시가 청산, 최대 보유일·비상 손절",
) -> Decision:
    """국면과 따로 움직이는 기법(과매도 반등)의 매수 결론. 떨어질 때 사는 기법이라 추세·국면 좌석은 늘 약세로 보이므로
    투표하지 않고 기법 신호로 '보통' 확신 매수한다. 크기는 관문이 기법의 위험·노출 한도로 정한다(docs/research/09)."""
    return Decision(
        code, name, "entry", "BUY", "medium",
        thesis=f"{technique_name} 신호. 투표 없이 규칙으로 삽니다({note})",
        key_risks=[s.summary for s in seats if s.stance == "bearish"][:3],
        invalidation=invalidation, dissent=_sentence(seats, "bearish"), source="rules", votes=votes(seats),
    )


def decide_holding(code: str, name: str, seats: list[Signal], exit_signals: list[str]) -> Decision:
    score = blend(seats)
    tally = votes(seats)
    if exit_signals:
        return Decision(code, name, "holding", "SELL", "high", thesis="청산 규칙 충족: " + ", ".join(exit_signals),
                        source="rules", votes=tally)
    if score <= SELL_THRESHOLD:
        return Decision(code, name, "holding", "SELL", "medium",
                        thesis=f"위원 의견 평균 {score:+.2f}가 매도 기준 {SELL_THRESHOLD:+.2f} 이하입니다. " + _sentence(seats, "bearish"),
                        dissent=_sentence(seats, "bullish"), source="rules", votes=tally)
    return Decision(code, name, "holding", "HOLD", conviction_for(max(score, 0.0)),
                    thesis=f"위원 의견 평균 {score:+.2f}. 계속 듭니다", dissent=_sentence(seats, "bearish"),
                    source="rules", votes=tally)
