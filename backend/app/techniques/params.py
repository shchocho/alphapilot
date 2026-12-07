"""기법 임계값. 전부 설정값이다.

기본값은 공개 저장소(tradermonty/claude-trading-skills)의 코드 기본값과 고전 규칙에서 가져왔고,
그 저장소 스스로 "실증 검증 안 됨"이라 밝힌 시작값이다. KRX 데이터 백테스트로 다시 맞춰야 한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class TrendTemplateParams:
    min_low_gain: float = 0.25  # 52주 저가 대비 +25% 이상
    max_high_gap: float = 0.25  # 52주 고가 대비 −25% 이내
    min_rs: float = 70.0
    min_pass: int = 6  # 7개 중 6개


@dataclass(frozen=True, slots=True)
class VcpParams:
    lookback: int = 120
    zigzag_atr_mult: float = 1.5
    max_contractions: int = 4
    min_first_depth: float = 0.10
    max_depth_ratio: float = 0.70  # 다음 수축 깊이 ≤ 이전 × 0.70
    max_dryup: float = 0.70  # 10봉/50일 거래량 비율
    pivot_buffer: float = 0.001  # 진입 = 피벗 × 1.001
    chase_limit: float = 0.02  # 추격 한도 = 피벗 × 1.02
    max_below_pivot: float = 0.08  # 피벗보다 8% 넘게 아래면 아직 멀다
    breakout_zone: float = 0.03  # 피벗 +3%까지 돌파 구간
    stop_buffer: float = 0.01  # 손절 = 수축 저점 × 0.99
    max_risk: float = 0.08
    reward_multiple: float = 2.0


@dataclass(frozen=True, slots=True)
class CanslimParams:
    near_high: float = 0.05  # N: 52주 고가 −5% 이내
    breakout_volume: float = 1.4  # N: 거래량 1.4배
    udvr_full: float = 2.0  # S: 상승일/하락일 거래량비
    min_rs: float = 80.0  # L
    pass_score: float = 70.0
    stop_pct: float = 0.07  # 오닐 7~8% 손절
    target_pct: float = 0.20  # 20% 익절 규칙
    max_gap_from_close: float = 0.03


@dataclass(frozen=True, slots=True)
class BurstParams:
    min_gain: float = 0.04
    min_volume: int = 100_000
    max_base_width: float = 0.15
    max_risk: float = 0.10
    pass_score: float = 60.0
    max_hold_days: int = 5
    max_gap_from_close: float = 0.03


@dataclass(frozen=True, slots=True)
class TurtleParams:
    stop_n: float = 2.0  # 손절 = 진입 − 2N
    near_n: float = 1.0  # 종가가 20일 고가에서 이 배수 × N 이내일 때만 다음 날 돌파를 기다린다
    max_gap_from_close: float = 0.03  # 돌파 가격보다 이만큼 넘게 뛰어서 시작하면 따라 사지 않는다


@dataclass(frozen=True, slots=True)
class VolBreakoutParams:
    k: float = 0.5
    min_range_pct: float = 0.02
    max_range_pct: float = 0.12
    min_rs: float = 50.0
    chase_limit: float = 0.02


@dataclass(frozen=True, slots=True)
class OversoldParams:
    """과매도 반등. 값은 docs/research/09 검증(2.3년, 변형 11가지 모두 수익)에서 고른 기본형."""

    max_rsi3: float = 10.0  # 종가 RSI(3)가 이 값 아래
    min_atr_rank: float = 50.0  # 그날 변동성(ATR20 ÷ 종가) 순위가 상위 절반
    below_low: float = 0.01  # 다음 날 지정가 = 오늘 저가 × (1 − 1%)
    stop_pct: float = 0.20  # 비상 손절: 지정가 −20%. 반등 기법은 가까운 손절이 성과를 망친다(09 4-2절)
    risk_per_trade_pct: float = 0.025  # 거래당 위험 2.5% ÷ 손절 20% = 종목당 약 12.5%
    exposure_floor: float = 0.30  # 국면 노출 상한이 이보다 낮아도 반등 매수는 총 노출 30%까지 허용
    max_hold_days: int = 5


@dataclass(frozen=True, slots=True)
class AccumulateParams:
    """하락 적립. 값은 docs/research/12 검증(코스피 30년 사다리, 엔진 5-2절의 가장 작은 형태)에서 골랐다."""

    lookback: int = 250  # 코스피 고점을 재는 기간(약 1년)
    # (코스피 고점 대비 낙폭, 적립 종목 매수 금액 합계 상한). 깊이 빠질수록 더 산다
    ladder: tuple[tuple[float, float], ...] = ((0.20, 0.05), (0.30, 0.10), (0.40, 0.15))
    recover: float = 0.10  # 코스피가 고점 −10% 안으로 돌아오면 판다
    stop_pct: float = 0.50  # 비상 손절. 가까운 손절은 하락 중에 연달아 걸려 성과를 망친다(12 5-1절)
    risk_per_trade_pct: float = 0.025  # 거래당 위험 2.5% ÷ 손절 50% = 종목당 약 5%


@dataclass(frozen=True, slots=True)
class ValueParams:
    cheap_percentile: float = 35.0  # 업종 안 PER·PBR 백분위가 이 값 이하면 저평가
    quality_percentile: float = 60.0  # 업종 안 ROE 백분위가 이 값 이상이면 우량
    min_peers: int = 4


@dataclass(frozen=True, slots=True)
class TechniqueParams:
    trend: TrendTemplateParams = field(default_factory=TrendTemplateParams)
    vcp: VcpParams = field(default_factory=VcpParams)
    canslim: CanslimParams = field(default_factory=CanslimParams)
    burst: BurstParams = field(default_factory=BurstParams)
    turtle: TurtleParams = field(default_factory=TurtleParams)
    volbreak: VolBreakoutParams = field(default_factory=VolBreakoutParams)
    oversold: OversoldParams = field(default_factory=OversoldParams)
    accumulate: AccumulateParams = field(default_factory=AccumulateParams)
    value: ValueParams = field(default_factory=ValueParams)


DEFAULT_PARAMS = TechniqueParams()
