"""키움 주문 실행기(모의투자): 승인된 주문 계획을 장중에 실제 주문으로 내고, 체결을 받아 원장과 보유에 적는다.

가상 계좌(sim.execute_day)가 장 마감 뒤 일봉으로 하루를 재현하는 일을, 같은 주문 계획(Intent)과 같은 규칙으로 장중에 한다.
스케줄러가 장중(09:00~15:30) 1분마다 tick을, 장 마감 뒤 일봉을 갱신하고 tick(closing=True)을 부른다
(EngineService.broker_tick · close_broker_day).

| 계획 | 주문 | 언제 |
|---|---|---|
| 매도(위원회·청산 규칙·전량 매도), 다음 날 시가 청산 | 시장가 | 09:00 뒤 첫 틱 |
| 시가 매수 | 지정가 = 추격 한도(없으면 예상가 +5%) | 09:00 뒤 첫 틱 |
| 지정가 매수(과매도 반등) | 지정가 = 계획 가격 | 09:00 뒤 첫 틱 |
| 돌파 매수 | 지정가 = 현재가 +1%(곧바로 체결되는 값). 추격 한도를 넘지 않는다 | 10~15시 정각 확인 15분 뒤(확인은 EngineService.watch_breakouts) |
| ETF 추세 분산 | 매도 시장가, 매수 지정가(예상가 +5%) | 매도 09:06, 매수 09:10 뒤 ETF 매도가 끝나면 |
| 보호 청산(손절·추적 손절·목표가) | 시장가 | 현재가(5분마다 받는다)가 손절가 이하이거나 목표가 이상인 틱 |

- 늦게 여는 날(clock.LATE_OPEN)은 위의 아침 시각이 모두 그만큼 늦어진다.
- 매수는 시장가로 내지 않는다. 증권사는 시장가 매수에 상한가 기준 금액을 묶어 작은 계좌에서 거절되기 쉽고, 값의 상한도 없다.
- 매수를 내기 전에 현재가로 오늘 손실을 다시 본다. 하루 손실 한도에 닿았으면 내지 않는다(장후 심의만으로는 급락한 날 오전을 못 막는다).
- 거래소 기준가가 저장된 전날 종가와 크게 다르면 액면분할·권리락으로 보고 그 종목은 팔지 않는다. 보유 수량과 손절가는 장 마감 뒤
  일봉을 다시 받을 때 맞춘다(EngineService._rebase_positions).
- 미체결은 승인 기한(15:20)에 취소한다. 정지로 취소된 계획의 미체결은 다음 틱에 취소한다.
- 체결은 틱마다 체결 조회(ka10076)로 받는다. 주문번호별 누적 수량·금액과 이미 적은 몫을 비교해 새 몫만
  sim.book_buy·book_sell로 적는다(가상 계좌와 같은 장부 함수).
- 주문은 그 자리에서 다시 보내지 않는다(SPEC §3.4). 보내기 전에 'sending'을 먼저 적는다. 응답이 애매하거나
  (시간 초과·유량 초과·키움 내부 통신 오류) 보내는 중에 서버가 꺼졌으면 다음 틱부터 미체결·체결 조회로 같은 종목·방향의
  주문을 찾는다. UNKNOWN_GRACE가 지나도 없으면 접수되지 않은 것으로 보고, 기한 전이면 한 번만 다시 보낸다(MAX_RESENDS).
- 수수료·세금은 가상 계좌와 같은 비용 모델로 계산한다. 증권사가 더 뗀 만큼은 장 마감 뒤 reconcile이 장부 현금에서 뺀다.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select

from app.broker.base import Broker, BrokerFill, OrderRequest, Quote
from app.core import clock
from app.core.market_rules import PRICE_LIMIT_RATE, CostModel, round_down_tick, round_up_tick
from app.core.models import Fill, Intent, Portfolio, Position
from app.data.store import REBASE_MIN
from app.engine import repo
from app.engine.core import Event
from app.engine.service import (
    ACTIVE_ORDER_STATES,
    BREAKOUT_FILL_DELAY,
    FILL_SUMMARY,
    EngineService,
    carry_liquidation,
    explain,
    fill_event,
)
from app.engine.settings import ENV_LABELS, STATE_LABELS, EngineSettings
from app.engine.sim import GAP_GUARD, DayResult, book_buy, book_sell, hold_conflict, sell_qty
from app.risk.exits import stop_reason
from app.store.db import AccountRow, IntentRow, TradeRow
from app.techniques.etf_trend import ETF_KEY

DEADLINE = time(15, 20)  # 승인 기한. 미체결을 취소하고 내지 못한 계획을 끝낸다
BREAKOUT_BUFFER = 0.01  # 돌파 매수 지정가: 현재가보다 이만큼 높게(곧바로 체결되면서 값의 상한은 둔다)
UNKNOWN_GRACE = timedelta(minutes=2)  # 접수 여부를 모르는 주문을 '접수 안 됨'으로 볼 때까지 기다리는 시간
MAX_RESENDS = 1  # 조회로 접수되지 않았음을 확인한 주문을 다시 보내는 횟수(일시 오류 한 번에 하루를 놓치지 않게)
ETF_SELL_AFTER = timedelta(minutes=6)  # 장을 열고 5분 동안은 ETF 유동성 공급자가 호가를 내지 않아도 된다. 그동안 시장가로 팔면 헐값에 팔릴 수 있다
ETF_BUY_AFTER = timedelta(minutes=10)
QUOTE_MAX_AGE = timedelta(minutes=15)  # 보유 종목의 현재가가 이보다 오래되면 하나씩 다시 묻는다
FEE_GAP_MAX = 0.005  # 대사: 그날 거래대금의 이만큼까지는 수수료·세금 차이로 보고 장부 현금을 맞춘다
CASH_TOLERANCE = 1_000  # 대사: 장부 현금이 주문가능금액보다 이만큼 넘게 많으면 문제로 본다(수수료 끝수 차이)
LINKED_KEY = "broker_account_linked:{env}"
LINK_KEY_FP = "broker_link_key:{env}"  # 장부를 연 때의 앱키 지문(키 자체는 두지 않는다)
RELINK_KEY = "broker_relink:{env}"  # 값이 있으면 다음 틱에 새 계좌 잔고로 장부를 다시 연다(키를 다른 계좌 것으로 바꿨을 때)
ENTRY_REASON = {"open": "entry_open", "limit": "entry_limit", "trigger": "entry_trigger", "vb": "entry_vb"}


def key_fingerprint(app_key: str) -> str:
    """앱키 지문. 키움 계좌는 앱키에 묶이므로(연구 자료 03 §8) 앱키가 바뀌면 다른 계좌일 수 있다."""
    return hashlib.sha256(app_key.encode()).hexdigest()[:16]


def _no(order_no: str | None) -> str:
    """주문번호 비교용: 앞자리 0을 뗀다(7자리가 아닌 번호가 올 수 있다, 연구 자료 03 §19-10)."""
    return (order_no or "").strip().lstrip("0")


def fill_totals(fills: list[BrokerFill]) -> dict[str, tuple[int, int]]:
    """주문번호별 (누적 체결 수량, 누적 체결 금액). 체결 조회가 체결마다 한 줄이든 주문마다 한 줄이든 같게 나온다."""
    out: dict[str, tuple[int, int]] = {}
    for f in fills:
        qty, amount = out.get(_no(f.order_id), (0, 0))
        out[_no(f.order_id)] = (qty + f.qty, amount + f.qty * f.price)
    return out


def _sell_reason(intent: Intent) -> str:
    if intent.source == "protective":
        return intent.exit_kind or "stop"
    return intent.source if intent.source in ("rule_exit", "liquidate", "manual") else "committee_sell"


def _protective_kind(pos: Position, day: date, quote: Quote | None) -> str | None:
    """지금 팔아야 하는 보호 청산 사유. 시가 청산 예약은 현재가 없이도 낸다."""
    if pos.exit_on_next_open and pos.opened_on < day:
        return "time_exit" if (pos.max_hold_days is not None and pos.days_held >= pos.max_hold_days) else "next_open_exit"
    if quote is None:
        return None
    if quote.price <= pos.stop:
        return stop_reason(pos)
    if pos.target is not None and quote.price >= pos.target:
        return "target"
    return None


def _buy_price(it: Intent, quotes: dict[str, Quote], quotes_at: datetime | None) -> tuple[int | None, str]:
    """매수 지정가. (None, "")은 아직 낼 때가 아님, (None, 사유)는 사지 않음."""
    quote = quotes.get(it.code)
    if it.entry_type == "open":
        limit = it.chase_limit if it.chase_limit is not None else it.est_price * (1 + GAP_GUARD)
        if quote is not None and quote.open > limit:  # 가상 계좌와 같은 거름: 시가가 추격 한도 위면 사지 않는다
            return None, f"시가 {quote.open:,}원이 추격 한도 {limit:,.0f}원을 넘었습니다"
        if quote is not None and quote.price <= (it.stop or 0):
            return None, f"현재가 {quote.price:,}원이 손절가 {it.stop:,}원 이하입니다"
        return (round_down_tick(limit), "") if limit > 0 else (None, "추격 한도가 없습니다")
    if it.entry_type == "limit":
        return (round_down_tick(it.trigger), "") if it.trigger else (None, "지정가가 없습니다")
    # 돌파형: 정각 확인 15분 뒤에 받은 현재가로 산다
    if it.confirmed_at is None or quotes_at is None or quotes_at < datetime.fromisoformat(it.confirmed_at) + BREAKOUT_FILL_DELAY:
        return None, ""
    if quote is None:
        return None, ""
    if quote.price <= (it.stop or 0):
        return None, f"확인 15분 뒤 현재가 {quote.price:,}원이 손절가 {it.stop or 0:,}원 이하입니다"
    price = round_up_tick(quote.price * (1 + BREAKOUT_BUFFER))
    if it.chase_limit is not None:
        if quote.price > it.chase_limit:
            return None, f"확인 15분 뒤 현재가 {quote.price:,}원이 추격 한도 {it.chase_limit:,}원을 넘었습니다"
        price = min(price, round_down_tick(it.chase_limit))
    return price, ""


def _unsent_reason(it: Intent) -> str:
    if it.side == "buy" and it.entry_type in ("trigger", "vb"):
        if it.confirmed_at is None:
            hours = "·".join(str(h) for h in sorted(it.checked_hours))
            return f"정각 확인({hours}시)에서 기준가 위인 적이 없었습니다" if hours else "정각 확인을 하지 못했습니다(장중 현재가를 받지 못함)"
        return "확인 15분 뒤 현재가를 받지 못했습니다"
    return "장중에 주문을 내지 못했습니다(서버가 꺼져 있었거나 증권사 연결이 끊김)"


def _event(it: Intent | IntentRow, kind: str, text: str) -> Event:
    return Event(kind, text, it.code, it.name, it.chain_id, qty=it.qty)


def _event_of(pos: Position, kind: str, text: str) -> Event:
    return Event(kind, text, pos.code, pos.name, pos.chain_id, qty=pos.qty)


class BrokerRunner:
    """한 환경(지금은 모의투자)의 키움 주문 실행기. 상태는 모두 DB(주문 계획 본문)에 두고 메모리에는 두지 않는다."""

    def __init__(self, svc: EngineService, broker: Broker) -> None:
        self.svc = svc
        self.broker = broker

    async def tick(self, now: datetime, *, closing: bool = False) -> DayResult:
        """한 차례 돈다. closing이면 주문은 내지 않고, 늦은 체결만 받은 뒤 그날 계획과 주문을 모두 끝낸다."""
        st = self.svc.settings()
        result = DayResult()
        await self._link_account(st)
        try:
            await self._book_fills(st, now, result)
            await self._resolve_unknown(st, now)
            if not closing:
                await self._cancel_due(st, now, result)
                if clock.session_phase(now, self.svc.holidays(st)) == "regular":
                    await self._send(st, now, result)
        finally:
            if closing or now.time() >= DEADLINE:
                self._expire(st, now, result, closing=closing)
        if result.fills or result.skipped:
            self.svc.bus.publish("status")
        return result

    # ── 계좌 ───────────────────────────────────────────────────────────────

    async def _link_account(self, st: EngineSettings) -> None:
        """증권사 주문가능금액으로 이 환경의 장부를 연다. 시작 자금(설정)보다 많으면 시작 자금만큼만 쓴다.

        처음 한 번 열고, 키를 다른 계좌 것으로 바꿔 '다시 열기'가 걸려 있으면 한 번 더 연다.
        다시 열 때 보유 종목이 있으면 장부를 지우지 않는다(같은 계좌의 키를 재발급했을 수 있다). 걸린 주문이 있으면 끝난 뒤에 연다.
        """
        svc, env = self.svc, st.env
        key, relink_key, fp_key = LINKED_KEY.format(env=env), RELINK_KEY.format(env=env), LINK_KEY_FP.format(env=env)
        fingerprint = key_fingerprint(svc.config.kiwoom_keys(env)[0])  # type: ignore[arg-type]
        relink = bool(svc.kv.get(key))
        if relink and not svc.kv.get(relink_key):
            if not svc.kv.get(fp_key):  # 지문을 남기기 전에 연 장부: 지금 키를 연결 때의 키로 적어 둔다
                svc.kv.set(fp_key, fingerprint)
            return
        if relink:
            with svc.sf() as s:
                held = len(repo.load_portfolio(s, env, st.sim_initial_cash).positions)
                busy = any(repo.row_to_intent(r).order_state in ACTIVE_ORDER_STATES for r in repo.intents_for(s, env))
            if busy:
                return
            if held:
                svc.kv.set(relink_key, None)
                svc.kv.set(fp_key, fingerprint)
                svc.log_event(env, Event("broker", f"키움 키가 바뀌었지만 장부에 보유 종목 {held}개가 있어 장부를 그대로 둡니다. "
                                                   "다른 계좌의 키라면 장이 끝난 뒤 잔고를 비교할 때 차이를 알려 드립니다"))
                return
        snap = await self.broker.account()
        cash = min(snap.cash, st.sim_initial_cash)
        with svc.sf() as s, s.begin():
            repo.reset_env(s, env, cash)
        svc.kv.set(key, clock.now_kst().isoformat(timespec="seconds"))
        svc.kv.set(fp_key, fingerprint)
        svc.kv.set(relink_key, None)
        outside = f" 앱 밖에서 산 {len(snap.positions)}종목은 건드리지 않습니다." if snap.positions else ""
        head = "키움 키가 바뀌어 새 계좌로 장부를 다시 열었습니다" if relink else f"{ENV_LABELS[env]} 계좌 연결"
        svc.log_event(env, Event("broker", f"{head}: 키움에서 주문할 수 있는 돈 {snap.cash:,}원 가운데 {cash:,}원으로 시작합니다. "
                                           f"시작 자금으로 정한 금액까지만 쓰고, 더 쓰려면 설정의 '입출금 기록'에 적으세요.{outside}", payload={"broker_cash": snap.cash, "cash": cash, "relink": relink}))

    async def reconcile(self) -> list[str]:
        """장부와 증권사 잔고 대조. 증권사 보유가 장부보다 적거나 장부 현금이 주문가능금액보다 많으면 그 내용을 돌려준다.

        증권사 보유가 더 많은 것은 알리기만 한다(앱 밖에서 산 종목일 수 있다).
        수수료·세금이 추정보다 많아 생긴 작은 현금 차이는 장부에서 빼고 넘어간다. 그대로 두면 날마다 쌓여 결국 자동 매매가 멈춘다.
        """
        st = self.svc.settings()
        snap = await self.broker.account()
        held: dict[str, int] = {}
        for p in snap.positions:
            held[p.code] = held.get(p.code, 0) + p.qty
        with self.svc.sf() as s:
            portfolio = repo.load_portfolio(s, st.env, st.sim_initial_cash)
            today = clock.now_kst().date().isoformat()
            traded = s.execute(select(func.coalesce(func.sum(TradeRow.qty * TradeRow.price), 0))
                               .where(TradeRow.env == st.env, TradeRow.day == today)).scalar_one()
        problems = [f"{pos.name} 장부 {pos.qty}주 · 증권사 {held.get(code, 0)}주"
                    for code, pos in portfolio.positions.items() if held.get(code, 0) < pos.qty]
        more = [f"{pos.name} 장부 {pos.qty}주 · 증권사 {held[code]}주"
                for code, pos in portfolio.positions.items() if held.get(code, 0) > pos.qty]
        if more:
            self.svc.log_event(st.env, Event("broker", "증권사에 더 많이 있는 종목: " + " · ".join(more)
                                             + ". 더 있는 주식은 앱이 팔지 않습니다. 직접 산 것이 아니면 확인하세요"))
        gap = portfolio.cash - snap.cash
        if gap > CASH_TOLERANCE and gap <= CASH_TOLERANCE + float(traded) * FEE_GAP_MAX:
            with self.svc.sf() as s, s.begin():
                account = s.get(AccountRow, st.env)
                assert account is not None
                account.cash = int(account.cash) - gap
            self.svc.log_event(st.env, Event("broker", f"수수료·세금이 어림보다 {gap:,}원 많아 장부 현금에서 뺐습니다"), cash_after=snap.cash)
        elif gap > CASH_TOLERANCE:
            problems.append(f"현금 장부 {portfolio.cash:,}원 · 주문가능금액 {snap.cash:,}원")
        return problems

    # ── 체결 ───────────────────────────────────────────────────────────────

    async def _book_fills(self, st: EngineSettings, now: datetime, result: DayResult) -> None:
        svc, env, day = self.svc, st.env, now.date()
        with svc.sf() as s:
            if not any(repo.row_to_intent(r).order_no for r in repo.intents_for(s, env, trade_date=day)):
                return
        totals = fill_totals(await self.broker.fills_today())
        costs = st.cost_model()
        events: list[tuple[Event, int | None]] = []
        with svc.sf() as s, s.begin():
            account = repo.get_account(s, env, st.sim_initial_cash)
            portfolio = repo.load_portfolio(s, env, st.sim_initial_cash)
            for row in repo.intents_for(s, env, trade_date=day):
                it = repo.row_to_intent(row)
                qty, amount = totals.get(_no(it.order_no), (0, 0)) if it.order_no else (0, 0)
                new_qty = qty - it.filled_qty
                if new_qty <= 0:
                    continue
                fill = self._book(portfolio, it, new_qty, round((amount - it.filled_amount) / new_qty), day, costs)
                if fill is None:
                    events.append((_event(it, "error", f"보유에 없는 종목의 매도 체결 {new_qty}주를 받았습니다. 증권사 잔고를 확인하세요"), None))
                else:
                    repo.save_fill(s, env, fill, broker_order_id=it.order_no)
                    result.fills.append(fill)
                    events.append((fill_event(fill, it.confirmed_at), portfolio.cash))
                changes: dict[str, object] = {"filled_qty": qty, "filled_amount": amount}
                if qty >= row.qty or it.order_state == "done":
                    row.status = "filled"
                    changes["order_state"] = "done"
                repo.update_intent_body(s, row, **changes)
            repo.save_portfolio(s, env, portfolio, int(account.initial_cash))
        for event, cash in events:
            svc.log_event(env, event, day=day, cash_after=cash)

    @staticmethod
    def _book(portfolio: Portfolio, it: Intent, qty: int, price: int, day: date, costs: CostModel) -> Fill | None:
        if it.side == "buy":
            return book_buy(portfolio, it, qty, price, day, ENTRY_REASON.get(it.entry_type, "entry_open"), costs, it.stop or 0)
        pos = portfolio.positions.get(it.code)
        if pos is None:
            return None
        return book_sell(portfolio, pos, min(qty, pos.qty), price, day, _sell_reason(it), costs, it.id)

    # ── 애매한 주문·취소 ────────────────────────────────────────────────────

    async def _resolve_unknown(self, st: EngineSettings, now: datetime) -> None:
        """접수 여부를 모르는 주문을 미체결·체결 조회에서 찾는다. 기한까지 없으면 한 번만 다시 보내도록 되돌린다."""
        svc, env = self.svc, st.env
        with svc.sf() as s:
            intents = [repo.row_to_intent(r) for r in repo.intents_for(s, env, trade_date=now.date())]
        # 'sending'이 남아 있으면 보내는 중에 서버가 꺼졌던 것이다(틱은 겹치지 않는다)
        waiting = [it for it in intents if it.order_state in ("sending", "unknown")]
        if not waiting:
            return
        seen = [(o.order_id, o.code, o.side) for o in await self.broker.open_orders()]
        seen += [(f.order_id, f.code, f.side) for f in await self.broker.fills_today()]
        known = {_no(it.order_no) for it in intents if it.order_no}
        events: list[Event] = []
        with svc.sf() as s, s.begin():
            for it in waiting:
                row = s.get(IntentRow, it.id)
                assert row is not None
                match = next((no for no, code, side in seen if code == it.code and side == it.side and _no(no) not in known), None)
                if match:
                    known.add(_no(match))
                    repo.update_intent_body(s, row, order_state="live", order_no=match)
                    events.append(_event(it, "broker", f"응답을 못 받은 주문을 조회로 찾았습니다 · 주문번호 {match}"))
                elif it.sent_at is None or now - datetime.fromisoformat(it.sent_at) >= UNKNOWN_GRACE:
                    if it.resends < MAX_RESENDS and now.time() < DEADLINE and row.status == "approved":
                        repo.update_intent_body(s, row, order_state=None, resends=it.resends + 1)  # _send가 이번 틱에 값을 다시 매겨 낸다
                        events.append(_event(it, "broker", "키움에 주문이 없습니다: 들어가지 않은 것으로 보고 한 번 다시 보냅니다"))
                        continue
                    row.status = "skipped"
                    note = "주문이 들어갔는지 확인하지 못했습니다: 더 보내지 않습니다. 키움 앱에서 주문 내역을 확인하세요" if it.resends else \
                        "주문이 들어갔는지 확인하지 못했습니다: 기한이 지나 다시 보내지 않습니다. 키움 앱에서 주문 내역을 확인하세요"
                    repo.update_intent_body(s, row, order_state="done", note=note)
                    events.append(_event(it, "error", note))
        for event in events:
            svc.log_event(env, event, day=now.date())

    async def _cancel_due(self, st: EngineSettings, now: datetime, result: DayResult) -> None:
        """기한(15:20)이 지났거나 정지로 계획이 취소된 주문의 미체결을 취소한다. 수량은 잔량을 적어 보낸다."""
        svc, env = self.svc, st.env
        late = now.time() >= DEADLINE
        with svc.sf() as s:
            due = [it for r in repo.intents_for(s, env, trade_date=now.date())
                   if (it := repo.row_to_intent(r)).order_state == "live" and (late or it.status == "cancelled")]
        if not due:
            return
        open_orders = {_no(o.order_id): o for o in await self.broker.open_orders()}
        for it in due:
            why = "기한(15:20)이 지나" if late else "엔진 정지로"
            order = open_orders.get(_no(it.order_no))
            if order is not None and order.remaining_qty > 0:
                res = await self.broker.cancel_order(order)
                if not res.ok:
                    svc.log_event(env, _event(it, "error", f"체결되지 않은 주문을 취소하지 못했습니다: {res.message}. 1분 뒤 다시 취소합니다"), day=now.date())
                    continue
                svc.log_event(env, _event(it, "broker", f"미체결 {order.remaining_qty}주 취소 · {why} · 주문번호 {it.order_no}"), day=now.date())
            self._finish(env, it, f"{why} 취소", result)

    def _finish(self, env: str, it: Intent, why: str, result: DayResult) -> None:
        """주문을 끝낸다. 일부라도 체결됐으면 체결, 아니면 미체결(정지로 취소된 계획은 취소 그대로)."""
        with self.svc.sf() as s, s.begin():
            row = s.get(IntentRow, it.id)
            assert row is not None
            fresh = repo.row_to_intent(row)  # 그사이 체결이 적혔을 수 있다
            if fresh.filled_qty > 0:
                row.status = "filled"
                note = f"{fresh.filled_qty}/{row.qty}주 체결, 나머지는 {why}" if fresh.filled_qty < row.qty else fresh.note
            else:
                row.status = "cancelled" if row.status == "cancelled" else "skipped"
                note = f"체결되지 않음: {why}"
                result.skipped.append((fresh, note))
            repo.update_intent_body(s, row, order_state="done", note=note)

    def _expire(self, st: EngineSettings, now: datetime, result: DayResult, *, closing: bool) -> None:
        """기한 뒤: 승인되지 않은 계획은 만료, 내지 못한 계획은 미체결로 끝낸다. closing이면 남은 주문도 끝낸다(거래소가 지웠다)."""
        svc, env, day = self.svc, st.env, now.date()
        events: list[Event] = []
        finishing: list[Intent] = []
        with svc.sf() as s, s.begin():
            for row in repo.intents_for(s, env, trade_date=day):
                it = repo.row_to_intent(row)
                if row.status == "pending_approval":
                    row.status = "expired"
                    events.append(_event(row, "expire", f"승인하지 않아 만료: {'매수' if row.side == 'buy' else '매도'} {row.qty}주"))
                elif row.status == "approved" and it.order_state is None and it.source == "liquidate":
                    events.append(_event(row, "skip", carry_liquidation(row, svc.next_day(day, st))))
                elif row.status == "approved" and it.order_state is None:
                    why = _unsent_reason(it)
                    row.status = "skipped"
                    repo.update_intent_body(s, row, note=why)
                    result.skipped.append((it, why))
                    events.append(_event(row, "skip", f"체결되지 않음: {why}"))
                elif closing and it.order_state in ACTIVE_ORDER_STATES:
                    finishing.append(it)
        for event in events:
            svc.log_event(env, event, day=day)
        for it in finishing:
            self._finish(env, it, "장이 끝나 거래소가 미체결을 지웠습니다", result)

    # ── 주문 ───────────────────────────────────────────────────────────────

    async def _quotes(self, st: EngineSettings, now: datetime) -> dict[str, Quote]:
        """받아 둔 현재가. 보유 종목의 것이 없거나 오래됐으면 하나씩 다시 묻는다(시세 갱신이 막혀도 손절을 놓치지 않게)."""
        svc = self.svc
        quotes = dict(svc.live_quotes())
        stale = svc.quotes_at is None or now - svc.quotes_at > QUOTE_MAX_AGE
        with svc.sf() as s:
            held = repo.load_portfolio(s, st.env, st.sim_initial_cash).positions
        for code, pos in held.items():
            if code in quotes and not stale:
                continue
            quotes.pop(code, None)
            try:
                quote = await self.broker.quote(code)
            except Exception as exc:  # noqa: BLE001 - 한 종목을 못 받아도 나머지 주문은 낸다
                svc.log_once(st.env, f"quote:{code}", _event_of(pos, "error", f"현재가를 받지 못해 손절가를 확인하지 못합니다: {explain(exc)}"))
                continue
            if quote.price > 0:
                quotes[code] = quote
        return quotes

    def _loss_today(self, portfolio: Portfolio, quotes: dict[str, Quote], history: list[tuple[date, float]], limit: float, day: date) -> str:
        """현재가로 본 오늘 손실이 하루 한도에 닿았으면 그 까닭, 아니면 빈 글."""
        market = self.svc.market
        past = [e for d, e in history if d < day]
        if market is None or not past or past[-1] <= 0:
            return ""
        prices = market.prices_on(market.last_day()) | {c: float(quotes[c].price) for c in portfolio.positions if c in quotes}
        pct = portfolio.equity(prices) / past[-1] - 1
        return f"오늘 손실 {-pct * 100:.1f}%가 하루 한도 {limit * 100:g}%에 닿아 사지 않습니다" if pct <= -limit else ""

    def _rebased(self, code: str, quotes: dict[str, Quote], day: date) -> bool:
        """거래소 기준가가 저장된 전날 종가와 크게 다른지(액면분할·권리락). 장부의 수량과 손절가가 옛 기준이라 이 종목은 팔면 안 된다."""
        market, quote = self.svc.market, quotes.get(code)
        feat = market.stocks.get(code) if market is not None else None
        if feat is None or quote is None or quote.prev_close <= 0 or feat.day(-1) >= day:
            return False
        # 전날 봉이 빠졌으면 저장된 종가와의 차이에 며칠치 등락이 섞인다: 하루 가격제한폭보다 클 때만 분할로 본다
        fresh = feat.day(-1) >= clock.previous_trading_day(day, self.svc.holidays(self.svc.settings()))
        return abs(quote.prev_close / float(feat.close[-1]) - 1) > (REBASE_MIN if fresh else PRICE_LIMIT_RATE)

    async def _send(self, st: EngineSettings, now: datetime, result: DayResult) -> None:
        """낼 때가 된 주문을 낸다: 시가 주문(매도·시가 매수·지정가 매수), 돌파 확인 15분 뒤 매수, 보호 청산."""
        svc, env, day = self.svc, st.env, now.date()
        since_open = now - datetime.combine(day, clock.open_time(day), tzinfo=clock.KST)
        costs = st.cost_model()
        quotes, quotes_at = await self._quotes(st, now), svc.quotes_at
        loss_limit = svc.limits().daily_loss_limit_pct
        orders: list[tuple[str, OrderRequest, str]] = []  # (계획 id, 주문, 원장에 적을 설명)
        events: list[Event] = []
        with svc.sf() as s, s.begin():
            portfolio = repo.load_portfolio(s, env, st.sim_initial_cash)
            rows = repo.intents_for(s, env, trade_date=day)
            intents = {r.id: repo.row_to_intent(r) for r in rows}
            # 이미 나간 매수 주문의 남은 몫만큼 현금을 묶어 둔다
            cash = portfolio.cash - sum((it.qty - it.filled_qty) * (it.order_price or 0) * (1 + costs.commission_rate)
                                        for it in intents.values() if it.side == "buy" and it.order_state in ACTIVE_ORDER_STATES)
            selling = {it.code for it in intents.values()
                       if it.side == "sell" and (it.status in ("approved", "filled") or it.order_state in ACTIVE_ORDER_STATES)}
            busy = {it.code for it in intents.values() if it.side == "sell" and it.order_state in ACTIVE_ORDER_STATES}
            etf_selling = any(it.side == "sell" and it.technique == ETF_KEY and it.status == "approved" for it in intents.values())
            frozen = {code for code in portfolio.positions if self._rebased(code, quotes, day)}
            too_much_loss = self._loss_today(portfolio, {c: q for c, q in quotes.items() if c not in frozen},
                                             repo.equity_history(s, env), loss_limit, day)

            def drop(row: IntentRow, it: Intent, why: str, status: str = "skipped") -> None:
                row.status = status
                repo.update_intent_body(s, row, note=why)
                result.skipped.append((it, why))
                events.append(_event(row, "skip" if status == "skipped" else "expire", f"체결되지 않음: {why}" if status == "skipped" else why))

            for row in rows:
                it = intents[row.id]
                if row.status != "approved" or it.order_state is not None or it.code in frozen:
                    continue
                if it.technique == ETF_KEY and (since_open < ETF_SELL_AFTER if it.side == "sell" else since_open < ETF_BUY_AFTER or etf_selling):
                    continue
                if it.side == "sell":
                    pos = portfolio.positions.get(it.code)
                    if pos is None:
                        drop(row, it, "이미 보유하고 있지 않습니다")
                    elif it.code not in busy:  # 한 종목의 매도는 한 번에 하나만 낸다. 다음 것은 앞 주문이 끝난 뒤 남은 수량으로
                        busy.add(it.code)
                        qty = sell_qty(it, pos)
                        orders.append((row.id, OrderRequest(it.code, "sell", qty), f"시장가 매도 {qty}주"))
                    continue
                if st.state != "running":
                    drop(row, it, f"엔진이 {STATE_LABELS[st.state]} 상태라 매수하지 않음", status="cancelled")
                    continue
                if conflict := hold_conflict(it, portfolio):
                    drop(row, it, conflict)
                    continue
                price, why = _buy_price(it, quotes, quotes_at)
                if price is None:
                    if why:
                        drop(row, it, why)
                    continue
                if too_much_loss:
                    drop(row, it, too_much_loss)
                    continue
                qty = min(it.qty, int(cash // (price * (1 + costs.commission_rate))))
                if qty < 1:
                    drop(row, it, "현금이 모자랍니다")
                    continue
                cash -= qty * price * (1 + costs.commission_rate)
                orders.append((row.id, OrderRequest(it.code, "buy", qty, "limit", price), f"지정가 매수 {qty}주 · {price:,}원"))

            for code, pos in portfolio.positions.items():
                if code in frozen or code in selling or any(req.code == code and req.side == "sell" for _, req, _ in orders):
                    continue
                kind = _protective_kind(pos, day, quotes.get(code))
                intent_id = repo.scoped(env, f"{day:%y%m%d}-{code}-p")
                if kind is None or s.get(IntentRow, intent_id) is not None:  # 보호 청산은 하루 한 번만 낸다(거부되면 원장의 오류를 보고 사람이 판단)
                    continue
                repo.upsert_intent(s, env, Intent(
                    id=intent_id, chain_id=pos.chain_id or f"{day:%y%m%d}-{code}", created_on=day, trade_date=day, code=code,
                    name=pos.name, side="sell", qty=pos.qty, status="approved", source="protective", technique=pos.technique,
                    reason=FILL_SUMMARY[kind], sector=pos.sector, exit_kind=kind))
                orders.append((intent_id, OrderRequest(code, "sell", pos.qty), f"{FILL_SUMMARY[kind]} · 시장가 매도 {pos.qty}주"))

            stamp = now.isoformat(timespec="seconds")
            for intent_id, req, _ in orders:
                row = s.get(IntentRow, intent_id)
                assert row is not None
                row.qty = req.qty
                repo.update_intent_body(s, row, order_state="sending", sent_at=stamp, order_price=req.price)
        for event in events:
            svc.log_event(env, event, day=day)
        for code in frozen:
            svc.log_once(env, f"rebased:{code}", _event_of(portfolio.positions[code], "error", "거래소 기준가가 전날 종가와 크게 달라 액면분할·권리락으로 "
                                                           "보입니다. 장 마감 뒤 보유 수량과 손절가를 맞출 때까지 이 종목은 팔지 않습니다"))

        for intent_id, req, label in orders:
            res = await self.broker.place_order(req)
            with svc.sf() as s, s.begin():
                row = s.get(IntentRow, intent_id)
                assert row is not None
                if res.ok:
                    repo.update_intent_body(s, row, order_state="live", order_no=res.order_id)
                    event = _event(row, "broker", f"주문 접수 · {label} · 주문번호 {res.order_id}")
                elif res.ambiguous:
                    repo.update_intent_body(s, row, order_state="unknown")
                    event = _event(row, "error", f"키움에서 주문 답을 받지 못했습니다: 주문이 들어갔는지 2분 동안 확인합니다. 그동안 같은 종목을 직접 주문하지 마세요({res.message})")
                else:
                    row.status = "skipped"
                    again = "오늘 다시 사지 않습니다" if req.side == "buy" else "오늘은 자동으로 다시 팔지 않습니다. 팔아야 하면 키움 앱에서 직접 파세요"
                    note = f"키움이 주문을 받지 않았습니다: {again}. 키움이 알려 준 까닭은 {res.message}"
                    repo.update_intent_body(s, row, order_state="done", note=note)
                    result.skipped.append((repo.row_to_intent(row), res.message))
                    event = _event(row, "skip" if req.side == "buy" else "error", note)
            svc.log_event(env, event, day=day)
