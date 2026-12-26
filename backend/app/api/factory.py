"""FastAPI 앱 조립: 라우트, 인증 의존성, 보안 헤더, 실전 전환 잠금."""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, FastAPI, Query, Request, Response
from fastapi import Path as FastApiPath
from fastapi.exceptions import RequestValidationError
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    StreamingResponse,
)
from pydantic import SecretStr, ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker
from starlette.middleware.body_limit import RequestBodyLimitMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api import views
from app.api.schemas import (
    DAY,
    RECORD_ID,
    STOCK_CODE,
    AdvanceBody,
    BacktestBody,
    BrokerKeysBody,
    BrokerTestBody,
    CodeBody,
    ConfirmBody,
    DecideBody,
    DepositBody,
    EnvBody,
    InviteBody,
    InviteConfirmBody,
    LoginBody,
    PasswordBody,
    PlanBody,
    PreviewBody,
    RestoreBody,
    SeenBody,
    SetupBody,
    SimResetBody,
    SleeveRunBody,
    UserCreateBody,
    UserUpdateBody,
)
from app.api.security import (
    CSRF_HEADER,
    HSTS,
    IDLE_TIMEOUT,
    MAX_BODY_BYTES,
    SECURITY_HEADERS,
    SESSION_COOKIE,
    Auth,
    AuthError,
    SessionInfo,
)
from app.backtest.runner import run_backtest
from app.broker.kiwoom.broker import KiwoomBroker
from app.broker.kiwoom.client import KiwoomClient
from app.broker.kiwoom.errors import KiwoomError
from app.config import Settings, get_settings
from app.core.clock import now_kst
from app.engine.core import EngineConfig
from app.engine.scheduler import Scheduler
from app.engine.service import EngineError, EngineService
from app.engine.settings import FIELD_LABELS, EngineSettings, field_text
from app.journal.ledger import row_to_dict
from app.notify.kakao import CALLBACK_PATH, KakaoNotifier
from app.risk.limits import RiskLimits
from app.sleeves.config import CODE_PATTERN, SLEEVE_ID_PATTERN
from app.sleeves.service import SleeveService
from app.store.db import BacktestRow, make_engine, make_session_factory
from app.store.lock import EngineLock
from app.store.maintenance import MaintenancePlan, run_daily
from app.techniques.registry import ENTRY_KEYS

log = logging.getLogger("alphapilot")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# 보기 전용(viewer)이 보낼 수 있는 쓰기 요청: 자기 계정 관리만. 나머지(주문 승인·엔진·설정·키·바구니·백테스트 실행)는 관리자만.
VIEWER_WRITE_PATHS = frozenset({
    "/api/auth/stepup", "/api/auth/logout-all", "/api/auth/password", "/api/auth/recovery-codes", "/api/auth/totp/reset", "/api/auth/totp/confirm",
})
# 올리면 사람 확인 없이 나가는 돈이 커지는 설정. 올릴 때만 인증 코드를 다시 받는다
STEPUP_TO_RAISE = ("automation_level", "auto_max_order_value", "ai_daily_budget_usd", "etf_share")


# 화면 파일의 콘텐츠 형식. 운영체제 설정(mimetypes)에 기대지 않는다: 윈도우는 .js를 text/plain으로 알려주기도 해서
# 그대로 두면 브라우저가 모듈 스크립트를 거부하고 빈 화면이 된다.
STATIC_TYPES: dict[str, str] = {
    ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css",
    ".json": "application/json", ".map": "application/json", ".webmanifest": "application/manifest+json", ".txt": "text/plain",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp", ".ico": "image/x-icon",
    ".woff2": "font/woff2", ".woff": "font/woff",
}


def _invalid_text(error: dict[str, Any]) -> str:
    """입력 오류를 화면에 보이는 이름과 한국어로 바꾼다. 영어 원문은 보내지 않는다."""
    if error["type"] == "value_error":  # 우리가 적은 문장
        return str(error["msg"]).removeprefix("Value error, ")
    key = next((str(p) for p in reversed(error["loc"]) if str(p) in FIELD_LABELS), "")
    if not key:
        return "넣은 값을 저장할 수 없습니다. 숫자와 범위를 다시 확인하세요"
    for bound, words in (("le", "이하로"), ("lt", "보다 작게"), ("ge", "이상으로"), ("gt", "보다 크게")):
        if bound in (ctx := error.get("ctx") or {}):
            return f"'{FIELD_LABELS[key]}'에 넣은 값이 범위를 벗어났습니다. {field_text(key, ctx[bound])} {words} 넣으세요"
    return f"'{FIELD_LABELS[key]}'에 넣은 값을 저장할 수 없습니다. 다시 확인하세요"


def _error(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, **extra}}, status_code=status)


# ── 의존성 (모듈 수준에 둬야 FastAPI가 타입 별칭을 해석한다) ─────────────────────

