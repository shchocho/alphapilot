"""기법 목록과 일괄 평가.

화면의 '종목 발굴' 프리셋과 위원회 좌석이 이 목록을 읽는다.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from app.core.models import TechniqueResult
from app.indicators.features import Market
from app.techniques import accumulate, momentum, oversold, trend, value
from app.techniques.params import DEFAULT_PARAMS, TechniqueParams


@dataclass(frozen=True, slots=True)
class TechniqueMeta:
    key: str
    name: str
    origin: str  # 원저자
    kind: str  # gate(관문) | entry(진입) | value(가치)
    summary: str
    rules: tuple[str, ...]  # 화면의 규칙 칩
    holding: str  # 보유 기간 성격
    data: str

    def to_dict(self) -> dict:
        return asdict(self)


def metas(p: TechniqueParams = DEFAULT_PARAMS) -> tuple[TechniqueMeta, ...]:
    return (
        TechniqueMeta(
            trend.TREND_KEY, "트렌드 템플릿", "Mark Minervini", "gate",
            "장기 이동평균이 정배열이고 52주 고가 근처에 있는 주도주",
            ("주가 > 150·200일선", "150일선 > 200일선", "200일선 상승", "주가 > 50일선",
             f"52주 저가 +{p.trend.min_low_gain * 100:.0f}% 이상", f"52주 고가 −{p.trend.max_high_gap * 100:.0f}% 이내",
             f"상대강도 > {p.trend.min_rs:.0f}", f"7개 중 {p.trend.min_pass}개 이상"),
            "몇 주~몇 달", "일봉",
        ),
        TechniqueMeta(
            trend.VCP_KEY, "VCP 돌파", "Mark Minervini", "entry",
            "수축이 점점 얕아지고 거래량이 마른 뒤, 마지막 고점을 넘는 순간",
            ("눌림이 2번 이상", f"첫 눌림은 {p.vcp.min_first_depth * 100:.0f}% 이상", f"다음 눌림은 앞 눌림의 {p.vcp.max_depth_ratio:g}배 이하",
             f"거래량이 평소의 {p.vcp.max_dryup:g}배 이하로 줄어듦", "마지막 고점을 넘으면 매수", f"손절 폭 {p.vcp.max_risk * 100:.0f}% 이하",
             "목표 이익은 손절 폭의 2배"),
            "몇 주", "일봉",
        ),
        TechniqueMeta(
            momentum.CANSLIM_KEY, "CANSLIM 일봉 요소", "William O'Neil", "entry",
            "신고가 근처에서 거래량이 붙는 주도주 (N·S·L·M)",
            (f"52주 고가 −{p.canslim.near_high * 100:.0f}% 이내", f"돌파 거래량 ≥ {p.canslim.breakout_volume:.1f}배",
             f"상승/하락 거래량비 ≥ {p.canslim.udvr_full:.1f}", f"상대강도 ≥ {p.canslim.min_rs:.0f}", "지수 50일선 근처 이상",
             f"손절 −{p.canslim.stop_pct * 100:.0f}%", f"익절 +{p.canslim.target_pct * 100:.0f}%"),
            "몇 주~몇 달", "일봉 (재무·수급 자료는 아직 받지 않음)",
        ),
        TechniqueMeta(
            momentum.BURST_KEY, "모멘텀 버스트", "Pradeep Bonde (Stockbee)", "entry",
            "조용한 베이스 뒤 거래량을 동반한 큰 양봉, 3~5일 단기",
            (f"당일 +{p.burst.min_gain * 100:.0f}% 이상", "거래량 전일보다 증가", f"{p.burst.min_volume:,}주 이상",
             f"직전 10일 가격 폭 {p.burst.max_base_width * 100:.0f}% 이하", "상한가로 끝난 날은 뺌", "손절 = 당일 저가", f"최대 {p.burst.max_hold_days}일 보유"),
            "3~5일", "일봉",
        ),
        TechniqueMeta(
            momentum.TURTLE_KEY, "터틀 돌파", "Richard Dennis", "entry",
            "20일 고가 근처에서 기다리다, 장중에 그 고가를 넘는 순간 사는 추세 추종",
            (f"20일 최고가까지 남은 거리가 하루 평균 변동폭의 {p.turtle.near_n:g}배 이내", "다음 날 장중에 그 가격을 넘으면 매수",
             f"손절은 산 가격보다 하루 평균 변동폭의 {p.turtle.stop_n:g}배 아래", "10일 최저가 아래로 내려가면 매도"),
            "몇 주", "일봉",
        ),
        TechniqueMeta(
            momentum.VOLBREAK_KEY, "변동성 돌파", "Larry Williams", "entry",
            f"당일 시가에 전날 변동폭의 {p.volbreak.k:g}배를 더한 값을 장중에 넘으면 사서 다음 날 시가에 판다",
            ("20·50일선 위", f"전날 변동폭 {p.volbreak.min_range_pct * 100:.0f}~{p.volbreak.max_range_pct * 100:.0f}%",
             f"상대강도 ≥ {p.volbreak.min_rs:.0f}", "다음 거래일 시가 청산"),
            "1일", "일봉 + 장중 시세",
        ),
        TechniqueMeta(
            oversold.OVERSOLD_KEY, "과매도 반등", "Larry Connors 계열 (RSI 단기 과매도)", "entry",
            "변동성 큰 종목이 단기 과매도일 때, 다음 날 하루 더 빠지면 지정가로 사서 첫 상승 마감에 판다",
            (f"RSI(3) < {p.oversold.max_rsi3:g}", "변동성 상위 절반", f"지정가 = 저가 −{p.oversold.below_low * 100:g}%",
             "종가가 전날보다 오르면 다음 날 시가 청산", f"최대 {p.oversold.max_hold_days}일 보유", f"비상 손절 −{p.oversold.stop_pct * 100:.0f}%",
             f"국면이 나빠도 총 노출 {p.oversold.exposure_floor * 100:.0f}%까지", "시장이 약한 날은 위원 의견 평균 0 이상만"),
            "1~5일", "일봉",
        ),
        TechniqueMeta(
            accumulate.ACCUMULATE_KEY, accumulate.NAME, "깊은 하락 분할 매수 (코스피 30년 검증)", "entry",
            "코스피가 1년 고점보다 깊이 빠질수록 거래대금이 큰 종목을 조금씩 더 사서, 코스피가 회복할 때까지 들고 있는다",
            (*(f"코스피 고점 −{depth * 100:g}% → 합계 {budget * 100:g}%까지" for depth, budget in p.accumulate.ladder),
             f"종목당 약 {p.accumulate.risk_per_trade_pct / p.accumulate.stop_pct * 100:g}%", "거래대금 큰 종목부터",
             "국면·보유 종목 수 한도와 따로", f"코스피가 고점 −{p.accumulate.recover * 100:g}% 안으로 회복하면 매도",
             f"비상 손절 −{p.accumulate.stop_pct * 100:g}%"),
            "몇 달 이상", "일봉 + 코스피 지수",
        ),
        TechniqueMeta(
            value.VALUE_KEY, "가치 점검", "Benjamin Graham · Peter Lynch", "value",
            "같은 업종 안에서 싸고(PER·PBR) 돈을 잘 버는(ROE) 회사",
            (f"PER 또는 PBR 업종 백분위 ≤ {p.value.cheap_percentile:.0f}", f"ROE 업종 백분위 ≥ {p.value.quality_percentile:.0f}", "흑자"),
            "참고 관점", "재무 (아직 받지 않음)",
        ),
    )


ENTRY_KEYS: tuple[str, ...] = (trend.VCP_KEY, momentum.CANSLIM_KEY, momentum.BURST_KEY, momentum.TURTLE_KEY, momentum.VOLBREAK_KEY,
                               oversold.OVERSOLD_KEY, accumulate.ACCUMULATE_KEY)
# 따로 켜야 하는 기법은 기본값에서 뺀다. 하락 적립은 하락이 끝나기 전에는 성적을 깎고 오래 들고 가야 한다(docs/research/12)
DEFAULT_ENTRY_KEYS: tuple[str, ...] = tuple(k for k in ENTRY_KEYS if k != accumulate.ACCUMULATE_KEY)
ALL_KEYS: tuple[str, ...] = (trend.TREND_KEY, *ENTRY_KEYS, value.VALUE_KEY)
# 기법이 겹칠 때 주문 계획으로 쓸 우선순위(보유 기간이 긴 추세 기법 먼저).
PLAN_PRIORITY: tuple[str, ...] = (trend.VCP_KEY, momentum.CANSLIM_KEY, momentum.TURTLE_KEY, momentum.BURST_KEY, momentum.VOLBREAK_KEY,
                                  oversold.OVERSOLD_KEY, accumulate.ACCUMULATE_KEY)
# 국면과 따로 움직이는 기법: 국면이 막은 날에도 후보로 내고(좌석 평균 0 이상만, docs/research/11), 위원회 투표 없이 규칙으로만 사고판다(docs/research/09).
REGIME_FREE: tuple[str, ...] = (oversold.OVERSOLD_KEY, accumulate.ACCUMULATE_KEY)
# 자기 예산을 쓰는 기법: 후보 자리·보유 종목 수·열린 위험 한도를 다른 기법과 따로 센다. 함께 쓰면 추세 매매를 밀어낸다(docs/research/12 5절).
OWN_BUDGET: tuple[str, ...] = (accumulate.ACCUMULATE_KEY,)


def evaluate_all(market: Market, code: str, i: int, p: TechniqueParams = DEFAULT_PARAMS) -> dict[str, TechniqueResult]:
    """한 종목의 i번째 봉(장 마감 시점) 기준 모든 기법 평가."""
    tt = trend.trend_template(market, code, i, p.trend)
    return {
        trend.TREND_KEY: tt,
        trend.VCP_KEY: trend.vcp(market, code, i, p.vcp, tt),
        momentum.CANSLIM_KEY: momentum.canslim_daily(market, code, i, p.canslim),
        momentum.BURST_KEY: momentum.momentum_burst(market, code, i, p.burst),
        momentum.TURTLE_KEY: momentum.turtle(market, code, i, p.turtle),
        momentum.VOLBREAK_KEY: momentum.volatility_breakout(market, code, i, p.volbreak),
        oversold.OVERSOLD_KEY: oversold.oversold_rebound(market, code, i, p.oversold),
        accumulate.ACCUMULATE_KEY: accumulate.crash_accumulate(market, code, i, p.accumulate),
        value.VALUE_KEY: value.value_check(market, code, i, p.value),
    }


def best_plan(results: dict[str, TechniqueResult], enabled: tuple[str, ...] = DEFAULT_ENTRY_KEYS) -> TechniqueResult | None:
    """통과한 진입 기법 중 우선순위가 가장 높은 것."""
    for key in PLAN_PRIORITY:
        r = results.get(key)
        if key in enabled and r is not None and r.passed and r.plan is not None:
            return r
    return None
