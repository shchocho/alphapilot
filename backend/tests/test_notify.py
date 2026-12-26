"""카카오톡 알림 테스트.

카카오 서버는 FakeKakao가 흉내 낸다. 주소·항목·오류 모양은 카카오 디벨로퍼스 문서(카카오 로그인·카카오톡 메시지 REST API,
2026-12-26 확인)를 따른다. 실제 카카오 서버는 부르지 않는다.
"""

import json
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy import text

from app.core.clock import now_kst
from app.engine.core import Event
from app.notify.kakao import CURSOR_KEY, MAX_TEXT
from tests.helpers import END
from tests.test_api import Session, invite, make, register

KEYS = {"KAKAO_REST_API_KEY": "rest-key-1", "KAKAO_CLIENT_SECRET": "client-secret-1"}


class FakeKakao:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.sent: list[str] = []
        self.auth_headers: list[str] = []
        self.scope = "talk_message"
        self.token_error: dict | None = None
        self.send_status = 200
        self.new_refresh: str | None = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        self.calls.append((request.url.path, form))
        if request.url.host == "kauth.kakao.com" and request.url.path == "/oauth/token":
            if self.token_error:
                return httpx.Response(400, json=self.token_error)
            body = {"token_type": "bearer", "access_token": f"access-{len(self.calls)}", "expires_in": 43199}
            if form["grant_type"] == "authorization_code":
                body |= {"refresh_token": "refresh-1", "refresh_token_expires_in": 5184000, "scope": self.scope}
            elif self.new_refresh:  # 남은 기간이 한 달보다 짧을 때만 새로 준다
                body |= {"refresh_token": self.new_refresh, "refresh_token_expires_in": 5184000}
            return httpx.Response(200, json=body)
        assert (request.url.host, request.url.path) == ("kapi.kakao.com", "/v2/api/talk/memo/default/send")
        self.auth_headers.append(request.headers["authorization"])
        if self.send_status != 200:
            return httpx.Response(self.send_status, json={"code": -1, "msg": "error"})
        template = json.loads(form["template_object"])
        assert template["object_type"] == "text" and len(template["text"]) <= MAX_TEXT == 200
        assert template["link"] == {"web_url": "http://testserver", "mobile_web_url": "http://testserver"}
        self.sent.append(template["text"])
        return httpx.Response(200, json={"result_code": 0})


@pytest.fixture
def kakao(tmp_path, monkeypatch):
    client, svc, _ = make(tmp_path, monkeypatch, **KEYS)
    fake = FakeKakao()
    client.app.state.notifier.transport = httpx.MockTransport(fake.handle)
    with client:
        user = Session(client)
        user.setup()
        user.login()
        yield user, svc, fake