def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def require_session(request: Request) -> SessionInfo:
    auth: Auth = request.app.state.auth
    session = auth.session(request.cookies.get(SESSION_COOKIE))
    if session is None:
        raise AuthError(401, "not_authenticated", "로그인이 필요합니다")
    if request.method not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not sent or not hmac.compare_digest(sent.encode(), session.csrf.encode()):
            raise AuthError(403, "csrf", "요청을 확인할 수 없습니다. 페이지를 새로 고친 뒤 다시 시도하세요")
    path = request.url.path
    if not session.is_admin and (path.startswith("/api/admin/") or (request.method not in SAFE_METHODS and path not in VIEWER_WRITE_PATHS)):
        raise AuthError(403, "read_only", "보기 전용 계정이라 바꿀 수 없습니다. 관리자에게 요청하세요")
    request.state.actor = session.username
    return session


def require_elevated(session: Annotated[SessionInfo, Depends(require_session)]) -> SessionInfo:
    if not session.elevated:
        raise AuthError(403, "stepup_required", "이 동작은 인증 코드를 다시 입력해야 합니다")
    return session


def require_admin(session: Annotated[SessionInfo, Depends(require_session)]) -> SessionInfo:
    if not session.is_admin:  # require_session이 이미 막지만, 관리자 라우터는 한 번 더 확인한다
        raise AuthError(403, "read_only", "관리자만 할 수 있습니다")
    return session


def require_admin_elevated(session: Annotated[SessionInfo, Depends(require_admin)]) -> SessionInfo:
    return require_elevated(session)


Authed = Annotated[SessionInfo, Depends(require_session)]
Elevated = Annotated[SessionInfo, Depends(require_elevated)]
AdminElevated = Annotated[SessionInfo, Depends(require_admin_elevated)]


