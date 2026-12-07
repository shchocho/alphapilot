import numpy as np
import pytest

from app.core.market_rules import tick_size
from app.indicators.features import Fundamentals
from app.core.market_rules import round_down_tick, round_up_tick
from app.techniques import accumulate, momentum, oversold, registry, trend, value
from app.techniques.params import DEFAULT_PARAMS as P
from tests.helpers import END, flat_bars, linear, make_bars, make_market, rising_index

CODE = "000001"


def last(market, code=CODE) -> int:
    return len(market.stocks[code]) - 1


# ── 트렌드 템플릿 ────────────────────────────────────────────────────────────

def test_trend_template_passes_for_steady_uptrend_leader():
    market = make_market({CODE: make_bars(10_000 * 1.003 ** np.arange(320))})
    result = trend.trend_template(market, CODE, last(market), P.trend)
    assert result.passed
    assert result.passed_count == 7
    assert result.score == pytest.approx(100.0)


def test_trend_template_fails_for_downtrend():
    market = make_market({CODE: make_bars(30_000 * 0.998 ** np.arange(320))})
    result = trend.trend_template(market, CODE, last(market), P.trend)
    assert not result.passed
    assert result.passed_count <= 2


def test_trend_template_needs_enough_history():
    market = make_market({CODE: make_bars(10_000 * 1.003 ** np.arange(150))})
    result = trend.trend_template(market, CODE, last(market), P.trend)
    assert result.state == "insufficient"
    assert not result.passed


def test_trend_template_allows_one_failed_rule():
    # 오르다가 최근에 50일선 아래로 살짝 내려온 경우: 7개 중 6개
    closes = np.concatenate([10_000 * 1.003 ** np.arange(300), linear(10_000 * 1.003**299, 10_000 * 1.003**299 * 0.93, 12)])
    market = make_market({CODE: make_bars(closes)})
    result = trend.trend_template(market, CODE, last(market), P.trend)
    failed = [c.key for c in result.checks if not c.passed]
    assert failed == ["above_50"]
    assert result.passed


# ── VCP ─────────────────────────────────────────────────────────────────────

def vcp_closes(depths=(0.15, 0.08, 0.04), final=19_500.0, rise=None) -> np.ndarray:
    """상승(rise, 20,000에서 끝남) 뒤 깊이가 depths인 수축이 차례로 나오는 종가."""
    parts = [linear(8_000, 20_000, 260) if rise is None else rise]
    peak = 20_000.0
    legs = [(10, 10), (8, 8), (6, 6)]
    for depth, (down, up) in zip(depths, legs, strict=True):
        trough = peak * (1 - depth)
        next_peak = peak * 0.99
        parts.append(linear(peak, trough, down))
        parts.append(linear(trough, next_peak, up))
        peak = next_peak
    closes = np.concatenate(parts)
    closes[-6:] = linear(closes[-7], final, 6)
    return closes


def vcp_volumes(n: int, dry: float = 0.4) -> np.ndarray:
    volumes = np.full(n, 1_000_000.0)
    volumes[-10:] = 1_000_000.0 * dry
    return volumes


def test_vcp_detects_tightening_contractions_and_plans_pivot_entry():
    closes = vcp_closes()
    market = make_market({CODE: make_bars(closes, volumes=vcp_volumes(len(closes)))})
    result = trend.vcp(market, CODE, last(market), P.vcp)
    assert result.passed, [(c.key, c.value, c.passed) for c in result.checks]
    assert result.state == "setup"
    plan = result.plan
    assert plan is not None and plan.entry_type == "trigger"
    assert plan.trigger > closes[-1]  # 아직 피벗 아래: 돌파해야 산다
    assert plan.chase_limit > plan.trigger
    assert plan.stop < plan.trigger
    assert plan.risk_pct <= P.vcp.max_risk
    assert plan.target == pytest.approx(plan.trigger + 2 * (plan.trigger - plan.stop), abs=tick_size(plan.target))
    for price in (plan.trigger, plan.stop, plan.chase_limit, plan.target):
        assert price % tick_size(price) == 0


def test_vcp_counts_contractions_from_the_base_high_not_older_swings():
    # 베이스 전 상승 중의 10% 눌림은 베이스의 수축이 아니다. 이것까지 세면 '점점 얕아짐'이 깨진다.
    rise = np.concatenate([linear(8_000, 17_000, 200), linear(17_000, 15_300, 8), linear(15_300, 20_000, 52)])
    closes = vcp_closes(rise=rise)
    market = make_market({CODE: make_bars(closes, volumes=vcp_volumes(len(closes)))})
    result = trend.vcp(market, CODE, last(market), P.vcp)
    assert result.passed, [(c.key, c.value, c.passed) for c in result.checks]
    assert next(c for c in result.checks if c.key == "contractions").value == 3


