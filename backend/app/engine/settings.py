"""엔진 설정(사용자가 화면에서 바꾸는 값). KV 저장소에 JSON으로 둔다."""

from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy.orm import Session, sessionmaker

from app.committee.deliberation import DEPTH_LABELS
from app.committee.llm import DEFAULT_MODEL, EFFORTS, MODEL_LABELS, SELECTABLE_MODELS
from app.core.clock import now_kst
from app.core.market_rules import CostModel
from app.core.models import CONVICTION_LABEL
from app.risk.limits import LIMIT_LABELS, RiskLimits
from app.store.db import KV
from app.techniques.registry import DEFAULT_ENTRY_KEYS, ENTRY_KEYS, metas

AUTOMATION_LABELS: dict[int, str] = {0: "알림만", 1: "모두 승인", 2: "한도 안 자동", 3: "완전 자동"}
STATE_LABELS: dict[str, str] = {"running": "가동 중", "paused": "일시정지", "stopped": "정지"}
ENV_LABELS: dict[str, str] = {"sim": "시뮬레이션", "mock": "모의투자", "live": "실전"}
# 설정과 한도의 화면 이름. 장부의 '설정 변경' 줄과 입력 오류 안내에 쓴다
FIELD_LABELS: dict[str, str] = {
    "automation_level": "자동화 단계", "auto_max_order_value": "자동 매수 한도", "decider": "판단 주체", "ai_model": "AI 모델",
    "ai_depth": "심의 깊이", "ai_effort": "AI가 생각하는 정도", "ai_daily_budget_usd": "하루 AI 예산(달러)", "max_candidates": "하루 심의 후보 수",
    "etf_share": "ETF 몫", "enabled_techniques": "쓰는 기법", "commission_rate": "수수료", "sell_tax_rate": "매도세",
    "slippage_rate": "체결 오차", "sim_initial_cash": "시작 자금", "extra_holidays": "휴장일 추가", **LIMIT_LABELS,
}
VALUE_LABELS: dict[str, dict[Any, str]] = {
    "automation_level": dict(AUTOMATION_LABELS), "decider": {"ai": "AI 위원회", "rules": "규칙 위원회", "hybrid": "규칙 + AI 분기"},
    "ai_model": dict(MODEL_LABELS), "ai_depth": dict(DEPTH_LABELS), "ai_effort": {"low": "낮게", "medium": "보통", "high": "높게"}, "min_buy_conviction": dict(CONVICTION_LABEL),
    "enabled_techniques": {m.key: m.name for m in metas()},
}


def field_text(key: str, value: Any) -> str:
    """설정·한도 값을 화면에 적는 모양으로."""
    names = VALUE_LABELS.get(key, {})
    if isinstance(value, list):
        return "·".join(names.get(v, str(v)) for v in value) or "없음"
    if value in names:
        return names[value]
    if key.endswith(("_pct", "_rate", "_share")):
        return f"{value * 100:g}%"
    return f"{value:,}" if isinstance(value, int) else f"{value}"


def changes_text(before: BaseModel, after: BaseModel, keys: Iterable[str]) -> str:
    """장부에 적을 변경 내용. 예: '하루 손실 한도 2% → 3%'."""
    return ", ".join(f"{FIELD_LABELS.get(k, k)} {field_text(k, getattr(before, k))} → {field_text(k, getattr(after, k))}" for k in keys)


