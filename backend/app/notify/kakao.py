"""카카오톡 '나에게 보내기' 알림. 장부에 새로 적힌 줄 가운데 사람이 알아야 할 것만 추려 보낸다.

매매와 따로 돈다: 카카오가 느리거나 죽어도 주문에는 영향이 없고, 못 보낸 줄은 다음에 다시 보낸다.
연결 순서와 카카오 쪽 설정은 docs/kakao-setup.md.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

import httpx

from app.core.clock import now_kst
from app.engine.core import Event
from app.engine.service import EngineError, EngineService
from app.engine.settings import ENV_LABELS
from app.journal.ledger import KIND_LABELS
from app.store.db import LedgerRow

if TYPE_CHECKING:
    from app.api.security import Auth
    from app.config import Settings

log = logging.getLogger(__name__)

AUTHORIZE_URL = "https://kauth.kakao.com/oauth/authorize"
TOKEN_URL = "https://kauth.kakao.com/oauth/token"
SEND_URL = "https://kapi.kakao.com/v2/api/talk/memo/default/send"
CALLBACK_PATH = "/api/notify/kakao/callback"
SCOPE = "talk_message"

KINDS = ("error", "breaker", "intent", "protective", "fill_sell", "fill_buy")  # 메시지에 적는 순서: 손볼 일이 먼저
FILLS = KINDS[3:]
MAX_TEXT = 200  # 카카오 텍스트 템플릿의 글자 수 한도
MAX_LINE = 140
MORE = "\n나머지는 앱의 장부에서 보세요"
CURSOR_KEY = "notify_cursor"  # {"seq": 어디까지 보냈는지, "sent_at": 마지막으로 보낸 때}

INTERVAL = 30
RETRY_AFTER = 300
RENEW_BEFORE = timedelta(minutes=10)
LINK_WITHIN = timedelta(minutes=10)


class KakaoError(Exception):
    pass


class LinkBroken(KakaoError):
    """다시 연결해야만 풀리는 실패(토큰 만료, 연결 해제, 동의 철회)."""


def worth_sending(row: LedgerRow) -> bool:
    return row.kind in KINDS and (row.kind != "intent" or "승인 대기" in row.summary)


def _line(row: LedgerRow) -> str:
    if row.kind == "intent":
        text = f"{row.name} {row.summary}"
    elif row.kind in FILLS:
        text = f"{row.name} {KIND_LABELS[row.kind]} {row.qty}주 · {row.summary}"
    else:
        text = f"{KIND_LABELS[row.kind]}: {f'{row.name} · ' if row.name else ''}{row.summary}"
    return text if len(text) <= MAX_LINE else text[:MAX_LINE - 1] + "…"


def compose(rows: list[LedgerRow]) -> str:
    head = f"[알파봇 {ENV_LABELS[rows[-1].env]}] {len(rows)}건"
    lines = [_line(r) for r in sorted(rows, key=lambda r: KINDS.index(r.kind))]
    whole = "\n".join([head, *lines])
    if len(whole) <= MAX_TEXT:
        return whole
    text = head
    for line in lines:
        if len(text) + 1 + len(line) + len(MORE) > MAX_TEXT:
            break
        text += "\n" + line
    return text + MORE


class KakaoNotifier:
    def __init__(self, config: Settings, service: EngineService, auth: Auth) -> None:
        self._svc = service
        self._auth = auth
        self._key = config.kakao_rest_api_key.get_secret_value()
        self._secret = config.kakao_client_secret.get_secret_value()
        self._pending: tuple[str, datetime, str, str] | None = None  # (state, 기한, 접속 주소, 연결하는 사람)
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self.transport: httpx.AsyncBaseTransport | None = None  # 테스트에서 가짜 카카오를 끼우는 자리

    @property
    def configured(self) -> bool:
        return bool(self._key and self._secret)

    def status(self, origin: str) -> dict[str, Any]:
        link = self._auth.notify_link()
        return {"configured": self.configured, "linked_at": link["linked_at"] if link else None,
                "sent_at": (self._svc.kv.get(CURSOR_KEY) or {}).get("sent_at") if link else None, "redirect_uri": origin + CALLBACK_PATH}

    # ── 연결 ───────────────────────────────────────────────────────────────

    def begin(self, origin: str, actor: str) -> str:
        """카카오 동의 화면 주소. 돌아올 때 같은 state를 들고 와야 연결된다(한 번만, 10분 안에)."""
        if not self.configured:
            raise EngineError("서버에 카카오 앱 키가 없습니다. docs/kakao-setup.md 순서대로 .env에 넣고 서버를 다시 켜세요", "not_configured")
        state = secrets.token_urlsafe(24)
        self._pending = (state, now_kst() + LINK_WITHIN, origin, actor)
        return f"{AUTHORIZE_URL}?" + urlencode({"client_id": self._key, "redirect_uri": origin + CALLBACK_PATH, "response_type": "code",
                                                "scope": SCOPE, "state": state})

    async def finish(self, state: str, code: str, ip: str) -> str:
        """카카오에서 돌아온 뒤. 첫 메시지까지 보내 본 다음에만 연결을 저장한다. 반환: linked · denied · consent · failed."""
        pending = self._pending
        if pending is None or not secrets.compare_digest(state.encode(), pending[0].encode()) or now_kst() > pending[1]:
            return "failed"
        self._pending = None
        _, _, origin, actor = pending
        if not code:
            return "denied"
        try:
            async with self._lock:
                body = await self._token(grant_type="authorization_code", redirect_uri=origin + CALLBACK_PATH, code=code)
                if SCOPE not in body.get("scope", SCOPE):
                    return "consent"
                now = now_kst()
                link = {"refresh": body["refresh_token"], "origin": origin, "linked_at": now.isoformat(timespec="seconds"), **self._access(body, now)}
                await self._send(link, "[알파봇] 카카오톡 알림을 연결했습니다. 체결, 승인 대기, 오류가 생기면 여기로 알려 드립니다")
                self._auth.save_notify_link(link)
                self._sent(self._svc.ledger.last_seq())  # 연결하기 전의 일은 보내지 않는다
        except (KakaoError, httpx.HTTPError) as exc:
            log.warning("카카오톡 알림을 연결하지 못했습니다: %s", exc)
            return "failed"
        self._auth.audit("notify_linked", None, ip, actor=actor)
        return "linked"

    async def unlink(self) -> None:
        async with self._lock:
            self._auth.save_notify_link(None)

    # ── 보내기 ─────────────────────────────────────────────────────────────

    async def tick(self, now: datetime) -> None:
        async with self._lock:
            link = self._auth.notify_link()
            if link is None or not self.configured:
                return
            try:
                await self._deliver(link, now)
            except LinkBroken as exc:
                log.warning("카카오톡 알림 연결이 끊겼습니다: %s", exc)
                self._auth.save_notify_link(None)
                self._svc.log_event(self._svc.settings().env, Event("error", "카카오톡 알림 연결이 끊겼습니다. 설정에서 다시 연결하세요"))

    async def _deliver(self, link: dict[str, Any], now: datetime) -> None:
        if now >= datetime.fromisoformat(link["expires_at"]) - RENEW_BEFORE:  # 보낼 일이 없어도 갱신한다. 안 하면 60일 뒤 연결이 끊긴다
            body = await self._token(grant_type="refresh_token", refresh_token=link["refresh"])
            link |= {"refresh": body.get("refresh_token") or link["refresh"], **self._access(body, now)}
            self._auth.save_notify_link(link)
        seq = (self._svc.kv.get(CURSOR_KEY) or {}).get("seq", 0)
        fresh = self._svc.ledger.rows(after_seq=seq, newest_first=False, limit=500)
        if not fresh:
            return
        rows = [r for r in fresh if worth_sending(r) and (r.env != "sim" or self._svc.sim_following())]  # 지난 구간을 재생하는 중이면 조용히 넘긴다
        if rows:
            try:
                await self._send(link, compose(rows))
            except KakaoError:
                self._auth.save_notify_link(link | {"expires_at": now.isoformat()})  # 토큰을 거부했을 수 있으니 다음에는 새로 받는다
                raise
        self._sent(fresh[-1].seq, bool(rows))

    def _sent(self, seq: int, sent: bool = True) -> None:
        before = self._svc.kv.get(CURSOR_KEY) or {}
        self._svc.kv.set(CURSOR_KEY, {"seq": seq, "sent_at": now_kst().isoformat(timespec="seconds") if sent else before.get("sent_at")})

    # ── 카카오 API ─────────────────────────────────────────────────────────

    @staticmethod
    def _access(body: dict[str, Any], now: datetime) -> dict[str, str]:
        return {"access": body["access_token"], "expires_at": (now + timedelta(seconds=int(body["expires_in"]))).isoformat(timespec="seconds")}

    async def _post(self, url: str, data: dict[str, str], headers: dict[str, str] | None = None) -> httpx.Response:
        async with httpx.AsyncClient(timeout=10, transport=self.transport) as http:
            return await http.post(url, data=data, headers=headers)

    async def _token(self, **data: str) -> dict[str, Any]:
        response = await self._post(TOKEN_URL, {**data, "client_id": self._key, "client_secret": self._secret})
        if response.status_code == 200:
            return response.json()
        with contextlib.suppress(ValueError):
            body = response.json()
            if body.get("error") in ("invalid_grant", "invalid_client"):
                raise LinkBroken(f"{body['error']} {body.get('error_code', '')}")
        raise KakaoError(f"토큰 요청에 HTTP {response.status_code}")

    async def _send(self, link: dict[str, Any], text: str) -> None:
        template = {"object_type": "text", "text": text, "link": {"web_url": link["origin"], "mobile_web_url": link["origin"]}}
        response = await self._post(SEND_URL, {"template_object": json.dumps(template, ensure_ascii=False)}, {"Authorization": f"Bearer {link['access']}"})
        if response.status_code == 403:
            raise LinkBroken("메시지 전송 동의가 없습니다")
        if response.status_code != 200:
            raise KakaoError(f"메시지 요청에 HTTP {response.status_code}")

    # ── 되풀이 ─────────────────────────────────────────────────────────────

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="alphapilot-notify")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task

    async def _run(self) -> None:
        while True:
            wait = INTERVAL
            try:
                await self.tick(now_kst())
            except (KakaoError, httpx.HTTPError) as exc:
                log.warning("카카오톡 알림을 보내지 못했습니다: %s. %s초 뒤 다시 보냅니다", exc, RETRY_AFTER)
                wait = RETRY_AFTER
            except Exception:  # 알림이 죽어도 매매는 계속돼야 하고, 알림도 다시 살아나야 한다
                log.exception("카카오톡 알림 오류")
                wait = RETRY_AFTER
            await asyncio.sleep(wait)
