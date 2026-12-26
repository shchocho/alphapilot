"""키움 주문 실행기(모의투자) 테스트.

키움 서버는 FakeKiwoom이 흉내 낸다. 응답 본문은 연구 자료 03(§9.4 미체결, §9.5 체결, §10.1·10.2 주문·취소)의
예시와 2026-11-30 모의 도메인 실측 형태를 그대로 따른다. 실제 키움 서버는 부르지 않는다.
"""

import json
from datetime import date, datetime, time
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.broker.base import Quote
from app.broker.kiwoom.broker import KiwoomBroker
from app.broker.kiwoom.client import BASE_URL, KiwoomClient, RateLimiter
from app.broker.kiwoom.errors import KiwoomAuthError, KiwoomError
from app.config import Settings
from app.core import clock
from app.core.clock import kst
from app.core.models import Intent, Position
from app.data.kiwoom import KiwoomProvider
from app.data.sample import SampleProvider
from app.engine import repo
from app.engine import service as service_module
from app.engine.runner import LINK_KEY_FP, LINKED_KEY, fill_totals, key_fingerprint
from app.engine.scheduler import Scheduler
from app.engine.service import LAST_CYCLE_KEY, EngineError, EngineService
from app.engine.settings import EngineSettings
from app.store.db import AccountRow, EquityRow, IntentRow, TradeRow, make_engine, make_session_factory
from tests.helpers import END

DAY = date(2026, 11, 16)  # 월요일
OK = {"return_code": 0, "return_msg": "정상적으로 처리되었습니다"}
TOKEN_BODY = {"expires_dt": "20261117080500", "token_type": "bearer", "token": "TKN-1", **OK}
START_CASH = 1_000_000


