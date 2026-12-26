"""엔진 서비스: 코어 로직에 DB·원장·AI·자동화 단계·정지 제어를 붙인다.

주문을 실행하는 환경은 가상 계좌(sim)와 키움 모의투자(mock)다. 가상 계좌는 장 마감 뒤 일봉으로 하루를
재현하고(sim.execute_day), 모의투자는 키움 주문 실행기(app/engine/runner.py)가 장중에 실제 주문을 낸다.
실전(live)도 같은 실행기를 쓴다(2026-12-13 사용자 요청으로 모의투자 검증 없이 열었다. 모의 주문이 RC5006으로 거부돼 실제 키움 체결은 아직 확인 못 함).
실전으로 바꾸면 자동화가 "모두 승인"으로 돌아가 승인한 계획만 주문이 된다.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.broker.base import Broker, Quote
from app.broker.kiwoom.errors import KiwoomError
from app.committee.deliberation import deliberate_entry, deliberate_holding
from app.committee.escalation import entry_branch, holding_branch, second_opinion
from app.committee.llm import AnthropicLlm, LlmClient, LlmError, LlmUsage, close_llm
from app.config import Settings
from app.core import clock
from app.core.models import DayBar, Decision, Fill, Intent, Portfolio
from app.data.kiwoom import KiwoomProvider
from app.data.naver import NaverProvider
from app.data.provider import INDEX_CODES, DailyBarProvider, DataProviderError
from app.data.sample import SampleProvider
from app.data.store import BarStore, RefreshReport, refresh_bars
from app.data.universe import ETFS, load_universe, universe_map
from app.engine import repo
from app.engine.core import (
    CycleDraft,
    EngineConfig,
    EntryPrefilter,
    Event,
    finalize_cycle,
    prepare_cycle,
    rules_decisions,
    rules_entry,
)
from app.engine.settings import (
    AUTOMATION_LABELS,
    ENV_LABELS,
    FIELD_LABELS,
    STATE_LABELS,
    EngineSettings,
    KVStore,
    changes_text,
    kv_put,
)
from app.engine.sim import DayResult, breakout_levels, end_of_day, execute_day
from app.indicators.features import Market, build_market
from app.journal.ledger import Ledger
from app.regime.regime import RegimeState, compute_regime
from app.risk.limits import RiskLimits
from app.store.db import AccountRow, AiUsageRow, DepositRow, EquityRow, IntentRow
from app.techniques.registry import REGIME_FREE

if TYPE_CHECKING:
    from app.engine.runner import BrokerRunner

log = logging.getLogger(__name__)

FILL_SUMMARY = {
    "entry_open": "시가 매수", "entry_trigger": "돌파 매수", "entry_vb": "변동성 돌파 매수", "entry_limit": "지정가 매수",
    "stop": "손절", "trail_stop": "추적 손절", "target": "목표가 익절", "next_open_exit": "다음 날 시가 청산",
    "time_exit": "보유 기간 만료 청산", "rule_exit": "청산 규칙 매도", "committee_sell": "위원회 매도",
    "liquidate": "전량 매도", "manual": "수동 주문",
}
LEDGER_EPOCH_KEY = "ledger_epoch:sim"
# 시뮬레이션이 최신 일봉까지 따라온 마지막 날. 서버가 멈췄다 켜졌을 때 '따라가던 중'이었는지(밀린 날을 자동으로 처리할지) 가른다.
CAUGHT_UP_KEY = "sim_caught_up_day"
SIM_LEVEL_KEY = "sim_automation_level"  # 가상 계좌를 떠날 때의 자동화 단계. 돌아오면 되돌린다
# 마지막 장후 심의의 날짜와 결과. 주문 계획과 한 트랜잭션에 적으므로, 이 날짜가 처리한 거래일보다 앞서면 그날 계획이 없는 것이다
LAST_CYCLE_KEY = "last_cycle:{env}"
STARTED_KEY = "engine_started:{env}"  # 이 환경에서 엔진을 마지막으로 켠 시각
RESUME_REASON_KEY = "resume_reason:{env}"  # 재시작 점검을 건 까닭: {"kind": "restart" | "mismatch", "problems": [...]}
MISSING_BARS_MAX = 0.10  # 전날 봉이 있던 종목 가운데 이보다 많이 빠지면 그날 일봉이 덜 들어온 것으로 본다
DAY_DONE_BY = time(23, 15)  # 이때까지는 오늘 거래일 처리(장 마감 → 일봉 → 심의)가 끝나야 한다. 스케줄러가 다시 시도하는 끝 시각(23:00)보다 조금 뒤
RUNNER_ERROR = "키움에 주문을 보내거나 체결을 확인하지 못했습니다: "  # last_error 머리말. 다음 틱이 성공하면 지운다
INTENT_STATUS = {"approved": "주문 예정", "rejected": "거절", "expired": "기한 만료", "cancelled": "취소", "filled": "체결", "skipped": "미체결", "notified": "알림만"}
PROTECTIVE_REASONS = frozenset({"stop", "trail_stop", "target", "next_open_exit", "time_exit"})
# 돌파형 매수의 정각 확인(watch_breakouts): 문을 연 다음 시간부터 15시까지(보통 10~15시) 정각에 기준가 위면 15분 뒤 현재가에 산다
BREAKOUT_FILL_DELAY = timedelta(minutes=15)
BREAKOUT_LAST_CHECK = time(15, 5)  # 이보다 늦으면 15분 뒤가 동시호가(15:20)를 넘으므로 그 정각 확인은 건너뛴다
# 키움 주문 실행기를 켠 환경. 실전은 2026-12-13 사용자 요청으로 모의투자 검증 없이 열었다(확인 못 한 항목: docs/kiwoom-mock-runner.md 6번)
RUNNER_ENVS = frozenset({"mock", "live"})
ACTIVE_ORDER_STATES = ("sending", "live", "unknown")  # Intent.order_state 중 아직 끝나지 않은 주문


class EngineError(RuntimeError):
    """사용자에게 그대로 보여줄 수 있는 엔진 오류. code는 화면이 따로 다루는 오류에만 붙인다."""

    def __init__(self, message: str, code: str = "engine") -> None:
        super().__init__(message)
        self.code = code


def carry_liquidation(row: IntentRow, later: date) -> str:
    """내지 못한 전량 매도를 다음 장으로 넘긴다. 엔진이 멈춰 있어 다시 계획해 줄 곳이 없으니 팔 때까지 남겨야 한다. 반환: 장부에 적을 말."""
    row.trade_date = later.isoformat()
    return f"장중에 내지 못한 전량 매도를 {later.month}월 {later.day}일에 냅니다"


def explain(exc: BaseException) -> str:
    """오류를 장부와 화면에 적을 말로 바꾼다. 원래 오류 이름은 서버 로그와 payload에만 둔다."""
    if isinstance(exc, KiwoomError):
        return f"{exc}. {exc.hint}" if exc.hint else str(exc)
    if isinstance(exc, (EngineError, DataProviderError)):
        return str(exc)
    if isinstance(exc, (ConnectionError, TimeoutError, httpx.HTTPError)):
        return "네트워크 연결이 끊겼거나 응답이 없습니다"
    if isinstance(exc, OSError):  # 디스크가 가득 찼을 때 등
        return f"서버 파일을 읽거나 쓰지 못했습니다({exc.strerror or exc})"
    return "프로그램 오류입니다. 서버 로그를 봐야 까닭을 알 수 있습니다"


def fill_event(fill: Fill, confirmed_at: str | None = None) -> Event:
    """체결 한 건을 원장 한 줄로. 가상 계좌와 키움 주문 실행기가 같이 쓴다."""
    if fill.side == "buy":
        text = f"{FILL_SUMMARY.get(fill.reason, fill.reason)} · {fill.price:,}원"
        if fill.reason in ("entry_trigger", "entry_vb"):
            text += f" · {datetime.fromisoformat(confirmed_at):%H:%M} 정각 확인 15분 뒤" if confirmed_at else " · 장중 확인 기록이 없어 일봉으로 판정"
        return Event("fill_buy", text, fill.code, fill.name, fill.chain_id, qty=fill.qty, amount=fill.amount,
                     payload={"reason": fill.reason, "fee": fill.fee, "technique": fill.technique})
    kind = "protective" if fill.reason in PROTECTIVE_REASONS else "fill_sell"
    text = f"{FILL_SUMMARY.get(fill.reason, fill.reason)} · {fill.price:,}원 · 손익 {fill.pnl:+,}원 ({(fill.pnl_pct or 0) * 100:+.1f}%)"
    return Event(kind, text, fill.code, fill.name, fill.chain_id, qty=fill.qty, amount=fill.amount,
                 payload={"reason": fill.reason, "pnl": fill.pnl, "pnl_pct": fill.pnl_pct, "fee": fill.fee,
                          "tax": fill.tax, "hold_days": fill.hold_days})


class EventBus:
    """화면에 실시간으로 알릴 이벤트(SSE)."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def publish(self, kind: str, data: dict[str, Any] | None = None) -> None:
        message = {"kind": kind, "data": data or {}}
        for queue in list(self._subscribers):
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(message)


class BudgetGuard:
    """AI 하루 예산. 넘으면 호출을 막고(→ 판단 보류), 모든 호출의 토큰·추정 비용을 기록한다."""

    def __init__(self, session_factory: sessionmaker[Session], env: str, daily_budget_usd: float,
                 today: Callable[[], date] = lambda: clock.now_kst().date()) -> None:
        self._sf = session_factory
        self._env = env
        self._budget = daily_budget_usd
        self._today = today

    def spent_today(self) -> float:
        with self._sf() as s:
            total = s.execute(select(func.coalesce(func.sum(AiUsageRow.cost_usd), 0.0)).where(AiUsageRow.day == self._today().isoformat())).scalar_one()
        return float(total)

    def check(self) -> None:
        if self.spent_today() >= self._budget:
            raise LlmError("budget", f"하루 AI 예산 ${self._budget:.2f}을 다 썼습니다")

    def record(self, role: str, usage: LlmUsage | None, ok: bool, error: str) -> None:
        with self._sf() as s, s.begin():
            s.add(AiUsageRow(
                ts=clock.now_kst().isoformat(timespec="seconds"), day=self._today().isoformat(), env=self._env, role=role,
                model=usage.model if usage else "", input_tokens=usage.input_tokens if usage else 0,
                output_tokens=usage.output_tokens if usage else 0, cache_read_tokens=usage.cache_read_tokens if usage else 0,
                cost_usd=usage.cost_usd if usage else 0.0, ok=ok, error=error,
            ))