class EngineSettings(BaseModel):
    env: Literal["sim", "mock", "live"] = "sim"
    state: Literal["running", "paused", "stopped"] = "stopped"
    # 재시작·재접속 뒤에는 사용자가 확인할 때까지 모든 주문을 승인 대기로 돌린다(데드맨 스위치).
    resume_check_required: bool = False
    automation_level: int = Field(1, ge=0, le=3)
    auto_max_order_value: int = Field(1_000_000, ge=0, le=1_000_000_000)  # 2단계: 이 금액 이하 매수만 자동

    decider: Literal["ai", "rules", "hybrid"] = "ai"  # hybrid = 규칙이 결론, 애매한 분기만 AI에게 묻는다
    ai_model: str = DEFAULT_MODEL
    ai_depth: Literal["light", "standard", "deep"] = "standard"
    ai_effort: str = "medium"
    ai_daily_budget_usd: float = Field(5.0, ge=0, le=500)
    max_candidates: int = Field(8, ge=1, le=30)

    etf_share: float = Field(0.7, ge=0, le=1)  # ETF 추세 분산이 쓰는 몫. 나머지를 종목 기법이 쓴다(docs/research/13)
    enabled_techniques: list[str] = Field(default_factory=lambda: list(DEFAULT_ENTRY_KEYS))
    commission_rate: float = Field(0.00015, ge=0, le=0.01)
    sell_tax_rate: float = Field(0.0020, ge=0, le=0.01)
    slippage_rate: float = Field(0.0005, ge=0, le=0.02)
    sim_initial_cash: int = Field(30_000_000, ge=100_000, le=100_000_000_000)
    extra_holidays: list[str] = Field(default_factory=list)

    @field_validator("ai_model")
    @classmethod
    def _known_model(cls, value: str) -> str:
        if value not in SELECTABLE_MODELS:
            raise ValueError("선택할 수 없는 모델입니다")
        return value

    @field_validator("ai_effort")
    @classmethod
    def _known_effort(cls, value: str) -> str:
        if value not in EFFORTS:
            raise ValueError("'AI가 생각하는 정도'에 고를 수 없는 값입니다")
        return value

    @field_validator("enabled_techniques")
    @classmethod
    def _known_techniques(cls, value: list[str]) -> list[str]:
        unknown = [k for k in value if k not in ENTRY_KEYS]
        if unknown:
            raise ValueError(f"알 수 없는 기법: {unknown}")
        return [k for k in ENTRY_KEYS if k in value]

    def cost_model(self) -> CostModel:
        return CostModel(self.commission_rate, self.sell_tax_rate, self.slippage_rate)


WHOLE = "(전체)"


def tolerant_load[M: BaseModel](model: type[M], raw: Any) -> tuple[M, list[str]]:
    """저장된 값을 모델로 읽는다. 맞지 않는 필드만 기본값으로 되돌리고, 그래도 안 되면 전체를 기본값으로 한다.

    코드가 바뀌어 예전에 저장한 값이 더는 허용되지 않을 때(없어진 모델 이름, 좁아진 범위) 서버가 멈추지 않게 하기 위해서다.
    없어진 필드는 모델이 무시하므로 여기서 따로 다루지 않는다.
    """
    if not isinstance(raw, dict):
        return model(), ([] if raw is None else [WHOLE])
    try:
        return model.model_validate(raw), []
    except ValidationError as exc:
        bad = sorted({str(err["loc"][0]) for err in exc.errors() if err["loc"]})
    try:
        return model.model_validate({k: v for k, v in raw.items() if k not in bad}), bad or [WHOLE]
    except ValidationError:
        return model(), [WHOLE]


def kv_put(s: Session, key: str, value: Any) -> None:
    """다른 저장과 한 트랜잭션에 넣을 때 쓴다. 따로 저장할 때는 KVStore.set."""
    payload = json.dumps(value, ensure_ascii=False, default=str)
    stamp = now_kst().isoformat(timespec="seconds")
    row = s.get(KV, key)
    if row is None:
        s.add(KV(key=key, value=payload, updated_at=stamp))
    else:
        row.value, row.updated_at = payload, stamp


class KVStore:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    def get(self, key: str, default: Any = None) -> Any:
        with self._sf() as s:
            row = s.get(KV, key)
        return json.loads(row.value) if row is not None else default

    def set(self, key: str, value: Any) -> None:
        with self._sf() as s, s.begin():
            kv_put(s, key, value)

    def load_settings(self) -> EngineSettings:
        return self.load_settings_checked()[0]

    def load_settings_checked(self) -> tuple[EngineSettings, list[str]]:
        """(설정, 기본값으로 되돌린 필드). 저장된 값이 지금 버전에서 맞지 않아도 엔진이 멈추지 않게 한다."""
        return tolerant_load(EngineSettings, self.get("engine_settings", {}))

    def save_settings(self, settings: EngineSettings) -> None:
        self.set("engine_settings", settings.model_dump())

    def load_limits(self) -> RiskLimits:
        return self.load_limits_checked()[0]

    def load_limits_checked(self) -> tuple[RiskLimits, list[str]]:
        return tolerant_load(RiskLimits, self.get("risk_limits", {}))

    def save_limits(self, limits: RiskLimits) -> None:
        self.set("risk_limits", limits.model_dump())
