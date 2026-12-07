import { describe, expect, it } from "vitest";
import { buyOutcomes } from "./trades";

const t = (side: string, code: string, pnl_pct: number | null = null) => ({ side, code, pnl_pct });

describe("buyOutcomes", () => {
  it("판 종목은 그 수익률을, 안 판 종목은 null을 붙인다", () => {
    const a1 = t("buy", "A");
    const b1 = t("buy", "B");
    const a2 = t("buy", "A");
    const out = buyOutcomes([a1, b1, t("sell", "A", 0.05), a2, t("sell", "A", -0.02), t("buy", "C")]);
    expect(out.get(a1)).toBe(0.05);
    expect(out.get(a2)).toBe(-0.02);
    expect(out.get(b1)).toBeNull();
    expect([...out.values()].filter((v) => v === null)).toHaveLength(2);
  });

  it("나눠 판 경우 처음 판 수익률을 남긴다", () => {
    const a = t("buy", "A");
    expect(buyOutcomes([a, t("sell", "A", 0.1), t("sell", "A", 0.3)]).get(a)).toBe(0.1);
  });
});