class EngineService:
    def __init__(
        self,
        config: Settings,
        session_factory: sessionmaker[Session],
        *,
        provider: DailyBarProvider | None = None,
        llm_factory: Callable[[EngineSettings], LlmClient] | None = None,
        broker_factory: Callable[[str], Broker] | None = None,
    ) -> None:
        self.config = config
        self.sf = session_factory
        self.kv = KVStore(session_factory)
        self.store = BarStore(session_factory)
        self.ledger = Ledger(session_factory)
        self.bus = EventBus()
        # 실데이터는 키움 키가 있으면 키움, 없거나 실패하면 네이버로 받는다(app/data/kiwoom.py)
        self.provider: DailyBarProvider = provider or (
            SampleProvider() if config.data_provider == "sample" else KiwoomProvider(config, NaverProvider()))
        self.market: Market | None = None
        self.regimes: list[RegimeState] = []
        self._prefilter: tuple[tuple, EntryPrefilter] | None = None
        self._llm_factory = llm_factory
        self._broker_factory = broker_factory  # 테스트용. 없으면 시세 공급자의 키움 클라이언트를 같이 쓴다
        self._lock = asyncio.Lock()
        self._runner_lock = asyncio.Lock()  # 주문 실행기 틱이 겹치지 않게
        self.busy: str = ""
        self.last_error: str = ""
        self.data_refreshed_at: str | None = None
        # 장중 현재가: 메모리에만 둔다. 화면 표시와 돌파형 매수의 정각 확인(watch_breakouts)에만 쓴다
        self.quotes: dict[str, Quote] = {}
        self.quotes_at: datetime | None = None
        self._noted: set[tuple[date, str]] = set()  # 하루 한 번만 남기는 알림(log_once)
        # 내 종목 운용(app/sleeves). SleeveService가 붙으면 채운다: 일봉 갱신에 더할 종목, 장 마감 뒤 심의
        self.extra_codes: Callable[[], list[str]] = lambda: []
        self.sleeves: Any = None

    # ── 설정 ───────────────────────────────────────────────────────────────

    def settings(self) -> EngineSettings:
        return self.kv.load_settings()

    def limits(self) -> RiskLimits:
        return self.kv.load_limits()

    def update_settings(self, patch: dict[str, Any]) -> EngineSettings:
        current = self.settings()
        protected = {"env", "state", "resume_check_required"}
        changed = {k: v for k, v in patch.items() if k not in protected and getattr(current, k, None) != v}
        updated = EngineSettings.model_validate({**current.model_dump(), **changed})
        if changed:
            self.kv.save_settings(updated)
            self.log_event(updated.env, Event("settings", "설정 변경: " + changes_text(current, updated, changed), payload={"changed": changed}))
        return updated

    def update_limits(self, patch: dict[str, Any]) -> tuple[RiskLimits, list[str]]:
        """(새 한도, 느슨해진 항목). 느슨해지는 변경은 호출한 쪽(API)이 재인증을 요구한다."""
        current = self.limits()
        updated = RiskLimits.model_validate({**current.model_dump(), **patch})
        loosened = updated.is_looser_than(current)
        changed = {k: v for k, v in updated.model_dump().items() if getattr(current, k) != v}
        if changed:
            self.kv.save_limits(updated)
            self.log_event(self.settings().env, Event("settings", "리스크 한도 변경: " + changes_text(current, updated, changed),
                                                 payload={"changed": changed, "before": {k: getattr(current, k) for k in changed}}))
        return updated, loosened

    def engine_config(self, st: EngineSettings | None = None) -> EngineConfig:
        st = st or self.settings()
        return EngineConfig(limits=self.limits(), costs=st.cost_model(), enabled_techniques=tuple(st.enabled_techniques),
                            max_candidates=st.max_candidates, etf_share=st.etf_share)

    def holidays(self, st: EngineSettings) -> frozenset[date]:
        out = set()
        for text in st.extra_holidays:
            with contextlib.suppress(ValueError):
                out.add(date.fromisoformat(text))
        return frozenset(out)

    # ── 데이터 ─────────────────────────────────────────────────────────────

    def load_bars(self, codes: list[str]) -> tuple[dict, dict]:
        """캐시에서 종목 일봉과 지수 일봉(빈 것은 뺀다)을 읽는다."""
        bars = self.store.load_many(codes)
        index_bars = {c: frame for c in INDEX_CODES if not (frame := self.store.load(c)).empty}
        return bars, index_bars

    def load_market(self) -> bool:
        """캐시된 일봉으로 시장 객체를 만든다. 지수 봉이 없으면 False."""
        bars, index_bars = self.load_bars([s.code for s in (*load_universe(), *ETFS)])
        if "KOSPI" not in index_bars or not bars:
            return False
        self.market = build_market(bars, index_bars, universe_map() | {e.code: e for e in ETFS}, source=self.provider.name)
        self.regimes = compute_regime(self.market)
        self._prefilter = None
        return True

    async def refresh_data(self) -> RefreshReport:
        async with self._lock:
            self.busy = "일봉을 갱신하고 있습니다"
            self.bus.publish("status")
            try:
                if bind := getattr(self.provider, "bind_loop", None):
                    bind(asyncio.get_running_loop())
                codes = [s.code for s in (*load_universe(), *ETFS)] + list(INDEX_CODES)
                codes += [c for c in self.extra_codes() if c not in codes]
                report = await asyncio.to_thread(refresh_bars, self.provider, self.store, codes)
                self._rebase_positions(report.rebased)
                await asyncio.to_thread(self.load_market)
                self.data_refreshed_at = clock.now_kst().isoformat(timespec="seconds")
                summary = f"일봉 갱신: 새 봉 {len(report.updated)}종목, 변동 없음 {len(report.unchanged)}, 실패 {len(report.failed)}"
                if report.refetched:
                    summary += f", 수정주가 재수신 {len(report.refetched)}"
                self.log_event(self.settings().env, Event("data", summary, payload={"failed": report.failed, "source": self.provider.name}))
                return report
            finally:
                self.busy = ""
                self.bus.publish("status")

    def _rebase_positions(self, ratios: dict[str, float]) -> None:
        """액면분할·병합·무상증자로 지난 봉까지 값이 바뀐 종목: 보유 수량과 단가·손절가를 같은 비율로 옮긴다.

        그대로 두면 다음 처리 때 나뉜 값이 옛 손절가 아래로 보여 없는 손실로 팔린다. 1주가 안 되는 몫은 평단으로 현금에 더한다.
        """
        events: list[tuple[str, Event]] = []
        with self.sf() as s, s.begin():
            for env in ENV_LABELS if ratios else ():
                account = s.get(AccountRow, env)
                portfolio = repo.load_portfolio(s, env, 0) if account is not None else Portfolio(cash=0)
                for code in portfolio.positions.keys() & ratios.keys():
                    pos, ratio = portfolio.positions[code], ratios[code]
                    exact, before = pos.qty / ratio, pos.qty
                    pos.qty = int(exact + 1e-6)
                    pos.avg_price, pos.entry_risk, pos.highest_close = pos.avg_price * ratio, pos.entry_risk * ratio, pos.highest_close * ratio
                    pos.stop = max(1, round(pos.stop * ratio))
                    pos.target = round(pos.target * ratio) if pos.target is not None else None
                    portfolio.cash += int(max(0.0, exact - pos.qty) * pos.avg_price)
                    events.append((env, Event("engine", f"액면분할·증자로 주가 기준이 바뀌어 보유를 맞췄습니다: {before}주 → {pos.qty}주, "
                                                        f"평단 {pos.avg_price:,.0f}원, 손절가 {pos.stop:,}원", code, pos.name, pos.chain_id, qty=pos.qty)))
                    if pos.qty == 0:
                        del portfolio.positions[code]
                    repo.save_portfolio(s, env, portfolio, 0)
        for env, event in events:
            self.log_event(env, event)

    async def refresh_quotes(self) -> int:
        """장중 현재가를 받아 둔다. 받은 종목 수를 돌려준다(공급자가 현재가를 주지 않으면 0)."""
        fetch = getattr(self.provider, "quotes", None)
        if fetch is None:
            return 0
        codes = [s.code for s in (*load_universe(), *ETFS)]
        codes += [c for c in self.extra_codes() if c not in codes]
        found = await fetch(codes)
        if found:
            self.quotes, self.quotes_at = found, clock.now_kst()
            self.bus.publish("status")
        return len(found)

    def live_quotes(self) -> dict[str, Quote]:
        """오늘 장중에 받은 현재가. 오늘 일봉이 이미 들어왔거나 지난 날 받은 값이면 비어 있다."""
        if self.quotes_at is None or self.quotes_at.date() != clock.now_kst().date():
            return {}
        if self.market is not None and self.market.last_day() >= self.quotes_at.date():
            return {}
        return self.quotes

    def watch_breakouts(self) -> int:
        """돌파형 매수의 정각 확인. 현재가를 받을 때마다 부른다. 반환: 새로 확인하거나 체결가를 적은 건수.

        - 10~15시 정각 뒤 처음 받은 현재가로 오늘 승인된 돌파 주문을 본다. 기준가 이상이고 추격 한도 안이면 확인 시각을,
          아니면 확인한 정각(시)을 주문에 적는다. 손절가도 적는다(변동성 돌파는 그날 시가로 정해진다).
        - 가상 계좌: 확인 15분 뒤 받은 현재가를 체결가로 적는다. 체결 자체는 장 마감 뒤 sim.execute_day가 이 기록으로 한다.
          한 번도 확인하지 못한 주문(서버가 장중에 꺼졌거나 현재가를 못 받음)은 일봉 규칙으로 체결한다.
        - 모의투자: 확인 15분 뒤 주문은 키움 주문 실행기(runner.py)가 낸다. 확인하지 못한 주문은 사지 않는다.
        """
        quotes, at = self.live_quotes(), self.quotes_at
        env = self.settings().env
        if (env != "sim" and env not in RUNNER_ENVS) or not quotes or at is None:
            return 0
        on_the_hour = at.hour > clock.open_time(at.date()).hour and at.time() <= BREAKOUT_LAST_CHECK
        events: list[Event] = []
        with self.sf() as s, s.begin():
            for row in repo.intents_for(s, env, trade_date=at.date(), statuses=("approved",)):
                intent = repo.row_to_intent(row)
                quote = quotes.get(intent.code)
                if intent.side != "buy" or intent.entry_type not in ("trigger", "vb") or quote is None:
                    continue
                if intent.confirmed_at is None:
                    if not on_the_hour or at.hour in intent.checked_hours:
                        continue
                    trigger, stop, chase = breakout_levels(intent, quote.open)
                    if trigger <= 0 or quote.price < trigger or (chase is not None and quote.price > chase):
                        repo.update_intent_body(s, row, checked_hours=[*intent.checked_hours, at.hour])
                        continue
                    note = f"{at:%H:%M} 돌파 확인: 현재가 {quote.price:,}원 ≥ 기준가 {trigger:,}원. 15분 뒤 가격에 삽니다"
                    repo.update_intent_body(s, row, confirmed_at=at.isoformat(timespec="minutes"), note=note, stop=stop)
                elif env == "sim" and intent.fill_price is None and at >= datetime.fromisoformat(intent.confirmed_at) + BREAKOUT_FILL_DELAY:
                    note = f"{datetime.fromisoformat(intent.confirmed_at):%H:%M} 돌파 확인 → {at:%H:%M} 현재가 {quote.price:,}원. 장 마감 뒤 이 가격으로 체결합니다"
                    repo.update_intent_body(s, row, fill_price=float(quote.price), note=note)
                else:
                    continue
                events.append(Event("intent", note, intent.code, intent.name, intent.chain_id, qty=intent.qty))
        for event in events:
            self.log_event(env, event, day=at.date())
        if events:
            self.bus.publish("status")
        return len(events)

    def missing_bars(self, day: date) -> str:
        """그날 일봉이 덜 들어와 판단을 미뤄야 하면 그 까닭, 괜찮으면 빈 글.

        전날까지 거래되던 종목만 센다. 거래정지가 이어지는 종목은 전날 봉도 없어서 걸리지 않는다.
        """
        market = self.market
        t = market.cal_index(day) if market is not None else None
        if market is None or not t:
            return ""
        traded = [c for c, f in market.stocks.items() if f.index_of(market.calendar[t - 1]) is not None]
        missing = {c for c in traded if market.stocks[c].index_of(day) is None}
        if not missing:
            return ""
        st = self.settings()
        with self.sf() as s, s.begin():
            mine = set(repo.load_portfolio(s, st.env, st.sim_initial_cash).positions)
            mine |= {r.code for r in repo.intents_for(s, st.env, trade_date=day, statuses=("pending_approval", "approved"))}
        if mine & missing:
            return "보유했거나 주문할 종목의 일봉이 아직 없습니다: " + ", ".join(sorted(market.info[c].name for c in mine & missing))
        return f"{len(missing)}종목의 일봉이 아직 없습니다" if len(missing) > len(traded) * MISSING_BARS_MAX else ""

    def etf_gap(self) -> str:
        """일봉을 한 번도 받지 못한 ETF가 있으면 그 내용. 순위를 다 매길 수 없으니 ETF를 새로 사지 않는다."""
        if self.market is None or self.settings().etf_share <= 0:
            return ""
        names = [e.name for e in ETFS if e.code not in self.market.stocks]
        return f"일봉을 받지 못한 ETF가 있습니다({', '.join(names)})" if names else ""

    def prefilter(self, cfg: EngineConfig) -> EntryPrefilter:
        assert self.market is not None
        key = (id(self.market), cfg.params, cfg.enabled_techniques)
        if self._prefilter is None or self._prefilter[0] != key:
            self._prefilter = (key, EntryPrefilter(self.market, cfg.params, cfg.enabled_techniques))
        return self._prefilter[1]

    # ── 원장 ───────────────────────────────────────────────────────────────

    def log_event(self, env: str, event: Event, *, day: date | None = None, cash_after: int | None = None) -> int:
        day_text = day.isoformat() if day else None
        if day_text is None and env == "sim":
            # 시뮬레이션에서 사용자가 한 조작(승인·거절·설정)은 그때의 시뮬레이션 날짜로 적는다. 읽기만 한다(쓰기 잠금을 잡지 않는다).
            with self.sf() as s:
                day_text = s.execute(select(AccountRow.sim_day).where(AccountRow.env == "sim")).scalar_one_or_none()
        seq = self.ledger.append(env=env, kind=event.kind, summary=event.summary, day=day_text,
                                 chain_id=event.chain_id, code=event.code, name=event.name, qty=event.qty, amount=event.amount,
                                 cash_after=cash_after, payload=event.payload)
        self.bus.publish("ledger", {"seq": seq, "kind": event.kind})
        return seq

    def log_once(self, env: str, key: str, event: Event) -> None:
        """1분마다 되풀이되는 알림을 하루에 한 번만 남긴다. 메모리에 두므로 재시작하면 한 번 더 남을 수 있다."""
        today = clock.now_kst().date()
        if (today, key) not in self._noted:
            self._noted = {n for n in self._noted if n[0] == today} | {(today, key)}
            self.log_event(env, event)

    # ── 엔진 제어 ──────────────────────────────────────────────────────────

    def startup(self) -> None:
        """프로세스 시작 시 호출. 저장된 설정을 지금 버전에 맞추고, 키움 환경에서 가동 중에 꺼졌다 켜졌으면 안전한 쪽(승인 대기)으로 돌린다.

        가상 계좌는 돈이 나가지 않아 하던 대로 이어 간다. 서버가 다시 켜질 때마다 확인을 기다리면 매매가 조용히 멈춘다.
        """
        st, repaired = self.kv.load_settings_checked()
        if repaired:
            self.kv.save_settings(st)
            self.log_event(st.env, Event("settings", f"지금 버전에서 쓸 수 없는 설정을 기본값으로 되돌렸습니다: {', '.join(FIELD_LABELS.get(k, k) for k in repaired)}"))
        limits, repaired_limits = self.kv.load_limits_checked()
        if repaired_limits:
            self.kv.save_limits(limits)
            self.log_event(st.env, Event("settings", f"지금 버전에서 쓸 수 없는 리스크 한도를 기본값으로 되돌렸습니다: {', '.join(FIELD_LABELS.get(k, k) for k in repaired_limits)}"))
        self.load_market()
        if st.env == "sim":
            if st.resume_check_required:
                st.resume_check_required = False
                self.kv.save_settings(st)
        elif st.state == "running" and not st.resume_check_required:
            st.resume_check_required = True
            self.kv.save_settings(st)
            self.kv.set(RESUME_REASON_KEY.format(env=st.env), {"kind": "restart"})
            self.log_event(st.env, Event("engine", "서버 재시작: 확인할 때까지 새 계획은 승인을 기다립니다. 이미 승인된 주문과 청산 매도는 그대로 나갑니다"))

    def _set_state(self, state: str, summary: str, **changes: Any) -> EngineSettings:
        st = self.settings()
        st.state = state  # type: ignore[assignment]
        for key, value in changes.items():
            setattr(st, key, value)
        self.kv.save_settings(st)
        self.log_event(st.env, Event("engine", summary, payload={"state": state}))
        self.bus.publish("status")
        return st

    def start(self) -> EngineSettings:
        if self.market is None:
            raise EngineError("일봉 데이터가 없습니다. 먼저 데이터를 갱신하세요")
        st = self._set_state("running", "엔진 가동", resume_check_required=False)
        self.kv.set(STARTED_KEY.format(env=st.env), clock.now_kst().isoformat(timespec="seconds"))
        return st

    def confirm_resume(self) -> EngineSettings:
        st = self.settings()
        st.resume_check_required = False
        self.kv.save_settings(st)
        self.log_event(st.env, Event("engine", f"확인 완료: 자동화 단계 '{AUTOMATION_LABELS[st.automation_level]}'로 돌아갑니다"))
        self.bus.publish("status")
        return st

    def pause(self) -> EngineSettings:
        st = self.settings()
        if st.state == "paused":
            return st
        if st.state == "stopped":  # 정지를 푸는 것은 가동(재인증)만 할 수 있다
            raise EngineError("정지한 엔진은 일시정지로 바꿀 수 없습니다. 다시 켜려면 '엔진 켜기'를 누르세요")
        return self._set_state("paused", "일시정지: 새로 사지 않습니다. 아직 안 나간 매수 계획은 주문할 때가 되면 취소됩니다. 이미 나간 주문과 손절·익절은 그대로 둡니다")

    def stop(self) -> dict[str, Any]:
        """정지: 새 주문을 멈추고 실행 전 주문 계획을 모두 취소한다. 보유와 보호 청산은 유지한다."""
        st = self._set_state("stopped", "정지: 아직 안 나간 매수·매도 계획을 취소합니다. 손절·익절은 계속 작동합니다")
        cancelled = self._cancel_open_intents(st.env, "정지로 취소")
        return {"state": st.state, "cancelled": cancelled}

    def liquidate(self) -> dict[str, Any]:
        """전량 매도 후 정지: 정지 처리 뒤 모든 보유 종목의 매도 계획을 만든다. 가상 계좌는 다음 거래일 시가에 판다.

        키움 계좌는 장중이면 지금 팔고, 그날 주문을 더 낼 수 없는 시각이면 다음 장이 열릴 때 판다.
        """
        from app.engine.runner import DEADLINE  # 실행기가 이 모듈을 가져다 쓰므로 여기서 불러온다

        result = self.stop()
        st = self.settings()
        now = clock.now_kst()
        with self.sf() as s, s.begin():
            portfolio = repo.load_portfolio(s, st.env, st.sim_initial_cash)
            account = repo.get_account(s, st.env, st.sim_initial_cash)
            if st.env == "sim":
                base = date.fromisoformat(account.sim_day) if account.sim_day else now.date()
            else:
                base = now.date() if now.time() >= DEADLINE else now.date() - timedelta(days=1)
            trade_date = self.next_day(base, st)
            created = len(portfolio.positions)
            # stop()이 남겨 둔 매도는 먼저 누른 전량 매도나 손절이다: 다시 만들면 같은 주식을 두 번 판다
            leaving = {r.code for r in repo.intents_for(s, st.env, trade_date=trade_date, statuses=("approved",)) if r.side == "sell"}
            for pos in portfolio.positions.values():
                if pos.code in leaving:
                    continue
                intent = Intent(id=repo.scoped(st.env, f"{base:%y%m%d}-{pos.code}-liq"), chain_id=pos.chain_id or f"{base:%y%m%d}-{pos.code}", created_on=base,
                                trade_date=trade_date, code=pos.code, name=pos.name, side="sell", qty=pos.qty, status="approved",
                                source="liquidate", technique=pos.technique, reason="전량 매도 후 정지", sector=pos.sector)
                repo.upsert_intent(s, st.env, intent)
        self.log_event(st.env, Event("engine", f"전량 매도 예약: {created}종목을 {trade_date}에 모두 팝니다", payload={"count": created}))
        return {**result, "sell_intents": created, "trade_date": trade_date.isoformat()}

    @staticmethod
    def _stoppable(s: Session, env: str) -> list[IntentRow]:
        """정지하면 취소되는 계획. 전량 매도와 보호 청산(손절·목표가, 키움 주문 실행기가 만든다)은 정지해도 그대로 낸다."""
        return [r for r in repo.intents_for(s, env, statuses=("pending_approval", "approved"))
                if r.side == "buy" or repo.row_to_intent(r).source not in ("liquidate", "protective")]

    def _cancel_open_intents(self, env: str, note: str, *, buys_only: bool = False) -> int:
        events: list[Event] = []
        with self.sf() as s, s.begin():
            for row in self._stoppable(s, env):
                if buys_only and row.side == "sell":
                    continue
                row.status = "cancelled"
                row.decided_at = clock.now_kst().isoformat(timespec="seconds")
                events.append(Event("expire", f"{note}: {'매수' if row.side == 'buy' else '매도'} 계획 {row.qty}주", row.code, row.name, row.chain_id, qty=row.qty))
        for event in events:
            self.log_event(env, event)
        return len(events)

    # ── 환경 전환 ──────────────────────────────────────────────────────────

    LIVE_CONFIRM_PHRASE = "실전 매매를 시작합니다"

    @staticmethod
    def runner_available(env: str) -> bool:
        """키움 주문 실행기를 그 환경에서 쓸 수 있는지(모의투자·실전)."""
        return env in RUNNER_ENVS

    def switch_env(self, target: str, confirm: str = "", *, leave_holdings: bool = False) -> EngineSettings:
        """환경 전환. 실전은 키·서버 잠금 해제·확인 문구가 모두 있어야 한다(재인증은 API 계층이 확인)."""
        st = self.settings()
        if target not in ENV_LABELS:
            raise EngineError("알 수 없는 환경입니다")
        if target == st.env:
            return st
        if target != "sim":
            if not self.config.has_kiwoom_keys(target):  # type: ignore[arg-type]
                raise EngineError(f"키움 {ENV_LABELS[target]} 앱키가 서버에 설정되지 않았습니다")
            if target == "live":
                if not self.config.allow_live_trading:
                    raise EngineError("서버 환경변수 ALLOW_LIVE_TRADING=true가 없어 실전으로 전환할 수 없습니다")
                if confirm.strip() != self.LIVE_CONFIRM_PHRASE:
                    raise EngineError("확인 문구가 일치하지 않습니다")
            if not self.runner_available(target):
                raise EngineError(f"{ENV_LABELS[target]} 주문 실행기는 아직 열려 있지 않습니다. 모의투자에서 주문·체결을 검증한 뒤에 엽니다")
        if self._active_orders(st.env):
            # 떠나면 실행기가 그 환경을 돌지 않아 체결을 놓친다
            raise EngineError(f"{ENV_LABELS[st.env]}에 아직 끝나지 않은 주문이 있습니다. 엔진을 정지하고 1~2분 뒤 미체결이 취소되면 바꾸세요")
        previous = st.env
        if previous != "sim" and not leave_holdings:
            with self.sf() as s:
                held = len(repo.load_portfolio(s, previous, st.sim_initial_cash).positions)
            if held:
                raise EngineError(f"{ENV_LABELS[previous]} 계좌에 {held}종목을 들고 있습니다. 바꾸면 이 종목들의 손절 감시가 멈춥니다. "
                                  "손절은 키움 앱에서 직접 해야 합니다", code="holdings_left")
        st.env = target  # type: ignore[assignment]
        st.state = "stopped"
        st.resume_check_required = False  # 엔진을 켤 때 사람이 다시 확인한다
        if target == "sim":
            st.automation_level = self.kv.get(SIM_LEVEL_KEY, st.automation_level)
        else:
            if previous == "sim":
                self.kv.set(SIM_LEVEL_KEY, st.automation_level)
            st.automation_level = min(st.automation_level, 1)  # 주문이 나가는 환경은 승인 단계부터 다시 시작한다
        self.kv.save_settings(st)
        self.log_event(target, Event("engine", f"환경 전환: {ENV_LABELS[previous]} → {ENV_LABELS[target]} "
                                               f"(엔진 정지, 자동화 '{AUTOMATION_LABELS[st.automation_level]}')"))
        self.bus.publish("status")
        return st

    def _active_orders(self, env: str) -> int:
        """오늘 키움에 나가 있거나 접수 여부를 확인 중인 주문 수."""
        if env not in RUNNER_ENVS:
            return 0
        with self.sf() as s:
            rows = repo.intents_for(s, env, trade_date=clock.now_kst().date())
            return sum(1 for r in rows if repo.row_to_intent(r).order_state in ACTIVE_ORDER_STATES)

    # ── 키움 주문 실행기 ───────────────────────────────────────────────────

    async def broker_runner(self) -> BrokerRunner:
        from app.engine.runner import BrokerRunner  # 실행기가 이 모듈을 가져다 쓰므로 여기서 불러온다

        env = self.settings().env
        if not self.runner_available(env):
            raise EngineError(f"{ENV_LABELS[env]}에는 키움 주문 실행기가 없습니다")
        if self._broker_factory is not None:
            return BrokerRunner(self, self._broker_factory(env))
        broker_for = getattr(self.provider, "broker_for", None)
        if broker_for is None:
            raise EngineError("키움 시세 공급자를 쓰지 않는 설정이라 주문을 낼 수 없습니다")
        return BrokerRunner(self, await broker_for(env))

    async def broker_tick(self, now: datetime) -> DayResult | None:
        """장중에 스케줄러가 틱(1분)마다 부른다. 키움 환경이 아니면 아무것도 하지 않는다."""
        if not self.runner_available(self.settings().env):
            return None
        runner = await self.broker_runner()
        async with self._runner_lock:
            return await runner.tick(now)

    async def close_broker_day(self, day: date) -> dict[str, Any]:
        """키움 환경의 장 마감 처리. 일봉을 갱신한 뒤 스케줄러가 부른다.

        늦게 온 체결 반영과 남은 주문 정리 → 장 마감 처리(추적 손절·보유 일수·자산 기록) → 증권사 잔고와 대사 → 장후 심의.
        증권사를 부르는 단계가 실패해도 장부 처리와 장후 심의는 한다(다음 날 주문 계획이 빠지지 않게).
        서버가 꺼져 지나간 거래일은 장 마감 기록만 차례로 채우고, 심의는 마지막 날만 한다.
        """
        if self.market is None or (t := self.market.cal_index(day)) is None:
            raise EngineError(f"{day} 일봉이 없어 장 마감 처리를 할 수 없습니다")
        st = self.settings()
        env = st.env
        with self.sf() as s, s.begin():
            closed = repo.get_account(s, env, st.sim_initial_cash).sim_day
        if closed is not None and closed >= day.isoformat():
            await self.plan_missing()
            return {"day": day.isoformat(), "fills": 0, "halted": False}
        runner = await self.broker_runner()
        today = clock.now_kst().date()
        result = DayResult()
        self._close_unseen_plans(env, upto=day, today=today)
        before = self.market.cal_index(date.fromisoformat(closed)) if closed is not None else None
        for k in range(t if before is None else before + 1, t + 1):
            d = self.market.calendar[k]
            if d == today:  # 증권사는 오늘 체결만 알려 준다
                async with self._runner_lock:
                    try:
                        result = await runner.tick(datetime.combine(day, time(15, 40), tzinfo=clock.KST), closing=True)
                    except Exception as exc:  # noqa: BLE001 - 장부 처리와 장후 심의는 계속한다
                        self.log_event(env, Event("error", f"장 마감 뒤 체결을 확인하지 못했습니다: {explain(exc)}. 늦게 온 체결이 빠졌을 수 있으니 키움 앱의 잔고와 비교하세요",
                                                        payload={"error": repr(exc)}), day=day)
            events: list[Event] = []
            with self.sf() as s, s.begin():
                portfolio = repo.load_portfolio(s, env, st.sim_initial_cash)
                account = repo.get_account(s, env, st.sim_initial_cash)
                for code, old, new in end_of_day(d, portfolio, self._bars_on(d, set(portfolio.positions))):
                    pos = portfolio.positions[code]
                    events.append(Event("stop_raise", f"추적 손절 상향 {old:,}원 → {new:,}원", code, pos.name, pos.chain_id))
                equity = self._record_close(s, env, d, k, portfolio, account, float(account.initial_cash))
            for event in events:
                self.log_event(env, event, day=d)

        try:
            problems = await runner.reconcile()
        except Exception as exc:  # noqa: BLE001 - 대사를 못 하면 불일치로 보고 안전한 쪽으로 간다
            log.warning("대사 실패: %s", exc)
            problems = [f"키움 잔고를 읽지 못했습니다({explain(exc)})"]
        st = self.settings()
        if problems:
            st.resume_check_required = True
            self.kv.save_settings(st)
            self.kv.set(RESUME_REASON_KEY.format(env=env), {"kind": "mismatch", "problems": problems})
            self.log_event(env, Event("error", "키움 잔고와 장부가 맞는지 확인이 필요합니다: " + " · ".join(problems)
                                      + ". 키움 앱에서 보유 수량과 현금을 확인하세요. 확인할 때까지 새 계획은 승인을 기다립니다", payload={"problems": problems}), day=day)

        halted = False
        summary: dict[str, Any] = {}
        if st.state == "stopped":
            self.log_event(env, Event("cycle", "엔진이 정지 상태라 장후 심의를 건너뜁니다(보호 청산만 처리)"), day=day)
        else:
            summary, halted = await self._after_close(day, t, st, self.engine_config(st))
        self.bus.publish("status")
        return {"day": day.isoformat(), "fills": len(result.fills), "equity": round(equity), "halted": halted,
                "mismatches": problems, **summary}

    def _close_unseen_plans(self, env: str, *, upto: date, today: date) -> None:
        """장중에 돌지 못한 날의 주문 계획을 끝낸다. 그대로 두면 승인 대기나 미체결로 영영 남는다."""
        events: list[tuple[Event, str]] = []
        with self.sf() as s, s.begin():
            for row in repo.intents_for(s, env):
                it = repo.row_to_intent(row)
                active = it.order_state in ACTIVE_ORDER_STATES
                if it.trade_date > upto or it.trade_date == today or not (active or row.status in ("pending_approval", "approved")):
                    continue
                side = f"{'매수' if row.side == 'buy' else '매도'} {row.qty}주"
                if not active and row.status == "approved" and it.source == "liquidate":
                    note = carry_liquidation(row, self.next_day(today - timedelta(days=1), self.settings()))  # 오늘 장이 있으면 오늘
                    events.append((Event("skip", note, row.code, row.name, row.chain_id, qty=row.qty), it.trade_date.isoformat()))
                    continue
                if active:
                    row.status, kind = "filled" if it.filled_qty else "skipped", "error"
                    note = "그날 서버가 돌지 않아 체결을 확인하지 못했습니다. 증권사 잔고와 대조하세요"
                elif row.status == "pending_approval":
                    row.status, kind, note = "expired", "expire", "승인하지 않아 만료"
                else:
                    row.status, kind, note = "skipped", "skip", "그날 서버가 돌지 않아 주문을 내지 못했습니다"
                repo.update_intent_body(s, row, note=note, order_state="done" if active else it.order_state)
                events.append((Event(kind, f"{side}: {note}", row.code, row.name, row.chain_id, qty=row.qty), row.trade_date))
        for event, day in events:
            self.log_event(env, event, day=date.fromisoformat(day))

    # ── 승인 ───────────────────────────────────────────────────────────────

    def _price_moved(self, it: Intent) -> str:
        """오늘 시가에 사는 계획을 장중에 승인할 때, 지금 가격이 계획한 가격과 한도 넘게 다르면 그 내용. 돌파·지정가 계획은 주문이 가격을 확인한다."""
        quote = self.live_quotes().get(it.code)
        if it.side != "buy" or it.entry_type != "open" or quote is None or not it.est_price or it.trade_date != clock.now_kst().date():
            return ""
        gap = quote.price / it.est_price - 1
        if abs(gap) <= self.limits().price_recheck_pct:
            return ""
        return (f"지금 가격 {quote.price:,}원이 계획한 {it.est_price:,.0f}원보다 {abs(gap) * 100:.1f}% {'높습니다' if gap > 0 else '낮습니다'}. "
                "그래도 사려면 한 번 더 승인하세요")

    def decide_intent(self, intent_id: str, approve: bool, note: str = "", *, accept_price: bool = False) -> dict[str, Any]:
        from app.engine.runner import DEADLINE  # 실행기가 이 모듈을 가져다 쓰므로 여기서 불러온다

        st, now = self.settings(), clock.now_kst()
        with self.sf() as s, s.begin():
            row = s.get(IntentRow, intent_id)
            if row is None or row.env != st.env:
                raise EngineError("주문 계획을 찾을 수 없습니다")
            if row.status != "pending_approval":
                raise EngineError(f"이미 끝난 계획입니다. 지금 상태는 '{INTENT_STATUS.get(row.status, row.status)}'입니다", code="ended")
            if approve and row.trade_date == now.date().isoformat() and now.time() >= DEADLINE:  # 종가를 보고 그날 시가에 산 것으로 적히지 않게
                raise EngineError(f"승인 기한({DEADLINE:%H:%M})이 지났습니다. 이 계획은 장 마감 처리 때 사라집니다")
            if approve and not accept_price and (moved := self._price_moved(repo.row_to_intent(row))):
                raise EngineError(moved, code="price_moved")
            row.status = "approved" if approve else "rejected"
            row.decided_at = clock.now_kst().isoformat(timespec="seconds")
            side = "매수" if row.side == "buy" else "매도"
            summary = f"{side} {row.qty}주 {'승인' if approve else '거절'}" + (f" · {note}" if note else "")
            event = Event("approve" if approve else "reject", summary, row.code, row.name, row.chain_id, qty=row.qty)
            data = repo.intent_to_dict(row)
        self.log_event(st.env, event)
        self.bus.publish("status")
        return data

    # ── 시뮬레이션 진행 ────────────────────────────────────────────────────

    def next_day(self, day: date, st: EngineSettings) -> date:
        if self.market is not None:
            t = self.market.cal_index(day)
            if t is not None and t + 1 < len(self.market.calendar):
                return self.market.calendar[t + 1]
        return clock.next_trading_day(day, self.holidays(st))

    def sim_reset(self, start: date | None = None, initial_cash: int | None = None) -> dict[str, Any]:
        st = self.settings()
        if initial_cash is not None:
            st = self.update_settings({"sim_initial_cash": initial_cash})
        with self.sf() as s, s.begin():
            repo.reset_env(s, "sim", st.sim_initial_cash)
        self.kv.set("sim_start", start.isoformat() if start else None)
        self.kv.set(CAUGHT_UP_KEY, None)  # 과거 구간을 고르면 최신까지 온 뒤부터 다시 자동으로 따라간다
        self.kv.set(LAST_CYCLE_KEY.format(env="sim"), None)
        # 원장은 지우지 않는다. 대신 "이번 실행은 여기서부터"라는 경계를 남겨, 화면과 판단 사슬에 지난 실행의 줄이 섞이지 않게 한다.
        self.kv.set(LEDGER_EPOCH_KEY, self.ledger.last_seq("sim"))
        self._set_state("stopped", f"시뮬레이션 초기화: 시작 자금 {st.sim_initial_cash:,}원" + (f", 시작일 {start}" if start else ""))
        return {"start": start.isoformat() if start else None, "initial_cash": st.sim_initial_cash}

    # ── 증권사 키 ───────────────────────────────────────────────────────────

    def note_broker_key(self, env: str, app_key: str, previous_app_key: str) -> bool:
        """증권사 키를 저장한 뒤 부른다. 장부를 연 때와 다른 앱키면 다음 틱에 새 계좌 잔고로 장부를 다시 열도록 걸어 둔다.

        previous_app_key: 저장하기 전에 쓰던 앱키. 지문을 남기기 전에 연결한 장부는 이것을 연결 때의 키로 본다.
        반환: 다시 열기가 걸려 있는지.
        """
        from app.engine.runner import LINK_KEY_FP, LINKED_KEY, RELINK_KEY, key_fingerprint

        if not self.kv.get(LINKED_KEY.format(env=env)):
            return False  # 아직 연결 전이면 첫 틱이 새 키로 연다
        linked = self.kv.get(LINK_KEY_FP.format(env=env))
        if not linked:  # 연결 때의 키를 지금 적어 둔다: 새 키를 한 번 더 저장해도 다시 열기가 풀리지 않게
            linked = key_fingerprint(previous_app_key)
            self.kv.set(LINK_KEY_FP.format(env=env), linked)
        changed = key_fingerprint(app_key) != linked
        was_pending = bool(self.kv.get(RELINK_KEY.format(env=env)))
        self.kv.set(RELINK_KEY.format(env=env), clock.now_kst().isoformat(timespec="seconds") if changed else None)
        if changed and not was_pending:
            self.log_event(env, Event("broker", "키움 키가 바뀌었습니다. 다음 장 시작 때 새 계좌의 주문가능금액으로 장부를 다시 엽니다"))
        elif was_pending and not changed:
            self.log_event(env, Event("broker", "장부를 연 때의 키로 돌아와 장부 다시 열기를 취소했습니다"))
        return changed

    def broker_link(self, env: str) -> dict[str, Any]:
        """설정 화면용: 이 환경의 장부를 언제 열었는지, 다시 열기가 걸려 있는지."""
        from app.engine.runner import LINKED_KEY, RELINK_KEY

        return {"linked_at": self.kv.get(LINKED_KEY.format(env=env)), "relink_pending": bool(self.kv.get(RELINK_KEY.format(env=env)))}

    # ── 입금 ───────────────────────────────────────────────────────────────

    def deposits(self) -> dict[str, Any]:
        st = self.settings()
        with self.sf() as s, s.begin():
            account = repo.get_account(s, st.env, st.sim_initial_cash)
            rows = s.execute(select(DepositRow).where(DepositRow.env == st.env).order_by(DepositRow.id.desc())).scalars().all()
            items = [repo.deposit_to_dict(r) for r in rows]
            initial = int(account.initial_cash)
            invested, withdrawn = repo.money_in_out(initial, repo.deposit_list(s, st.env))
        return {"env": st.env, "initial_cash": initial, "total": sum(d["amount"] for d in items), "invested": invested, "withdrawn": withdrawn, "items": items}

    async def record_deposit(self, amount: int, note: str = "", actor: str = "") -> dict[str, Any]:
        """계좌에 더 넣은 돈을 장부 현금에 더한다. 음수면 뺀 돈이다. 키움 환경은 더한 장부 현금이 증권사 주문가능금액을 넘지 않을 때만 받는다."""
        # 실행기가 이 모듈을 가져다 쓰므로 여기서 불러온다
        from app.engine.runner import CASH_TOLERANCE, LINKED_KEY

        st = self.settings()
        env = st.env
        broker = env != "sim"
        if broker and not self.kv.get(LINKED_KEY.format(env=env)):
            raise EngineError(f"{ENV_LABELS[env]} 계좌가 아직 연결되지 않았습니다. 첫 장이 열려 계좌가 연결된 뒤에 기록하세요")
        # 체결 반영·장 마감 기록과 겹쳐 장부 현금을 덮어쓰지 않게, 그 일을 하는 쪽과 같은 잠금을 잡는다
        async with self._runner_lock if broker else self._lock:
            broker_cash = (await (await self.broker_runner()).broker.account()).cash if broker else None
            with self.sf() as s, s.begin():
                account = repo.get_account(s, env, st.sim_initial_cash)
                if account.cash + amount < 0:
                    raise EngineError(f"장부 현금 {int(account.cash):,}원보다 많이 뺄 수 없습니다")
                if amount > 0 and broker_cash is not None and account.cash + amount > broker_cash + CASH_TOLERANCE:
                    raise EngineError(f"장부 현금 {int(account.cash):,}원에 {amount:,}원을 더하면 증권사 주문가능금액 {broker_cash:,}원보다 많아집니다. "
                                      "입금이 증권사에 들어왔는지 확인하세요. 장중에 걸린 매수 주문이 있으면 장 마감 뒤에 다시 하세요")
                prices = self.market.prices_on(date.fromisoformat(account.sim_day) if not broker and account.sim_day else self.market.last_day()) if self.market else {}
                if broker:
                    prices |= {c: float(q.price) for c, q in self.live_quotes().items()}
                equity = repo.load_portfolio(s, env, st.sim_initial_cash).equity(prices)
                row = repo.add_deposit(s, env, amount, equity=equity, note=note, actor=actor)
                result = repo.deposit_to_dict(row)
                cash_after = int(account.cash)
        done = f"{amount:,}원을 장부 현금에 더했습니다" if amount > 0 else f"출금: {-amount:,}원을 장부 현금에서 뺐습니다"  # 적요 이름이 '입출금'이라 뺀 돈은 먼저 밝힌다
        summary = done + (f" · {note}" if note else "")
        self.log_event(env, Event("deposit", summary, amount=amount, payload={"deposit_id": result["id"], "broker_cash": broker_cash}),
                       cash_after=cash_after)
        self.bus.publish("status")
        return result

    def next_sim_day(self) -> tuple[date | None, bool]:
        """(다음에 처리할 거래일, 첫 처리 여부). 처리할 날이 없으면 (None, False)."""
        assert self.market is not None
        calendar = self.market.calendar
        st = self.settings()
        with self.sf() as s, s.begin():
            account = repo.get_account(s, "sim", st.sim_initial_cash)
            last = account.sim_day
        if last is None:
            start_text = self.kv.get("sim_start")
            if start_text:
                start = date.fromisoformat(start_text)
                day = next((d for d in calendar if d >= start), None)
                return day, True
            return calendar[-1], True
        t = self.market.cal_index(date.fromisoformat(last))
        if t is None or t + 1 >= len(calendar):
            return None, False
        return calendar[t + 1], False

    async def advance(self, days: int = 1, *, auto_approve: bool = False, rules_only: bool = False) -> list[dict[str, Any]]:
        """시뮬레이션을 거래일 단위로 진행한다. auto_approve는 과거 구간 재생용(승인 대기를 자동 승인).

        rules_only: AI에게 묻지 않고 규칙으로 판단한다. 밀린 날을 따라잡을 때 쓴다(지난 날 심의에 하루 예산을 다 쓰면 정작 오늘을 못 묻는다).
        """
        if self.market is None:
            raise EngineError("일봉 데이터가 없습니다. 먼저 데이터를 갱신하세요")
        if self.settings().env != "sim":
            raise EngineError("거래일 진행은 시뮬레이션에서만 쓸 수 있습니다")
        results: list[dict[str, Any]] = []
        async with self._lock:
            try:
                for _ in range(max(1, min(days, 250))):
                    day, first = self.next_sim_day()
                    if day is None:
                        break
                    self.busy = f"{day} 처리 중"
                    self.bus.publish("status")
                    results.append(await self._advance_one(day, first=first, auto_approve=auto_approve, rules_only=rules_only))
                    if self.settings().state == "stopped" and results[-1].get("halted"):
                        break
                    await asyncio.sleep(0)
            except Exception as exc:  # noqa: BLE001 - 어떤 오류든 기록하고 다시 올린다
                self.last_error = f"거래일을 처리하다 멈췄습니다: {explain(exc)}"
                self.log_event("sim", Event("error", self.last_error, payload={"error": repr(exc)}))
                raise
            finally:
                self.busy = ""
                self.bus.publish("status")
        if not results:
            raise EngineError("처리할 새 거래일이 없습니다. 장 마감 뒤 데이터를 갱신하면 다음 거래일을 처리할 수 있습니다")
        self.last_error = ""
        sim_day, behind = self.sim_lag()
        if sim_day is not None and behind == 0:
            self.kv.set(CAUGHT_UP_KEY, sim_day)
        return results

    def sim_following(self) -> bool:
        """가상 계좌가 최신 거래일을 따라가던 중인지. 과거 구간을 재생하던 중이면 False다(사람이 진행한다)."""
        sim_day, behind = self.sim_lag()
        if sim_day is None:
            return not self.kv.get("sim_start")
        caught = self.kv.get(CAUGHT_UP_KEY)
        return behind <= 1 or (caught is not None and sim_day >= caught)

    def unplanned_day(self) -> date | None:
        """장 마감 기록은 있는데 장후 심의를 마치지 못한 거래일(심의 중 오류·재시작, 정지했다 다시 켠 날). 없으면 None."""
        st = self.settings()
        sim_day = self.sim_day()
        last = self.kv.get(LAST_CYCLE_KEY.format(env=st.env))
        if st.state == "stopped" or self.market is None or sim_day is None or (last is not None and last["day"] >= sim_day):
            return None
        if last is None and self._behind_days(sim_day) > 0:
            return None  # 심의 기록을 남기지 않던 때의 계좌다: 밀린 날부터 처리하면 기록이 생긴다
        day = date.fromisoformat(sim_day)
        return day if self.market.cal_index(day) is not None else None

    async def plan_missing(self, *, rules_only: bool = False) -> bool:
        """빠진 장후 심의가 있으면 그것만 다시 한다. 반환: 새로 했는지. rules_only: 주문할 날이 이미 지난 심의라 AI에게 묻지 않는다."""
        async with self._lock:
            day = self.unplanned_day()
            if day is None:
                return False
            assert self.market is not None
            st = self.settings()
            if rules_only:
                st.decider = "rules"
            t = self.market.cal_index(day)
            assert t is not None
            self.log_event(st.env, Event("engine", f"{day} 장후 심의가 빠져 있어 다시 합니다"), day=day)
            await self._after_close(day, t, st, self.engine_config(st))
            self.last_error = ""
        self.bus.publish("status")
        return True

    def sim_lag(self) -> tuple[str | None, int]:
        """(시뮬레이션이 마지막으로 처리한 거래일, 최신 일봉보다 며칠 뒤인지)."""
        st = self.settings()
        with self.sf() as s, s.begin():
            sim_day = repo.get_account(s, "sim", st.sim_initial_cash).sim_day
        return sim_day, self._behind_days(sim_day)

    async def _advance_one(self, day: date, *, first: bool, auto_approve: bool, rules_only: bool = False) -> dict[str, Any]:
        assert self.market is not None
        env = "sim"
        st = self.settings()
        if rules_only:
            st.decider = "rules"
        cfg = self.engine_config(st)
        market = self.market
        t = market.cal_index(day)
        assert t is not None
        events: list[tuple[Event, int | None]] = []  # (이벤트, 현금 잔액)
        fills_count = 0

        # 1) 오늘 주문 계획 체결 + 장 마감 처리
        with self.sf() as s, s.begin():
            portfolio = repo.load_portfolio(s, env, st.sim_initial_cash)
            account = repo.get_account(s, env, st.sim_initial_cash)
            # 예상 못 한 휴장으로 거래일이 밀린 계획도 오늘 체결한다(그날로만 찾으면 영영 남는다)
            rows = [r for r in repo.intents_for(s, env, statuses=("pending_approval", "approved")) if r.trade_date <= day.isoformat()]
            for row in rows:
                row.trade_date = day.isoformat()
                if row.status == "pending_approval":
                    if auto_approve:
                        row.status = "approved"
                        events.append((Event("approve", "재생 구간 자동 승인", row.code, row.name, row.chain_id, qty=row.qty), None))
                    else:
                        row.status = "expired"
                        events.append((Event("expire", f"승인하지 않아 만료: {'매수' if row.side == 'buy' else '매도'} {row.qty}주", row.code, row.name, row.chain_id, qty=row.qty), None))
                if row.status == "approved" and row.side == "buy" and st.state != "running":
                    row.status = "cancelled"
                    events.append((Event("expire", f"엔진이 {STATE_LABELS[st.state]} 상태라 매수하지 않음", row.code, row.name, row.chain_id, qty=row.qty), None))
            intents = [repo.row_to_intent(r) for r in rows if r.status == "approved"]
            bars = self._bars_on(day, set(portfolio.positions) | {it.code for it in intents})
            cash = portfolio.cash
            if not first:
                confirmed = {it.id: it.confirmed_at for it in intents if it.confirmed_at}
                day_result = execute_day(day, portfolio, intents, bars, cfg.costs)
                for fill in day_result.fills:
                    repo.save_fill(s, env, fill)
                    fills_count += 1
                    cash += -(fill.amount + fill.fee) if fill.side == "buy" else fill.amount - fill.fee - fill.tax
                    events.append((fill_event(fill, confirmed_at=confirmed.get(fill.intent_id or "")), cash))
                for intent, why in day_result.skipped:
                    events.append((Event("skip", f"체결되지 않음: {why}", intent.code, intent.name, intent.chain_id, qty=intent.qty), None))
                for intent in intents:
                    repo.sync_intent_status(s, intent)
                for code, before, after in end_of_day(day, portfolio, bars):
                    pos = portfolio.positions[code]
                    events.append((Event("stop_raise", f"추적 손절 상향 {before:,}원 → {after:,}원", code, pos.name, pos.chain_id), None))
            equity = self._record_close(s, env, day, t, portfolio, account, float(st.sim_initial_cash))
        for event, cash_after in events:
            self.log_event(env, event, day=day, cash_after=cash_after)

        # 2) 장 마감 뒤 사이클
        halted = False
        cycle_summary: dict[str, Any] = {}
        if st.state == "stopped":
            self.log_event(env, Event("cycle", "엔진이 정지 상태라 장후 심의를 건너뜁니다(보호 청산만 처리)"), day=day)
        else:
            cycle_summary, halted = await self._after_close(day, t, st, cfg)
        self.bus.publish("status")
        return {"day": day.isoformat(), "fills": fills_count, "equity": round(equity), "halted": halted, **cycle_summary}

    def _bars_on(self, day: date, codes: set[str]) -> dict[str, DayBar]:
        """그날 일봉. 봉이 없는 종목(거래 정지 등)은 빠진다."""
        assert self.market is not None
        bars = {}
        for code in codes:
            feat = self.market.stocks.get(code)
            i = feat.index_of(day) if feat is not None else None
            if feat is not None and i is not None:
                bars[code] = feat.bar(i)
        return bars

    def _record_close(self, s: Session, env: str, day: date, t: int, portfolio: Portfolio, account: AccountRow, base_cash: float) -> float:
        """장 마감 기록: 보유·현금 저장, 그날 자산과 코스피 비교값, 처리한 거래일. 반환: 그날 자산."""
        assert self.market is not None
        market = self.market
        prices = market.prices_on(day)
        equity = portfolio.equity(prices)
        portfolio.peak_equity = max(portfolio.peak_equity, equity)
        repo.save_portfolio(s, env, portfolio, int(account.initial_cash))
        first_row = s.execute(select(EquityRow.d).where(EquityRow.env == env).order_by(EquityRow.d).limit(1)).scalar_one_or_none()
        base_day = date.fromisoformat(first_row) if first_row else day
        kospi = market.indexes["KOSPI"]
        base_t = market.cal_index(base_day) or t
        benchmark = base_cash * float(kospi.close[t]) / float(kospi.close[base_t])
        for after, amount, _ in repo.deposit_list(s, env):  # 입금은 들어온 날 코스피를 산 것으로 친다
            dep_t = market.cal_index(date.fromisoformat(after)) if after else None
            benchmark += amount * float(kospi.close[t]) / float(kospi.close[base_t if dep_t is None else dep_t])
        repo.save_equity(s, env, day, equity, portfolio.cash, portfolio.exposure(prices), benchmark)
        account.sim_day = day.isoformat()
        return equity

    async def _after_close(self, day: date, t: int, st: EngineSettings, cfg: EngineConfig) -> tuple[dict[str, Any], bool]:
        assert self.market is not None
        env = st.env
        market = self.market
        next_day = self.next_day(day, st)
        with self.sf() as s, s.begin():
            portfolio = repo.load_portfolio(s, env, st.sim_initial_cash)
            history = [h for h in repo.equity_history(s, env) if h[0] < day]
            exits = repo.recent_exits(s, env)
            open_rows = repo.intents_for(s, env, trade_date=next_day, statuses=("pending_approval", "approved"))
            pending_codes = frozenset(r.code for r in open_rows if r.side == "buy")
            leaving = {r.code for r in open_rows if repo.row_to_intent(r).source == "liquidate"}
        draft = prepare_cycle(day, next_day, market, self.regimes[t], portfolio, cfg, equity_history=history, recent_exits=exits,
                              prefilter=self.prefilter(cfg), pending_codes=pending_codes, data_complete=not self.missing_bars(day), etf_gap=self.etf_gap(),
                              previous_day=market.calendar[t - 1] if t > 0 else None)
        # 전량 매도를 누른 뒤 엔진을 다시 켰다: 이미 팔기로 한 주식은 매도 계획을 또 만들지 않는다
        draft.holdings = [h for h in draft.holdings if h.info.code not in leaving]
        draft.etf_orders = [it for it in draft.etf_orders if it.code not in leaving]
        if st.decider == "rules":
            entries, holds = rules_decisions(draft)
        elif st.decider == "hybrid":
            entries, holds = await self._branch_decisions(draft, st)
        else:
            entries, holds = await self._ai_decisions(draft, st)
        st = self.settings()  # AI가 답하는 몇 분 사이에 사람이 정지·전량 매도를 누르거나 단계를 바꿨을 수 있다
        cycle = finalize_cycle(draft, entries, holds, portfolio, cfg, pending_codes=pending_codes)
        for it in cycle.intents:
            it.id = repo.scoped(env, it.id)
        for r in cycle.records:
            r.id = repo.scoped(env, r.id)
            r.intent_id = repo.scoped(env, r.intent_id) if r.intent_id else None

        expires_at = datetime.combine(next_day, datetime.min.time(), tzinfo=clock.KST).replace(hour=15, minute=20).isoformat(timespec="seconds")
        approval_events: list[Event] = []
        with self.sf() as s, s.begin():
            if draft.breaker.rebase_peak:
                repo.get_account(s, env, st.sim_initial_cash).peak_equity = draft.equity
            for record in cycle.records:
                repo.save_decision(s, env, record)
            for intent in cycle.intents:
                intent.status, note = self._initial_status(intent, st)
                if note:
                    intent.note = note
                intent.decision_id = next((r.id for r in cycle.records if r.intent_id == intent.id), None)
                repo.upsert_intent(s, env, intent, expires_at if intent.status == "pending_approval" else None)
                side = "매수" if intent.side == "buy" else "매도"
                if intent.status == "pending_approval":
                    approval_events.append(Event("intent", f"{side} {intent.qty}주 승인 대기 · {next_day.month}월 {next_day.day}일 15:20까지", intent.code, intent.name, intent.chain_id, qty=intent.qty))
                elif intent.status == "notified":
                    approval_events.append(Event("intent", f"알림만: {side} {intent.qty}주 계획(주문하지 않음)", intent.code, intent.name, intent.chain_id, qty=intent.qty))
                elif intent.status == "cancelled":
                    approval_events.append(Event("expire", note, intent.code, intent.name, intent.chain_id, qty=intent.qty))
            kv_put(s, LAST_CYCLE_KEY.format(env=env), {
                "day": day.isoformat(), "next_day": next_day.isoformat(), "breaker": draft.breaker.to_dict(), "signalled": draft.signalled, "candidates": len(draft.candidates),
                "buys": sum(1 for it in cycle.intents if it.side == "buy"), "on_hold": sum(1 for r in cycle.records if r.decision.status != "ok")})
        for event in [*cycle.events[:-1], *approval_events, cycle.events[-1]]:
            self.log_event(env, event, day=day)

        halted = False
        if draft.breaker.halt_engine and st.state != "stopped":
            self._set_state("stopped", "낙폭 한도에 닿아 엔진을 정지했습니다. 설정과 보유 종목을 점검하세요")
            self._cancel_open_intents(env, "엔진 정지로 취소", buys_only=True)  # 손실이 커서 멈춘 것이라 청산 규칙 매도는 그대로 낸다
            halted = True
        last = cycle.events[-1].payload
        return {"candidates": last.get("candidates", 0), "buys": last.get("buys", 0), "sells": last.get("sells", 0),
                "regime": draft.regime.label}, halted

    def _initial_status(self, intent: Intent, st: EngineSettings) -> tuple[str, str]:
        """자동화 단계에 따른 주문 계획의 첫 상태. 청산 규칙·전량 매도는 단계와 상관없이 실행한다."""
        if st.state == "stopped":  # 정지 단추는 심의가 끝나기 전에 눌렀어도 계획을 모두 취소한다
            return "cancelled", "심의하는 사이 엔진을 정지해 취소했습니다"
        if intent.source in ("rule_exit", "liquidate", "protective"):
            return "approved", ""
        if intent.side == "buy" and st.state != "running":
            return "cancelled", f"엔진이 {STATE_LABELS[st.state]} 상태라 매수 계획을 만들지 않습니다"
        level = min(st.automation_level, 1) if st.resume_check_required else st.automation_level
        if level == 0:
            return "notified", ""
        if level == 1:
            return "pending_approval", ""
        if intent.side == "sell":
            return "approved", ""
        if level == 2 and intent.qty * intent.est_price > st.auto_max_order_value:
            return "pending_approval", ""
        return "approved", ""

    def make_llm(self, st: EngineSettings) -> LlmClient:
        if self._llm_factory is not None:
            return self._llm_factory(st)
        return AnthropicLlm(self.config.anthropic_api_key.get_secret_value(), model=st.ai_model, effort=st.ai_effort)

    async def _ai_decisions(self, draft: CycleDraft, st: EngineSettings) -> tuple[dict[str, tuple[Decision, dict | None]], dict[str, tuple[Decision, dict | None]]]:
        entries: dict[str, tuple[Decision, dict | None]] = {}
        holds: dict[str, tuple[Decision, dict | None]] = {}
        review_targets = [h for h in draft.holdings if h.needs_review]
        # 국면과 따로 움직이는 기법은 AI 심의 없이 규칙으로(docs/research/09). AI가 없거나 실패해도 그대로다
        for cand in draft.candidates:
            if cand.primary.key in REGIME_FREE:
                entries[cand.info.code] = (rules_entry(cand), None)
        ai_cands = [c for c in draft.candidates if c.primary.key not in REGIME_FREE]
        if not ai_cands and not review_targets:
            return entries, holds
        try:
            llm = self.make_llm(st)
        except LlmError as exc:
            for cand in ai_cands:
                entries[cand.info.code] = (Decision(cand.info.code, cand.info.name, "entry", "HOLD", "very_low", thesis="AI 판단을 받지 못해 보류합니다",
                                                    source="ai", status="review", status_detail=str(exc)), None)
            for h in review_targets:
                holds[h.info.code] = (Decision(h.info.code, h.info.name, "holding", "HOLD", "very_low", thesis="AI 판단을 받지 못해 보류합니다",
                                               source="ai", status="review", status_detail=str(exc)), None)
            return entries, holds
        budget = BudgetGuard(self.sf, st.env, st.ai_daily_budget_usd)
        try:
            for h in review_targets:
                self.busy = f"AI 위원회: {h.info.name} 보유 재심의"
                self.bus.publish("status")
                decision, transcript = await deliberate_holding(h.context, llm, budget, depth=st.ai_depth)
                holds[h.info.code] = (decision, transcript.to_dict())
            for cand in ai_cands:
                self.busy = f"AI 위원회: {cand.info.name} 심의"
                self.bus.publish("status")
                decision, transcript = await deliberate_entry(cand.context, llm, budget, depth=st.ai_depth)
                entries[cand.info.code] = (decision, transcript.to_dict())
        finally:
            await close_llm(llm)
        return entries, holds

    async def _branch_decisions(self, draft: CycleDraft, st: EngineSettings) -> tuple[dict[str, tuple[Decision, dict | None]], dict[str, tuple[Decision, dict | None]]]:
        """규칙으로 결론을 내고, 애매한 분기(committee/escalation.py)에서만 Claude에게 묻는다. AI를 못 쓰면 규칙 결론 그대로다."""
        entries, holds = rules_decisions(draft)
        asks = [(entries, c.info, c.context, why) for c in draft.candidates
                if c.primary.key not in REGIME_FREE and (why := entry_branch(c.seats, entries[c.info.code][0]))]
        asks += [(holds, h.info, h.context, why) for h in draft.holdings
                 if h.info.code in holds and (why := holding_branch(h.seats, holds[h.info.code][0], h.pnl_pct))]
        if not asks:
            return entries, holds
        try:
            llm = self.make_llm(st)
        except LlmError as exc:
            self.log_event(st.env, Event("error", f"AI 분기 판단 {len(asks)}건을 건너뛰고 규칙 결론을 씁니다: {exc}"), day=draft.day)
            return entries, holds
        budget = BudgetGuard(self.sf, st.env, st.ai_daily_budget_usd)
        try:
            for table, info, context, why in asks:
                self.busy = f"AI 분기 판단: {info.name}"
                self.bus.publish("status")
                decision, transcript = await second_opinion(context, table[info.code][0], why, llm, budget)
                table[info.code] = (decision, transcript.to_dict())
        finally:
            await close_llm(llm)
        return entries, holds

    # ── 상태 요약 ──────────────────────────────────────────────────────────

    def sim_day(self) -> str | None:
        """지금 거래 환경에서 처리한 마지막 거래일(ISO). 화면의 기준일을 정할 때 status() 전체를 부르지 않으려고 따로 둔다."""
        st = self.settings()
        with self.sf() as s, s.begin():
            return repo.get_account(s, st.env, st.sim_initial_cash).sim_day

    def trading_health(self, now: datetime) -> str:
        """외부 감시용 한 단어. 매매가 멈췄는데 사람이 모를 수 있으면 ok·off가 아닌 말을 준다.

        ok · off(사람이 멈췄거나 과거 구간 재생 중) · halted(낙폭 한도에 닿아 엔진이 스스로 멈춤) · broker(키움이 키를 거부)
        · confirm(재시작이나 잔고 불일치 뒤 사람의 확인을 기다림) · behind(끝났어야 할 거래일을 처리하지 못함)
        """
        st = self.settings()
        cycle = self.kv.get(LAST_CYCLE_KEY.format(env=st.env)) or {}
        if st.env == "sim" and not self.sim_following():
            return "off"
        if st.state != "running":
            return "halted" if st.state == "stopped" and (cycle.get("breaker") or {}).get("halt_engine") else "off"
        if st.env != "sim" and self.broker_auth_error():
            return "broker"
        if st.resume_check_required:
            return "confirm"
        due = now.date() if now.time() >= DAY_DONE_BY else now.date() - timedelta(days=1)
        while not clock.is_trading_day(due, self.holidays(st)):
            due -= timedelta(days=1)
        started = self.kv.get(STARTED_KEY.format(env=st.env))
        if started and datetime.fromisoformat(started) >= datetime.combine(due, clock.MARKET_CLOSE, tzinfo=clock.KST):
            return "ok"  # 켠 뒤로 끝난 거래일이 아직 없다
        done = min(self.sim_day() or "", cycle.get("day", ""))
        return "ok" if done >= due.isoformat() else "behind"

    def broker_auth_error(self) -> str:
        """키움이 지금 쓰는 키를 거부했으면 그 까닭, 괜찮으면 빈 글. 키움 환경이면 주문 키만 본다(시세는 다른 환경의 키로 받을 수 있다)."""
        env = self.settings().env
        if env == "sim":
            return getattr(self.provider, "auth_error", "")
        rejected = getattr(self.provider, "rejected", None)
        return rejected(env) if rejected is not None else ""

    def status(self) -> dict[str, Any]:
        st = self.settings()
        limits = self.limits()
        now = clock.now_kst()
        with self.sf() as s, s.begin():
            account = repo.get_account(s, st.env, st.sim_initial_cash)
            pending = s.execute(select(func.count()).select_from(IntentRow).where(IntentRow.env == st.env, IntentRow.status == "pending_approval")).scalar_one()
            open_plans = len(self._stoppable(s, st.env))
            last_two = s.execute(select(EquityRow.d, EquityRow.equity).where(EquityRow.env == st.env).order_by(EquityRow.d.desc()).limit(2)).all()
            deposits = repo.deposit_list(s, st.env)
            sim_day = account.sim_day
            initial_cash = int(account.initial_cash)
        # 입출금은 손익이 아니다: 두 날 모두 그 뒤에 넣고 뺀 돈에 맞춰 비교한다
        last_two = repo.deposit_adjusted([(date.fromisoformat(d), float(e)) for d, e in last_two], deposits)
        daily_pct = (last_two[0][1] / last_two[1][1] - 1) if len(last_two) == 2 and last_two[1][1] > 0 else 0.0
        equity = last_two[0][1] if last_two else float(initial_cash + sum(a for _, a, _ in deposits))
        regime = None
        data_day = None
        if self.market is not None:
            data_day = self.market.last_day().isoformat()
            t = self.market.cal_index(date.fromisoformat(sim_day)) if sim_day else len(self.regimes) - 1
            if t is not None and self.regimes:
                r = self.regimes[t]
                regime = {"label": r.label, "score": round(r.score), "exposure_cap": round(r.exposure_cap, 3), "allow_new_buys": r.allow_new_buys, "day": r.day.isoformat()}
        budget = BudgetGuard(self.sf, st.env, st.ai_daily_budget_usd)
        phase = clock.session_phase(now, self.holidays(st))
        return {
            "env": st.env, "env_label": ENV_LABELS[st.env], "state": st.state, "state_label": STATE_LABELS[st.state],
            "automation_level": st.automation_level, "automation_label": AUTOMATION_LABELS[st.automation_level],
            "resume_check_required": st.resume_check_required, "decider": st.decider,
            "resume_reason": self.kv.get(RESUME_REASON_KEY.format(env=st.env)) if st.resume_check_required else None,
            "sim_day": sim_day, "data_day": data_day, "data_source": self.provider.name, "data_refreshed_at": self.data_refreshed_at,
            "quotes_at": self.quotes_at.isoformat(timespec="minutes") if self.quotes_at and self.live_quotes() else None,
            "has_data": self.market is not None,
            "behind_days": self._behind_days(sim_day), "following": st.env != "sim" or self.sim_following(),
            "session": {"phase": phase, "seconds_to_close": clock.seconds_until_close(now), "now": now.isoformat(timespec="seconds"),
                        "calendar_confirmed_through": clock.CALENDAR_CONFIRMED_THROUGH.isoformat()},
            "regime": regime,
            "pending_approvals": int(pending), "open_plans": open_plans,
            "risk": {"daily_pct": round(daily_pct, 5), "daily_limit_pct": limits.daily_loss_limit_pct,
                     "daily_used": round(min(1.0, max(0.0, -daily_pct) / limits.daily_loss_limit_pct), 4), "equity": round(equity)},
            "ai": {"configured": self.config.has_anthropic_key or self._llm_factory is not None, "model": st.ai_model,
                   "spent_today_usd": round(budget.spent_today(), 4), "budget_usd": st.ai_daily_budget_usd},
            "broker": {"kind": "paper" if st.env == "sim" else "kiwoom", "mock_keys": self.config.has_kiwoom_keys("mock"),
                       "live_keys": self.config.has_kiwoom_keys("live"), "live_allowed": self.config.allow_live_trading,
                       "auth_error": self.broker_auth_error(), "quote_auth_error": getattr(self.provider, "auth_error", "")},
            "busy": self.busy, "last_error": self.last_error,
            "ledger_last_seq": self.ledger.last_seq(st.env), "ledger_seen_seq": int(self.kv.get(f"ledger_seen:{st.env}", 0) or 0),
        }

    def ledger_epoch(self, env: str) -> int:
        """이 번호보다 큰 장부 줄이 '이번 실행'의 기록이다. 시뮬레이션을 다시 시작하면 올라간다(다른 환경은 항상 0)."""
        return int(self.kv.get(LEDGER_EPOCH_KEY, 0) or 0) if env == "sim" else 0

    def _behind_days(self, sim_day: str | None) -> int:
        """시뮬레이션이 최신 일봉보다 며칠 뒤에 있는지. 시작일만 정하고 아직 처리하지 않은 과거 구간은 그날부터 모두 센다."""
        if self.market is None:
            return 0
        if sim_day is None:
            start = self.kv.get("sim_start") if self.settings().env == "sim" else None
            return sum(d.isoformat() >= start for d in self.market.calendar) if start else 0
        t = self.market.cal_index(date.fromisoformat(sim_day))
        return 0 if t is None else len(self.market.calendar) - 1 - t