class FakeKiwoom:
    """키움 모의투자 서버 흉내. 주문을 받아 두고, execute()로 체결을 만든다."""

    def __init__(self, cash: int = 50_000_000) -> None:
        self.cash = cash
        self.holdings: dict[str, int] = {}
        self.orders: dict[str, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.seq = 137
        self.reject = ""  # 다음 주문을 이 메시지로 거부
        self.timeout = ""  # "accepted": 접수하고 응답은 시간 초과 · "lost": 접수 없이 시간 초과
        self.prices: dict[str, int] = {}  # 한 종목씩 묻는 현재가(ka10007). 없으면 0원

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/oauth2/token":
            return httpx.Response(200, json=TOKEN_BODY)
        api = request.headers["api-id"]
        body = json.loads(request.content)
        self.calls.append((api, body))
        if api in ("kt10000", "kt10001"):
            return self._order(api, body, request)
        return httpx.Response(200, json=getattr(self, api)(body))

    def _order(self, api: str, body: dict, request: httpx.Request) -> httpx.Response:
        if self.reject:
            message, self.reject = self.reject, ""
            return httpx.Response(200, json={"return_code": 20, "return_msg": message})
        mode, self.timeout = self.timeout, ""
        if mode != "lost":
            self.seq += 1
            no = f"{self.seq:07d}"
            self.orders[no] = {"code": body["stk_cd"], "side": "buy" if api == "kt10000" else "sell", "qty": int(body["ord_qty"]),
                               "price": int(body["ord_uv"] or 0), "fills": [], "cancelled": 0}
        if mode:
            raise httpx.ReadTimeout("timeout", request=request)
        side = "매수" if api == "kt10000" else "매도"
        return httpx.Response(200, json={"ord_no": no, "dmst_stex_tp": "KRX", "return_code": 0, "return_msg": f"{side}주문이 완료되었습니다."})

    def execute(self, no: str, qty: int, price: int) -> None:
        order = self.orders[no]
        order["fills"].append((qty, price))
        sign = 1 if order["side"] == "buy" else -1
        self.holdings[order["code"]] = self.holdings.get(order["code"], 0) + sign * qty
        self.cash -= sign * qty * price

    def _remaining(self, order: dict) -> int:
        return order["qty"] - sum(q for q, _ in order["fills"]) - order["cancelled"]

    def kt10003(self, body: dict) -> dict:
        order = self.orders[body["orig_ord_no"]]
        qty = int(body["cncl_qty"])
        order["cancelled"] += qty
        self.seq += 1
        return {"ord_no": f"{self.seq:07d}", "base_orig_ord_no": body["orig_ord_no"], "cncl_qty": f"{qty:012d}", **OK}

    def ka10075(self, body: dict) -> dict:
        rows = [{"ord_no": no, "stk_cd": o["code"], "stk_nm": f"종목{o['code']}", "ord_stt": "접수", "ord_qty": str(o["qty"]),
                 "ord_pric": str(o["price"]), "oso_qty": str(self._remaining(o)), "cntr_qty": str(sum(q for q, _ in o["fills"])),
                 "io_tp_nm": "+매수" if o["side"] == "buy" else "-매도", "trde_tp": "보통", "tm": "090105", "orig_ord_no": "0000000"}
                for no, o in self.orders.items() if self._remaining(o) > 0]
        return {"oso": rows, **OK}

    def ka10076(self, body: dict) -> dict:
        # 체결마다 한 줄. 실행기는 주문번호별로 더해서 쓰므로 주문마다 한 줄로 와도 같다
        rows = [{"ord_no": no, "stk_cd": o["code"], "stk_nm": f"종목{o['code']}", "io_tp_nm": "+매수" if o["side"] == "buy" else "-매도",
                 "ord_pric": str(o["price"]), "ord_qty": str(o["qty"]), "cntr_pric": str(price), "cntr_qty": str(qty),
                 "oso_qty": str(self._remaining(o)), "tdy_trde_cmsn": "0", "tdy_trde_tax": "0", "ord_stt": "체결", "trde_tp": "보통",
                 "orig_ord_no": "0000000", "ord_tm": "093015", "stex_tp": "1"}
                for no, o in self.orders.items() for qty, price in o["fills"]]
        return {"cntr": rows, **OK}

    def kt00018(self, body: dict) -> dict:
        rows = [{"stk_cd": f"A{code}", "stk_nm": f"종목{code}", "rmnd_qty": f"{qty:015d}", "trde_able_qty": f"{qty:015d}",
                 "pur_pric": "000000000010000", "cur_prc": "000000010000"} for code, qty in self.holdings.items() if qty > 0]
        return {"acnt_evlt_remn_indv_tot": rows, "prsm_dpst_aset_amt": f"{self.cash:015d}", **OK}

    def kt00001(self, body: dict) -> dict:
        return {"entr": f"{self.cash:015d}", "ord_alow_amt": f"{self.cash:015d}", **OK}

    def ka10007(self, body: dict) -> dict:
        price = str(self.prices.get(body["stk_cd"], 0))
        return {"cur_prc": price, "pred_close_pric": price, "open_pric": price, "high_pric": price, "low_pric": price, "trde_qty": "1", **OK}

    def sent(self) -> list[dict]:
        return [b for api, b in self.calls if api in ("kt10000", "kt10001")]

    def number_for(self, code: str) -> str:
        return next(no for no, o in self.orders.items() if o["code"] == code)


async def _no_sleep(_: float) -> None:
    return None


def make_broker(server: FakeKiwoom) -> KiwoomBroker:
    http = httpx.AsyncClient(transport=httpx.MockTransport(server.handle), base_url=BASE_URL["mock"])
    limiter = RateLimiter("mock", clock=lambda: 0.0, sleep=_no_sleep)
    return KiwoomBroker(KiwoomClient("mock", "app-key", "secret-key", http=http, limiter=limiter, sleep=_no_sleep,
                                     now=lambda: kst(2026, 11, 16, 8, 0)))


@pytest.fixture
def server() -> FakeKiwoom:
    return FakeKiwoom()


@pytest.fixture
def svc(server, monkeypatch) -> EngineService:
    config = Settings(_env_file=None, AP_DATA_PROVIDER="sample", KIWOOM_MOCK_APP_KEY="k", KIWOOM_MOCK_SECRET_KEY="s")
    broker = make_broker(server)
    service = EngineService(config, make_session_factory(make_engine(None)), provider=SampleProvider(end=END),
                            broker_factory=lambda env: broker)
    service.kv.save_settings(EngineSettings(env="mock", state="running", decider="rules", sim_initial_cash=START_CASH))
    with service.sf() as s, s.begin():
        repo.reset_env(s, "mock", START_CASH)
    service.kv.set(LINKED_KEY.format(env="mock"), "2026-11-13T20:00:00+09:00")  # 계좌 연결은 따로 시험한다
    monkeypatch.setattr(clock, "now_kst", lambda: kst(2026, 11, 16, 8, 0))
    return service


def at(monkeypatch, svc: EngineService, hour: int, minute: int, quotes: dict[str, tuple[int, int]] | None = None) -> datetime:
    """시각을 맞춘다. quotes: {종목: (현재가, 시가)}를 주면 그 시각에 받은 현재가로 둔다."""
    stamp = kst(DAY.year, DAY.month, DAY.day, hour, minute)
    monkeypatch.setattr(clock, "now_kst", lambda: stamp)
    if quotes is not None:
        svc.quotes = {c: Quote(c, price=p, prev_close=o, open=o, high=max(p, o), low=min(p, o), volume=1) for c, (p, o) in quotes.items()}
        svc.quotes_at = stamp
    return stamp


def plan(svc: EngineService, code: str, side: str = "buy", qty: int = 10, status: str = "approved", **fields) -> str:
    intent = Intent(id=f"t-{code}-{side}", chain_id=f"261113-{code}", created_on=date(2026, 11, 13), trade_date=DAY, code=code,
                    name=f"종목{code}", side=side, qty=qty, status=status, technique="turtle", **fields)  # type: ignore[arg-type]
    with svc.sf() as s, s.begin():
        repo.upsert_intent(s, "mock", intent)
    return intent.id


def hold(svc: EngineService, code: str, qty: int, avg: float = 10_000.0, stop: int = 9_000, **fields) -> None:
    with svc.sf() as s, s.begin():
        portfolio = repo.load_portfolio(s, "mock", START_CASH)
        portfolio.positions[code] = Position(code, f"종목{code}", qty, avg, date(2026, 11, 12), "turtle", stop, avg - stop,
                                             chain_id=f"261112-{code}", **fields)
        repo.save_portfolio(s, "mock", portfolio, START_CASH)


def intent(svc: EngineService, intent_id: str) -> tuple[str, dict]:
    with svc.sf() as s:
        row = s.get(IntentRow, intent_id)
        return row.status, json.loads(row.body)


def portfolio(svc: EngineService):
    with svc.sf() as s:
        return repo.load_portfolio(s, "mock", START_CASH)


def ledger(svc: EngineService, kind: str | None = None) -> list[str]:
    return [r.summary for r in svc.ledger.rows(env="mock") if kind is None or r.kind == kind]


# ── 장 시작 주문과 체결 반영 ──────────────────────────────────────────────────

async def test_morning_orders_follow_the_plan_and_fills_reach_the_ledger(svc, server, monkeypatch):
    hold(svc, "000001", qty=5)
    sell = plan(svc, "000001", side="sell", qty=5, source="rule_exit")
    opening = plan(svc, "000002", entry_type="open", est_price=20_000, chase_limit=20_480, stop=18_000)
    limit = plan(svc, "000003", entry_type="limit", trigger=15_020, stop=14_000)

    await svc.broker_tick(at(monkeypatch, svc, 8, 55))  # 장 시작 전에는 내지 않는다
    assert server.sent() == []

    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    assert server.sent() == [
        {"dmst_stex_tp": "KRX", "stk_cd": "000001", "ord_qty": "5", "ord_uv": "", "trde_tp": "3", "cond_uv": ""},  # 시장가 매도
        {"dmst_stex_tp": "KRX", "stk_cd": "000002", "ord_qty": "10", "ord_uv": "20450", "trde_tp": "0", "cond_uv": ""},  # 추격 한도를 호가단위로 내림
        {"dmst_stex_tp": "KRX", "stk_cd": "000003", "ord_qty": "10", "ord_uv": "15020", "trde_tp": "0", "cond_uv": ""},
    ]
    assert intent(svc, sell)[1]["order_state"] == "live" and intent(svc, sell)[1]["order_no"] == server.number_for("000001")

    server.execute(server.number_for("000001"), 5, 10_500)
    server.execute(server.number_for("000002"), 4, 20_300)
    server.execute(server.number_for("000002"), 6, 20_350)
    result = await svc.broker_tick(at(monkeypatch, svc, 9, 2))
    assert [(f.side, f.qty, f.price, f.reason) for f in result.fills] == [("sell", 5, 10_500, "rule_exit"), ("buy", 10, 20_330, "entry_open")]

    book = portfolio(svc)
    assert "000001" not in book.positions
    pos = book.positions["000002"]
    assert (pos.qty, pos.stop, pos.opened_on) == (10, 18_000, DAY)
    assert pos.avg_price == pytest.approx((203_300 + 30) / 10)  # 수수료 포함 취득 단가
    assert book.cash == START_CASH + 52_500 - 8 - 105 - 203_300 - 30  # 수수료 0.015%·세금 0.2%
    with svc.sf() as s:
        trades = list(s.execute(select(TradeRow).order_by(TradeRow.id)).scalars())
    assert [(t.code, t.broker_order_id) for t in trades] == [("000001", server.number_for("000001")), ("000002", server.number_for("000002"))]
    assert intent(svc, sell)[0] == intent(svc, opening)[0] == "filled"
    assert intent(svc, limit)[0] == "approved" and intent(svc, limit)[1]["order_state"] == "live"
    assert any(s.startswith("시가 매수 · 20,330원") for s in ledger(svc, "fill_buy"))
    assert any(s.startswith("청산 규칙 매도 · 10,500원 · 손익 +2,387원") for s in ledger(svc, "fill_sell"))

    await svc.broker_tick(at(monkeypatch, svc, 9, 3))  # 같은 체결을 두 번 적지 않고, 주문도 다시 내지 않는다
    assert len(server.sent()) == 3
    with svc.sf() as s:
        assert len(list(s.execute(select(TradeRow)).scalars())) == 2


async def test_deadline_cancels_the_unfilled_rest_and_closes_every_plan(svc, server, monkeypatch):
    limit = plan(svc, "000003", entry_type="limit", trigger=15_020, stop=14_000)
    waiting = plan(svc, "000004", status="pending_approval", entry_type="open", est_price=10_000)
    never = plan(svc, "000005", entry_type="trigger", trigger=50_000, stop=47_000, checked_hours=[10, 11])
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    server.execute(server.number_for("000003"), 4, 15_020)

    result = await svc.broker_tick(at(monkeypatch, svc, 15, 21))
    assert [(f.qty, f.price) for f in result.fills] == [(4, 15_020)]
    assert server.calls[-1] == ("kt10003", {"dmst_stex_tp": "KRX", "orig_ord_no": server.number_for("000003"), "stk_cd": "000003", "cncl_qty": "6"})
    status, body = intent(svc, limit)
    assert status == "filled" and body["order_state"] == "done" and body["note"] == "4/10주 체결, 나머지는 기한(15:20)이 지나 취소"
    assert portfolio(svc).positions["000003"].qty == 4
    assert intent(svc, waiting)[0] == "expired"
    status, body = intent(svc, never)
    assert status == "skipped" and "정각 확인(10·11시)에서 기준가 위인 적이 없었습니다" in body["note"]
    assert any("미체결 6주 취소" in s for s in ledger(svc, "broker"))


# ── 돌파형: 정각 확인 15분 뒤 ─────────────────────────────────────────────────

async def test_breakouts_buy_fifteen_minutes_after_the_hourly_confirmation(svc, server, monkeypatch):
    trigger = plan(svc, "000006", entry_type="trigger", qty=3, trigger=50_000, chase_limit=51_000, stop=47_000)
    vb = plan(svc, "000007", entry_type="vb", qty=2, vb_k=0.5, vb_range=2_000.0)
    quotes = {"000006": (50_300, 49_500), "000007": (50_600, 49_500)}  # 변동성 돌파 기준가 = 49,500 + 0.5 × 2,000

    await svc.broker_tick(at(monkeypatch, svc, 9, 30, quotes))  # 9시대는 확인하지 않는다
    assert svc.watch_breakouts() == 0

    await svc.broker_tick(at(monkeypatch, svc, 10, 1, quotes))
    assert svc.watch_breakouts() == 2
    assert intent(svc, vb)[1]["stop"] == 48_500  # 그날 시가로 정한 손절가를 적어 둔다
    await svc.broker_tick(at(monkeypatch, svc, 10, 6, quotes))
    assert server.sent() == []  # 아직 15분이 안 됐다

    await svc.broker_tick(at(monkeypatch, svc, 10, 16, {"000006": (50_600, 49_500), "000007": (50_900, 49_500)}))
    assert [(b["stk_cd"], b["ord_qty"], b["ord_uv"], b["trde_tp"]) for b in server.sent()] == [
        ("000006", "3", "51000", "0"),  # 50,600 × 1.01을 호가단위로 올리면 51,200이지만 추격 한도를 넘지 않는다
        ("000007", "2", "51500", "0"),
    ]
    server.execute(server.number_for("000007"), 2, 50_900)
    await svc.broker_tick(at(monkeypatch, svc, 10, 17))
    assert portfolio(svc).positions["000007"].stop == 48_500
    assert any("10:01 정각 확인 15분 뒤" in s for s in ledger(svc, "fill_buy"))
    assert intent(svc, trigger)[1]["order_state"] == "live"


async def test_breakout_is_not_bought_if_the_price_fell_to_the_stop(svc, server, monkeypatch):
    trigger = plan(svc, "000006", entry_type="trigger", qty=3, trigger=50_000, stop=47_000)
    await svc.broker_tick(at(monkeypatch, svc, 10, 1, {"000006": (50_300, 49_500)}))
    svc.watch_breakouts()
    await svc.broker_tick(at(monkeypatch, svc, 10, 16, {"000006": (46_900, 49_500)}))
    assert server.sent() == []
    assert intent(svc, trigger)[0] == "skipped"


# ── 보호 청산 ─────────────────────────────────────────────────────────────────

async def test_stop_loss_sells_at_market_once(svc, server, monkeypatch):
    hold(svc, "000008", qty=7, avg=10_000.0, stop=9_500)
    await svc.broker_tick(at(monkeypatch, svc, 11, 0, {"000008": (9_480, 9_900)}))
    assert server.sent() == [{"dmst_stex_tp": "KRX", "stk_cd": "000008", "ord_qty": "7", "ord_uv": "", "trde_tp": "3", "cond_uv": ""}]
    status, body = intent(svc, "mock-261116-000008-p")
    assert (status, body["source"], body["exit_kind"]) == ("approved", "protective", "stop")

    await svc.broker_tick(at(monkeypatch, svc, 11, 1, {"000008": (9_400, 9_900)}))
    assert len(server.sent()) == 1  # 같은 날 두 번 내지 않는다

    server.execute(server.number_for("000008"), 7, 9_470)
    await svc.broker_tick(at(monkeypatch, svc, 11, 2))
    assert "000008" not in portfolio(svc).positions
    assert any(s.startswith("손절 · 9,470원 · 손익 -") for s in ledger(svc, "protective"))


async def test_next_open_exit_goes_out_at_nine_without_a_quote(svc, server, monkeypatch):
    hold(svc, "000009", qty=4, exit_on_next_open=True)
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    assert [(b["stk_cd"], b["trde_tp"]) for b in server.sent()] == [("000009", "3")]
    assert intent(svc, "mock-261116-000009-p")[1]["exit_kind"] == "next_open_exit"


# ── 애매한 응답·거부·정지 ─────────────────────────────────────────────────────

async def test_ambiguous_order_is_not_resent_at_once_and_is_found_by_lookup(svc, server, monkeypatch):
    hold(svc, "000010", qty=3)
    sell = plan(svc, "000010", side="sell", qty=3, source="committee")
    server.timeout = "accepted"
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    assert intent(svc, sell)[1]["order_state"] == "unknown"
    assert any("들어갔는지 2분 동안 확인합니다" in s for s in ledger(svc, "error"))

    await svc.broker_tick(at(monkeypatch, svc, 9, 2))
    status, body = intent(svc, sell)
    assert (body["order_state"], body["order_no"]) == ("live", server.number_for("000010"))
    assert len(server.sent()) == 1


async def test_lost_order_is_sent_once_more_after_the_lookups_then_given_up(svc, server, monkeypatch):
    buy = plan(svc, "000011", entry_type="limit", trigger=10_000, stop=9_000)
    server.timeout = "lost"
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    await svc.broker_tick(at(monkeypatch, svc, 9, 2))
    assert intent(svc, buy)[1]["order_state"] == "unknown"  # 아직 기다린다
    server.timeout = "lost"  # 다시 보낸 주문도 사라진다
    await svc.broker_tick(at(monkeypatch, svc, 9, 4))
    assert len(server.sent()) == 2 and intent(svc, buy)[1]["resends"] == 1
    assert any("한 번 다시 보냅니다" in s for s in ledger(svc, "broker"))
    await svc.broker_tick(at(monkeypatch, svc, 9, 7))
    status, body = intent(svc, buy)
    assert (status, body["order_state"]) == ("skipped", "done") and "더 보내지 않습니다" in body["note"]
    assert len(server.sent()) == 2


async def test_a_kiwoom_glitch_is_looked_up_then_the_order_goes_out_once_more(svc, server, monkeypatch):
    buy = plan(svc, "000016", entry_type="limit", trigger=10_000, stop=9_000)
    server.reject = "[2000](-994:fail to sendReceive:WINGSJ)"  # 12/11 모의투자에서 받은 응답
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    status, body = intent(svc, buy)
    assert (status, body["order_state"]) == ("approved", "unknown")
    await svc.broker_tick(at(monkeypatch, svc, 9, 4))
    status, body = intent(svc, buy)
    assert (body["order_state"], body["order_no"], body["resends"]) == ("live", server.number_for("000016"), 1)
    assert len(server.sent()) == 2


async def test_a_lost_order_is_not_resent_after_the_deadline(svc, server, monkeypatch):
    buy = plan(svc, "000017", entry_type="limit", trigger=10_000, stop=9_000)
    with svc.sf() as s, s.begin():
        repo.update_intent_body(s, s.get(IntentRow, buy), order_state="unknown", sent_at="2026-11-16T15:17:00+09:00", order_price=10_000)
    await svc.broker_tick(at(monkeypatch, svc, 15, 21))
    status, body = intent(svc, buy)
    assert (status, body["order_state"]) == ("skipped", "done") and "기한이 지나" in body["note"]
    assert server.sent() == []


async def test_order_left_in_sending_by_a_crash_is_looked_up_not_resent(svc, server, monkeypatch):
    buy = plan(svc, "000012", entry_type="limit", trigger=10_000, stop=9_000)
    with svc.sf() as s, s.begin():  # 보내는 중에 서버가 꺼졌다: 'sending'만 남았다
        repo.update_intent_body(s, s.get(IntentRow, buy), order_state="sending", sent_at="2026-11-16T09:01:00+09:00", order_price=10_000)
    server.orders["0000999"] = {"code": "000012", "side": "buy", "qty": 10, "price": 10_000, "fills": [], "cancelled": 0}
    await svc.broker_tick(at(monkeypatch, svc, 9, 2))
    assert intent(svc, buy)[1]["order_no"] == "0000999"
    assert server.sent() == []


async def test_rejected_orders_are_skipped_with_the_brokers_reason(svc, server, monkeypatch):
    hold(svc, "000013", qty=2)
    sell = plan(svc, "000013", side="sell", qty=2, source="committee")
    server.reject = "[2000](RC4058:모의투자 장종료)"
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    status, body = intent(svc, sell)
    assert status == "skipped" and "키움 앱에서 직접 파세요" in body["note"] and body["note"].endswith("[2000](RC4058:모의투자 장종료)")
    assert body["note"] in ledger(svc, "error")  # 못 판 것은 오류로 남긴다


async def test_paused_engine_still_sells_but_does_not_buy(svc, server, monkeypatch):
    hold(svc, "000014", qty=2)
    plan(svc, "000014", side="sell", qty=2, source="committee")
    buy = plan(svc, "000015", entry_type="open", est_price=10_000, stop=9_000)
    svc.pause()
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    assert [b["stk_cd"] for b in server.sent()] == ["000014"]
    assert intent(svc, buy)[0] == "cancelled"


async def test_buys_never_spend_more_than_the_ledger_cash(svc, server, monkeypatch):
    plan(svc, "000016", entry_type="limit", qty=100, trigger=8_000, stop=7_000)  # 80만원
    second = plan(svc, "000017", entry_type="limit", qty=100, trigger=5_000, stop=4_500)  # 남은 약 20만원으로는 39주
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    assert [(b["stk_cd"], b["ord_qty"]) for b in server.sent()] == [("000016", "100"), ("000017", "39")]
    with svc.sf() as s:
        assert s.get(IntentRow, second).qty == 39  # 장부 수량도 실제로 낸 수량으로 줄인다


async def test_stop_cancels_live_orders_at_the_broker_but_keeps_protective_sells(svc, server, monkeypatch):
    buy = plan(svc, "000018", entry_type="limit", trigger=10_000, stop=9_000)
    hold(svc, "000019", qty=3, stop=9_500)
    await svc.broker_tick(at(monkeypatch, svc, 9, 1, {"000019": (9_400, 9_900)}))
    assert len(server.sent()) == 2

    svc.stop()
    assert intent(svc, "mock-261116-000019-p")[0] == "approved"  # 보호 청산은 정지해도 그대로
    await svc.broker_tick(at(monkeypatch, svc, 9, 2))
    assert server.calls[-1] == ("kt10003", {"dmst_stex_tp": "KRX", "orig_ord_no": server.number_for("000018"), "stk_cd": "000018", "cncl_qty": "10"})
    status, body = intent(svc, buy)
    assert (status, body["order_state"]) == ("cancelled", "done")
    assert any("엔진 정지로" in s for s in ledger(svc, "broker"))


# ── 계좌 연결·환경 전환 ───────────────────────────────────────────────────────

async def test_first_tick_links_the_mock_account_capped_by_the_start_cash(svc, server, monkeypatch):
    svc.kv.set(LINKED_KEY.format(env="mock"), None)
    server.holdings["005930"] = 3
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    with svc.sf() as s:
        account = s.get(AccountRow, "mock")
        assert (account.cash, account.initial_cash) == (START_CASH, START_CASH)
    linked = ledger(svc, "broker")[0]
    assert "주문할 수 있는 돈 50,000,000원 가운데 1,000,000원으로 시작합니다" in linked and "앱 밖에서 산 1종목은 건드리지 않습니다" in linked


async def test_money_taken_out_on_a_losing_day_does_not_blow_up_the_loss(svc):
    """−1%인 날 낮에 70%를 빼면 하루 손실이 −3.3%로 읽혀 매수가 막혔다."""
    with svc.sf() as s, s.begin():
        repo.save_equity(s, "mock", date(2026, 11, 13), START_CASH, START_CASH, 0.0, None)
        repo.get_account(s, "mock", START_CASH).cash = 990_000
    await svc.record_deposit(-700_000)
    with svc.sf() as s:
        assert 290_000 / repo.equity_history(s, "mock")[-1][1] - 1 == pytest.approx(-0.01)


async def test_a_deposit_must_already_be_at_the_broker(svc, server, monkeypatch):
    server.cash = START_CASH + 100_000  # 15만 원을 넣었다고 적지만 증권사에는 10만 원만 더 있다
    with pytest.raises(EngineError, match="주문가능금액"):
        await svc.record_deposit(150_000)
    assert portfolio(svc).cash == START_CASH and svc.deposits()["items"] == []
    server.cash = START_CASH + 150_000
    await svc.record_deposit(150_000, "적립")
    assert portfolio(svc).cash == START_CASH + 150_000
    assert ledger(svc, "deposit")[0].startswith("150,000원을 장부 현금에 더했습니다")
    assert not await (await svc.broker_runner()).reconcile()  # 장부와 증권사가 맞는다
    # 계좌를 다시 연결하면 주문가능금액으로 장부를 새로 열고, 그 전 입금 기록은 지운다
    svc.kv.set(LINKED_KEY.format(env="mock"), None)
    with pytest.raises(EngineError, match="연결되지 않았습니다"):
        await svc.record_deposit(150_000)
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    assert svc.deposits()["items"] == []


def _new_key(svc: EngineService, app_key: str) -> bool:
    """설정 화면에서 키를 바꿔 저장한 것처럼: 서비스에 알리고 config도 새 키로 바꾼다(factory.apply_broker_keys)."""
    previous = svc.config.kiwoom_keys("mock")[0]
    svc.config.kiwoom_mock_app_key = SecretStr(app_key)
    return svc.note_broker_key("mock", app_key, previous)


async def test_keys_for_another_account_reopen_the_ledger_with_its_cash(svc, server, monkeypatch):
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))  # 지문을 남기기 전에 연 장부: 이 틱이 지금 키를 연결 때의 키로 적는다
    assert svc.kv.get(LINK_KEY_FP.format(env="mock")) == key_fingerprint("k")
    assert not _new_key(svc, "k") and not svc.broker_link("mock")["relink_pending"]  # 같은 키를 다시 넣으면 그대로
    with svc.sf() as s, s.begin():
        repo.add_deposit(s, "mock", 100_000)
    assert _new_key(svc, "new-account-key") and svc.broker_link("mock")["relink_pending"]
    assert "다음 장 시작 때 새 계좌의 주문가능금액으로" in ledger(svc, "broker")[0]
    server.cash = 600_000  # 새 계좌에는 60만 원이 있다
    await svc.broker_tick(at(monkeypatch, svc, 9, 2))
    with svc.sf() as s:
        account = s.get(AccountRow, "mock")
        assert (account.cash, account.initial_cash) == (600_000, 600_000)
    assert svc.deposits()["items"] == [] and not svc.broker_link("mock")["relink_pending"]
    assert ledger(svc, "broker")[0].startswith("키움 키가 바뀌어 새 계좌로 장부를 다시 열었습니다: 키움에서 주문할 수 있는 돈 600,000원")
    assert svc.kv.get(LINK_KEY_FP.format(env="mock")) == key_fingerprint("new-account-key")


