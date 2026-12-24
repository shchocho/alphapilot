"""백그라운드 루프(Scheduler): 장중 현재가 갱신, 장 마감 뒤 일봉 갱신, 밀린 거래일 처리, 하루 한 번 DB 점검.

엔진 서비스(app/engine/service.py)의 공개 메서드만 부른다.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time as systime
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any

from app.broker.kiwoom.errors import KiwoomAuthError
from app.core import clock
from app.engine.core import Event
from app.engine.service import CAUGHT_UP_KEY, RUNNER_ERROR, EngineService, explain
from app.engine.settings import EngineSettings

log = logging.getLogger(__name__)


SCHEDULER_DONE_KEY = "scheduler_done_day"  # 일봉 갱신과 거래일 처리를 모두 마친 날. 다 끝난 뒤에 적으므로 도중에 꺼지면 이어서 한다
MAINTENANCE_DONE_KEY = "maintenance_done_day"


class Scheduler:
    """백그라운드 루프. 서버 한 대가 사람 없이 24시간 돌 때를 기준으로 짰다.

    거래일 장중(09:00~15:30): QUOTES_EVERY마다(정각이 지나면 바로) 현재가를 받고, 돌파형 매수를 정각 확인한다.
      현재가를 못 받으면 그 차례 확인을 건너뛴다. 한 번도 확인하지 못한 돌파 주문은 일봉 규칙으로 체결한다.
      키움 환경(모의투자)이면 틱마다 주문 실행기를 돌린다(주문·체결 반영·미체결 취소, app/engine/runner.py).
    거래일 장 마감(15:45) 뒤:
      1) 일봉을 갱신한다. 오늘 봉이 없거나 덜 들어왔으면 RETRY_EVERY마다 다시 시도한다. GIVE_UP_AT까지도 못 받으면
         원장에 오류를 남긴다. 일부 종목만 빠졌으면 새로 사지 않고 처리하고, 전부 없으면 그날은 넘긴다(나중에 _recover가 채운다).
      2) 시뮬레이션이 최신 일봉을 따라가던 중이면 밀린 거래일을 며칠이든 모두 처리한다. 과거 구간을 재생하던 중이면
         자동으로 진행하지 않는다.
         키움 환경이면 오늘 장 마감 처리를 한다(늦은 체결·대사·장후 심의, EngineService.close_broker_day).
      3) 하루 한 번 DB 점검(백업·정리·무결성)을 한다.
         1)~2) 중 실패한 일은 GIVE_UP_AT까지 RETRY_EVERY마다 다시 한다(모두 다시 해도 되는 일이다).
    그 밖의 시간(저녁·휴장일·장 시작 전): 못 받은 일봉, 밀린 거래일, 만들지 못한 주문 계획이 있으면 다음 장 마감을 기다리지 않고 채운다(_recover).
    health()는 루프가 살아 있는지를 /api/health에 알려 준다.
    """

    QUOTES_EVERY = timedelta(minutes=5)  # 호출이 100종목당 1번이라 부담이 없다. 돌파 확인은 정각·15분 뒤만 보므로 더 잦을 이유도 없다
    REFRESH_AFTER = time(15, 45)
    RETRY_EVERY = timedelta(minutes=15)
    RECHECK_EVERY = timedelta(hours=3)  # 장 마감 처리 밖에서 빠진 일봉을 다시 찾아보는 간격
    GIVE_UP_AT = time(23, 0)
    STALE_AFTER = timedelta(minutes=5)  # 쉬는 중 마지막 틱이 이보다 오래되면 멈춘 것으로 본다
    BUSY_LIMIT = timedelta(minutes=60)  # 한 틱(갱신·처리)이 이보다 오래 걸리면 걸린 것으로 본다
    STOP_GRACE = 45.0  # 끌 때 진행 중인 틱이 끝나기를 기다리는 초(docker-compose의 stop_grace_period보다 짧게)

    def __init__(self, service: EngineService, *, interval: float = 60.0,
                 maintenance: Callable[[datetime], dict[str, Any]] | None = None) -> None:
        self._service = service
        self._interval = interval
        self._maintenance = maintenance
        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self._wake = asyncio.Event()
        self._retry_at: datetime | None = None
        self._recover_at: datetime | None = None
        self._warned_day: date | None = None
        self._quotes_tried: datetime | None = None
        self._quotes_warned_day: date | None = None
        self._broker_warned_day: date | None = None
        self._broker_retry_at: datetime | None = None
        self._replay_noted_day: date | None = None
        self._sleeves_day: date | None = None
        self.tick_started: datetime | None = None
        self.tick_finished: datetime | None = None

    def start(self) -> None:
        if self._task is None:
            self._stopping = False
            self._wake.clear()
            self._task = asyncio.create_task(self._run(), name="alphapilot-scheduler")

    async def stop(self, grace: float | None = None) -> None:
        """진행 중인 틱(일봉 갱신·거래일 처리)은 끝까지 하게 두고 멈춘다. grace초 안에 안 끝나면 그때 끊는다.

        거래일 처리 도중에 끊으면 체결은 반영됐는데 장후 심의·주문 계획은 없는 날이 생길 수 있어서다.
        """
        task = self._task
        if task is None:
            return
        self._stopping = True
        self._wake.set()
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=self.STOP_GRACE if grace is None else grace)
        except TimeoutError:
            log.warning("스케줄러가 %s초 안에 끝나지 않아 중단합니다", self.STOP_GRACE if grace is None else grace)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        except asyncio.CancelledError:
            task.cancel()
            raise
        finally:
            self._task = None

    def health(self, now: datetime) -> tuple[bool, str]:
        """(정상 여부, 상태). 상태: off · starting · ok · busy · stale · stuck · dead."""
        if self._task is None:
            return True, "off"
        if self._task.done():
            return False, "dead"
        if self.tick_started is None:
            return True, "starting"
        if self.tick_finished is None or self.tick_finished < self.tick_started:
            within = now - self.tick_started <= self.BUSY_LIMIT
            return within, "busy" if within else "stuck"
        fresh = now - self.tick_finished <= self.STALE_AFTER
        return fresh, "ok" if fresh else "stale"

    async def _run(self) -> None:
        while not self._stopping:
            try:
                await self.tick(clock.now_kst())
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 루프는 죽지 않고 오류를 기록한다
                log.exception("스케줄러 오류")
                self._service.last_error = explain(exc)
            if self._stopping:
                break
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=self._interval)

    async def tick(self, now: datetime) -> None:
        self.tick_started, began = now, systime.monotonic()
        try:
            await self._tick(now)
        finally:  # 오래 걸린 틱이 끝나자마자 '멈춤'으로 보이지 않게 실제로 끝난 시각을 적는다
            self.tick_finished = now + timedelta(seconds=systime.monotonic() - began)

    async def _tick(self, now: datetime) -> None:
        service = self._service
        st = service.settings()
        today = now.date()
        phase = clock.session_phase(now, service.holidays(st))
        if phase in ("regular", "closing_auction"):
            await self._quotes(now, st)
            await self._broker(now, st)
        done = service.kv.get(SCHEDULER_DONE_KEY) == today.isoformat()
        if done or not clock.is_trading_day(today, service.holidays(st)) or now.time() < self.REFRESH_AFTER:
            if done or phase in ("closed", "pre_open"):  # 장중 일봉은 아직 바뀌는 값이라 건드리지 않는다
                await self._recover(now, today_final=done)
            return
        if self._retry_at is not None and now < self._retry_at:
            return

        problem, partial, raw = "", False, {}
        try:
            await service.refresh_data()
            if service.market is None or service.market.last_day() < today:
                problem = "오늘 일봉이 아직 올라오지 않았습니다"
            elif missing := service.missing_bars(today):
                problem, partial = missing, True
        except Exception as exc:  # noqa: BLE001 - 네트워크·공급자 오류는 다시 시도한다
            log.warning("일봉 갱신 실패: %s", exc)
            problem, raw = "일봉을 받지 못했습니다", {"error": repr(exc)}

        late = now.time() >= self.GIVE_UP_AT
        if problem and not late:
            self._retry_at = now + self.RETRY_EVERY
            if self._warned_day != today:
                self._warned_day = today
                minutes = int(self.RETRY_EVERY.total_seconds() // 60)
                service.log_event(st.env, Event("data", f"{problem}. {minutes}분마다 다시 시도합니다", payload=raw))
            return
        if problem:
            tail = "빠진 종목을 두고 처리하고, 이날은 새로 사지 않습니다" if partial else "오늘 처리를 넘기고, 일봉이 들어오면 이어서 합니다"
            service.last_error = f"{today} {problem}. {tail}"
            service.log_event(st.env, Event("error", service.last_error, payload=raw))

        self._retry_at = now + self.RETRY_EVERY
        self._recover_at = now + (self.RECHECK_EVERY if problem else self.RETRY_EVERY)
        try:
            finished = True
            if not problem or partial:
                finished = await self._follow(now)
                finished = await self._close_broker_day(today) and finished
                if self._sleeves_day != today:
                    self._sleeves_day = today
                    await self._sleeves()
            if finished or late:
                self._retry_at = None
                service.kv.set(SCHEDULER_DONE_KEY, today.isoformat())
        finally:
            await self._maintain(now)

    async def _quotes(self, now: datetime, st: EngineSettings) -> None:
        last = self._quotes_tried
        # 정각이 지나면 5분을 채우지 않아도 바로 받는다: 돌파형 매수의 정각 확인(watch_breakouts)이 정각 가격을 쓰게
        if last is not None and now - last < self.QUOTES_EVERY and now.hour == last.hour:
            return
        self._quotes_tried = now
        try:
            await self._service.refresh_quotes()
        except Exception as exc:  # noqa: BLE001 - 다음 차례에 다시 받는다
            log.warning("현재가 갱신 실패: %s", exc)
            if self._quotes_warned_day != now.date():  # 장부에는 하루 한 번만 남긴다
                self._quotes_warned_day = now.date()
                minutes = int(self.QUOTES_EVERY.total_seconds() // 60)
                self._service.log_event(st.env, Event("data", f"장중 현재가를 받지 못했습니다: {explain(exc)}. {minutes}분마다 다시 시도합니다",
                                                       payload={"error": repr(exc)}))
            return
        self._service.watch_breakouts()

    async def _broker(self, now: datetime, st: EngineSettings) -> None:
        """키움 주문 실행기를 한 번 돌린다. 실패해도 루프는 계속 돌고 다음 틱(1분 뒤)에 다시 한다."""
        service = self._service
        waiting = self._broker_retry_at is not None and now < self._broker_retry_at and service.broker_auth_error()  # 키나 환경을 바꾸면 바로 다시 한다
        if waiting or not service.runner_available(st.env):
            return
        try:
            await service.broker_tick(now)
            self._broker_retry_at = None
            if service.last_error.startswith(RUNNER_ERROR):
                service.last_error = ""
        except Exception as exc:  # noqa: BLE001 - 네트워크·증권사 오류는 다음 틱에 다시 한다
            log.warning("주문 실행기 실패: %s", exc)
            service.last_error, minutes = f"{RUNNER_ERROR}{explain(exc)}", 1
            if isinstance(exc, KiwoomAuthError):  # 거부된 키로 1분마다 토큰을 달라고 하지 않는다
                self._broker_retry_at, minutes = now + self.RETRY_EVERY, int(self.RETRY_EVERY.total_seconds() // 60)
            if self._broker_warned_day != now.date():  # 장부에는 하루 한 번만 남긴다
                self._broker_warned_day = now.date()
                service.log_event(st.env, Event("error", f"{service.last_error}. {minutes}분마다 다시 시도합니다", payload={"error": repr(exc)}))

    async def _close_broker_day(self, day: date) -> bool:
        """키움 환경의 장 마감 처리. 반환: 할 일을 다 했는지."""
        service = self._service
        env = service.settings().env
        if not service.runner_available(env):
            return True
        try:
            await service.close_broker_day(day)
        except Exception as exc:  # noqa: BLE001 - 기록하고 나중에 다시 한다
            log.exception("장 마감 처리 실패")
            service.last_error = f"{day} 장 마감 처리를 끝내지 못했습니다: {explain(exc)}"
            service.log_event(env, Event("error", f"{service.last_error}. 다시 시도합니다. 끝나기 전에는 다음 거래일 주문 계획이 없습니다", payload={"error": repr(exc)}))
            return False
        if not service.last_error.startswith(RUNNER_ERROR):  # 그날 처리를 마쳤으니 지난 오류 안내를 거둔다. 실행기 오류는 다음 틱이 지운다
            service.last_error = ""
        return True

    async def _sleeves(self) -> None:
        """내 종목 운용: 대기 주문을 체결하고 차례가 된 바구니를 심의한다. 실패해도 엔진은 멈추지 않는다."""
        service = self._service
        sleeves = service.sleeves
        if sleeves is None or sleeves.current() is None:
            return
        try:
            await sleeves.run(trigger="schedule")
        except Exception as exc:  # noqa: BLE001 - 바구니 오류가 자동매매 엔진을 막지 않게 기록만 한다
            log.exception("바구니 심의 실패")
            service.log_event(service.settings().env, Event("error", f"바구니 심의를 하지 못했습니다: {explain(exc)}", payload={"error": repr(exc)}))

    async def _follow(self, now: datetime) -> bool:
        """시뮬레이션이 최신을 따라가던 중이면 빠진 심의와 밀린 거래일을 모두 처리한다. 반환: 할 일을 다 했는지(실패하면 나중에 이어서 한다).

        정지 상태에서도 거래일은 넘긴다. 새로 사지 않을 뿐, 보유 종목의 손절은 계속 봐야 한다.
        """
        service = self._service
        st = service.settings()
        if st.env != "sim":
            return True
        sim_day, behind = service.sim_lag()
        if sim_day is None:
            if st.state != "running" or service.kv.get("sim_start"):
                return True  # 아직 켜지 않았거나, 시작일을 정한 과거 구간 재생이다: 사람이 시작한다
            behind = 1  # 처음부터 다시 시작한 가상 계좌: 최신 거래일부터 따라간다
        elif not service.sim_following():
            if self._replay_noted_day != now.date():
                self._replay_noted_day = now.date()
                service.log_event("sim", Event("engine", f"지난 구간을 재생하던 중이라 자동으로 처리하지 않습니다. {behind}거래일이 남아 있습니다"))
            return True
        try:
            await service.plan_missing(rules_only=behind > 0)
            if behind > 1:
                service.log_event("sim", Event("engine", f"밀린 {behind}거래일을 차례로 처리합니다"
                                               + ("" if st.decider == "rules" else ". 지난 날은 규칙으로 판단하고 마지막 날만 AI에게 묻습니다")))
                await service.advance(behind - 1, rules_only=True)
            if behind > 0:
                await service.advance(1)
        except Exception:  # noqa: BLE001 - advance가 장부에 남겼다. 바구니 심의와 DB 점검은 계속한다
            log.exception("거래일 처리 실패")
            return False
        return True

    def _unfinished(self) -> bool:
        """장 마감 처리 밖에서 이어서 할 일이 남았는지: 밀린 거래일, 만들지 못한 주문 계획."""
        service = self._service
        assert service.market is not None
        sim = service.settings().env == "sim"
        if sim and not service.sim_following():
            return False  # 과거 구간 재생은 사람이 진행한다
        if service.unplanned_day() is not None:
            return True
        if not sim:
            day = service.sim_day()
            return day is not None and day < service.market.last_day().isoformat()
        sim_day, behind = service.sim_lag()
        if sim_day is None:  # 저녁에 처음 켠 가상 계좌: 다음 장 마감을 기다리지 않고 내일 계획을 세운다
            return service.settings().state == "running" and not service.kv.get("sim_start")
        caught = service.kv.get(CAUGHT_UP_KEY)
        return behind > 0 and caught is not None and sim_day >= caught

    async def _recover(self, now: datetime, *, today_final: bool) -> None:
        """장 마감 처리 밖에서 빠진 일을 찾으면 채운다(서버를 늦게 켰거나 처리하다 실패한 날)."""
        service = self._service
        if service.market is None or (self._recover_at is not None and now < self._recover_at):
            return
        expected = now.date() if today_final else clock.previous_trading_day(now.date(), service.holidays(service.settings()))
        stale = service.market.last_day() < expected
        if not stale and not self._unfinished():
            return
        self._recover_at = now + (self.RECHECK_EVERY if stale else self.RETRY_EVERY)  # 실패해도 1분마다 되풀이하지 않는다
        await service.refresh_data()  # 저장해 둔 마지막 봉이 장중 값일 수 있어 먼저 다시 받는다
        last = service.market.last_day()
        if today_final or last < now.date():
            await self._follow(now)
            if service.sim_day() is not None:  # 아직 연결하지 않은 증권사 계좌는 첫 장중 틱이 장부를 연다
                await self._close_broker_day(last)

    async def _maintain(self, now: datetime) -> None:
        service = self._service
        if self._maintenance is None or service.kv.get(MAINTENANCE_DONE_KEY) == now.date().isoformat():
            return
        service.kv.set(MAINTENANCE_DONE_KEY, now.date().isoformat())
        env = service.settings().env
        if now.date() + timedelta(days=30) > clock.CALENDAR_CONFIRMED_THROUGH and now.weekday() == 0:
            service.log_event(env, Event("error", f"휴장일 목록이 {clock.CALENDAR_CONFIRMED_THROUGH}까지만 있습니다. 다음 해 휴장일을 넣으세요(설정의 휴장일 추가)"))
        try:
            report = await asyncio.to_thread(self._maintenance, now)
        except Exception as exc:  # noqa: BLE001 - 점검 실패가 매매를 막지는 않는다. 기록만 남긴다
            log.exception("일일 점검 실패")
            service.log_event(env, Event("error", f"기록 저장 점검을 하지 못했습니다: {explain(exc)}", payload={"error": repr(exc)}))
            return
        integrity = report.get("integrity", "ok")
        if integrity != "ok":
            service.log_event(env, Event("error", "기록 파일이 손상됐을 수 있습니다: 엔진을 정지하고 서버의 백업 파일로 되돌리세요. "
                                                  f"점검 결과는 {integrity}입니다", payload=report))
        else:
            saved = f"오늘 백업은 {report['backup']}입니다" if report.get("backup") else "백업은 만들지 않았습니다"
            service.log_event(env, Event("engine", f"기록 저장 점검: 이상 없습니다. {saved}", payload=report))
        log.info("일일 점검: %s", report)