def begin(user: Session) -> dict[str, str]:
    user.stepup()
    r = user.post("/api/notify/link")
    assert r.status_code == 200, r.text
    url = urlsplit(r.json()["url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://kauth.kakao.com/oauth/authorize"
    return {k: v[0] for k, v in parse_qs(url.query).items()}


def come_back(user: Session, **params: str) -> str:
    """카카오에서 돌아온 브라우저. 다른 사이트에서 넘어온 요청이라 로그인 쿠키(SameSite=Strict)가 실리지 않는다."""
    cookies = dict(user.client.cookies)
    user.client.cookies.clear()
    r = user.client.get("/api/notify/kakao/callback", params=params, follow_redirects=False)
    user.client.cookies.update(cookies)
    assert r.status_code == 303, r.text
    return r.headers["location"]


def link(user: Session, fake: FakeKakao) -> None:
    assert come_back(user, code="code-1", state=begin(user)["state"]) == "/settings?notify=linked"
    fake.sent.clear()


async def tick(user: Session, **later) -> None:
    await user.client.app.state.notifier.tick(now_kst() + timedelta(**later))


# ── 연결 ─────────────────────────────────────────────────────────────────────

def test_without_keys_the_panel_says_so_and_linking_is_refused(tmp_path, monkeypatch):
    client, _, _ = make(tmp_path, monkeypatch)
    with client:
        user = Session(client)
        user.setup()
        user.login()
        status = client.get("/api/notify").json()
        assert status["configured"] is False and status["linked_at"] is None
        assert status["redirect_uri"] == "http://testserver/api/notify/kakao/callback"  # 카카오에 등록할 주소를 화면이 알려 준다
        user.stepup()
        assert user.post("/api/notify/link").json()["error"]["code"] == "not_configured"


def test_linking_needs_a_fresh_code_and_ends_with_a_first_message(kakao):
    user, _, fake = kakao
    assert user.post("/api/notify/link").json()["error"]["code"] == "stepup_required"
    asked = begin(user)
    assert asked["client_id"] == "rest-key-1" and asked["response_type"] == "code" and asked["scope"] == "talk_message"
    assert asked["redirect_uri"] == "http://testserver/api/notify/kakao/callback"
    assert "client-secret-1" not in json.dumps(asked)

    assert come_back(user, code="code-1", state=asked["state"]) == "/settings?notify=linked"
    assert fake.calls[0] == ("/oauth/token", {"grant_type": "authorization_code", "client_id": "rest-key-1", "client_secret": "client-secret-1",
                                              "redirect_uri": asked["redirect_uri"], "code": "code-1"})
    assert len(fake.sent) == 1 and "연결" in fake.sent[0]
    status = user.client.get("/api/notify").json()
    assert status["linked_at"] and status["sent_at"]
    assert "notify_linked" in [row["action"] for row in user.client.app.state.auth.audit_rows()]


def test_a_return_with_an_unknown_or_used_state_never_reaches_kakao(kakao):
    user, _, fake = kakao
    assert come_back(user, code="code-1", state="guess") == "/settings?notify=failed"
    asked = begin(user)
    assert come_back(user, code="code-1", state="guess") == "/settings?notify=failed"
    assert fake.calls == []
    assert come_back(user, code="code-1", state=asked["state"]) == "/settings?notify=linked"
    calls = len(fake.calls)
    assert come_back(user, code="code-2", state=asked["state"]) == "/settings?notify=failed"
    assert len(fake.calls) == calls


def test_cancelling_or_leaving_out_the_message_consent_links_nothing(kakao):
    user, _, fake = kakao
    assert come_back(user, error="access_denied", state=begin(user)["state"]) == "/settings?notify=denied"
    assert fake.calls == []
    fake.scope = "profile_nickname"
    user.reset_codes()
    assert come_back(user, code="code-1", state=begin(user)["state"]) == "/settings?notify=consent"
    assert user.client.get("/api/notify").json()["linked_at"] is None


def test_a_wrong_secret_is_reported_and_links_nothing(kakao):
    user, _, fake = kakao
    fake.token_error = {"error": "invalid_client", "error_description": "Bad client credentials", "error_code": "KOE010"}
    assert come_back(user, code="code-1", state=begin(user)["state"]) == "/settings?notify=failed"
    assert user.client.get("/api/notify").json()["linked_at"] is None


def test_tokens_are_stored_encrypted_and_never_sent_to_the_browser(kakao):
    user, svc, fake = kakao
    link(user, fake)
    with svc.sf() as s:
        stored = " ".join(s.execute(text("SELECT value FROM kv")).scalars())
    seen = user.client.get("/api/notify").text + user.client.get("/api/settings").text
    for secret in ("access-1", "refresh-1", "client-secret-1", "rest-key-1"):
        assert secret not in stored and secret not in seen


def test_a_viewer_can_neither_link_nor_unlink(kakao):
    user, _, fake = kakao
    link(user, fake)
    member = register(user.client.app, invite(user))
    assert member.post("/api/notify/link").json()["error"]["code"] == "read_only"
    assert member.delete("/api/notify").json()["error"]["code"] == "read_only"


# ── 보내기 ───────────────────────────────────────────────────────────────────

async def test_only_what_needs_knowing_is_sent_once(kakao):
    user, svc, fake = kakao
    svc.log_event("sim", Event("error", "연결하기 전의 오류"))
    link(user, fake)
    await tick(user)
    assert fake.sent == []  # 연결하기 전의 일은 보내지 않는다

    svc.log_event("sim", Event("decision", "위원회 판단"))
    svc.log_event("sim", Event("intent", "다음 거래일 시가 매수 계획", "005930", "삼성전자", qty=2))
    svc.log_event("sim", Event("engine", "기록 저장 점검: 이상 없습니다"))
    await tick(user)
    assert fake.sent == []

    svc.log_event("sim", Event("fill_buy", "시가 매수 · 70,000원", "005930", "삼성전자", qty=2, amount=140_000))
    svc.log_event("sim", Event("error", "일봉을 받지 못했습니다"))
    svc.log_event("sim", Event("intent", "매수 3주 승인 대기 · 12월 29일 15:20까지", "000660", "SK하이닉스", qty=3))
    await tick(user)
    await tick(user)
    assert len(fake.sent) == 1
    lines = fake.sent[0].splitlines()
    assert "시뮬레이션" in lines[0]
    assert lines[1:] == ["오류: 일봉을 받지 못했습니다", "SK하이닉스 매수 3주 승인 대기 · 12월 29일 15:20까지",
                         "삼성전자 매수 체결 2주 · 시가 매수 · 70,000원"]  # 손볼 일이 먼저


async def test_a_plan_that_really_waits_for_approval_is_announced(kakao, monkeypatch):
    """엔진이 실제로 적는 문장으로 확인한다. 문장이 바뀌면 이 시험이 알려 준다."""
    user, svc, fake = kakao
    await svc.refresh_data()
    svc.sim_reset(END - timedelta(days=120))
    svc.kv.save_settings(svc.settings().model_copy(update={"state": "running", "decider": "rules", "automation_level": 1}))
    for _ in range(60):
        seq = svc.ledger.last_seq()
        await svc.advance(rules_only=True)
        with svc.sf() as s:
            waiting = s.execute(text("SELECT count(*) FROM intents WHERE status = 'pending_approval'")).scalar_one()
        if waiting:
            break
    assert waiting
    link(user, fake)
    svc.kv.set(CURSOR_KEY, {"seq": seq})
    monkeypatch.setattr(svc, "sim_following", lambda: True)
    await tick(user)
    assert "승인 대기" in fake.sent[0]


async def test_a_flood_becomes_one_short_message(kakao):
    user, svc, fake = kakao
    link(user, fake)
    for i in range(30):
        svc.log_event("sim", Event("error", f"{i}번째 오류 " + "가" * 300))
    await tick(user)
    assert len(fake.sent) == 1 and len(fake.sent[0]) <= 200
    assert "30건" in fake.sent[0] and "장부" in fake.sent[0]


async def test_a_failed_send_is_tried_again_and_nothing_is_lost(kakao):
    user, svc, fake = kakao
    link(user, fake)
    svc.log_event("sim", Event("error", "꼭 알아야 하는 오류"))
    fake.send_status = 500
    with pytest.raises(Exception):  # noqa: B017 - 되풀이하는 쪽이 받아서 5분 뒤 다시 한다
        await tick(user)
    fake.send_status = 200
    await tick(user)
    assert len(fake.sent) == 1 and "꼭 알아야 하는 오류" in fake.sent[0]


async def test_replaying_past_days_stays_quiet(kakao, monkeypatch):
    user, svc, fake = kakao
    link(user, fake)
    monkeypatch.setattr(svc, "sim_following", lambda: False)
    svc.log_event("sim", Event("fill_buy", "지난날의 매수", "005930", "삼성전자", qty=1))
    await tick(user)
    monkeypatch.setattr(svc, "sim_following", lambda: True)
    await tick(user)
    assert fake.sent == []


# ── 토큰 ─────────────────────────────────────────────────────────────────────

async def test_an_old_access_token_is_renewed_even_when_there_is_nothing_to_send(kakao):
    """보낼 일이 없어도 갱신해야 60일 뒤에 연결이 끊기지 않는다."""
    user, svc, fake = kakao
    link(user, fake)
    before = len(fake.calls)
    await tick(user, hours=1)
    assert len(fake.calls) == before
    await tick(user, hours=13)
    assert fake.calls[-1][1] == {"grant_type": "refresh_token", "client_id": "rest-key-1", "client_secret": "client-secret-1", "refresh_token": "refresh-1"}

    fake.new_refresh = "refresh-2"
    await tick(user, hours=26)
    assert fake.calls[-1][1]["refresh_token"] == "refresh-1"  # 새로 받지 않았으면 쓰던 것을 그대로 쓴다
    await tick(user, hours=39)
    assert fake.calls[-1][1]["refresh_token"] == "refresh-2"


async def test_a_refused_access_token_is_replaced_and_the_message_still_goes(kakao):
    user, svc, fake = kakao
    link(user, fake)
    svc.log_event("sim", Event("error", "꼭 알아야 하는 오류"))
    fake.send_status = 401
    with pytest.raises(Exception):  # noqa: B017
        await tick(user)
    fake.send_status = 200
    used = fake.auth_headers[-1]
    await tick(user)
    assert len(fake.sent) == 1 and fake.auth_headers[-1] != used


@pytest.mark.parametrize("broken", ["expired", "consent"])
async def test_a_dead_link_is_dropped_and_written_in_the_ledger(kakao, broken):
    user, svc, fake = kakao
    link(user, fake)
    svc.log_event("sim", Event("error", "꼭 알아야 하는 오류"))
    if broken == "expired":
        fake.token_error = {"error": "invalid_grant", "error_description": "expired_or_invalid_refresh_token", "error_code": "KOE322"}
    else:
        fake.send_status = 403
    await tick(user, hours=13)
    assert user.client.get("/api/notify").json()["linked_at"] is None
    assert "카카오톡 알림 연결이 끊겼습니다" in svc.ledger.rows(kinds=["error"], limit=1)[0].summary
    calls = len(fake.calls)
    await tick(user, hours=14)
    assert len(fake.calls) == calls


async def test_unlinking_stops_everything(kakao):
    user, svc, fake = kakao
    link(user, fake)
    assert user.delete("/api/notify").json() == {"ok": True}
    svc.log_event("sim", Event("error", "끊은 뒤의 오류"))
    await tick(user)
    assert fake.sent == [] and user.client.get("/api/notify").json()["linked_at"] is None