def test_vcp_rejects_when_contractions_get_deeper():
    closes = vcp_closes(depths=(0.06, 0.10, 0.14))
    market = make_market({CODE: make_bars(closes, volumes=vcp_volumes(len(closes)))})
    result = trend.vcp(market, CODE, last(market), P.vcp)
    assert not result.passed
    assert result.plan is None


def test_vcp_rejects_when_volume_does_not_dry_up():
    closes = vcp_closes()
    market = make_market({CODE: make_bars(closes, volumes=vcp_volumes(len(closes), dry=1.3))})
    result = trend.vcp(market, CODE, last(market), P.vcp)
    dry = next(c for c in result.checks if c.key == "dryup")
    assert not dry.passed
    assert not result.passed


def test_vcp_switches_to_open_entry_once_price_is_above_pivot():
    closes = vcp_closes(final=20_000.0)  # 피벗(약 19,700) 위 +1.5%
    market = make_market({CODE: make_bars(closes, volumes=vcp_volumes(len(closes)))})
    result = trend.vcp(market, CODE, last(market), P.vcp)
    assert result.passed
    assert result.state == "actionable"
    assert result.plan.entry_type == "open"
    assert result.plan.chase_limit is not None


def test_vcp_marks_extended_and_gives_no_plan_far_above_pivot():
    closes = vcp_closes(final=21_500.0)  # 피벗 +9%
    market = make_market({CODE: make_bars(closes, volumes=vcp_volumes(len(closes)))})
    result = trend.vcp(market, CODE, last(market), P.vcp)
    assert result.state == "extended"
    assert result.plan is None
    assert not result.passed


def test_vcp_uses_only_past_bars():
    closes = vcp_closes()
    full = make_market({CODE: make_bars(closes, volumes=vcp_volumes(len(closes)))})
    extended = np.concatenate([closes, linear(closes[-1], closes[-1] * 1.2, 15)])
    longer = make_market({CODE: make_bars(extended, volumes=np.concatenate([vcp_volumes(len(closes)), np.full(15, 2e6)]))}, index=rising_index(len(extended)))
    i = last(full)
    assert trend.vcp(longer, CODE, i, P.vcp).plan.trigger == trend.vcp(full, CODE, i, P.vcp).plan.trigger


# ── CANSLIM 일봉 요소 ─────────────────────────────────────────────────────────

def canslim_bars(n: int = 300):
    steps = np.where(np.arange(n) % 2 == 0, 1.01, 0.997)
    closes = 10_000 * np.cumprod(steps)
    volumes = np.where(steps > 1, 1_500_000.0, 500_000.0)
    closes[-1] = closes[-2] * 1.02
    volumes[-1] = 3_000_000.0
    return make_bars(closes, volumes=volumes)


def test_canslim_passes_for_leader_breaking_out_on_volume():
    market = make_market({CODE: canslim_bars()})
    result = momentum.canslim_daily(market, CODE, last(market), P.canslim)
    assert result.passed, [(c.key, c.value, c.passed) for c in result.checks]
    plan = result.plan
    assert plan.entry_type == "open"
    close = market.stocks[CODE].close[-1]
    assert plan.stop == pytest.approx(close * 0.93, rel=0.01)
    assert plan.target == pytest.approx(close * 1.20, rel=0.01)


def test_canslim_blocks_buying_when_market_score_is_zero():
    n = 300
    falling = make_bars(np.concatenate([np.full(n - 30, 3000.0), linear(3000.0, 2500.0, 30)]), spread=0.003)
    market = make_market({CODE: canslim_bars(n)}, index=falling)
    result = momentum.canslim_daily(market, CODE, last(market), P.canslim)
    m = next(c for c in result.checks if c.key == "m_market")
    assert not m.passed
    assert not result.passed
    assert result.plan is None


def test_canslim_m_check_names_the_index_it_measures():
    market = make_market({CODE: canslim_bars()})
    m = next(c for c in momentum.canslim_daily(market, CODE, last(market), P.canslim).checks if c.key == "m_market")
    assert "코스피" in m.label
    market.info[CODE].market = "KOSDAQ"
    m = next(c for c in momentum.canslim_daily(market, CODE, last(market), P.canslim).checks if c.key == "m_market")
    assert "코스닥" in m.label