def create_app(
    config: Settings | None = None,
    *,
    session_factory: sessionmaker[Session] | None = None,
    service: EngineService | None = None,
    run_scheduler: bool = True,
) -> FastAPI:
    config = config or get_settings()
    factory = session_factory or make_session_factory(make_engine(config.db_path))
    db_engine = factory.kw.get("bind")
    svc = service or EngineService(config, factory)
    sleeves: SleeveService = svc.sleeves or SleeveService(svc)
    auth = Auth(config, factory)
    env_keys = {env: config.kiwoom_keys(env) for env in ("mock", "live")}  # .env 값. DB 키를 지우면 이것으로 돌아간다

    def apply_broker_keys() -> None:
        """DB에 저장한 증권사 키가 있으면 .env 값 대신 쓴다. 키를 읽는 곳은 모두 config를 보므로 여기서 바꿔 둔다."""
        stored = auth.broker_keys()
        for env in ("mock", "live"):
            app_key, secret = stored.get(env, env_keys[env])
            setattr(config, f"kiwoom_{env}_app_key", SecretStr(app_key))
            setattr(config, f"kiwoom_{env}_secret_key", SecretStr(secret))

    apply_broker_keys()
    plan = MaintenancePlan(backup_dir=config.backup_dir, backup_keep=config.backup_keep, idle_timeout=IDLE_TIMEOUT)
    scheduler = Scheduler(svc, maintenance=(lambda now: run_daily(db_engine, factory, plan, now)) if db_engine is not None else None)
    notifier = KakaoNotifier(config, svc, auth)
    engine_lock = EngineLock(config.lock_path)
    backtest_lock = asyncio.Lock()

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if run_scheduler:
            engine_lock.acquire()  # 엔진(스케줄러)은 데이터 폴더당 하나만. 이미 돌고 있으면 여기서 멈춘다
        try:
            svc.startup()
            if run_scheduler:
                scheduler.start()
                notifier.start()
            yield
            await notifier.stop()
            await scheduler.stop()
        finally:
            engine_lock.release()

    app = FastAPI(title="AlphaPilot", docs_url="/api/docs" if not config.is_prod else None, redoc_url=None,
                  openapi_url="/api/openapi.json" if not config.is_prod else None, lifespan=lifespan)
    app.state.service = svc
    app.state.auth = auth
    app.state.notifier = notifier
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[*config.host_list, "testserver"] if not config.is_prod else config.host_list)
    app.add_middleware(RequestBodyLimitMiddleware, max_body_size=MAX_BODY_BYTES)  # 길이를 알리지 않고 나눠 보내는 요청. 길이를 알린 것은 harden이 먼저 막는다

    @app.middleware("http")
    async def harden(request: Request, call_next):
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_BODY_BYTES:
            return _error(413, "too_large", "요청이 너무 큽니다")
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        if config.is_prod:
            response.headers.setdefault("Strict-Transport-Security", HSTS)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(AuthError)
    async def _auth_error(_: Request, exc: AuthError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message)

    @app.exception_handler(EngineError)
    async def _engine_error(_: Request, exc: EngineError) -> JSONResponse:
        return _error(409, exc.code, str(exc))

    @app.exception_handler(ValidationError)
    async def _validation_error(_: Request, exc: ValidationError) -> JSONResponse:
        return _error(422, "invalid", _invalid_text(exc.errors()[0]))

    @app.exception_handler(RequestValidationError)
    async def _request_invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        return _error(422, "invalid", _invalid_text(exc.errors()[0]) if exc.errors() else "요청 형식이 올바르지 않습니다")

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, exc: Exception) -> JSONResponse:
        ref = uuid.uuid4().hex[:8]
        log.exception("처리하지 못한 오류 [%s]", ref)
        return _error(500, "internal", f"서버 오류가 발생했습니다(문의 코드 {ref})")

    def audit(request: Request, action: str, detail: dict[str, Any] | None = None) -> None:
        auth.audit(action, detail, client_ip(request), actor=getattr(request.state, "actor", "admin"))

    # ── 공개 엔드포인트 ─────────────────────────────────────────────────────

    public = APIRouter(prefix="/api")

    @public.get("/health")
    def health(response: Response) -> dict[str, Any]:
        """컨테이너 상태 검사·외부 감시용. 로그인 없이 열려 있으므로 상태 이름만 알려 준다."""
        now = now_kst()
        try:
            with factory() as s:
                s.execute(text("SELECT 1"))
            db_ok = True
        except Exception:  # noqa: BLE001 - 어떤 DB 오류든 '비정상'으로 알린다
            log.exception("상태 검사: DB 접근 실패")
            db_ok = False
        scheduler_ok, scheduler_state = scheduler.health(now)
        ok = db_ok and scheduler_ok
        if not ok:
            response.status_code = 503
        checks = {"db": "ok" if db_ok else "error", "scheduler": scheduler_state, "trading": svc.trading_health(now) if db_ok else "unknown"}
        return {"ok": ok, "time": now.isoformat(timespec="seconds"), "checks": checks}

    @public.head("/health/trading", include_in_schema=False)  # 무료 감시 서비스는 HEAD로 묻는다
    @public.get("/health/trading")
    def health_trading(response: Response) -> dict[str, Any]:
        """매매가 멈췄는지 밖에서 알 수 있게 한다. 이 결과로 서버를 다시 켜면 안 된다(다시 켜도 풀리지 않는다)."""
        state = svc.trading_health(now_kst())
        if state not in ("ok", "off"):
            response.status_code = 503
        return {"trading": state}

    @public.get("/auth/state")
    def auth_state(request: Request) -> dict[str, Any]:
        session = auth.session(request.cookies.get(SESSION_COOKIE))
        return {
            "setup": auth.setup_state(), "authenticated": session is not None,
            "csrf": session.csrf if session else None, "elevated": bool(session and session.elevated),
            "setup_token_required": bool(config.setup_token.get_secret_value()) or config.is_prod,
            "user": {"username": session.username, "role": session.role} if session else None,
        }

    @public.post("/auth/setup")
    def auth_setup(body: SetupBody, request: Request) -> dict[str, str]:
        return auth.begin_setup(body.username, body.password, body.setup_token, client_ip(request))

    @public.post("/auth/setup/confirm")
    def auth_setup_confirm(body: CodeBody, request: Request) -> dict[str, Any]:
        return {"ok": True, "recovery_codes": auth.confirm_setup(body.code, client_ip(request))}

    @public.post("/auth/invite")
    def auth_invite(body: InviteBody, request: Request) -> dict[str, str]:
        return auth.accept_invite(body.code, body.password, client_ip(request))

    @public.post("/auth/invite/confirm")
    def auth_invite_confirm(body: InviteConfirmBody, request: Request) -> dict[str, Any]:
        return {"ok": True, **auth.confirm_invite(body.code, body.totp, client_ip(request))}

    @public.post("/auth/login")
    def auth_login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
        token, session = auth.login(body.username, body.password, body.code, client_ip(request), request.headers.get("user-agent", ""))
        response.set_cookie(SESSION_COOKIE, token, httponly=True, secure=config.is_prod, samesite="strict", max_age=7 * 24 * 3600, path="/")
        return {"ok": True, "csrf": session.csrf, "recovery": session.elevated}

    @public.post("/auth/logout")
    def auth_logout(request: Request, response: Response) -> dict[str, bool]:
        auth.logout(request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @public.get(CALLBACK_PATH.removeprefix("/api"), include_in_schema=False)
    async def notify_callback(request: Request, state: str = "", code: str = "") -> RedirectResponse:
        """카카오 동의 화면에서 돌아오는 곳. 다른 사이트에서 넘어와 로그인 쿠키(SameSite=Strict)가 없으므로 state로 확인한다."""
        return RedirectResponse(f"/settings?notify={await notifier.finish(state, code, client_ip(request))}", status_code=303)

    # ── 인증 필요 ───────────────────────────────────────────────────────────

    api = APIRouter(prefix="/api", dependencies=[Depends(require_session)])

    @api.post("/auth/stepup")
    def auth_stepup(body: CodeBody, session: Authed, request: Request) -> dict[str, Any]:
        return {"ok": True, "elevated_until": auth.step_up(session, body.code, client_ip(request))}

    @api.post("/auth/logout-all")
    def auth_logout_all(session: Elevated, request: Request, response: Response) -> dict[str, int]:
        response.delete_cookie(SESSION_COOKIE, path="/")
        closed = auth.logout_all(session)
        audit(request, "logout_all", {"closed": closed})
        return {"closed": closed}

    @api.get("/auth/account")
    def auth_account(session: Authed) -> dict[str, Any]:
        return auth.account(session)

    @api.post("/auth/password")
    def auth_password(body: PasswordBody, session: Elevated, request: Request) -> dict[str, int]:
        return {"closed": auth.change_password(session, body.current, body.new, client_ip(request))}

    @api.post("/auth/recovery-codes")
    def auth_recovery_codes(session: Elevated, request: Request) -> dict[str, list[str]]:
        return {"recovery_codes": auth.new_recovery_codes(session, client_ip(request))}

    @api.post("/auth/totp/reset")
    def auth_totp_reset(session: Elevated, request: Request) -> dict[str, str]:
        audit(request, "totp_reset_started")
        return auth.begin_totp_reset(session)

    @api.post("/auth/totp/confirm")
    def auth_totp_confirm(body: CodeBody, session: Elevated, request: Request) -> dict[str, bool]:
        auth.confirm_totp_reset(session, body.code, client_ip(request))
        return {"ok": True}

    @api.get("/auth/sessions")
    def auth_sessions(session: Authed) -> dict[str, Any]:
        # 관리자는 전체 관리 기록, 보기 전용은 자기 기록만 본다
        return {"sessions": auth.sessions(session), "audit": auth.audit_rows(60, None if session.is_admin else session.username)}

    # ── 회원 관리(관리자) ───────────────────────────────────────────────────
    # 목록·접속 끊기는 관리자면 되고, 사람을 만들거나 권한·사용 여부를 바꾸거나 지우는 일은 인증 코드 재입력(step-up)이 필요하다.

    @api.get("/admin/users")
    def admin_users(_: Annotated[SessionInfo, Depends(require_admin)]) -> dict[str, Any]:
        return {"users": auth.users(), "audit": auth.audit_rows(40)}

    @api.post("/admin/users")
    def admin_user_create(body: UserCreateBody, session: AdminElevated, request: Request) -> dict[str, Any]:
        return auth.create_user(session, body.username, body.role, body.note, client_ip(request))

    @api.put("/admin/users/{user_id}")
    def admin_user_update(user_id: int, body: UserUpdateBody, session: AdminElevated, request: Request) -> dict[str, Any]:
        return auth.update_user(session, user_id, client_ip(request), role=body.role, active=body.active, note=body.note)

    @api.post("/admin/users/{user_id}/invite")
    def admin_user_invite(user_id: int, session: AdminElevated, request: Request) -> dict[str, Any]:
        return auth.reissue_invite(session, user_id, client_ip(request))

    @api.post("/admin/users/{user_id}/logout")
    def admin_user_logout(user_id: int, session: Annotated[SessionInfo, Depends(require_admin)], request: Request) -> dict[str, int]:
        return {"closed": auth.revoke_sessions(session, user_id, client_ip(request))}

    @api.delete("/admin/users/{user_id}")
    def admin_user_delete(user_id: int, session: AdminElevated, request: Request) -> dict[str, bool]:
        auth.delete_user(session, user_id, client_ip(request))
        return {"ok": True}

    @api.get("/status")
    def status() -> dict[str, Any]:
        return svc.status()

    @api.get("/dashboard")
    def dashboard() -> dict[str, Any]:
        return views.dashboard(svc)

    @api.get("/ledger")
    def ledger(after: Annotated[int, Query(ge=0)] = 0, before: Annotated[int | None, Query(ge=1)] = None,
               kind: Annotated[str | None, Query(max_length=200)] = None, code: Annotated[str | None, Query(pattern=STOCK_CODE)] = None,
               limit: Annotated[int, Query(ge=1, le=500)] = 100) -> dict[str, Any]:
        kinds = [k for k in (kind or "").split(",") if k] or None
        rows = svc.ledger.rows(env=svc.settings().env, after_seq=after, before_seq=before, kinds=kinds, code=code, limit=limit)
        return {"rows": [row_to_dict(r) for r in rows]}

    @api.post("/ledger/seen")
    def ledger_seen(body: SeenBody) -> dict[str, int]:
        env = svc.settings().env
        seq = min(body.seq, svc.ledger.last_seq(env))
        svc.kv.set(f"ledger_seen:{env}", seq)
        return {"seen_seq": seq}

    @api.get("/ledger/chain/{chain_id}")
    def ledger_chain(chain_id: Annotated[str, Path_(RECORD_ID)]) -> dict[str, Any]:
        return views.chain(svc, chain_id)

    @api.get("/ledger/verify")
    def ledger_verify() -> dict[str, Any]:
        ok, broken = svc.ledger.verify()
        return {"ok": ok, "broken_seq": broken}

    @api.get("/ledger/export.csv")
    def ledger_export() -> PlainTextResponse:
        body = "﻿" + svc.ledger.to_csv(svc.settings().env)  # 엑셀이 한글을 읽도록 BOM을 붙인다
        return PlainTextResponse(body, media_type="text/csv; charset=utf-8",
                                 headers={"Content-Disposition": 'attachment; filename="alphapilot-ledger.csv"'})

    @api.get("/screener")
    def screener(technique: Annotated[str | None, Query(max_length=40)] = None) -> dict[str, Any]:
        return views.screener(svc, technique)

    @api.get("/stocks/search")
    def stock_search(q: Annotated[str, Query(min_length=1, max_length=30)]) -> dict[str, Any]:
        return {"results": views.search(svc, q)}

    @api.get("/stocks/{code}")
    def stock(code: Annotated[str, Path_(STOCK_CODE)]) -> dict[str, Any]:
        return views.stock_detail(svc, code)

    @api.get("/committee")
    def committee(day: Annotated[str | None, Query(pattern=DAY)] = None) -> dict[str, Any]:
        return views.committee_sessions(svc, day)

    @api.get("/committee/{decision_id}")
    def committee_decision(decision_id: Annotated[str, Path_(RECORD_ID)]) -> dict[str, Any]:
        return views.decision_detail(svc, decision_id)

    @api.get("/intents/pending")
    def intents_pending() -> dict[str, Any]:
        return {"cards": views.pending_cards(svc)}

    @api.post("/intents/{intent_id}/decide")
    def intent_decide(intent_id: Annotated[str, Path_(RECORD_ID)], body: DecideBody, request: Request) -> dict[str, Any]:
        data = svc.decide_intent(intent_id, body.approve, body.note, accept_price=body.accept_price)
        audit(request, "intent_approved" if body.approve else "intent_rejected", {"intent": intent_id})
        return data

    @api.get("/portfolio")
    def portfolio() -> dict[str, Any]:
        return views.portfolio(svc)

    # 엔진 제어
    @api.post("/engine/start")
    def engine_start(request: Request, session: Authed) -> dict[str, Any]:
        # 정지에서 다시 켜는 것은 재인증이 필요하다(일시정지 해제는 필요 없다).
        if svc.settings().state == "stopped" and not session.elevated:
            raise AuthError(403, "stepup_required", "정지한 엔진을 다시 켜려면 인증 코드를 다시 입력해야 합니다")
        st = svc.start()
        audit(request, "engine_start")
        return {"state": st.state}

    @api.post("/engine/pause")
    def engine_pause(request: Request) -> dict[str, Any]:
        st = svc.pause()
        audit(request, "engine_pause")
        return {"state": st.state}

    @api.post("/engine/stop")
    def engine_stop(request: Request) -> dict[str, Any]:
        result = svc.stop()
        audit(request, "engine_stop", result)
        return result

    @api.post("/engine/liquidate")
    def engine_liquidate(body: ConfirmBody, request: Request) -> dict[str, Any]:
        if body.confirm.strip() != "전량 매도":
            raise EngineError("확인 문구 '전량 매도'를 입력해야 합니다")
        result = svc.liquidate()
        audit(request, "engine_liquidate", result)
        return result

    @api.post("/engine/confirm-resume")
    def engine_confirm_resume(request: Request) -> dict[str, Any]:
        st = svc.confirm_resume()
        audit(request, "engine_confirm_resume")
        return {"resume_check_required": st.resume_check_required}

    @api.post("/engine/advance")
    async def engine_advance(body: AdvanceBody, request: Request) -> dict[str, Any]:
        audit(request, "engine_advance", {"days": body.days, "auto_approve": body.auto_approve})
        return {"days": await svc.advance(body.days, auto_approve=body.auto_approve)}

    @api.post("/engine/refresh-data")
    async def engine_refresh(request: Request) -> dict[str, Any]:
        audit(request, "data_refresh")
        report = await svc.refresh_data()
        return {"updated": len(report.updated), "unchanged": len(report.unchanged), "failed": report.failed, "refetched": len(report.refetched)}

    # 설정
    @api.get("/settings")
    def settings_get() -> dict[str, Any]:
        return views.settings_view(svc)

    @api.put("/settings/engine")
    def settings_engine(patch: dict[str, Any], request: Request, session: Authed) -> dict[str, Any]:
        current = svc.settings()
        preview = EngineSettings.model_validate({**current.model_dump(), **patch})
        if any(getattr(preview, k) > getattr(current, k) for k in STEPUP_TO_RAISE) and not session.elevated:
            raise AuthError(403, "stepup_required", "자동화 단계, 자동 한도, ETF 비중, AI 예산을 올리려면 인증 코드를 다시 입력해야 합니다")
        updated = svc.update_settings(patch)
        audit(request, "settings_engine", {"keys": sorted(patch)})
        return updated.model_dump()

    @api.put("/settings/limits")
    def settings_limits(patch: dict[str, Any], request: Request, session: Authed) -> dict[str, Any]:
        preview = RiskLimits.model_validate({**svc.limits().model_dump(), **patch})
        loosened = preview.is_looser_than(svc.limits())
        if loosened and not session.elevated:
            return _error(403, "stepup_required", "한도를 느슨하게 바꾸려면 인증 코드를 다시 입력해야 합니다", loosened=loosened)  # type: ignore[return-value]
        updated, _ = svc.update_limits(patch)
        audit(request, "settings_limits", {"keys": sorted(patch), "loosened": loosened})
        return {"limits": updated.model_dump(), "loosened": loosened}

    @api.post("/settings/env")
    def settings_env(body: EnvBody, request: Request, session: Authed) -> dict[str, Any]:
        if (body.env != "sim" or svc.settings().env != "sim") and not session.elevated:
            raise AuthError(403, "stepup_required", "거래 환경을 바꾸려면 인증 코드를 다시 입력해야 합니다")
        st = svc.switch_env(body.env, body.confirm, leave_holdings=body.leave_holdings)
        audit(request, "env_switch", {"env": st.env})
        return {"env": st.env}

    @api.get("/settings/broker/keys")
    def broker_keys_source() -> dict[str, str | None]:
        """키가 어디서 왔는지만 알린다(db | env | None). 키 값은 절대 내려보내지 않는다."""
        stored = auth.broker_keys()
        return {env: "db" if env in stored else ("env" if all(env_keys[env]) else None) for env in ("mock", "live")}

    @api.put("/settings/broker/keys")
    def broker_keys_save(body: BrokerKeysBody, _: Elevated, request: Request) -> dict[str, bool]:
        previous = config.kiwoom_keys(body.env)[0]
        auth.save_broker_keys(body.env, body.app_key.strip(), body.secret_key.strip(), client_ip(request), actor=request.state.actor)
        apply_broker_keys()
        relink = svc.note_broker_key(body.env, body.app_key.strip(), previous)
        return {"ok": True, "relink": relink}

    @api.delete("/settings/broker/keys/{env}")
    def broker_keys_delete(env: Literal["mock", "live"], _: Elevated, request: Request) -> dict[str, bool]:
        previous = config.kiwoom_keys(env)[0]
        auth.delete_broker_keys(env, client_ip(request), actor=request.state.actor)
        apply_broker_keys()
        if fallback := config.kiwoom_keys(env)[0]:  # .env 키로 돌아갔다: 그 키가 다른 계좌 것일 수 있다
            svc.note_broker_key(env, fallback, previous)
        return {"ok": True}

    def own_origin(request: Request) -> str:
        """브라우저가 지금 접속한 주소. Host는 AP_ALLOWED_HOSTS에 있는 것만 여기까지 온다."""
        return f"{'https' if config.is_prod else 'http'}://{request.headers['host']}"

    @api.get("/notify")
    def notify_status(request: Request) -> dict[str, Any]:
        return notifier.status(own_origin(request))

    @api.post("/notify/link")
    def notify_link(_: Elevated, request: Request) -> dict[str, str]:
        return {"url": notifier.begin(own_origin(request), request.state.actor)}

    @api.delete("/notify")
    async def notify_unlink(request: Request) -> dict[str, bool]:
        await notifier.unlink()
        audit(request, "notify_unlinked")
        return {"ok": True}

    @api.post("/settings/broker/test")
    async def broker_test(body: BrokerTestBody, request: Request) -> dict[str, Any]:
        """키움 연결 테스트: 토큰 발급 + 잔고 조회(읽기 전용). 키 값은 응답에 넣지 않는다."""
        if not config.has_kiwoom_keys(body.env):
            prefix = "KIWOOM_MOCK" if body.env == "mock" else "KIWOOM_LIVE"
            return {"ok": False, "message": f"키가 없습니다. 설정 화면에서 넣거나 서버 환경변수 {prefix}_APP_KEY, {prefix}_SECRET_KEY를 설정하세요"}
        # 시세·주문과 같은 클라이언트를 쓴다: 같은 키로 토큰을 따로 받으면 주문 실행기의 토큰이 폐기될 수 있다
        broker_for = getattr(svc.provider, "broker_for", None)
        broker = await broker_for(body.env) if broker_for else KiwoomBroker(KiwoomClient(body.env, *config.kiwoom_keys(body.env)))
        try:
            token = await broker.client.token()
            account = await broker.account()
            audit(request, "broker_test_ok", {"env": body.env})
            return {"ok": True, "token_expires_at": token.expires_at.isoformat(timespec="seconds"), "cash": account.cash,
                    "total_equity": account.total_equity, "positions": len(account.positions)}
        except KiwoomError as exc:
            audit(request, "broker_test_failed", {"env": body.env, "code": exc.code})
            return {"ok": False, "code": exc.code, "message": str(exc), "hint": exc.hint}
        except Exception as exc:  # noqa: BLE001 - 네트워크 오류 등
            log.warning("키움 연결 확인 실패(%s): %s", body.env, type(exc).__name__)  # 메시지에 키가 섞일 수 있어 종류만 남긴다
            return {"ok": False, "message": f"연결하지 못했습니다({type(exc).__name__})"}
        finally:
            if not broker_for:
                await broker.client.aclose()

    @api.post("/settings/sim-reset")
    def sim_reset(body: SimResetBody, request: Request) -> dict[str, Any]:
        if svc.settings().env != "sim":
            raise EngineError("시뮬레이션 환경에서만 초기화할 수 있습니다")
        result = svc.sim_reset(body.start, body.initial_cash)
        audit(request, "sim_reset", result)
        return result

    @api.get("/account/deposits")
    def deposits() -> dict[str, Any]:
        return svc.deposits()

    @api.post("/account/deposits")
    async def deposit_add(body: DepositBody, request: Request, _: AdminElevated) -> dict[str, Any]:
        """계좌에 더 넣은 돈(음수면 뺀 돈)을 장부에 적는다. 운용 금액이 달라지므로 관리자가 인증 코드를 다시 넣어야 한다."""
        result = await svc.record_deposit(body.amount, body.note.strip(), actor=request.state.actor)
        audit(request, "deposit" if body.amount > 0 else "withdrawal", {"env": svc.settings().env, "amount": body.amount, "id": result["id"]})
        return result

    # 내 종목 운용(바구니). docs/sleeves.md
    @api.get("/sleeves")
    def sleeves_overview() -> dict[str, Any]:
        return sleeves.overview()

    @api.put("/sleeves/plan")
    def sleeves_save(body: PlanBody, request: Request) -> dict[str, Any]:
        result = sleeves.save(body.config, body.note)
        audit(request, "sleeves_plan", {"rev": result["rev"]})
        return {**result, "overview": sleeves.overview()}

    @api.get("/sleeves/revisions")
    def sleeves_revisions() -> dict[str, Any]:
        return {"revisions": sleeves.revisions()}

    @api.post("/sleeves/revisions/{rev}/restore")
    def sleeves_restore(rev: int, body: RestoreBody, request: Request) -> dict[str, Any]:
        result = sleeves.restore(rev, body.note)
        audit(request, "sleeves_restore", {"from": rev, "rev": result["rev"]})
        return {**result, "overview": sleeves.overview()}

    @api.get("/sleeves/lookup")  # GET이지만 일봉을 받아 저장한다: 관리자만
    async def sleeves_lookup(code: Annotated[str, Query(pattern=CODE_PATTERN)], _: Annotated[SessionInfo, Depends(require_admin)]) -> dict[str, Any]:
        return await asyncio.to_thread(sleeves.lookup, code)

    @api.get("/sleeves/estimate")
    def sleeves_estimate(force: bool = False) -> dict[str, Any]:
        return sleeves.estimate(force=force)

    @api.post("/sleeves/run")
    async def sleeves_run(body: SleeveRunBody, request: Request) -> dict[str, Any]:
        audit(request, "sleeves_run", {"force": body.force, "sleeves": body.sleeve_ids})
        return await sleeves.run(trigger="manual", force=body.force, sleeve_ids=body.sleeve_ids)

    @api.post("/sleeves/preview")
    async def sleeves_preview(body: PreviewBody) -> dict[str, Any]:
        return await sleeves.preview(body.config, body.start)

    @api.get("/sleeves/signals")
    def sleeves_signals(sleeve_id: Annotated[str | None, Query(pattern=SLEEVE_ID_PATTERN)] = None,
                        limit: Annotated[int, Query(ge=1, le=500)] = 100) -> dict[str, Any]:
        return {"signals": sleeves.signals(sleeve_id, limit)}

    @api.get("/sleeves/signals/{signal_id}")
    def sleeves_signal(signal_id: Annotated[str, Path_(r"^g[0-9a-f]{16}$")]) -> dict[str, Any]:
        return sleeves.signal(signal_id)

    @api.get("/sleeves/{sleeve_id}/performance")
    async def sleeves_performance(sleeve_id: Annotated[str, Path_(SLEEVE_ID_PATTERN)]) -> dict[str, Any]:
        return await asyncio.to_thread(sleeves.performance, sleeve_id)

    @api.post("/sleeves/{sleeve_id}/liquidate")
    def sleeves_liquidate(sleeve_id: Annotated[str, Path_(SLEEVE_ID_PATTERN)], request: Request) -> dict[str, Any]:
        result = sleeves.liquidate(sleeve_id)
        audit(request, "sleeves_liquidate", {"sleeve_id": sleeve_id})
        return result

    # 백테스트
    @api.get("/backtests")
    def backtest_list() -> dict[str, Any]:
        return {"runs": views.backtests(svc)}

    @api.get("/backtests/{run_id}")
    def backtest_get(run_id: Annotated[str, Path_(r"^[0-9a-f]{8,32}$")]) -> dict[str, Any]:
        with svc.sf() as s:
            row = s.get(BacktestRow, run_id)
        if row is None:
            raise EngineError("백테스트 결과를 찾을 수 없습니다")
        return {"id": row.id, "created_at": row.created_at, "params": json.loads(row.params), **json.loads(row.result)}

    @api.post("/backtests")
    async def backtest_run(body: BacktestBody) -> dict[str, Any]:
        if svc.market is None:
            raise EngineError("일봉 데이터가 없습니다. 설정에서 데이터를 갱신하세요")
        if backtest_lock.locked():
            raise EngineError("다른 백테스트가 돌고 있습니다. 끝난 뒤 다시 시도하세요")
        unknown = [k for k in body.techniques if k not in ENTRY_KEYS]
        if unknown or not body.techniques:
            raise EngineError("기법을 하나 이상 올바르게 골라야 합니다")
        st = svc.settings()
        cfg = EngineConfig(limits=svc.limits(), costs=st.cost_model(), enabled_techniques=tuple(k for k in ENTRY_KEYS if k in body.techniques),
                           max_candidates=body.max_candidates, etf_share=st.etf_share)
        async with backtest_lock:
            result = await asyncio.to_thread(run_backtest, svc.market, svc.regimes, cfg, start=body.start, end=body.end, initial_cash=body.initial_cash)
        params = {**body.model_dump(mode="json"), "costs": {"commission_rate": st.commission_rate, "sell_tax_rate": st.sell_tax_rate,
                                                            "slippage_rate": st.slippage_rate},
                  "limits": svc.limits().model_dump(), "etf_share": st.etf_share, "universe": len(svc.market.stock_codes), "data_source": svc.provider.name,
                  "decider": "rules"}
        run_id = uuid.uuid4().hex[:12]
        payload = result.to_dict()
        with svc.sf() as s, s.begin():
            s.add(BacktestRow(id=run_id, created_at=now_kst().isoformat(timespec="seconds"), params=json.dumps(params, ensure_ascii=False),
                              result=json.dumps(payload, ensure_ascii=False)))
        return {"id": run_id, "params": params, **payload}

    @api.get("/events")
    async def events(request: Request) -> StreamingResponse:
        queue = svc.bus.subscribe()

        async def stream() -> AsyncIterator[str]:
            try:
                yield "retry: 5000\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        message = await asyncio.wait_for(queue.get(), timeout=20)
                        yield f"data: {json.dumps(message, ensure_ascii=False)}\n\n"
                    except TimeoutError:
                        yield ": keep-alive\n\n"
            finally:
                svc.bus.unsubscribe(queue)

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"X-Accel-Buffering": "no"})

    app.include_router(public)
    app.include_router(api)

    # ── 화면(정적 파일) ─────────────────────────────────────────────────────
    static_dir = config.static_dir
    if static_dir and Path(static_dir).is_dir():
        root = Path(static_dir).resolve()
        index = root / "index.html"

        def served(target: Path, *, immutable: bool) -> FileResponse:
            # 이름에 내용 해시가 붙은 자산은 오래 캐시하고, 화면 문서(index.html)는 매번 새 버전인지 확인하게 한다.
            return FileResponse(target, media_type=STATIC_TYPES.get(target.suffix.lower()),
                                headers={"Cache-Control": "public, max-age=31536000, immutable" if immutable else "no-cache"})

        def page() -> Response:
            # 첫 화면 장면이 최신 장후 심의 수를 그리게 문서에 데이터로 넣는다. 실행되지 않는 JSON이라 CSP(script-src 'self')에 걸리지 않는다.
            html = index.read_text(encoding="utf-8")
            try:
                funnel = views.landing_funnel(svc) if svc.settings().env == "sim" else None  # 키움 계좌의 활동은 로그인 전에 보이지 않는다
            except Exception:  # 장부를 못 읽어도 화면은 열려야 한다(장면은 표본을 쓴다)
                log.exception("첫 화면 심의 수를 읽지 못했습니다")
                funnel = None
            if funnel:
                data = json.dumps(funnel, ensure_ascii=False).replace("<", "\\u003c")  # 값에 </script>가 와도 문서가 깨지지 않게
                html = html.replace("</head>", f'<script type="application/json" id="ap-funnel">{data}</script></head>', 1)
            return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> Response:
            if path.startswith("api/"):
                return _error(404, "not_found", "없는 주소입니다")
            target = (root / path).resolve()
            if target == index:
                return page()
            if path and target.is_file() and root in target.parents:
                return served(target, immutable=path.startswith("assets/"))
            if path.startswith("assets/"):
                return _error(404, "not_found", "없는 파일입니다")
            return page()

    return app


def Path_(pattern: str):  # noqa: N802 - FastAPI Path에 정규식만 붙이는 짧은 도우미
    return FastApiPath(pattern=pattern)

