"""ETF 추세 분산: 고르기, 두 몫 나누기, 비중 맞추기, 세금."""

from datetime import date

import numpy as np
import pytest

from app.api import views
from app.backtest.runner import run_backtest
from app.config import Settings
from app.core.market_rules import CostModel
from app.core.models import DayBar, Intent, Portfolio, Position
from app.data.sample import SampleProvider
from app.data.universe import ETFS, load_universe
from app.engine import repo
from app.engine import service as service_module
from app.engine.core import EngineConfig, finalize_cycle, prepare_cycle, rules_decisions
from app.engine.service import EngineService
from app.engine.sim import execute_day
from app.indicators.features import build_market
from app.regime.regime import compute_regime
from app.risk.breakers import ETF_EXIT
from app.store.db import make_engine, make_session_factory
from app.techniques import etf_trend
from app.techniques.etf_trend import ETF_KEY
from tests.helpers import flat_bars, make_bars, rising_index

MONTH_END, NEXT = date(2026, 10, 30), date(2026, 11, 2)  # 10월 마지막 거래일과 다음 거래일
MID, MID_NEXT = date(2026, 11, 12), date(2026, 11, 13)
UP = {ETFS[0].code: 0.0004, ETFS[2].code: 0.0012, ETFS[3].code: 0.0008, ETFS[4].code: 0.0010, ETFS[6].code: 0.0002}  # 하루 상승률
DOWN = {ETFS[1].code: -0.0005, ETFS[5].code: -0.0003}
TOP4 = [ETFS[2].code, ETFS[4].code, ETFS[3].code, ETFS[0].code]
FREE = CostModel(commission_rate=0.0, sell_tax_rate=0.002, slippage_rate=0.0)


@pytest.fixture(scope="module")
def market():
    n = 320
    bars = {c: make_bars(10_000 * (1 + r) ** np.arange(n)) for c, r in {**UP, **DOWN}.items()}
    stocks = {f"P{k:05d}": flat_bars(n, drift=-0.0005) for k in range(5)}
    info = {e.code: e for e in ETFS} | {c: type(ETFS[0])(c, c, "KOSPI", "테스트") for c in stocks}
    return build_market({**bars, **stocks}, {"KOSPI": rising_index(n), "KOSDAQ": rising_index(n)}, info)


def plan(market, day, next_day, portfolio, share=0.7, **kw):
    prices = market.prices_on(day)
    return etf_trend.orders(day, next_day, market, portfolio, prices, portfolio.equity(prices), share, **kw)


def held(code, qty, price):
    return Position(code=code, name=code, qty=qty, avg_price=price, opened_on=date(2026, 9, 1), technique=ETF_KEY, stop=1, entry_risk=price)


def test_month_end_picks_the_four_strongest_rising_etfs_in_equal_slots(market):
    orders, table, fresh = plan(market, MONTH_END, NEXT, Portfolio(cash=10_000_000))
    assert fresh and [s.code for s in sorted((s for s in table if s.rank), key=lambda s: s.rank)] == TOP4
    assert {it.code for it in orders} == set(TOP4) and all(it.side == "buy" and it.trade_date == NEXT for it in orders)
    for it in orders:
        assert 0 <= 10_000_000 * 0.7 / 4 - it.qty * it.est_price < it.est_price  # 자리마다 ETF 몫의 1/4


def test_a_missed_buy_is_planned_again_mid_month_and_a_dropped_etf_is_sold(market):
    price = market.prices_on(MID)
    portfolio = Portfolio(cash=6_000_000, positions={TOP4[0]: held(TOP4[0], 90, price[TOP4[0]]), ETFS[1].code: held(ETFS[1].code, 50, price[ETFS[1].code])})
    orders, _, fresh = plan(market, MID, MID_NEXT, portfolio, pending_codes=frozenset({TOP4[1]}))
    assert not fresh
    assert {(it.code, it.side) for it in orders} == {(ETFS[1].code, "sell"), (TOP4[2], "buy"), (TOP4[3], "buy")}  # 든 것과 이미 계획한 것은 그대로
    blocked, _, _ = plan(market, MID, MID_NEXT, portfolio, buys_blocked="일 손실")
    assert [(it.code, it.side, it.source) for it in blocked] == [(ETFS[1].code, "sell", "rule_exit")]