def test_canslim_volume_check_says_it_needs_an_up_day():
    bars = canslim_bars()
    bars.loc[bars.index[-1], "close"] = float(bars["close"].iloc[-2]) * 0.99  # 거래량은 크지만 내린 날
    market = make_market({CODE: bars})
    vol = next(c for c in momentum.canslim_daily(market, CODE, last(market), P.canslim).checks if c.key == "n_volume")
    assert vol.value >= P.canslim.breakout_volume
    assert not vol.passed
    assert "상승" in vol.threshold


def test_canslim_fails_far_below_52_week_high():
    closes = np.concatenate([10_000 * 1.004 ** np.arange(250), linear(10_000 * 1.004**249, 10_000 * 1.004**249 * 0.8, 50)])
    market = make_market({CODE: make_bars(closes)})
    result = momentum.canslim_daily(market, CODE, last(market), P.canslim)
    assert not result.passed


def test_market_m_score_bands():
    assert momentum.market_m_score(0.03) == 90
    assert momentum.market_m_score(0.0) == 70
    assert momentum.market_m_score(-0.01) == 40
    assert momentum.market_m_score(-0.04) == 20
    assert momentum.market_m_score(-0.06) == 0


# ── 모멘텀 버스트 ─────────────────────────────────────────────────────────────

def burst_bars(gain: float = 0.06, *, locked: bool = False, n: int = 120):
    base = flat_bars(n - 1)
    prev = float(base["close"].iloc[-1])
    closes = np.append(base["close"].to_numpy(), prev * (1 + gain))
    opens = np.append(base["open"].to_numpy(), prev * 1.005)
    highs = np.append(base["high"].to_numpy(), closes[-1] if locked else closes[-1] * 1.005)
    lows = np.append(base["low"].to_numpy(), prev * 1.002)
    volumes = np.append(base["volume"].to_numpy().astype(float), 3_000_000.0)
    return make_bars(closes, opens=opens, highs=highs, lows=lows, volumes=volumes)


def test_burst_passes_on_big_up_day_with_volume_from_tight_base():
    market = make_market({CODE: burst_bars()})
    result = momentum.momentum_burst(market, CODE, last(market), P.burst)
    assert result.passed, [(c.key, c.value, c.passed) for c in result.checks]
    assert result.score >= 80
    feat = market.stocks[CODE]
    assert result.plan.stop <= feat.low[-1]
    assert result.plan.max_hold_days == 5
    assert result.plan.trail_mult is None


def test_burst_ignores_small_gain():
    market = make_market({CODE: burst_bars(gain=0.02)})
    assert not momentum.momentum_burst(market, CODE, last(market), P.burst).passed


def test_burst_excludes_limit_up_locked_bar():
    market = make_market({CODE: burst_bars(gain=0.30, locked=True)})
    result = momentum.momentum_burst(market, CODE, last(market), P.burst)
    locked = next(c for c in result.checks if c.key == "not_locked")
    assert not locked.passed
    assert not result.passed


# ── 터틀 ─────────────────────────────────────────────────────────────────────

def test_turtle_waits_one_tick_above_20_day_high_with_2n_stop():
    base = flat_bars(119)
    closes = np.append(base["close"].to_numpy(), 10_500.0)
    market = make_market({CODE: make_bars(closes)})
    i = last(market)
    result = momentum.turtle(market, CODE, i, P.turtle)
    assert result.passed and result.state == "setup"
    feat = market.stocks[CODE]
    n = feat.f["atr20"][i]
    high20 = feat.high[i - 19 : i + 1].max()  # 오늘을 포함한 20일 고가
    plan = result.plan
    assert plan.entry_type == "trigger"
    assert high20 < plan.trigger <= high20 + 1 + tick_size(plan.trigger)
    assert plan.stop == pytest.approx(plan.trigger - 2 * n, abs=tick_size(plan.trigger))
    assert plan.chase_limit == pytest.approx(plan.trigger * 1.03, abs=tick_size(plan.trigger))
    assert plan.exit_rule == "close_below_low10"


def test_turtle_skips_stock_far_below_20_day_high():
    base = flat_bars(119)
    closes = np.append(base["close"].to_numpy(), 9_300.0)  # 고가에서 1N보다 훨씬 멀다
    market = make_market({CODE: make_bars(closes)})
    result = momentum.turtle(market, CODE, last(market), P.turtle)
    near = next(c for c in result.checks if c.key == "near20")
    assert not near.passed
    assert not result.passed and result.plan is None and result.score == 0.0