async def test_reopening_keeps_a_ledger_that_holds_stocks_and_waits_for_open_orders(svc, server, monkeypatch):
    plan(svc, "000002", qty=3, order_state="live", order_no="0000900")
    assert _new_key(svc, "reissued-key")
    runner = await svc.broker_runner()
    await runner._link_account(svc.settings())
    assert svc.broker_link("mock")["relink_pending"] and portfolio(svc).cash == START_CASH  # 걸린 주문이 끝날 때까지 기다린다
    with svc.sf() as s, s.begin():
        s.get(IntentRow, "t-000002-buy").status = "expired"
        repo.update_intent_body(s, s.get(IntentRow, "t-000002-buy"), order_state="done")
    hold(svc, "000001", qty=5)
    await runner._link_account(svc.settings())
    assert "000001" in portfolio(svc).positions and portfolio(svc).cash == START_CASH  # 보유가 있으면 장부를 지우지 않는다
    assert not svc.broker_link("mock")["relink_pending"]
    assert "보유 종목 1개가 있어 장부를 그대로 둡니다" in ledger(svc, "broker")[0]


def test_going_back_to_the_linked_key_cancels_the_reopen(svc):
    assert _new_key(svc, "other-key")
    assert not _new_key(svc, "k") and not svc.broker_link("mock")["relink_pending"]
    assert "다시 열기를 취소했습니다" in ledger(svc, "broker")[0]