def test_weights_are_reset_only_at_month_end(market):
    def book(day):
        price = market.prices_on(day)
        big, small = (int(f * 700_000 / price[c]) for f, c in ((4.0, TOP4[0]), (0.5, TOP4[1])))  # 1,000만 원 계좌의 자리 하나는 175만 원
        held_value = big * price[TOP4[0]] + small * price[TOP4[1]]
        return Portfolio(cash=int(10_000_000 - held_value), positions={TOP4[0]: held(TOP4[0], big, 1.0), TOP4[1]: held(TOP4[1], small, 1.0)})
    orders, _, _ = plan(market, MONTH_END, NEXT, book(MONTH_END))
    changes = {it.code: (it.side, it.resize) for it in orders}
    assert changes[TOP4[0]] == ("sell", True) and changes[TOP4[1]] == ("buy", True)
    assert not changes[TOP4[2]][1]
    orders, _, _ = plan(market, MID, MID_NEXT, book(MID))
    assert {it.code for it in orders} == {TOP4[2], TOP4[3]}


@pytest.mark.parametrize(("qty", "share", "sold"), [(2, 0.35, 1), (1, 0.05, 1), (2, 0.5, 0), (2, 0.7, 0)])
def test_lowering_the_share_sells_even_one_share_when_the_slot_is_that_small(market, qty, share, sold):
    # 100만 원 계좌에 한 주가 8만 원: 몫을 줄였는데 한 주 차이라고 그대로 두면 새 몫보다 훨씬 많이 든 채로 남는다
    price = dict.fromkeys(market.prices_on(MONTH_END), 80_000.0)
    portfolio = Portfolio(cash=1_000_000 - 4 * qty * 80_000, positions={c: held(c, qty, 80_000) for c in TOP4})
    orders, _, _ = etf_trend.orders(MONTH_END, NEXT, market, portfolio, price, 1_000_000, share)
    assert [(it.side, it.qty) for it in orders] == [("sell", sold)] * (4 if sold else 0)


@pytest.mark.parametrize(("drop", "halted"), [(0.16, False), (0.25, True)])
def test_loss_limits_stay_on_while_etfs_are_held(market, drop, halted):
    # 종목은 다 팔았어도 ETF를 들고 있으면 계좌가 계속 움직인다: 낙폭 기준점을 새로 잡아 한도를 풀면 안 된다
    price = market.prices_on(MID)
    portfolio = Portfolio(cash=0, positions={c: held(c, 100, price[c]) for c in TOP4})
    equity = portfolio.equity(price)
    portfolio.peak_equity = equity / (1 - drop)
    history = [(d, equity) for d in market.calendar[-40:] if d < MID]
    draft = prepare_cycle(MID, MID_NEXT, market, compute_regime(market)[-1], portfolio, EngineConfig(etf_share=0.7),
                          equity_history=history, recent_exits=[(history[-15][0], "stop", -1.0)])
    assert draft.breaker.new_buys_blocked and draft.breaker.halt_engine is halted and not draft.breaker.rebase_peak


def test_a_backtest_uses_the_etf_share(market):
    assert ETF_EXIT == ETF_KEY  # 두 층이 서로를 가져다 쓰지 않으려고 따로 적었다
    result = run_backtest(market, compute_regime(market), EngineConfig(etf_share=0.7), initial_cash=10_000_000)
    assert {f.technique for f in result.fills if f.side == "buy"} == {ETF_KEY}


def test_turning_the_share_to_zero_sells_what_is_held_and_missing_bars_change_nothing(market):
    portfolio = Portfolio(cash=1_000_000, positions={TOP4[0]: held(TOP4[0], 10, 1.0)})
    orders, _, _ = plan(market, MID, MID_NEXT, portfolio, share=0.0)
    assert [(it.code, it.side, it.qty) for it in orders] == [(TOP4[0], "sell", 10)]
    empty = build_market({"P00000": flat_bars(320)}, {"KOSPI": rising_index(320)}, {})
    assert etf_trend.orders(MID, MID_NEXT, empty, portfolio, {}, 1e6, 0.7) == ([], [], False)