# ── 변동성 돌파 ───────────────────────────────────────────────────────────────

def test_volatility_breakout_plans_next_day_trigger_from_todays_range():
    closes = 10_000 * 1.004 ** np.arange(300)  # 상대강도 계산에 1년 치 봉이 필요하다
    highs = closes * 1.02
    lows = closes * 0.98
    market = make_market({CODE: make_bars(closes, highs=highs, lows=lows)})
    i = last(market)
    result = momentum.volatility_breakout(market, CODE, i, P.volbreak)
    assert result.passed
    plan = result.plan
    rng = highs[-1] - lows[-1]
    assert plan.entry_type == "vb"
    assert plan.vb_k == 0.5
    assert plan.vb_range == pytest.approx(rng)
    assert plan.reference_price == pytest.approx(closes[-1] + 0.5 * rng)
    assert plan.exit_on_next_open


def test_volatility_breakout_skips_stock_below_moving_averages():
    closes = 20_000 * 0.997 ** np.arange(200)
    market = make_market({CODE: make_bars(closes, highs=closes * 1.02, lows=closes * 0.98)})
    assert not momentum.volatility_breakout(market, CODE, last(market), P.volbreak).passed


def test_volatility_breakout_skips_when_range_is_too_small():
    closes = 10_000 * 1.004 ** np.arange(300)
    market = make_market({CODE: make_bars(closes, spread=0.002)})
    result = momentum.volatility_breakout(market, CODE, last(market), P.volbreak)
    assert not next(c for c in result.checks if c.key == "range").passed


# ── 가치 점검 ─────────────────────────────────────────────────────────────────

def value_market(target: Fundamentals):
    codes = [CODE, "V00001", "V00002", "V00003", "V00004"]
    bars = {c: flat_bars(120) for c in codes}
    funds = {
        CODE: target,
        "V00001": Fundamentals(per=18, pbr=2.0, roe=8, eps=500, bps=5_000),
        "V00002": Fundamentals(per=22, pbr=2.5, roe=10, eps=450, bps=4_000),
        "V00003": Fundamentals(per=30, pbr=3.0, roe=6, eps=300, bps=3_300),
        "V00004": Fundamentals(per=15, pbr=1.6, roe=12, eps=660, bps=6_200),
    }
    return make_market(bars, sectors={c: "반도체" for c in codes}, fundamentals=funds, peers=0)


def test_value_passes_for_cheap_and_profitable_within_sector():
    market = value_market(Fundamentals(per=7, pbr=0.8, roe=18, eps=1_400, bps=12_000))
    result = value.value_check(market, CODE, last(market), P.value)
    assert result.passed, [(c.key, c.value, c.passed) for c in result.checks]
    assert next(c for c in result.checks if c.key == "graham").passed


def test_value_fails_for_expensive_low_quality():
    market = value_market(Fundamentals(per=45, pbr=4.0, roe=3, eps=200, bps=2_500))
    assert not value.value_check(market, CODE, last(market), P.value).passed


def test_value_abstains_without_fundamentals():
    market = make_market({CODE: flat_bars(120)})
    result = value.value_check(market, CODE, last(market), P.value)
    assert result.state == "insufficient"


# ── 레지스트리 ───────────────────────────────────────────────────────────────

def test_evaluate_all_returns_every_technique():
    market = make_market({CODE: canslim_bars()})
    results = registry.evaluate_all(market, CODE, last(market))
    assert set(results) == set(registry.ALL_KEYS)


def test_best_plan_prefers_trend_technique_over_short_term_one():
    market = make_market({CODE: canslim_bars()})
    results = registry.evaluate_all(market, CODE, last(market))
    chosen = registry.best_plan(results)
    assert chosen is not None and chosen.key == momentum.CANSLIM_KEY


def test_best_plan_respects_enabled_list():
    market = make_market({CODE: canslim_bars()})
    results = registry.evaluate_all(market, CODE, last(market))
    assert registry.best_plan(results, enabled=(momentum.BURST_KEY,)) is None


def test_metas_cover_all_keys_with_rule_chips():
    metas = registry.metas()
    assert [m.key for m in metas] == list(registry.ALL_KEYS)
    assert all(m.rules and m.summary and m.origin for m in metas)


# ── 과매도 반등 ───────────────────────────────────────────────────────────────

def sharp_drop(spread: float):
    closes = np.concatenate([10_000 * 1.002 ** np.arange(80), 10_160 * np.array([0.95, 0.91, 0.87])])
    return make_bars(closes, spread=spread)