def test_runner_opens_for_mock_and_live_and_live_needs_every_gate(svc):
    assert svc.runner_available("mock") and svc.runner_available("live") and not svc.runner_available("sim")
    svc.switch_env("sim")
    assert svc.switch_env("mock").env == "mock"
    with pytest.raises(EngineError, match="앱키"):
        svc.switch_env("live", svc.LIVE_CONFIRM_PHRASE)
    svc.config.kiwoom_live_app_key, svc.config.kiwoom_live_secret_key = SecretStr("lk"), SecretStr("ls")
    with pytest.raises(EngineError, match="ALLOW_LIVE_TRADING"):
        svc.switch_env("live", svc.LIVE_CONFIRM_PHRASE)
    svc.config.allow_live_trading = True
    with pytest.raises(EngineError, match="확인 문구"):
        svc.switch_env("live", "실전")
    st = svc.switch_env("live", svc.LIVE_CONFIRM_PHRASE)
    assert (st.env, st.state, st.automation_level) == ("live", "stopped", 1)  # 실전은 정지·모두 승인부터 시작한다


def test_the_paper_account_gets_its_own_automation_level_back(svc):
    """2026-12-15 서버: 모의투자에 다녀오자 가상 계좌가 '모두 승인'으로 바뀌어, 승인하지 않은 매수가 계속 만료됐다."""
    svc.switch_env("sim")
    svc.update_settings({"automation_level": 3})
    assert svc.switch_env("mock").automation_level == 1  # 주문이 나가는 환경은 승인부터 다시 시작한다
    st = svc.switch_env("sim")
    assert (st.automation_level, st.resume_check_required) == (3, False)