def test_an_etf_that_was_never_downloaded_holds_only_the_etf_buys(market):
    # 순위를 다 매길 수 없으면 엉뚱한 ETF가 그 자리에 들어온다. 종목 기법은 제 몫(30%)만 쓴다
    gap = "일봉을 받지 못한 ETF가 있습니다(KODEX 200)"
    portfolio = Portfolio(cash=10_000_000, positions={ETFS[1].code: held(ETFS[1].code, 10, 1.0)})
    regime = compute_regime(market)[-1]
    draft = prepare_cycle(MONTH_END, NEXT, market, regime, portfolio, EngineConfig(etf_share=0.7), equity_history=[], recent_exits=[], etf_gap=gap)
    assert [(it.code, it.side) for it in draft.etf_orders] == [(ETFS[1].code, "sell")]  # 꺾인 ETF를 파는 것은 막지 않는다
    assert any(gap in ev.summary for ev in draft.etf_events)
    names = [f"P{k:05d}" for k in range(5)]
    info = {c: type(ETFS[0])(c, c, "KOSPI", "테스트") for c in names}
    empty = build_market({c: flat_bars(320) for c in names}, {"KOSPI": rising_index(320), "KOSDAQ": rising_index(320)}, info)
    draft = prepare_cycle(MONTH_END, NEXT, empty, regime, Portfolio(cash=10_000_000), EngineConfig(etf_share=0.7), equity_history=[], recent_exits=[], etf_gap=gap)
    assert draft.etf_share == 0.7 and not draft.etf_orders


def test_the_cycle_keeps_two_books_and_never_ranks_an_etf_as_a_stock(market):
    regime = compute_regime(market)[-1]
    portfolio = Portfolio(cash=10_000_000, peak_equity=10_000_000)
    cfg = EngineConfig(etf_share=0.7)
    draft = prepare_cycle(MONTH_END, NEXT, market, regime, portfolio, cfg, equity_history=[], recent_exits=[])
    result = finalize_cycle(draft, *rules_decisions(draft), portfolio, cfg)
    assert {it.code for it in result.intents if it.technique == ETF_KEY} == set(TOP4)
    assert draft.equity == 10_000_000 and draft.scanned == 5  # 훑은 것은 종목 5개뿐
    assert market.rs_pct.keys() == {f"P{k:05d}" for k in range(5)}
    assert market.breadth.counted[-1] <= 5
    book, mine = etf_trend.stock_book(portfolio, {}, 10_000_000, 0.7)
    assert (book.cash, round(mine)) == (3_000_000, 3_000_000)
    no_etf = EngineConfig(etf_share=0.0)
    draft = prepare_cycle(MONTH_END, NEXT, market, regime, portfolio, no_etf, equity_history=[], recent_exits=[])
    assert draft.etf_orders == [] and draft.etf_share == 0.0
    all_etf = EngineConfig(etf_share=1.0)  # 종목에 쓸 돈이 0원이어도 멈추지 않는다(하락 적립이 0으로 나눴다)
    draft = prepare_cycle(MONTH_END, NEXT, market, regime, portfolio, all_etf, equity_history=[], recent_exits=[])
    assert len(draft.etf_orders) == 4 and draft.scanned == 0 and draft.candidates == []