def test_oversold_rebound_plans_a_limit_below_todays_low_for_a_volatile_stock_after_a_sharp_drop():
    market = make_market({CODE: sharp_drop(spread=0.02)})
    i = last(market)
    result = oversold.oversold_rebound(market, CODE, i, P.oversold)
    assert result.passed and result.score > 90
    plan = result.plan
    assert plan.entry_type == "limit"
    assert plan.trigger == round_down_tick(float(market.stocks[CODE].low[i]) * 0.99)
    assert plan.stop == round_up_tick(plan.trigger * 0.80)
    assert (plan.exit_rule, plan.max_hold_days, plan.trail_mult) == ("close_above_prev_close", 5, None)
    assert (plan.regime_exempt_cap, plan.risk_per_trade_pct) == (0.30, 0.025)


def test_oversold_rebound_skips_a_quiet_stock_and_a_stock_that_is_not_oversold():
    loud = {f"9{k:05d}": make_bars(10_000 * (1 + 0.03 * np.sin(np.arange(83) * 1.7)), spread=0.05) for k in range(12)}
    market = make_market({CODE: sharp_drop(spread=0.002), **loud})  # 더 출렁이는 종목이 절반을 넘는다
    result = oversold.oversold_rebound(market, CODE, last(market), P.oversold)
    assert next(c for c in result.checks if c.key == "rsi3").passed
    assert not next(c for c in result.checks if c.key == "atr_rank").passed and not result.passed

    rising = make_market({CODE: make_bars(10_000 * 1.004 ** np.arange(83), spread=0.02)})
    assert not oversold.oversold_rebound(rising, CODE, last(rising), P.oversold).passed


# ── 하락 적립 ─────────────────────────────────────────────────────────────────

def crashed_index(drop: float, n: int = 300):
    """고점 3000에서 마지막 40일 동안 drop만큼 내려온 지수."""
    return make_bars(np.concatenate([np.full(n - 40, 3000.0), linear(3000.0, 3000.0 * (1 - drop), 40)]), spread=0.003)


@pytest.mark.parametrize(("drop", "budget"), [(0.25, 0.05), (0.35, 0.10), (0.45, 0.15)])
def test_crash_accumulate_budget_grows_with_the_depth_of_the_index_fall(drop, budget):
    market = make_market({CODE: flat_bars(300)}, index=crashed_index(drop))
    result = accumulate.crash_accumulate(market, CODE, last(market), P.accumulate)
    assert result.passed
    plan = result.plan
    close = float(market.stocks[CODE].close[-1])
    assert (plan.entry_type, plan.own_budget_pct, plan.exit_rule) == ("open", budget, "index_recovered")
    assert plan.stop == round_up_tick(close * 0.5)  # 가까운 손절 없이 비상 손절만
    assert (plan.trail_mult, plan.max_hold_days, plan.risk_per_trade_pct) == (None, None, 0.025)


def test_crash_accumulate_stays_out_while_the_index_is_within_20_percent_of_its_high():
    market = make_market({CODE: flat_bars(300)}, index=crashed_index(0.15))
    result = accumulate.crash_accumulate(market, CODE, last(market), P.accumulate)
    assert not result.passed and result.plan is None


def test_crash_accumulate_prefers_the_more_heavily_traded_stock():
    thin = make_bars(np.full(300, 10_000.0), volumes=np.full(300, 400_000.0))  # 하루 40억 원
    market = make_market({CODE: make_bars(np.full(300, 50_000.0), volumes=np.full(300, 4_000_000.0)), "000002": thin},
                         index=crashed_index(0.25))
    big = accumulate.crash_accumulate(market, CODE, last(market), P.accumulate)
    small = accumulate.crash_accumulate(market, "000002", last(market, "000002"), P.accumulate)
    assert big.score > small.score > 0


def test_crash_accumulate_measures_the_fall_with_bars_up_to_that_day_only():
    market = make_market({CODE: flat_bars(300)}, index=crashed_index(0.25))
    assert not accumulate.crash_accumulate(market, CODE, last(market) - 30, P.accumulate).passed  # 그날은 아직 −6%였다


def test_the_index_counts_as_recovered_once_it_is_back_within_10_percent_of_its_high():
    deep = make_market({CODE: flat_bars(300)}, index=crashed_index(0.25))
    near = make_market({CODE: flat_bars(300)}, index=crashed_index(0.05))
    assert not accumulate.recovered(deep, END, P.accumulate)
    assert accumulate.recovered(near, END, P.accumulate)