async def test_cannot_leave_mock_while_an_order_is_open(svc, server, monkeypatch):
    plan(svc, "000020", entry_type="limit", trigger=10_000, stop=9_000)
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    with pytest.raises(EngineError, match="끝나지 않은 주문"):
        svc.switch_env("sim")


def test_fill_totals_add_up_rows_per_order_with_or_without_leading_zeros():
    from app.broker.base import BrokerFill

    rows = [BrokerFill("0000139", "005930", "", "buy", 3, 70_000), BrokerFill("139", "005930", "", "buy", 1, 70_100),
            BrokerFill("0000140", "000660", "", "sell", 2, 100_000)]
    assert fill_totals(rows) == {"139": (4, 280_100), "140": (2, 200_000)}


# ── 장 마감 처리·스케줄러 ─────────────────────────────────────────────────────

@pytest.fixture
def with_market(svc, monkeypatch):
    """샘플 일봉 6종목으로 시장을 만든 서비스. 마지막 거래일은 END(2026-11-13)."""
    from app.data.universe import load_universe

    stocks = load_universe()[:6]
    monkeypatch.setattr(service_module, "load_universe", lambda: stocks)
    monkeypatch.setattr(service_module, "universe_map", lambda: {s.code: s for s in stocks})
    monkeypatch.setattr(service_module, "ETFS", ())
    return svc, stocks


async def test_close_day_finishes_orders_records_equity_reconciles_and_plans_tomorrow(with_market, server, monkeypatch):
    svc, stocks = with_market
    await svc.refresh_data()
    code = stocks[0].code
    hold(svc, code, qty=5, avg=float(svc.market.stocks[code].close[-1]), stop=1)
    late = Intent(id="t-late", chain_id="x", created_on=date(2026, 11, 12), trade_date=END, code=stocks[1].code, name="늦은 주문",
                  side="buy", qty=1, entry_type="limit", trigger=1_000, order_state="live", order_no="0000500", order_price=1_000)
    with svc.sf() as s, s.begin():
        repo.upsert_intent(s, "mock", late)
    monkeypatch.setattr(clock, "now_kst", lambda: kst(2026, 11, 13, 15, 50))

    summary = await svc.close_broker_day(END)
    assert summary["mismatches"] == [f"종목{code} 장부 5주 · 증권사 0주"]  # 가짜 증권사에는 이 종목이 없다
    with svc.sf() as s:
        assert s.get(AccountRow, "mock").sim_day == END.isoformat()
        assert s.get(EquityRow, ("mock", END.isoformat())) is not None
        late_row = s.get(IntentRow, "t-late")
        assert late_row.status == "skipped" and "장이 끝나" in json.loads(late_row.body)["note"]
    assert svc.settings().resume_check_required  # 불일치면 다음 주문부터 승인을 받는다
    assert any("키움 잔고와 장부가 맞는지 확인이 필요합니다" in s for s in ledger(svc, "error"))
    assert any("장후 심의" in s for s in ledger(svc, "cycle"))
    assert (await svc.close_broker_day(END))["fills"] == 0  # 같은 날을 두 번 처리하지 않는다
    assert sum(1 for s in ledger(svc, "cycle") if "장후 심의" in s) == 1


async def test_scheduler_runs_the_runner_in_market_hours_and_closes_the_day_after(svc, monkeypatch):
    calls: list[str] = []

    async def tick(now):
        calls.append(f"tick {now:%H:%M}")

    async def close(day):
        calls.append(f"close {day}")

    async def refresh():
        return None

    monkeypatch.setattr(svc, "broker_tick", tick)
    monkeypatch.setattr(svc, "close_broker_day", close)
    monkeypatch.setattr(svc, "refresh_data", refresh)
    monkeypatch.setattr(svc, "missing_bars", lambda day: "")
    svc.market = SimpleNamespace(last_day=lambda: DAY)  # type: ignore[assignment]
    scheduler = Scheduler(svc)
    await scheduler.tick(kst(2026, 11, 16, 8, 30))
    await scheduler.tick(kst(2026, 11, 16, 10, 0))
    await scheduler.tick(kst(2026, 11, 16, 15, 25))
    await scheduler.tick(kst(2026, 11, 16, 15, 50))
    assert calls == ["tick 10:00", "tick 15:25", "close 2026-11-16"]


# ── 손절·손실 한도가 놓치지 않는지 ─────────────────────────────────────────────

async def test_held_stocks_are_asked_again_when_the_quotes_are_stale(svc, server, monkeypatch):
    hold(svc, "000001", qty=5)  # 손절가 9,000원
    at(monkeypatch, svc, 10, 0, {"000001": (9_500, 9_500)})
    server.prices["000001"] = 8_900
    await svc.broker_tick(at(monkeypatch, svc, 10, 14))  # 14분 전 값은 그대로 쓴다
    assert server.sent() == []
    await svc.broker_tick(at(monkeypatch, svc, 10, 16))
    assert [(o["stk_cd"], o["ord_qty"], o["trde_tp"]) for o in server.sent()] == [("000001", "5", "3")]


