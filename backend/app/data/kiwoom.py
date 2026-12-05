"""키움 REST 시세 공급자: 일봉(종목 ka10081, 지수 ka20006)과 장중 현재가(ka10095).

2026-11-30 모의투자 도메인 실측: ka10081 일봉은 네이버 금융 일봉과 시·고·저·종가가 같다(애프터마켓 종가 포함).
정규장 전용 ka11081은 종가·거래량이 달라서, 쌓아 둔 봉과 이어지도록 ka10081을 쓴다.
키가 없거나 키움이 연달아 실패하면 fallback(네이버)으로 받는다.

키움 클라이언트는 키마다 하나만 만들고 엔진의 이벤트 루프에서만 쓴다(토큰·유량 제한을 한곳에서 관리).
주문 실행기(app/engine/runner.py)와 연결 확인도 broker_for로 같은 클라이언트를 쓴다. 같은 키로 클라이언트가 둘이면
한쪽이 토큰을 새로 받을 때 다른 쪽 토큰이 폐기될 수 있고, 주문 TR은 인증 실패를 다시 시도하지 않는다.
일봉 갱신(refresh_bars)은 작업 스레드에서 도므로 daily_bars는 그 루프에 일을 넘기고 기다린다.
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx
import pandas as pd

from app.broker.base import Quote
from app.broker.kiwoom.broker import INDEX_CODES, KiwoomBroker
from app.broker.kiwoom.client import KiwoomClient
from app.broker.kiwoom.errors import KiwoomError
from app.config import Settings
from app.data.provider import DailyBarProvider

log = logging.getLogger(__name__)


class KiwoomProvider:
    FAILURES_BEFORE_PAUSE = 3
    PAUSE_SECONDS = 600.0  # 연달아 실패하면 이만큼 키움을 쉬고 fallback으로 받는다
    CALL_TIMEOUT = 60.0

    def __init__(self, config: Settings, fallback: DailyBarProvider) -> None:
        self._config = config
        self._fallback = fallback
        self._loop: asyncio.AbstractEventLoop | None = None
        self._brokers: dict[str, tuple[tuple[str, str, str], KiwoomBroker]] = {}  # 환경 → (키, 브로커)
        self._failures = 0
        self._paused_until = 0.0

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def name(self) -> str:
        return "kiwoom" if self._available() else self._fallback.name

    def _keys(self) -> tuple[str, str, str] | None:
        """(환경, 앱키, 시크릿). 시세는 두 도메인이 같으므로 호출 한도가 넉넉한 실전 키를 먼저 쓴다."""
        for env in ("live", "mock"):
            if self._config.has_kiwoom_keys(env):  # type: ignore[arg-type]
                return (env, *self._config.kiwoom_keys(env))  # type: ignore[arg-type]
        return None

    def _available(self) -> bool:
        return self._keys() is not None and time.monotonic() >= self._paused_until

    async def broker_for(self, env: str) -> KiwoomBroker:
        """그 환경 키로 된 브로커. 설정 화면에서 키를 바꾸면 클라이언트를 새로 만든다."""
        keys = (env, *self._config.kiwoom_keys(env))  # type: ignore[arg-type]
        cached = self._brokers.get(env)
        if cached is None or cached[0] != keys:
            if cached is not None:
                await cached[1].client.aclose()
            self._brokers[env] = (keys, KiwoomBroker(KiwoomClient(*keys)))  # type: ignore[arg-type]
        return self._brokers[env][1]

    async def _current_broker(self) -> KiwoomBroker:
        keys = self._keys()
        assert keys is not None
        return await self.broker_for(keys[0])

    def _failed(self, what: str, exc: BaseException) -> None:
        self._failures += 1
        log.warning("키움 시세 실패(%s): %s: %s", what, type(exc).__name__, exc)
        if self._failures >= self.FAILURES_BEFORE_PAUSE:
            self._failures = 0
            self._paused_until = time.monotonic() + self.PAUSE_SECONDS
            log.warning("키움 시세가 연달아 실패해 %d분 동안 %s(으)로 받습니다", self.PAUSE_SECONDS // 60, self._fallback.name)

    async def _daily(self, code: str, count: int) -> pd.DataFrame:
        broker = await self._current_broker()
        if code in INDEX_CODES:
            return await broker.index_daily_bars(code, count)
        return await broker.daily_bars(code, count)

    def daily_bars(self, code: str, count: int) -> pd.DataFrame:
        """작업 스레드에서 부른다(이벤트 루프 스레드에서 부르면 서로 기다리다 멈춘다)."""
        if self._loop is not None and self._available():
            future = asyncio.run_coroutine_threadsafe(self._daily(code, count), self._loop)
            try:
                bars = future.result(self.CALL_TIMEOUT)
                self._failures = 0
                if not bars.empty:
                    return bars
            except (KiwoomError, httpx.HTTPError, TimeoutError) as exc:
                future.cancel()
                self._failed(code, exc)
        return self._fallback.daily_bars(code, count)

    async def quotes(self, codes: list[str]) -> dict[str, Quote]:
        """장중 현재가. 키가 없거나 쉬는 중이면 빈 dict(네이버로는 받지 않는다)."""
        if not self._available():
            return {}
        try:
            found = await (await self._current_broker()).quotes(codes)
        except (KiwoomError, httpx.HTTPError) as exc:
            self._failed("현재가", exc)
            raise
        self._failures = 0
        return found