def test_resize_orders_sell_a_part_or_add_and_etf_gains_are_taxed():
    day = date(2026, 11, 2)
    taxed, plain = ETFS[2].code, ETFS[0].code  # 해외 주식형은 이익의 15.4%, 국내 주식형은 없음
    bars = {c: DayBar(20_000, 20_000, 20_000, 20_000, 1_000_000, 20_000, 100.0) for c in (taxed, plain)}
    portfolio = Portfolio(cash=1_000_000, positions={taxed: held(taxed, 10, 10_000.0), plain: held(plain, 10, 10_000.0)})
    base = {"chain_id": "c", "created_on": day, "trade_date": day, "technique": ETF_KEY, "est_price": 20_000.0, "resize": True}
    sell = Intent(id="s", code=taxed, name="a", side="sell", qty=4, source="rule_exit", **base)
    add = Intent(id="b", code=plain, name="b", side="buy", qty=5, stop=1, **base)
    gone = Intent(id="g", code="000000", name="c", side="buy", qty=5, stop=1, **base)
    bars["000000"] = bars[taxed]
    result = execute_day(day, portfolio, [sell, add, gone], bars, FREE)
    assert portfolio.positions[taxed].qty == 6 and portfolio.positions[plain].qty == 15
    fill = next(f for f in result.fills if f.side == "sell")
    assert fill.tax == int(4 * 10_000 * 0.154) and fill.pnl == 40_000 - fill.tax
    assert portfolio.cash == 1_000_000 + 80_000 - fill.tax - 100_000
    assert gone.status == "skipped"
    whole = Intent(id="w", code=plain, name="b", side="sell", qty=1, source="rule_exit", **{**base, "resize": False})
    result = execute_day(day, portfolio, [whole], bars, FREE)
    assert result.fills[0].tax == 0 and plain not in portfolio.positions


async def test_etfs_stay_out_of_the_stock_screens_but_open_on_their_own_page(monkeypatch):
    stocks, end = load_universe()[:3], date(2026, 11, 13)
    monkeypatch.setattr(service_module, "load_universe", lambda: stocks)
    monkeypatch.setattr(service_module, "universe_map", lambda: {s.code: s for s in stocks})
    svc = EngineService(Settings(_env_file=None, AP_DATA_PROVIDER="sample"), make_session_factory(make_engine(None)), provider=SampleProvider(end=end))
    await svc.refresh_data()
    assert len(svc.market.stocks) == 3 + len(ETFS)
    assert views.screener(svc, None)["universe"] == views.settings_view(svc)["data"]["stocks"] == 3
    table = views.settings_view(svc)["etf"]
    assert (table["picked_on"], table["next_pick"], len(table["rows"])) == ("2026-10-30", "2026-11-30", len(ETFS))
    assert [r["rank"] for r in table["rows"] if r["rank"]] == list(range(1, sum(1 for r in table["rows"] if r["rank"]) + 1))
    page = views.stock_detail(svc, "069500")
    assert (page["name"], page["market"]) == ("KODEX 200", "ETF")
    with svc.sf() as s, s.begin():
        book = repo.load_portfolio(s, "sim", 1_000_000)
        book.positions["069500"] = Position(code="069500", name="KODEX 200", qty=2, avg_price=80_000, opened_on=end, technique="etf_trend",
                                            stop=40_000, entry_risk=40_000, days_held=0)
        repo.save_portfolio(s, "sim", book, 1_000_000)
    board = views.dashboard(svc)
    assert (board["risk"]["positions"], board["risk"]["heat_pct"]) == (0, 0.0)  # 멀리 둔 비상 손절을 종목 위험으로 세지 않는다
    assert board["risk"]["etf_pct"] == board["account"]["exposure"] > 0 and round(board["risk"]["stock_share"], 2) == 0.3  # 국면 상한은 종목 몫에만 견준다
    assert board["watch"][0]["code"] == "069500"
    svc.update_settings({"etf_share": 1.0})  # 종목을 든 채 ETF 몫을 모두로 올렸다
    with svc.sf() as s, s.begin():
        book = repo.load_portfolio(s, "sim", 1_000_000)
        book.positions[stocks[0].code] = Position(code=stocks[0].code, name=stocks[0].name, qty=1, avg_price=10_000, opened_on=end, technique="turtle",
                                                  stop=1, entry_risk=9_999, days_held=0)
        repo.save_portfolio(s, "sim", book, 1_000_000)
    board = views.dashboard(svc)
    assert board["risk"]["stock_share"] == 0 and board["risk"]["heat_pct"] > 0  # 몫이 0이어도 손절 위험은 남아 있다
    why = {r["key"]: r["text"] for r in board["buying"]["reasons"]}
    assert "100%" in why["share"] and not {"regime", "full", "blocked", "candidates"} & set(why)