async def test_a_split_does_not_fire_a_false_stop_and_the_ledger_follows_after_close(with_market, server, monkeypatch):
    svc, stocks = with_market
    await svc.refresh_data()
    code, last = stocks[0].code, int(svc.market.stocks[stocks[0].code].close[-1])
    hold(svc, code, qty=5, avg=float(last), stop=int(last * 0.93))
    after = last // 5  # 5:1 분할: 거래소 기준가가 전날 종가의 1/5이다
    await svc.broker_tick(at(monkeypatch, svc, 9, 1, {code: (after, after)}))
    await svc.broker_tick(at(monkeypatch, svc, 9, 2))
    assert server.sent() == []
    assert len([s for s in ledger(svc, "error") if "액면분할" in s]) == 1  # 하루 한 번만 알린다

    svc._rebase_positions({code: 0.2})
    pos = portfolio(svc).positions[code]
    assert pos.qty == 25 and pos.avg_price == pytest.approx(last * 0.2) and pos.stop == round(int(last * 0.93) * 0.2)
    assert portfolio(svc).cash == START_CASH


async def test_a_missed_bar_does_not_hold_back_a_stop_loss(with_market, server, monkeypatch):
    """월요일 봉을 받지 못한 채 화요일 장이 열렸다. 금요일 종가와 8% 다른 것은 분할이 아니라 이틀치 등락이다."""
    svc, stocks = with_market
    await svc.refresh_data()
    code, last = stocks[0].code, int(svc.market.stocks[stocks[0].code].close[-1])
    hold(svc, code, qty=5, avg=float(last), stop=int(last * 0.93))
    now = kst(2026, 11, 17, 10, 0)
    monkeypatch.setattr(clock, "now_kst", lambda: now)
    price, base = int(last * 0.90), int(last * 0.92)
    svc.quotes, svc.quotes_at = {code: Quote(code, price=price, prev_close=base, open=base, high=base, low=price, volume=1)}, now
    await svc.broker_tick(now)
    assert [o["stk_cd"] for o in server.sent()] == [code]


@pytest.mark.parametrize(("hour", "minute", "day"), [(10, 0, DAY), (15, 21, date(2026, 11, 17)), (15, 35, date(2026, 11, 17))])
async def test_selling_everything_after_the_deadline_waits_for_the_next_open(svc, server, monkeypatch, hour, minute, day):
    hold(svc, "000001", qty=5)
    with svc.sf() as s, s.begin():
        repo.get_account(s, "mock", START_CASH).sim_day = "2026-11-13"  # 오늘 장 마감 처리는 아직이다
    for wait in (0, 2):  # 두 번 눌러도 주문이 겹치지 않는다
        at(monkeypatch, svc, hour, minute + wait)
        assert svc.liquidate()["trade_date"] == day.isoformat()
        await svc.broker_tick(at(monkeypatch, svc, hour, minute + wait + 1))
    assert len(server.sent()) == (1 if day == DAY else 0)
    with svc.sf() as s:
        assert [(r.trade_date, r.status) for r in repo.intents_for(s, "mock")] == [(day.isoformat(), "approved")]


async def test_restarting_after_selling_everything_does_not_sell_the_same_stock_twice(with_market, server, monkeypatch):
    svc, stocks = with_market
    await svc.refresh_data()
    code = next(i.code for i in stocks if (c := svc.market.stocks[i.code].close)[-1] > c[-2])
    price = int(svc.market.stocks[code].close[-1])
    hold(svc, code, qty=5, avg=float(price), stop=1, exit_rule="close_above_prev_close")  # 그날 저녁 청산 규칙에도 걸린다
    server.holdings[code] = 5
    with svc.sf() as s, s.begin():
        repo.get_account(s, "mock", START_CASH).sim_day = svc.market.calendar[-2].isoformat()
    monkeypatch.setattr(clock, "now_kst", lambda: kst(END.year, END.month, END.day, 15, 25))
    svc.liquidate()  # 주문 마감 뒤라 다음 거래일에 판다
    svc.start()
    await svc.close_broker_day(END)
    await svc.broker_tick(at(monkeypatch, svc, 9, 1, {code: (price, price)}))
    assert [(o["stk_cd"], o["ord_qty"]) for o in server.sent()] == [(code, "5")]


@pytest.mark.parametrize(("pressed", "sold"), [(("stop",), []), (("liquidate",), ["5"]), (("liquidate", "start"), ["5"])])
async def test_buttons_pressed_while_the_committee_is_thinking_are_obeyed(with_market, server, monkeypatch, pressed, sold):
    """AI의 답을 기다리는 몇 분 사이에 전량 매도를 누르면, 뒤늦게 저장된 청산 매도까지 두 번 나가 따로 산 주식도 팔렸다."""
    svc, stocks = with_market
    await svc.refresh_data()
    code = next(i.code for i in stocks if (c := svc.market.stocks[i.code].close)[-1] > c[-2])
    price = int(svc.market.stocks[code].close[-1])
    hold(svc, code, qty=5, avg=float(price), stop=1, exit_rule="close_above_prev_close")
    server.holdings[code] = 10  # 앱 밖에서 따로 산 5주가 더 있다
    with svc.sf() as s, s.begin():
        repo.get_account(s, "mock", START_CASH).sim_day = svc.market.calendar[-2].isoformat()
    monkeypatch.setattr(clock, "now_kst", lambda: kst(END.year, END.month, END.day, 15, 50))

    async def thinking(draft, st):
        for button in pressed:
            getattr(svc, button)()
        return service_module.rules_decisions(draft)

    svc.update_settings({"decider": "ai"})
    monkeypatch.setattr(svc, "_ai_decisions", thinking)
    await svc.close_broker_day(END)
    for minute in (1, 2):
        await svc.broker_tick(at(monkeypatch, svc, 9, minute, {code: (price, price)}))
    assert [o["ord_qty"] for o in server.sent()] == sold


async def test_selling_everything_in_the_last_minute_moves_to_the_next_open(svc, server, monkeypatch):
    """15:19:40에 누르면 그날도 다음 날도 팔리지 않았다."""
    hold(svc, "000001", qty=5)
    server.holdings["000001"] = 5
    at(monkeypatch, svc, 15, 19)
    assert svc.liquidate()["trade_date"] == DAY.isoformat()
    await svc.broker_tick(at(monkeypatch, svc, 15, 20))
    assert not server.sent() and "11월 17일" in ledger(svc, "skip")[0]
    tomorrow = kst(2026, 11, 17, 9, 1)
    monkeypatch.setattr(clock, "now_kst", lambda: tomorrow)
    await svc.broker_tick(tomorrow)
    assert [(o["stk_cd"], o["ord_qty"]) for o in server.sent()] == [("000001", "5")]


async def test_selling_everything_waits_out_a_day_the_server_was_off(with_market, server, monkeypatch):
    svc, stocks = with_market
    await svc.refresh_data()
    code = stocks[0].code
    hold(svc, code, qty=5, stop=1)
    server.holdings[code] = 5
    with svc.sf() as s, s.begin():
        repo.get_account(s, "mock", START_CASH).sim_day = svc.market.calendar[-2].isoformat()
    monkeypatch.setattr(clock, "now_kst", lambda: kst(END.year, END.month, END.day, 10, 0))
    assert svc.liquidate()["trade_date"] == END.isoformat()  # 누르자마자 서버가 꺼졌다
    at(monkeypatch, svc, 8, 0)
    await svc.close_broker_day(END)
    await svc.broker_tick(at(monkeypatch, svc, 9, 1))
    assert [(o["stk_cd"], o["ord_qty"]) for o in server.sent()] == [(code, "5")]


