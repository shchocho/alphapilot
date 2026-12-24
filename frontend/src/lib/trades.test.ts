import { describe, expect, it } from "vitest";
import { buyOutcomes } from "./trades";

const t = (side: string, code: string, pnl_pct: number | null = null, qty = 10) => ({ side, code, pnl_pct, qty });

describe("buyOutcomes", () => {
  it("판 종목은 그 수익률을, 안 판 종목은 null을 붙인다", () => {
    const a1 = t("buy", "A");
    const b1 = t("buy", "B");
    const a2 = t("buy", "A");
    const out = buyOutcomes([a1, b1, t("sell", "A", 0.05), a2, t("sell", "A", -0.02), t("buy", "C")]);
    expect(out.get(a1)).toBeCloseTo(0.05);
    expect(out.get(a2)).toBeCloseTo(-0.02);
    expect(out.get(b1)).toBeNull();
    expect([...out.values()].filter((v) => v === null)).toHaveLength(2);
  });

  it("일부만 판 종목은 보유 중이고, 다 팔면 판 수량만큼 섞은 수익률을 붙인다", () => {
    const a = t("buy", "A");
    const part = t("sell", "A", 0.1, 4);
    expect(buyOutcomes([a, part]).get(a)).toBeNull();
    expect(buyOutcomes([a, part, t("sell", "A", 0.3, 6)]).get(a)).toBeCloseTo(0.22);
  });

  it("더 산 종목을 다 팔면 앞서 산 줄도 함께 닫는다", () => {
    const first = t("buy", "A");
    const more = t("buy", "A", null, 2);
    const out = buyOutcomes([first, more, t("sell", "A", 0.2, 12)]);
    expect([out.get(first), out.get(more)]).toEqual([expect.closeTo(0.2), expect.closeTo(0.2)]);
  });
});
