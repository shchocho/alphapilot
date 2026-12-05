import { describe, expect, it } from "vitest";
import { checkValueText, entryText, exitPlanText, GATE_RULE, heldText, horizonGroups, kiboNote, kindTone } from "./labels";
import type { TechniqueMeta } from "./types";

describe("기법 점검 값", () => {
  it("기준에 %가 있으면 값도 퍼센트로, 기준에 부호가 있으면 값에도 부호를 붙인다", () => {
    expect(checkValueText(187.3, "≥ +25%")).toBe("+187.3%");
    expect(checkValueText(-50.8, "≥ −25%")).toBe("−50.8%");
    expect(checkValueText(3.7, "2% ~ 12%")).toBe("3.7%");
    expect(checkValueText(0, "≥ −25%")).toBe("0.0%");
  });
  it("퍼센트가 아닌 값은 그대로, 음수는 진짜 빼기 기호로", () => {
    expect(checkValueText(215_500, "> 194,958")).toBe("215,500");
    expect(checkValueText(96, "> 70")).toBe("96");
    expect(checkValueText(-0.35, "> 0")).toBe("−0.35");
    expect(checkValueText(null, "> 0")).toBe("자료 없음");
    expect(checkValueText("3단계", "")).toBe("3단계");
  });
});

describe("리스크 점검 규칙 이름", () => {
  it("서버 키 대신 설정 화면의 한도 이름으로 적는다", () => {
    expect(GATE_RULE.max_stop).toBe("손절 폭 상한");
    expect(GATE_RULE.max_heat).toBe("손절 시 총손실 상한");
    expect(GATE_RULE.cash).toBe("남겨 둘 현금");
  });
});

describe("주문 계획 설명", () => {
  it("매도는 진입 방식과 상관없이 다음 거래일 시가", () => {
    expect(entryText({ side: "sell", entry_type: "trigger", trigger: 50_000, chase_limit: null })).toBe("다음 거래일 시가에 매도");
  });
  it("돌파 매수는 정각 확인·15분 뒤 매수와 따라 사지 않는 상한을 적는다", () => {
    expect(entryText({ side: "buy", entry_type: "trigger", trigger: 50_000, chase_limit: 51_500 })).toBe("10~15시 정각에 50,000원 위면 15분 뒤 매수 (51,500원 위로는 따라 사지 않음)");
    expect(entryText({ side: "buy", entry_type: "open", trigger: null, chase_limit: null })).toBe("다음 거래일 시가에 매수");
  });
  it("지정가 매수는 그 가격 이하로 내려와야 산다고 적는다", () => {
    expect(entryText({ side: "buy", entry_type: "limit", trigger: 9_870, chase_limit: null })).toBe("다음 거래일에 9,870원 이하로 내려오면 지정가 매수");
  });
  it("변동성 돌파는 기준 가격이 아직 없어도 설명한다", () => {
    expect(entryText({ side: "buy", entry_type: "vb", trigger: null, chase_limit: null })).toContain("다음 날 시가에 청산");
  });
});

describe("보유 종목 문구", () => {
  it("산 날은 0일째가 아니라 매수 당일이라고 적는다", () => {
    expect(heldText(0)).toBe("매수 당일");
    expect(heldText(3)).toBe("3거래일째");
  });
  it("목표가가 없으면 어떻게 팔리는지 적는다", () => {
    expect(exitPlanText({ target: 60_000, exit_on_next_open: false, trailing: false })).toBe("목표 60,000원");
    expect(exitPlanText({ target: null, exit_on_next_open: true, trailing: false })).toBe("다음 거래일 시가에 청산");
    expect(exitPlanText({ target: null, exit_on_next_open: false, trailing: true })).toBe("목표가 없이 손절 가격을 따라 올림");
  });
});

describe("장부 적요의 색", () => {
  it("계획은 보라, 거부·오류는 위험, 체결은 굵게, 나머지는 보통", () => {
    expect(kindTone("intent")).toBe("plan");
    expect(kindTone("gate_block")).toBe("danger");
    expect(kindTone("fill_buy")).toBe("strong");
    expect(kindTone("precheck")).toBe("plain");
  });
});

describe("기간별 기법 묶음", () => {
  const tech = (key: string, kind: TechniqueMeta["kind"], holding: string): TechniqueMeta => ({ key, name: key, origin: "", kind, summary: "", rules: [], holding, data: "" });
  it("며칠 보유와 몇 주 이상 보유를 나누고, 이름은 holding 값에서 만든다", () => {
    const groups = horizonGroups([
      tech("trend_template", "gate", "몇 주~몇 달"),
      tech("vcp", "entry", "몇 주"),
      tech("canslim_daily", "entry", "몇 주~몇 달"),
      tech("momentum_burst", "entry", "3~5일"),
      tech("volatility_breakout", "entry", "1일"),
      tech("oversold_rebound", "entry", "1~5일"),
      tech("value_check", "value", "참고 관점"),
    ]);
    expect(groups.map((g) => [g.label, g.items.map((t) => t.key)])).toEqual([
      ["관문", ["trend_template"]],
      ["보유 1~5일", ["momentum_burst", "volatility_breakout", "oversold_rebound"]],
      ["보유 몇 주~몇 달", ["vcp", "canslim_daily"]],
      ["참고 관점", ["value_check"]],
    ]);
  });
  it("빈 묶음은 뺀다", () => {
    expect(horizonGroups([tech("volatility_breakout", "entry", "1일")]).map((g) => g.label)).toEqual(["보유 1일"]);
  });
});

describe("기보 해설 나누기", () => {
  it("'무엇: 왜'는 콜론에서, '무엇 · 덧붙임'은 첫 가운뎃점에서 나눈다", () => {
    expect(kiboNote("precheck", "터틀 돌파 신호였지만 심의 전에 제외: 시장 국면이 신규 매수를 허용하지 않습니다")).toEqual({ body: "터틀 돌파 신호였지만 심의 전에 제외", note: "시장 국면이 신규 매수를 허용하지 않습니다" });
    expect(kiboNote("gate_reduce", "축소 통과: 72주 → 58주 (종목당 비중 10%: 72주 → 58주)")).toEqual({ body: "축소 통과", note: "72주 → 58주 (종목당 비중 10%: 72주 → 58주)" });
    expect(kiboNote("intent", "매수 58주 승인 대기 · 11월 24일 15:20까지")).toEqual({ body: "매수 58주 승인 대기", note: "11월 24일 15:20까지" });
  });
  it("장후 심의와 체결, 구분자가 없는 문구는 그대로 둔다", () => {
    expect(kiboNote("cycle", "신호 32종목 → 심의 0 → 매수안 0 · 매도안 0").note).toBe("");
    expect(kiboNote("fill_sell", "청산 규칙 매도 · 254,500원 · 손익 +136,998원 (+4.7%)").note).toBe("");
    expect(kiboNote("screen_out", "터틀 돌파 신호(점수 85)였지만 심의 순위 밖")).toEqual({ body: "터틀 돌파 신호(점수 85)였지만 심의 순위 밖", note: "" });
  });
});