def test_two_environments_can_plan_the_same_stock_on_the_same_day(svc):
    kept = plan(svc, "069500")
    with svc.sf() as s, s.begin():
        repo.upsert_intent(s, "sim", Intent(id=kept, chain_id="c", created_on=date(2026, 11, 13), trade_date=DAY, code="069500", name="KODEX 200", side="buy", qty=1))
    with svc.sf() as s:
        assert [r.qty for r in repo.intents_for(s, "mock")] == [10] and [r.qty for r in repo.intents_for(s, "sim")] == [1]


async def test_buys_stop_during_the_day_once_the_daily_loss_limit_is_hit(with_market, server, monkeypatch):
    svc, stocks = with_market
    await svc.refresh_data()
    held, new = stocks[0].code, stocks[1].code
    last = int(svc.market.stocks[held].close[-1])
    hold(svc, held, qty=2_000_000 // last + 1, avg=float(last), stop=1)
    qty = portfolio(svc).positions[held].qty
    with svc.sf() as s, s.begin():
        repo.save_equity(s, "mock", END, START_CASH + qty * last, START_CASH, 0.5, None)
    price = int(svc.market.stocks[new].close[-1])
    buy = plan(svc, new, entry_type="open", est_price=price, stop=1, qty=1)
    await svc.broker_tick(at(monkeypatch, svc, 9, 1, {held: (int(last * 0.95), last), new: (price, price)}))
    assert server.sent() == []
    status, body = intent(svc, buy)
    assert status == "skipped" and "하루 한도" in body["note"]


async def test_breakout_orders_never_go_above_the_chase_limit(svc, server, monkeypatch):
    inside = plan(svc, "000001", entry_type="trigger", trigger=10_000, stop=9_000, chase_limit=10_100, qty=1)
    above = plan(svc, "000002", entry_type="trigger", trigger=10_000, stop=9_000, chase_limit=10_100, qty=1)
    at(monkeypatch, svc, 10, 0, {"000001": (10_050, 9_900), "000002": (10_050, 9_900)})
    assert svc.watch_breakouts() == 2
    await svc.broker_tick(at(monkeypatch, svc, 10, 16, {"000001": (10_080, 9_900), "000002": (10_150, 9_900)}))
    assert [(o["stk_cd"], o["ord_uv"]) for o in server.sent()] == [("000001", "10100")]  # 현재가 +1%가 아니라 추격 한도까지만
    assert intent(svc, inside)[0] == "approved" and intent(svc, above)[0] == "skipped"
    assert "추격 한도" in intent(svc, above)[1]["note"]


async def test_etf_orders_wait_for_market_makers_and_buys_wait_for_the_sells(svc, server, monkeypatch):
    hold(svc, "069500", qty=10)
    hold(svc, "360750", qty=10)
    out = plan(svc, "069500", side="sell", qty=10, source="rule_exit")
    trim = plan(svc, "360750", side="sell", qty=3, source="rule_exit", resize=True)
    buy = plan(svc, "379810", entry_type="open", est_price=20_000, stop=10_000, qty=2)
    with svc.sf() as s, s.begin():
        for intent_id in (out, trim, buy):
            repo.update_intent_body(s, s.get(IntentRow, intent_id), technique="etf_trend")
    quotes = {"069500": (10_000, 10_000), "360750": (10_000, 10_000), "379810": (20_000, 20_000)}
    await svc.broker_tick(at(monkeypatch, svc, 9, 1, quotes))
    assert server.sent() == []
    await svc.broker_tick(at(monkeypatch, svc, 9, 6))
    assert [(o["stk_cd"], o["ord_qty"]) for o in server.sent()] == [("069500", "10"), ("360750", "3")]  # 줄이는 매도는 정한 수량만
    await svc.broker_tick(at(monkeypatch, svc, 9, 10))
    assert len(server.sent()) == 2  # 매도가 끝나지 않아 매수는 기다린다
    server.execute(server.number_for("069500"), 10, 10_000)
    server.execute(server.number_for("360750"), 3, 10_000)
    await svc.broker_tick(at(monkeypatch, svc, 9, 11))
    assert [(o["stk_cd"], o["ord_qty"]) for o in server.sent()[2:]] == [("379810", "2")]
    assert portfolio(svc).positions["360750"].qty == 7


async def test_orders_wait_for_a_late_open(svc, server, monkeypatch):
    monkeypatch.setitem(clock.LATE_OPEN, DAY, time(10, 0))
    hold(svc, "000001", qty=5)
    hold(svc, "069500", qty=10)
    plan(svc, "000001", side="sell", qty=5, source="rule_exit")
    etf = plan(svc, "069500", side="sell", qty=10, source="rule_exit")
    with svc.sf() as s, s.begin():
        repo.update_intent_body(s, s.get(IntentRow, etf), technique="etf_trend")
    quotes = {"000001": (10_000, 10_000), "069500": (10_000, 10_000)}
    await svc.broker_tick(at(monkeypatch, svc, 9, 30, quotes))
    assert server.sent() == []
    await svc.broker_tick(at(monkeypatch, svc, 10, 0, quotes))
    assert [o["stk_cd"] for o in server.sent()] == ["000001"]  # ETF는 문을 열고 6분 뒤에 판다
    await svc.broker_tick(at(monkeypatch, svc, 10, 6, quotes))
    assert [o["stk_cd"] for o in server.sent()] == ["000001", "069500"]


async def test_reconcile_takes_a_small_fee_gap_from_the_ledger_and_only_mentions_extra_shares(svc, server, monkeypatch):
    at(monkeypatch, svc, 15, 45)
    hold(svc, "000001", qty=5)
    server.holdings["000001"] = 8  # 앱 밖에서 3주를 더 샀다
    with svc.sf() as s, s.begin():
        s.add(TradeRow(env="mock", day=DAY.isoformat(), code="000001", name="종목", side="buy", qty=5, price=100_000, fee=75, tax=0,
                       reason="entry_open", technique="turtle", chain_id="x"))
    runner = await svc.broker_runner()
    server.cash = START_CASH - 1_750  # 모의투자 수수료 0.35%
    assert await runner.reconcile() == []
    assert portfolio(svc).cash == START_CASH - 1_750
    assert any("더 많이 있는 종목" in s for s in ledger(svc, "broker"))
    server.cash -= 100_000  # 거래대금으로 설명되지 않는 차이는 문제로 알린다
    assert await runner.reconcile() == [f"현금 장부 {START_CASH - 1_750:,}원 · 주문가능금액 {START_CASH - 101_750:,}원"]
    assert portfolio(svc).cash == START_CASH - 1_750


async def test_closing_after_an_outage_fills_the_missed_days_and_ends_their_plans(with_market, server, monkeypatch):
    svc, stocks = with_market
    await svc.refresh_data()
    cal = svc.market.calendar
    code = stocks[0].code
    hold(svc, code, qty=1, avg=float(svc.market.stocks[code].close[-4]), stop=1)
    server.holdings[code] = 1
    with svc.sf() as s, s.begin():
        book = repo.load_portfolio(s, "mock", START_CASH)
        book.positions[code].opened_on = cal[-4]
        repo.save_portfolio(s, "mock", book, START_CASH)
        repo.get_account(s, "mock", START_CASH).sim_day = cal[-4].isoformat()
        for name, extra in {"unsent": {}, "sent": {"order_state": "live", "order_no": "0000500"}}.items():
            repo.upsert_intent(s, "mock", Intent(id=f"t-{name}", chain_id="x", created_on=cal[-4], trade_date=cal[-3], code=stocks[1].code,
                                                 name="밀린 주문", side="buy", qty=1, status="approved", **extra))
    monkeypatch.setattr(clock, "now_kst", lambda: kst(2026, 11, 14, 9, 0))  # 토요일에 서버가 돌아왔다
    result = await svc.close_broker_day(cal[-1])
    assert result["mismatches"] == []
    with svc.sf() as s:
        assert [d for d in s.execute(select(EquityRow.d).order_by(EquityRow.d)).scalars()] == [d.isoformat() for d in cal[-3:]]
        assert repo.get_account(s, "mock", START_CASH).sim_day == cal[-1].isoformat()
        assert repo.load_portfolio(s, "mock", START_CASH).positions[code].days_held == 3
    assert intent(svc, "t-unsent")[0] == intent(svc, "t-sent")[0] == "skipped"
    assert intent(svc, "t-sent")[1]["order_state"] == "done" and "대조하세요" in intent(svc, "t-sent")[1]["note"]
    assert svc.kv.get(LAST_CYCLE_KEY.format(env="mock"))["day"] == cal[-1].isoformat()  # 심의는 마지막 날만 한다
    assert sum(1 for s in ledger(svc, "cycle") if "장후 심의" in s) == 1


async def test_a_broken_broker_does_not_cost_tomorrows_plan(with_market, monkeypatch):
    svc, _ = with_market
    await svc.refresh_data()
    monkeypatch.setattr(clock, "now_kst", lambda: kst(2026, 11, 13, 15, 50))

    class Broken:
        env = "mock"

        def __getattr__(self, name):
            async def fail(*_a, **_k):
                raise ConnectionError("키움 응답 없음")
            return fail

    monkeypatch.setattr(svc, "_broker_factory", lambda env: Broken())
    result = await svc.close_broker_day(END)
    assert result["mismatches"] and svc.settings().resume_check_required
    assert svc.status()["resume_reason"]["kind"] == "mismatch"
    assert svc.kv.get(LAST_CYCLE_KEY.format(env="mock"))["day"] == END.isoformat()


# ── 키움 시세 ─────────────────────────────────────────────────────────────────

async def test_a_rejected_key_is_reported_and_not_tried_again_until_it_changes(monkeypatch):
    config = Settings(_env_file=None, KIWOOM_MOCK_APP_KEY="a", KIWOOM_MOCK_SECRET_KEY="b")
    provider = KiwoomProvider(config, SampleProvider(end=END))
    calls = []

    class Rejecting:
        async def quotes(self, codes):
            calls.append(codes)
            raise KiwoomAuthError("App Key와 Secret Key 검증에 실패했습니다", code=8001)

    async def rejecting():
        return Rejecting()

    monkeypatch.setattr(provider, "_current_broker", rejecting)
    for _ in range(2):
        with pytest.raises(KiwoomError):
            await provider.quotes(["005930"])
    assert len(calls) == 1 and "앱키·시크릿키가 맞는지" in provider.auth_error
    config.kiwoom_mock_app_key = SecretStr("c")
    assert provider.auth_error == ""
    with pytest.raises(KiwoomAuthError):
        await provider.quotes(["005930"])
    assert len(calls) == 2


async def test_a_rejected_order_key_is_reported_for_its_own_environment():
    """실전 키로 시세를 받는 동안 모의 키만 거부당하면, 시세만 봐서는 알 수 없다."""
    config = Settings(_env_file=None, KIWOOM_MOCK_APP_KEY="a", KIWOOM_MOCK_SECRET_KEY="b", KIWOOM_LIVE_APP_KEY="c", KIWOOM_LIVE_SECRET_KEY="d")
    provider = KiwoomProvider(config, SampleProvider(end=END))
    refuse = httpx.Response(200, json={"return_code": 3, "return_msg": "인증에 실패했습니다[8001:App Key와 Secret Key 검증에 실패했습니다]"})
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: refuse), base_url=BASE_URL["mock"])
    broker = KiwoomBroker(KiwoomClient("mock", "a", "b", http=http, limiter=RateLimiter("mock", clock=lambda: 0.0, sleep=_no_sleep), sleep=_no_sleep))
    provider._brokers["mock"] = (("mock", "a", "b"), broker)
    service = EngineService(config, make_session_factory(make_engine(None)), provider=provider)
    service.kv.save_settings(EngineSettings(env="mock", state="running", decider="rules"))
    assert service.broker_auth_error() == ""
    with pytest.raises(KiwoomAuthError):
        await broker.account()
    assert "앱키·시크릿키가 맞는지" in service.status()["broker"]["auth_error"]
    assert service.trading_health(kst(2026, 11, 16, 9, 0)) == "broker"
    service.kv.save_settings(EngineSettings(env="live", state="running", decider="rules"))
    assert service.broker_auth_error() == ""  # 실전 키는 거부당하지 않았다
    # 시세를 받는 실전 키만 거부됐다: 모의투자의 주문·잔고는 그대로 되므로 매매가 멈췄다고 알리지 않는다
    config.kiwoom_mock_app_key, provider._rejected = SecretStr("e"), (("live", "c", "d"), "시세 키 거부")
    service.kv.save_settings(EngineSettings(env="mock", state="running", decider="rules"))
    seen = service.status()["broker"]
    assert (seen["auth_error"], seen["quote_auth_error"]) == ("", "시세 키 거부") and service.trading_health(kst(2026, 11, 16, 9, 0)) != "broker"
    config.kiwoom_mock_app_key = SecretStr("a")
    service.kv.save_settings(EngineSettings(env="mock", state="running", decider="rules"))
    config.kiwoom_mock_app_key = SecretStr("e")
    assert service.broker_auth_error() == ""  # 새 키는 아직 물어보지 않았다


