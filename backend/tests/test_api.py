"""API 테스트: 인증·CSRF·재인증·실전 전환 잠금과 주요 화면 엔드포인트."""

import json
import re
import time
from datetime import date

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api import factory as factory_module
from app.api import security as security_module
from app.api import views
from app.api.factory import create_app
from app.api.security import SESSION_COOKIE, AuthError
from app.config import Settings
from app.core.clock import kst
from app.core.models import Position
from app.data.sample import SampleProvider
from app.data.universe import load_universe
from app.engine import repo
from app.engine import service as service_module
from app.engine.core import Event
from app.engine.service import EngineService
from app.store.db import IntentRow, make_engine, make_session_factory
from tests.helpers import END

PASSWORD = "correct horse battery staple"
USERNAME = "hank"


class Session:
    """테스트용 로그인 도우미. TOTP 코드는 한 번만 쓸 수 있어서 호출마다 다음 시간 창의 코드를 쓴다."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.secret = ""
        self.csrf = ""
        self._step = 0
        self.username = USERNAME

    def code(self) -> str:
        # 서버는 앞뒤 한 창(30초)을 허용하고, 한 번 받은 창과 그 앞 창은 다시 받지 않는다.
        # 그래서 '지금 시각 기준으로 아직 안 쓴 가장 이른 창'을 고른다. 호출 사이에 30초 경계를 넘어도
        # (느린 PC에서 Argon2가 몇 초 걸릴 때) 이미 지난 창을 내지 않는다.
        now = int(time.time() // 30)
        counter = max(self._step + 1, now - 1)
        assert counter <= now + 1, "이 창에서 쓸 수 있는 코드를 다 썼습니다. reset_codes()를 먼저 부르세요"
        self._step = counter
        return pyotp.TOTP(self.secret).at(counter * 30)

    def reset_codes(self) -> None:
        """서버가 받은 코드 기록을 지워 다시 세 개(직전·현재·다음 창)를 쓸 수 있게 한다. 코드를 많이 쓰는 테스트용."""
        with self.client.app.state.auth._sf() as s, s.begin():
            s.execute(text("UPDATE users SET totp_last_counter = 0"))
        self._step = 0

    def setup(self, token: str = "") -> None:
        r = self.client.post("/api/auth/setup", json={"username": USERNAME, "password": PASSWORD, "setup_token": token})
        assert r.status_code == 200, r.text
        self.secret = r.json()["secret"]
        r = self.client.post("/api/auth/setup/confirm", json={"code": self.code()})
        assert r.status_code == 200, r.text
        self.recovery_codes = r.json()["recovery_codes"]

    def login(self, code: str | None = None, password: str = PASSWORD):
        r = self.client.post("/api/auth/login", json={"username": self.username, "password": password, "code": code or self.code()})
        assert r.status_code == 200, r.text
        self.csrf = r.json()["csrf"]
        return r.json()

    def stepup(self) -> None:
        r = self.post("/api/auth/stepup", {"code": self.code()})
        assert r.status_code == 200, r.text

    def post(self, url: str, body: dict | None = None):
        return self.client.post(url, json=body or {}, headers={"x-csrf-token": self.csrf})

    def delete(self, url: str):
        return self.client.delete(url, headers={"x-csrf-token": self.csrf})

    def put(self, url: str, body: dict):
        return self.client.put(url, json=body, headers={"x-csrf-token": self.csrf})


def make(tmp_path, monkeypatch, **env) -> tuple[TestClient, EngineService, Settings]:
    stocks = load_universe()[:16]
    monkeypatch.setattr(service_module, "load_universe", lambda: stocks)
    monkeypatch.setattr(service_module, "universe_map", lambda: {s.code: s for s in stocks})
    monkeypatch.setattr(service_module, "ETFS", ())
    config = Settings(_env_file=None, AP_DATA_PROVIDER="sample", AP_DATA_DIR=str(tmp_path), **env)
    factory = make_session_factory(make_engine(None))
    service = EngineService(config, factory, provider=SampleProvider(end=END))
    app = create_app(config, session_factory=factory, service=service, run_scheduler=False)
    return TestClient(app), service, config


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    client, service, config = make(tmp_path, monkeypatch)
    with client:
        yield client, service, config


@pytest.fixture
def user(ctx) -> Session:
    client, _, _ = ctx
    session = Session(client)
    session.setup()
    session.login()
    return session


# ── 인증 ─────────────────────────────────────────────────────────────────────

def test_health_is_public_but_everything_else_needs_login(ctx):
    client, _, _ = ctx
    health = client.get("/api/health").json()
    assert health["ok"] is True and health["checks"] == {"db": "ok", "scheduler": "off", "trading": "off"}
    assert client.get("/api/health/trading").json() == {"trading": "off"}  # 꺼 둔 엔진은 고장이 아니다
    for url in ("/api/status", "/api/dashboard", "/api/portfolio", "/api/settings", "/api/ledger", "/api/events", "/api/backtests"):
        r = client.get(url)
        assert r.status_code == 401, url
        assert r.json()["error"]["code"] == "not_authenticated"
    assert client.post("/api/engine/stop").status_code == 401


def test_outside_monitors_can_ask_with_head(ctx, monkeypatch):
    """무료 감시 서비스는 HEAD로 묻는다(UptimeRobot). 405를 돌려주면 멀쩡한 서버를 고장으로 알린다."""
    client, svc, _ = ctx
    assert client.head("/api/health/trading").status_code == 200
    monkeypatch.setattr(svc, "trading_health", lambda now: "broker")
    assert client.head("/api/health/trading").status_code == 503


def test_a_stalled_paper_account_is_visible_from_outside_but_does_not_restart_the_server(ctx, monkeypatch):
    """2026-12-15~24: 서버는 '정상'이라고 답했지만 거래일을 처리하지 못하고 있었다."""
    client, svc, _ = ctx
    svc.kv.save_settings(svc.settings().model_copy(update={"state": "running"}))
    svc.kv.set("last_cycle:sim", {"day": "2026-11-12"})
    with svc.sf() as s, s.begin():
        repo.get_account(s, "sim", 30_000_000).sim_day = "2026-11-12"
    monkeypatch.setattr(factory_module, "now_kst", lambda: kst(2026, 11, 13, 22, 0))
    assert client.get("/api/health/trading").json() == {"trading": "ok"}  # 13일 처리는 아직 하는 중일 수 있다
    monkeypatch.setattr(factory_module, "now_kst", lambda: kst(2026, 11, 15, 9, 0))
    r = client.get("/api/health/trading")
    assert r.status_code == 503 and r.json() == {"trading": "behind"}
    health = client.get("/api/health")
    assert health.status_code == 200 and health.json()["checks"]["trading"] == "behind"


def test_setup_then_login_sets_a_hardened_session_cookie(ctx):
    client, _, _ = ctx
    assert client.get("/api/auth/state").json() == {"setup": "none", "authenticated": False, "csrf": None, "elevated": False, "setup_token_required": False,
                                                    "user": None}
    session = Session(client)
    session.setup()
    assert client.get("/api/auth/state").json()["setup"] == "done"
    r = client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD, "code": session.code()})
    cookie = r.headers["set-cookie"].lower()
    assert SESSION_COOKIE in cookie and "httponly" in cookie and "samesite=strict" in cookie
    state = client.get("/api/auth/state").json()
    assert state["authenticated"] and state["csrf"] == r.json()["csrf"]


def test_weak_password_and_repeat_setup_are_refused(ctx):
    client, _, _ = ctx
    assert client.post("/api/auth/setup", json={"username": USERNAME, "password": "short", "setup_token": ""}).status_code == 422
    Session(client).setup()
    assert client.post("/api/auth/setup", json={"username": USERNAME, "password": PASSWORD, "setup_token": ""}).status_code == 409


def test_setup_requires_the_server_token_when_configured(tmp_path, monkeypatch):
    client, _, _ = make(tmp_path, monkeypatch, AP_SETUP_TOKEN="one-time-value")
    with client:
        assert client.get("/api/auth/state").json()["setup_token_required"] is True
        assert client.post("/api/auth/setup", json={"username": USERNAME, "password": PASSWORD, "setup_token": "guess"}).status_code == 403
        assert client.post("/api/auth/setup", json={"username": USERNAME, "password": PASSWORD, "setup_token": "one-time-value"}).status_code == 200


def test_production_refuses_setup_without_a_token(tmp_path, monkeypatch):
    client, _, _ = make(tmp_path, monkeypatch, AP_ENV="prod", AP_SECRET_KEY="k" * 40, AP_ALLOWED_HOSTS="testserver")
    with client:
        r = client.post("/api/auth/setup", json={"username": USERNAME, "password": PASSWORD, "setup_token": ""})
        assert r.status_code == 403 and r.json()["error"]["code"] == "setup_disabled"
        assert "strict-transport-security" in r.headers


def test_wrong_password_or_code_gives_the_same_generic_error(user, ctx):
    client, _, _ = ctx
    client.cookies.clear()
    bad_password = client.post("/api/auth/login", json={"username": USERNAME, "password": "wrong password here", "code": user.code()})
    bad_code = client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD, "code": "000000"})
    assert bad_password.status_code == bad_code.status_code == 401
    assert bad_password.json() == bad_code.json()


def test_a_totp_code_cannot_be_used_twice(ctx):
    client, _, _ = ctx
    session = Session(client)
    session.setup()
    code = session.code()
    assert client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD, "code": code}).status_code == 200
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD, "code": code}).status_code == 401


def test_repeated_failures_are_rate_limited(ctx):
    client, _, _ = ctx
    Session(client).setup()
    for _ in range(5):
        assert client.post("/api/auth/login", json={"username": USERNAME, "password": "nope nope nope", "code": "123456"}).status_code == 401
    r = client.post("/api/auth/login", json={"username": USERNAME, "password": "nope nope nope", "code": "123456"})
    assert r.status_code == 429 and r.json()["error"]["code"] == "too_many_attempts"


def test_failures_from_other_addresses_do_not_lock_the_owner_out(ctx):
    client, _, _ = ctx
    session = Session(client)
    session.setup()
    auth = client.app.state.auth
    for k in range(25):
        auth._record_attempt(f"203.0.113.{k}", False)
    session.login()
    # 주소만 알면 누구나 해 볼 수 있는 초대 코드는 전체 합계로도 막는다
    assert client.post("/api/auth/invite", json={"code": "AAAA-BBBB-CCCC", "password": PASSWORD}).status_code == 429


def test_logins_are_checked_one_at_a_time(ctx, monkeypatch):
    client, _, _ = ctx
    session = Session(client)
    session.setup()
    monkeypatch.setattr(security_module, "LOGIN_WAIT_SECONDS", 0)
    lock = client.app.state.auth._login_lock
    body = {"username": USERNAME, "password": "wrong password here", "code": "000000"}
    with lock:
        assert client.post("/api/auth/login", json=body).status_code == 429
    assert client.post("/api/auth/login", json=body).status_code == 401  # 틀린 시도 뒤에도 자물쇠는 풀려 있다
    session.login()


def test_state_changing_requests_need_the_csrf_header(user, ctx):
    client, _, _ = ctx
    assert client.post("/api/engine/stop").status_code == 403
    assert client.post("/api/engine/stop", headers={"x-csrf-token": "forged"}).status_code == 403
    assert user.post("/api/engine/stop").status_code == 200
    assert client.get("/api/status").status_code == 200  # 읽기는 헤더가 없어도 된다


def test_logout_ends_the_session(user, ctx):
    client, _, _ = ctx
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/status").status_code == 401


# ── 아이디·복구 코드·비밀번호 변경·인증 앱 재연결 ─────────────────────────────

def test_login_needs_the_right_id_but_ignores_its_case(user, ctx):
    client, _, _ = ctx
    client.cookies.clear()
    wrong = client.post("/api/auth/login", json={"username": "someone", "password": PASSWORD, "code": "123456"})
    assert wrong.status_code == 401 and wrong.json()["error"]["code"] == "bad_credentials"
    r = client.post("/api/auth/login", json={"username": " HANK ", "password": PASSWORD, "code": user.code()})
    assert r.status_code == 200
    assert client.get("/api/auth/account").json() == {"username": "hank", "role": "admin", "recovery_codes_left": 10}


def test_setup_rejects_a_bad_login_id(ctx):
    client, _, _ = ctx
    r = client.post("/api/auth/setup", json={"username": "a b", "password": PASSWORD, "setup_token": ""})
    assert r.status_code == 422 and r.json()["error"]["code"] == "bad_username"


def test_a_recovery_code_works_once_and_lets_you_relink_the_authenticator(user, ctx):
    client, _, _ = ctx
    code = user.recovery_codes[0]
    client.cookies.clear()
    assert user.login(code=code.upper())["recovery"] is True
    assert client.get("/api/auth/state").json()["elevated"] is True  # 인증 앱 없이도 바로 다시 연결할 수 있게
    assert client.get("/api/auth/account").json()["recovery_codes_left"] == 9

    old_secret = user.secret
    r = user.post("/api/auth/totp/reset")
    assert r.status_code == 200 and r.json()["secret"] != old_secret
    assert user.post("/api/auth/totp/confirm", {"code": pyotp.TOTP(old_secret).now()}).status_code == 401
    user.secret = r.json()["secret"]
    user._step = 0  # 서버도 새 비밀값이라 이전 코드 기록을 지운다
    assert user.post("/api/auth/totp/confirm", {"code": user.code()}).status_code == 200
    assert user.post("/api/auth/totp/confirm", {"code": "000000"}).status_code == 409  # 끝난 뒤에는 확인할 것이 없다(코드를 보기 전에 막는다)

    client.cookies.clear()
    assert client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD, "code": code}).status_code == 401
    user.reset_codes()
    user.login()  # 새 인증 앱 코드로 들어온다


def test_new_recovery_codes_replace_the_old_ones_and_need_step_up(user, ctx):
    client, _, _ = ctx
    assert user.post("/api/auth/recovery-codes").json()["error"]["code"] == "stepup_required"
    user.stepup()
    fresh = user.post("/api/auth/recovery-codes").json()["recovery_codes"]
    assert len(fresh) == 10 and not set(fresh) & set(user.recovery_codes)
    client.cookies.clear()
    assert client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD, "code": user.recovery_codes[1]}).status_code == 401
    user.login(code=fresh[0])


def test_changing_the_password_checks_the_current_one_and_signs_out_other_devices(user, ctx):
    client, _, _ = ctx
    other = TestClient(client.app)
    peer = Session(other)
    peer.secret = user.secret
    user.reset_codes()
    peer.login()  # 직전 창의 코드
    user._step = peer._step  # 두 기기가 같은 인증 앱을 쓰므로 peer가 쓴 창 다음부터
    new = "a brand new long password"
    assert user.post("/api/auth/password", {"current": PASSWORD, "new": new}).json()["error"]["code"] == "stepup_required"
    user.stepup()
    assert user.post("/api/auth/password", {"current": "wrong wrong wrong", "new": new}).status_code == 401
    assert user.post("/api/auth/password", {"current": PASSWORD, "new": "short"}).status_code == 422
    assert user.post("/api/auth/password", {"current": PASSWORD, "new": new}).json() == {"closed": 1}
    assert client.get("/api/status").status_code == 200 and other.get("/api/status").status_code == 401
    client.cookies.clear()
    user.reset_codes()
    assert client.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD, "code": user.code()}).status_code == 401
    user.login(password=new)


def test_broker_keys_are_stored_encrypted_override_env_and_are_never_sent_back(tmp_path, monkeypatch):
    client, _, config = make(tmp_path, monkeypatch, KIWOOM_MOCK_APP_KEY="ENV-APP-KEY-0001", KIWOOM_MOCK_SECRET_KEY="ENV-SECRET-0001")
    with client:
        user = Session(client)
        user.setup()
        user.login()
        assert client.get("/api/settings/broker/keys").json() == {"mock": "env", "live": None}
        body = {"env": "live", "app_key": "DB-LIVE-APP-KEY-1", "secret_key": "DB-LIVE-SECRET-1"}
        assert user.put("/api/settings/broker/keys", body).json()["error"]["code"] == "stepup_required"
        user.stepup()
        assert user.put("/api/settings/broker/keys", body).status_code == 200
        assert client.get("/api/settings/broker/keys").json() == {"mock": "env", "live": "db"}
        assert config.kiwoom_keys("live") == ("DB-LIVE-APP-KEY-1", "DB-LIVE-SECRET-1")
        assert client.get("/api/settings").json()["broker"]["live"]["configured"] is True
        assert client.get("/api/settings/live").status_code in (404, 405)  # 키를 읽어 가는 경로는 없다

        factory = client.app.state.auth._sf
        with factory() as s:
            raw = s.execute(text("SELECT app_key_enc || secret_key_enc FROM broker_keys")).scalar_one()
        assert "DB-LIVE" not in raw
        blob = client.get("/api/settings").text + client.get("/api/settings/broker/keys").text + client.get("/api/auth/sessions").text
        assert "DB-LIVE" not in blob

        assert user.put("/api/settings/broker/keys", {**body, "env": "mock"}).status_code == 200
        assert config.kiwoom_keys("mock") == ("DB-LIVE-APP-KEY-1", "DB-LIVE-SECRET-1")
        assert user.delete("/api/settings/broker/keys/mock").status_code == 200
        assert config.kiwoom_keys("mock") == ("ENV-APP-KEY-0001", "ENV-SECRET-0001")  # 지우면 .env 값으로 돌아간다


# ── 보안 헤더·입력 검증 ───────────────────────────────────────────────────────

def test_security_headers_are_set(ctx):
    client, _, _ = ctx
    headers = client.get("/api/health").headers
    assert headers["x-frame-options"] == "DENY" and headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in headers["content-security-policy"] and "frame-ancestors 'none'" in headers["content-security-policy"]
    assert headers["cache-control"] == "no-store"


def test_unknown_host_header_is_rejected(ctx):
    client, _, _ = ctx
    assert client.get("/api/health", headers={"host": "evil.example"}).status_code == 400


def test_oversized_body_and_bad_paths_are_rejected(user, ctx):
    client, _, _ = ctx
    big = client.post("/api/auth/login", content=b"x" * 1_100_000, headers={"content-type": "application/json"})
    assert big.status_code == 413
    assert client.get("/api/stocks/DROP%20TABLE").status_code == 422
    assert client.get("/api/stocks/00593").status_code == 422
    assert user.post("/api/engine/advance", {"days": 9999}).status_code == 422


async def test_a_body_sent_in_chunks_stops_at_the_limit(ctx):
    """길이를 알리지 않고 나눠 보내는 요청. TestClient는 본문을 다 모아서 보내므로 ASGI로 직접 부른다."""
    client, _, _ = ctx
    read, statuses = [], []

    async def receive():
        read.append(1)
        return {"type": "http.request", "body": b"x" * 100_000, "more_body": len(read) < 50}

    async def send(message):
        if message["type"] == "http.response.start":
            statuses.append(message["status"])

    path = "/api/auth/login"
    await client.app({"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http", "path": path,
                      "raw_path": path.encode(), "query_string": b"", "root_path": "", "client": ("203.0.113.9", 1), "server": ("testserver", 80),
                      "headers": [(b"host", b"testserver"), (b"content-type", b"application/json")]}, receive, send)
    assert statuses and 400 <= statuses[0] < 500 and len(read) < 15


def test_input_errors_name_the_field_in_korean(user):
    def message(url, body):
        r = user.put(url, body)
        assert r.status_code == 422
        return r.json()["error"]["message"]

    assert message("/api/settings/limits", {"max_position_pct": 9}) == "'한 종목 최대 비중'에 넣은 값이 범위를 벗어났습니다. 50% 이하로 넣으세요"
    assert message("/api/settings/limits", {"daily_loss_limit_pct": 0.19}) == "손실 한도는 하루 ≤ 한 주 ≤ 한 달 순서여야 합니다"
    assert message("/api/settings/engine", {"automation_level": "높게"}) == "'자동화 단계'에 넣은 값을 저장할 수 없습니다. 다시 확인하세요"


def test_secrets_never_appear_in_responses(tmp_path, monkeypatch):
    client, _, _ = make(tmp_path, monkeypatch, KIWOOM_MOCK_APP_KEY="MOCK-APP-KEY-VALUE", KIWOOM_MOCK_SECRET_KEY="MOCK-SECRET-VALUE",
                        ANTHROPIC_API_KEY="sk-ant-test-value")
    with client:
        session = Session(client)
        session.setup()
        session.login()
        blob = client.get("/api/settings").text + client.get("/api/status").text
        for secret in ("MOCK-APP-KEY-VALUE", "MOCK-SECRET-VALUE", "sk-ant-test-value", PASSWORD, session.secret):
            assert secret not in blob
        assert client.get("/api/settings").json()["broker"]["mock"]["configured"] is True


# ── 재인증이 필요한 동작 ───────────────────────────────────────────────────────

def test_loosening_limits_needs_step_up_but_tightening_does_not(user):
    assert user.put("/api/settings/limits", {"max_positions": 5}).status_code == 200
    r = user.put("/api/settings/limits", {"max_position_pct": 0.3})
    assert r.status_code == 403 and r.json()["error"]["loosened"] == ["max_position_pct"]
    user.stepup()
    r = user.put("/api/settings/limits", {"max_position_pct": 0.3})
    assert r.status_code == 200 and r.json()["limits"]["max_position_pct"] == 0.3
    assert user.put("/api/settings/limits", {"max_position_pct": 9}).status_code == 422


def test_raising_automation_level_needs_step_up(user):
    assert user.put("/api/settings/engine", {"automation_level": 3}).status_code == 403
    assert user.put("/api/settings/engine", {"automation_level": 0}).status_code == 200
    raised = {"auto_max_order_value": 5_000_000, "ai_daily_budget_usd": 20, "etf_share": 0.9}
    for key, value in raised.items():
        assert user.put("/api/settings/engine", {key: value}).status_code == 403, key
        assert user.put("/api/settings/engine", {key: 0.1 if key == "etf_share" else 1}).status_code == 200, key
    assert user.put("/api/settings/engine", {"automation_level": "높게"}).status_code == 422
    user.stepup()
    assert user.put("/api/settings/engine", {"automation_level": 3}).json()["automation_level"] == 3
    assert user.put("/api/settings/engine", raised).status_code == 200


def test_restarting_a_stopped_engine_needs_step_up(user):
    assert user.post("/api/engine/refresh-data").status_code == 200
    assert user.post("/api/engine/pause").status_code == 409  # 정지를 일시정지로 바꿔 재인증을 건너뛰지 못한다
    r = user.post("/api/engine/start")
    assert r.status_code == 403 and r.json()["error"]["code"] == "stepup_required"
    user.stepup()
    assert user.post("/api/engine/start").json() == {"state": "running"}
    assert user.post("/api/engine/pause").json() == {"state": "paused"}
    assert user.post("/api/engine/start").json() == {"state": "running"}  # 일시정지 해제는 재인증 없이


LIVE_KEYS = {"KIWOOM_LIVE_APP_KEY": "live-key", "KIWOOM_LIVE_SECRET_KEY": "live-secret"}


@pytest.mark.parametrize(
    ("env", "confirm", "expected"),
    [({}, "실전 매매를 시작합니다", "앱키가 서버에 설정되지 않았습니다"),
     (LIVE_KEYS, "실전 매매를 시작합니다", "ALLOW_LIVE_TRADING"),
     ({**LIVE_KEYS, "ALLOW_LIVE_TRADING": "true"}, "네", "확인 문구")],
)
def test_live_switch_needs_every_condition(tmp_path, monkeypatch, env, confirm, expected):
    client, service, _ = make(tmp_path, monkeypatch, **env)
    with client:
        session = Session(client)
        session.setup()
        session.login()
        unelevated = session.post("/api/settings/env", {"env": "live", "confirm": confirm})
        assert unelevated.status_code == 403 and unelevated.json()["error"]["code"] == "stepup_required"
        session.stepup()
        r = session.post("/api/settings/env", {"env": "live", "confirm": confirm})
        assert r.status_code == 409 and expected in r.json()["error"]["message"]
        assert service.settings().env == "sim"  # 하나라도 빠지면 전환되지 않는다


def test_live_switch_with_every_condition_starts_stopped_and_asking_approval(tmp_path, monkeypatch):
    client, service, _ = make(tmp_path, monkeypatch, **LIVE_KEYS, ALLOW_LIVE_TRADING="true")
    with client:
        session = Session(client)
        session.setup()
        session.login()
        session.stepup()
        r = session.post("/api/settings/env", {"env": "live", "confirm": "실전 매매를 시작합니다"})
        assert r.status_code == 200, r.text
        st = service.settings()
        assert (st.env, st.state, st.automation_level) == ("live", "stopped", 1)
        assert client.get("/api/settings").json()["broker"]["live"]["runner_available"] is True


def test_leaving_a_broker_account_needs_step_up_and_a_warning_about_holdings(user, ctx):
    client, svc, _ = ctx
    svc.kv.save_settings(svc.settings().model_copy(update={"env": "mock"}))
    with svc.sf() as s, s.begin():
        portfolio = repo.load_portfolio(s, "mock", 1_000_000)
        portfolio.positions["005930"] = Position("005930", "삼성전자", 1, 70_000.0, END, "vcp", 65_000, 5_000.0)
        repo.save_portfolio(s, "mock", portfolio, 1_000_000)
    assert user.post("/api/settings/env", {"env": "sim"}).json()["error"]["code"] == "stepup_required"
    user.stepup()
    r = user.post("/api/settings/env", {"env": "sim"})
    assert r.status_code == 409 and "1종목" in r.json()["error"]["message"] and "손절 감시" in r.json()["error"]["message"]
    assert r.json()["error"]["code"] == "holdings_left"  # 화면은 이 코드를 보고 두고 바꿀지 다시 묻는다
    assert user.post("/api/settings/env", {"env": "sim", "leave_holdings": True}).json() == {"env": "sim"}


def test_broker_test_reports_missing_keys_without_calling_out(user):
    r = user.post("/api/settings/broker/test", {"env": "mock"})
    assert r.json()["ok"] is False and "KIWOOM_MOCK_APP_KEY" in r.json()["message"]


def test_liquidate_requires_the_confirmation_phrase(user):
    assert user.post("/api/engine/liquidate", {"confirm": "yes"}).status_code == 409
    assert user.post("/api/engine/liquidate", {"confirm": "전량 매도"}).status_code == 200


# ── 화면 엔드포인트 ───────────────────────────────────────────────────────────

@pytest.fixture
def running(user, ctx):
    client, service, _ = ctx
    assert user.post("/api/engine/refresh-data").status_code == 200
    user.stepup()
    assert user.put("/api/settings/engine", {"decider": "rules", "automation_level": 3}).status_code == 200
    assert user.post("/api/engine/start").status_code == 200
    service.kv.set("sim_start", service.market.calendar[-45].isoformat())
    r = user.post("/api/engine/advance", {"days": 40})
    assert r.status_code == 200 and len(r.json()["days"]) == 40
    return user


def test_dashboard_reports_account_risk_passbook_and_curve(running, ctx):
    client, _, _ = ctx
    data = client.get("/api/dashboard").json()
    assert data["source_label"] == "시뮬레이션"
    assert data["account"]["equity"] > 0 and len(data["curve"]) == 40
    assert set(data["risk"]) >= {"daily_used", "heat_pct", "positions", "max_positions", "drawdown_pct"}
    book = data["passbook"]
    assert book["new_count"] == len(book["rows"]) > 0 and book["rows"][0]["seq"] == book["last_seq"]
    assert data["regime"]["label"] in ("상승", "중립", "하락")
    # 형세 판단의 최근 흐름: 기준일로 끝나는 20거래일, 그리고 오늘의 수(살핌·신호·후보·주문)
    history = data["regime_history"]
    assert len(history) == 20 and history[-1]["day"] == data["regime"]["day"]
    assert all(isinstance(h["allow_new_buys"], bool) for h in history) and data["regime_floor"] == 50
    assert data["funnel"] is None or len(data["funnel"]["counts"]) == 4
    seen = running.post("/api/ledger/seen", {"seq": book["last_seq"]})
    assert seen.json()["seen_seq"] == book["last_seq"]
    assert client.get("/api/dashboard").json()["passbook"]["new_count"] == 0


def test_ledger_endpoints_filter_verify_and_export(running, ctx):
    client, _, _ = ctx
    rows = client.get("/api/ledger", params={"kind": "cycle", "limit": 5}).json()["rows"]
    assert rows and all(r["kind"] == "cycle" for r in rows)
    assert client.get("/api/ledger/verify").json() == {"ok": True, "broken_seq": None}
    export = client.get("/api/ledger/export.csv")
    assert export.headers["content-type"].startswith("text/csv") and "거래번호" in export.text


def test_ledger_chain_follows_one_judgement_from_first_line_to_last(running, ctx):
    client, _, _ = ctx
    rows = client.get("/api/ledger", params={"limit": 300}).json()["rows"]
    chained = next(r for r in rows if r["chain_id"] and r["kind"] in ("decision", "intent", "fill_buy"))
    data = client.get(f"/api/ledger/chain/{chained['chain_id']}").json()
    seqs = [r["seq"] for r in data["rows"]]
    assert seqs == sorted(seqs) and chained["seq"] in seqs  # 오래된 줄부터 차례로
    assert all(r["chain_id"] == chained["chain_id"] for r in data["rows"])
    assert data["name"] == chained["name"] and "decision_id" in data
    assert client.get("/api/ledger/chain/zzz-000000").json()["rows"] == []
    assert client.get("/api/ledger/chain/a b").status_code == 422


def test_after_a_simulation_reset_the_passbook_and_chains_show_only_the_new_run(running, ctx):
    # 장부는 지우지 않는다(위변조 검사 대상). 대신 다시 시작한 뒤의 화면에는 지난 실행의 줄이 섞이지 않아야 한다.
    client, _, _ = ctx
    before = client.get("/api/ledger", params={"limit": 300}).json()["rows"]
    old = next(r for r in before if r["chain_id"] and r["kind"] == "decision")
    assert client.get(f"/api/ledger/chain/{old['chain_id']}").json()["rows"]
    assert running.post("/api/settings/sim-reset", {}).status_code == 200
    assert client.get(f"/api/ledger/chain/{old['chain_id']}").json()["rows"] == []
    book = client.get("/api/dashboard").json()["passbook"]
    assert [r["kind"] for r in book["rows"] + book["older"]] == ["engine"]  # "초기화했다"는 한 줄만 보인다
    assert len(client.get("/api/ledger", params={"limit": 300}).json()["rows"]) > len(before) - 1  # 장부 전체에는 그대로 남아 있다
    assert client.get("/api/ledger/verify").json()["ok"] is True


def test_screener_lists_techniques_with_counts_and_rows(running, ctx):
    client, _, _ = ctx
    data = client.get("/api/screener", params={"technique": "volatility_breakout"}).json()
    assert data["technique"] == "volatility_breakout"
    assert [t["key"] for t in data["techniques"]][0] == "trend_template"
    assert all({"code", "name", "score", "spark", "passed", "total"} <= set(r) for r in data["rows"])
    assert client.get("/api/screener", params={"technique": "nope"}).json()["technique"] == "trend_template"


def test_stock_detail_has_chart_checks_seats_and_regime(running, ctx):
    client, service, _ = ctx
    code = next(iter(service.market.stocks))
    data = client.get(f"/api/stocks/{code}").json()
    assert len(data["bars"]) == 260 and len(data["overlays"]["sma50"]) == 260
    assert len(data["techniques"]) == 9 and len(data["seats"]) == 8
    assert data["regime"]["label"] and "stats" in data
    assert client.get("/api/stocks/999999").status_code == 409
    hits = client.get("/api/stocks/search", params={"q": data["name"][:2]}).json()["results"]
    assert any(h["code"] == code for h in hits)


def test_committee_and_decision_detail(running, ctx):
    client, _, _ = ctx
    data = client.get("/api/committee").json()
    assert data["day"] and data["decider"] == "rules" and "scorecard" in data
    if data["decisions"]:
        detail = client.get(f"/api/committee/{data['decisions'][0]['id']}").json()
        assert {"seats", "final", "chain"} <= set(detail)


def test_portfolio_has_positions_intents_trades_and_journal(running, ctx):
    client, _, _ = ctx
    data = client.get("/api/portfolio").json()
    assert {"positions", "intents", "trades", "journal", "daily_pnl", "summary"} <= set(data)
    assert data["summary"]["equity"] > 0
    assert all(t["reason_label"] for t in data["trades"])


def test_approval_flow_over_the_api(user, ctx):
    client, service, _ = ctx
    user.post("/api/engine/refresh-data")
    user.stepup()
    user.put("/api/settings/engine", {"decider": "rules", "automation_level": 1})
    user.post("/api/engine/start")
    service.kv.set("sim_start", service.market.calendar[-30].isoformat())
    for _ in range(25):  # 승인 대기가 생길 때까지 하루씩 진행
        user.post("/api/engine/advance", {"days": 1})
        cards = client.get("/api/intents/pending").json()["cards"]
        if cards:
            break
    else:
        pytest.skip("이 구간에는 승인 대기가 생기지 않았습니다")
    card = cards[0]
    assert {"thesis", "amount", "technique_name", "expires_at"} <= set(card)
    assert user.post(f"/api/intents/{card['id']}/decide", {"approve": True}).json()["status"] == "approved"
    assert user.post(f"/api/intents/{card['id']}/decide", {"approve": True}).status_code == 409


def test_backtest_runs_and_is_stored(running, ctx):
    client, _, _ = ctx
    r = running.post("/api/backtests", {"initial_cash": 20_000_000, "techniques": ["turtle", "canslim_daily"]})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["params"]["decider"] == "rules" and data["params"]["techniques"] == ["turtle", "canslim_daily"]
    assert data["params"]["etf_share"] == client.get("/api/settings").json()["engine"]["etf_share"] > 0
    assert data["curve"] and "cagr" in data["summary"]
    assert client.get("/api/backtests").json()["runs"][0]["id"] == data["id"]
    assert client.get(f"/api/backtests/{data['id']}").json()["summary"] == data["summary"]
    assert running.post("/api/backtests", {"techniques": ["martingale"]}).status_code == 409


def test_settings_and_sim_reset(running, ctx):
    client, service, _ = ctx
    data = client.get("/api/settings").json()
    assert data["engine"]["env"] == "sim" and data["broker"]["runner_available"] is True
    assert data["broker"]["mock"]["runner_available"] is True and data["broker"]["live"]["runner_available"] is True
    assert [o["value"] for o in data["options"]["automation"]] == [0, 1, 2, 3]
    assert running.put("/api/settings/engine", {"ai_model": "gpt-9"}).status_code == 422
    assert running.post("/api/settings/sim-reset", {"initial_cash": 50_000_000}).status_code == 200
    assert client.get("/api/status").json()["sim_day"] is None
    assert client.get("/api/auth/sessions").json()["audit"]


# ── 화면 파일 서빙 ───────────────────────────────────────────────────────────

def test_built_screen_files_get_correct_types_even_when_the_os_maps_js_to_text_plain(tmp_path, monkeypatch):
    # 윈도우는 레지스트리 때문에 .js를 text/plain으로 알려주는 경우가 있다. 그러면 브라우저가 모듈 스크립트를 거부해 빈 화면이 된다.
    import starlette.responses

    monkeypatch.setattr(starlette.responses, "guess_type", lambda *_a, **_k: ("text/plain", None))
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>t</title>", encoding="utf-8")
    (dist / "assets" / "app-abc123.js").write_text("export {}", encoding="utf-8")
    (dist / "assets" / "app-abc123.css").write_text("body{}", encoding="utf-8")
    (dist / "assets" / "font-abc123.woff2").write_bytes(b"wOF2")
    (dist / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    client, _, _ = make(tmp_path / "data", monkeypatch, AP_STATIC_DIR=str(dist))
    with client:
        assert client.get("/assets/app-abc123.js").headers["content-type"].startswith("text/javascript")
        assert client.get("/assets/app-abc123.css").headers["content-type"].startswith("text/css")
        assert client.get("/assets/font-abc123.woff2").headers["content-type"] == "font/woff2"
        assert client.get("/favicon.svg").headers["content-type"].startswith("image/svg+xml")
        page = client.get("/portfolio")  # 화면 주소는 index.html로 답한다
        assert page.headers["content-type"].startswith("text/html") and "<title>t</title>" in page.text


def test_hashed_assets_are_cached_long_and_the_page_itself_is_revalidated(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>t</title>", encoding="utf-8")
    (dist / "assets" / "app-abc123.js").write_text("export {}", encoding="utf-8")
    client, _, _ = make(tmp_path / "data", monkeypatch, AP_STATIC_DIR=str(dist))
    with client:
        assert "immutable" in client.get("/assets/app-abc123.js").headers["cache-control"]
        assert client.get("/").headers["cache-control"] == "no-cache"
        # 없는 자산 주소에 index.html을 돌려주면 브라우저가 HTML을 스크립트로 읽으려다 실패한다
        assert client.get("/assets/missing-000000.js").status_code == 404


def test_first_page_carries_the_latest_cycle_counts_without_stock_names(tmp_path, monkeypatch):
    # 첫 화면 3D 장면은 서버 빌드에서 늘 10/2 표본이었다. 문서에 최신 장후 심의 수를 넣어 보낸다. 로그인 전이라 종목 이름은 뺀다.
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><head><title>t</title></head><body></body>", encoding="utf-8")
    client, svc, _ = make(tmp_path / "data", monkeypatch, AP_STATIC_DIR=str(dist))
    with client:
        assert 'id="ap-funnel"' not in client.get("/").text  # 심의 기록이 없으면 표본을 쓰게 둔다
        env = svc.settings().env
        svc.log_event(env, Event("cycle", "장후 심의", payload={"scanned": 143, "signalled": 28, "candidates": 2, "buys": 1}), day=date(2026, 12, 4))
        with svc.sf() as s, s.begin():
            s.add(IntentRow(id="i1", env=env, chain_id="c1", created_on="2026-12-04", trade_date="2026-12-07", code="005930",
                            name="삼성전자", side="buy", qty=13, status="pending", body="{}", created_at="2026-12-04T15:50:00+09:00"))
        for path in ("/", "/index.html", "/portfolio"):
            page = client.get(path)
            assert page.headers["cache-control"] == "no-cache"
            data = re.search(r'<script type="application/json" id="ap-funnel">(.*?)</script></head>', page.text)
            assert data and json.loads(data.group(1)) == {"day": "2026-12-04", "counts": [143, 28, 2, 1], "plans": [{"name": "주문 계획 1", "qty": 13}]}
            assert "삼성전자" not in page.text
        svc.kv.save_settings(svc.settings().model_copy(update={"env": "mock"}))
        svc.log_event("mock", Event("cycle", "장후 심의", payload={"scanned": 1, "signalled": 1, "candidates": 1, "buys": 1}), day=date(2026, 12, 4))
        assert 'id="ap-funnel"' not in client.get("/").text  # 키움 계좌의 활동은 로그인 전에 보이지 않는다
        assert views.landing_funnel(svc)["counts"] == [1, 1, 1, 0]  # 로그인한 관제에는 그대로 보인다


# ── 내 종목 운용(바구니) ───────────────────────────────────────────────────────


def test_sleeve_endpoints_need_login_and_csrf(ctx):
    client, _, _ = ctx
    assert client.get("/api/sleeves").status_code == 401
    session = Session(client)
    session.setup()
    session.login()
    r = client.put("/api/sleeves/plan", json={"config": {"total": 100_000, "sleeves": []}})  # CSRF 머리글 없음
    assert r.status_code == 403


def test_sleeve_plan_round_trip(ctx, user, monkeypatch):
    from app.sleeves import service as sleeve_module

    client, service, _ = ctx
    stocks = load_universe()[:16]
    monkeypatch.setattr(sleeve_module, "universe_map", lambda: {s.code: s for s in stocks})
    assert user.post("/api/engine/refresh-data").status_code == 200
    assert client.get("/api/sleeves").json()["plan"] is None
    looked = client.get("/api/sleeves/lookup", params={"code": "069500"})
    assert looked.status_code == 200, looked.text
    code = stocks[0].code
    body = {"note": "처음", "config": {"total": 1_000_000, "sleeves": [
        {"name": "중장기", "amount": 500_000, "items": [{"code": code, "name": stocks[0].name}], "cadence": "weekly", "installments": 5},
        {"name": "ETF", "amount": 400_000, "items": [{"code": "069500", "name": "KODEX 200", "kind": "etf"}], "mode": "alert"},
    ]}}
    saved = user.put("/api/sleeves/plan", body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["rev"] == 1 and len(saved.json()["overview"]["sleeves"]) == 2
    too_much = {**body, "config": {**body["config"], "total": 500_000}}
    assert user.put("/api/sleeves/plan", too_much).status_code == 422
    run = user.post("/api/sleeves/run", {"force": False})
    assert run.status_code == 200, run.text
    assert len(run.json()["sleeves"]) == 2
    signals = client.get("/api/sleeves/signals").json()["signals"]
    assert len(signals) == 2
    detail = client.get(f"/api/sleeves/signals/{signals[0]['id']}")
    assert detail.status_code == 200 and "thesis" in detail.json()
    sid = saved.json()["overview"]["sleeves"][0]["id"]
    assert client.get(f"/api/sleeves/{sid}/performance").status_code == 200
    preview = user.post("/api/sleeves/preview", {"start": "2026-06-01"})
    assert preview.status_code == 200, preview.text
    revs = client.get("/api/sleeves/revisions").json()["revisions"]
    assert [r["rev"] for r in revs] == [1]
    assert user.post("/api/sleeves/revisions/1/restore", {}).status_code == 409  # 지금 쓰는 판(EngineError)


# ── 여러 명: 초대·권한·정지 ─────────────────────────────────────────────────────

MEMBER_PASSWORD = "tester long password 42"


def invite(admin: Session, username: str = "tester", role: str = "viewer") -> str:
    admin.reset_codes()  # 한 시간 창에 코드는 셋뿐이라 도우미마다 새로 센다
    admin.stepup()
    r = admin.post("/api/admin/users", {"username": username, "role": role, "note": "1차 테스트"})
    assert r.status_code == 200, r.text
    assert re.fullmatch(r"[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}", r.json()["invite_code"])
    return r.json()["invite_code"]


def register(app, code: str, username: str = "tester") -> Session:
    """초대 코드로 등록하고 로그인한 새 기기(브라우저)."""
    member = Session(TestClient(app))
    member.username = username
    r = member.client.post("/api/auth/invite", json={"code": code.lower(), "password": MEMBER_PASSWORD})  # 대소문자·하이픈은 상관없다
    assert r.status_code == 200, r.text
    assert r.json()["username"] == username
    member.secret = r.json()["secret"]
    r = member.client.post("/api/auth/invite/confirm", json={"code": code, "totp": member.code()})
    assert r.status_code == 200, r.text
    assert len(r.json()["recovery_codes"]) == 10
    member.login(password=MEMBER_PASSWORD)
    member.reset_codes()
    return member


def test_an_invited_viewer_registers_once_and_can_only_read(user, ctx):
    client, _, _ = ctx
    code = invite(user)
    member = register(client.app, code)
    state = member.client.get("/api/auth/state").json()
    assert state["user"] == {"username": "tester", "role": "viewer"} and state["authenticated"]
    assert member.client.get("/api/status").status_code == 200
    assert member.client.get("/api/settings").status_code == 200
    for method, url in (("post", "/api/engine/pause"), ("put", "/api/settings/limits"), ("post", "/api/backtests"), ("post", "/api/sleeves/run")):
        r = getattr(member, method)(url, {}) if method == "put" else member.post(url, {})
        assert r.status_code == 403 and r.json()["error"]["code"] == "read_only", (url, r.text)
    assert member.client.get("/api/admin/users").json()["error"]["code"] == "read_only"
    member.stepup()  # 자기 계정 관리는 된다
    assert member.client.get("/api/auth/account").json()["role"] == "viewer"
    audit = member.client.get("/api/auth/sessions").json()["audit"]
    assert audit and {a["actor"] for a in audit} == {"tester"}  # 남의 관리 기록은 안 보인다
    # 초대 코드는 한 번만
    again = TestClient(client.app).post("/api/auth/invite", json={"code": code, "password": MEMBER_PASSWORD})
    assert again.status_code == 401 and again.json()["error"]["code"] == "bad_invite"
    users = {u["username"]: u for u in user.client.get("/api/admin/users").json()["users"]}
    assert users["tester"]["state"] == "active" and users["tester"]["sessions"] == 1 and users[USERNAME]["role"] == "admin"


def test_member_changes_need_step_up_and_never_touch_yourself(user, ctx):
    r = user.post("/api/admin/users", {"username": "tester"})
    assert r.json()["error"]["code"] == "stepup_required"
    code = invite(user)
    assert user.post("/api/admin/users", {"username": "tester"}).json()["error"]["code"] == "username_taken"
    assert user.post("/api/admin/users", {"username": "No Spaces"}).json()["error"]["code"] == "bad_username"
    me = next(u for u in user.client.get("/api/admin/users").json()["users"] if u["username"] == USERNAME)
    for r in (user.put(f"/api/admin/users/{me['id']}", {"role": "viewer"}), user.delete(f"/api/admin/users/{me['id']}"),
              user.post(f"/api/admin/users/{me['id']}/invite")):
        assert r.status_code == 409 and r.json()["error"]["code"] == "self_change"
    assert code


def test_disabling_a_member_ends_their_session_and_blocks_login(user, ctx):
    client, _, _ = ctx
    member = register(client.app, invite(user))
    tid = next(u["id"] for u in user.client.get("/api/admin/users").json()["users"] if u["username"] == "tester")
    assert user.put(f"/api/admin/users/{tid}", {"active": False}).json()["changed"] == ["active"]
    assert member.client.get("/api/status").status_code == 401
    r = member.client.post("/api/auth/login", json={"username": "tester", "password": MEMBER_PASSWORD, "code": member.code()})
    assert r.status_code == 401 and r.json()["error"]["code"] == "bad_credentials"
    assert user.put(f"/api/admin/users/{tid}", {"active": True, "role": "admin", "note": "운영 도움"}).json()["changed"] == ["active", "note", "role"]
    member.reset_codes()
    member.login(password=MEMBER_PASSWORD)
    assert member.client.get("/api/auth/state").json()["user"]["role"] == "admin"
    actions = [a["action"] for a in user.client.get("/api/admin/users").json()["audit"]]
    assert "user_updated" in actions and "user_created" in actions


def test_a_new_invite_resets_the_login_and_delete_removes_the_member(user, ctx):
    client, _, _ = ctx
    member = register(client.app, invite(user))
    tid = next(u["id"] for u in user.client.get("/api/admin/users").json()["users"] if u["username"] == "tester")
    user.reset_codes()
    user.stepup()
    fresh = user.post(f"/api/admin/users/{tid}/invite").json()["invite_code"]
    assert member.client.get("/api/status").status_code == 401  # 다시 초대하면 접속이 끊긴다
    r = member.client.post("/api/auth/login", json={"username": "tester", "password": MEMBER_PASSWORD, "code": member.code()})
    assert r.status_code == 401
    state = {u["username"]: u["state"] for u in user.client.get("/api/admin/users").json()["users"]}
    assert state["tester"] == "invited"
    register(client.app, fresh)
    assert user.delete(f"/api/admin/users/{tid}").json() == {"ok": True}
    assert "tester" not in {u["username"] for u in user.client.get("/api/admin/users").json()["users"]}


def test_guessing_invite_codes_is_rate_limited(user, ctx):
    client, _, _ = ctx
    invite(user)
    guest = TestClient(client.app)
    codes = []
    for _ in range(5):
        r = guest.post("/api/auth/invite/confirm", json={"code": "AAAA-BBBB-CCCC", "totp": "123456"})
        codes.append(r.status_code)
    assert codes == [401] * 5
    assert guest.post("/api/auth/invite", json={"code": "AAAA-BBBB-CCCC", "password": MEMBER_PASSWORD}).status_code == 429


def test_a_demoted_admin_with_a_stale_session_cannot_change_members(user, ctx):
    # 관리자 둘이 동시에 서로를 내리는 경우: 요청 앞단(require_session)을 통과한 뒤 권한이 바뀌어도 트랜잭션 안에서 다시 막는다
    client, _, _ = ctx
    second = register(client.app, invite(user, "second", role="admin"), "second")
    auth = client.app.state.auth
    stale = auth.session(user.client.cookies.get(SESSION_COOKIE))
    ids = {u["username"]: u["id"] for u in user.client.get("/api/admin/users").json()["users"]}
    second.stepup()
    assert second.put(f"/api/admin/users/{ids[USERNAME]}", {"role": "viewer"}).json()["changed"] == ["role"]
    with pytest.raises(AuthError) as err:
        auth.update_user(stale, ids["second"], "testclient", role="viewer")
    assert err.value.code == "admin_only"
    assert auth.setup_state() == "done"  # 관리자가 남아 처음 등록이 다시 열리지 않는다
    assert user.client.get("/api/sleeves/lookup", params={"code": "005930"}).status_code == 403  # 일봉을 저장하는 GET도 관리자만
    assert user.client.post("/api/auth/setup/confirm", json={"code": user.code()}).status_code == 409
    actions = {a["action"] for a in second.client.get("/api/admin/users").json()["audit"]}
    assert {"invite_password_set", "invite_accepted"} <= actions


# ── 입금 ─────────────────────────────────────────────────────────────────────

def test_recording_a_deposit_needs_an_elevated_admin_and_is_audited(user):
    body = {"amount": 150_000, "note": "12월 적립"}
    assert user.post("/api/account/deposits", body).json()["error"]["code"] == "stepup_required"
    user.stepup()
    assert user.post("/api/account/deposits", {"amount": 5_000}).status_code == 422  # 1만 원 미만은 받지 않는다
    r = user.post("/api/account/deposits", body)
    assert r.status_code == 200 and r.json()["amount"] == 150_000
    listed = user.client.get("/api/account/deposits").json()
    assert listed["total"] == 150_000 and listed["items"][0]["note"] == "12월 적립"
    assert user.post("/api/account/deposits", {"amount": -50_000}).status_code == 200  # 계좌에서 뺀 돈
    assert user.client.get("/api/account/deposits").json()["total"] == 100_000
    assert {"deposit", "withdrawal"} <= {a["action"] for a in user.client.get("/api/admin/users").json()["audit"]}


def test_saving_keys_of_another_account_queues_a_ledger_reopen(user, ctx):
    _, svc, _ = ctx
    svc.kv.set("broker_account_linked:mock", "2026-12-08T09:00:28+09:00")
    user.stepup()
    body = {"env": "mock", "app_key": "NEW-MOCK-APP-KEY-1", "secret_key": "NEW-MOCK-SECRET-1"}
    assert user.put("/api/settings/broker/keys", body).json() == {"ok": True, "relink": True}
    mock = user.client.get("/api/settings").json()["broker"]["mock"]
    assert mock["relink_pending"] is True and mock["linked_at"].startswith("2026-12-08")
    assert user.put("/api/settings/broker/keys", body).json()["relink"] is True  # 같은 새 키를 다시 넣어도 대기는 그대로