async def test_a_new_key_is_tried_at_once_and_a_finished_close_clears_the_old_error(svc, monkeypatch):
    ticks: list[datetime] = []
    refused = ["거부"]

    async def tick(now):
        ticks.append(now)
        raise KiwoomAuthError("App Key와 Secret Key 검증에 실패했습니다", code=8001)

    monkeypatch.setattr(svc, "broker_tick", tick)
    monkeypatch.setattr(svc, "broker_auth_error", lambda: refused[0])
    scheduler, st = Scheduler(svc), svc.settings()
    await scheduler._broker(kst(2026, 11, 16, 9, 1), st)
    await scheduler._broker(kst(2026, 11, 16, 9, 2), st)
    assert len(ticks) == 1  # 거부된 키로 1분마다 다시 묻지 않는다
    refused[0] = ""  # 설정에서 키를 바꿨다
    await scheduler._broker(kst(2026, 11, 16, 9, 3), st)
    assert len(ticks) == 2

    async def failing(day):
        raise RuntimeError("일시 오류")

    async def fine(day):
        return {}

    monkeypatch.setattr(svc, "close_broker_day", failing)
    assert not await scheduler._close_broker_day(DAY) and "장 마감 처리를 끝내지 못했습니다" in svc.last_error
    monkeypatch.setattr(svc, "close_broker_day", fine)
    assert await scheduler._close_broker_day(DAY) and svc.last_error == ""


async def test_provider_shares_one_kiwoom_client_per_key():
    config = Settings(_env_file=None, KIWOOM_MOCK_APP_KEY="a", KIWOOM_MOCK_SECRET_KEY="b")
    provider = KiwoomProvider(config, SampleProvider(end=END))
    first = await provider.broker_for("mock")
    assert await provider.broker_for("mock") is first
    assert await provider._current_broker() is first  # 실전 키가 없으면 시세도 같은 클라이언트를 쓴다
    config.kiwoom_mock_app_key = SecretStr("c")
    second = await provider.broker_for("mock")
    assert second is not first and first.client._http.is_closed
    await second.client.aclose()
