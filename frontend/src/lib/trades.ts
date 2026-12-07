/**
 * 산 체결마다 결과를 붙인다: 그 뒤 같은 종목을 처음 판 수익률, 아직 안 팔았으면 null(보유 중).
 * 체결은 날짜순이어야 한다. 엔진은 보유 중인 종목을 다시 사지 않으므로 종목당 열린 매수는 하나다.
 */
export function buyOutcomes<T extends { side: string; code: string; pnl_pct: number | null }>(trades: T[]): Map<T, number | null> {
  const open = new Map<string, T>();
  const out = new Map<T, number | null>();
  for (const t of trades) {
    if (t.side === "buy") {
      open.set(t.code, t);
      out.set(t, null);
    } else {
      const buy = open.get(t.code);
      if (buy) out.set(buy, t.pnl_pct);
      open.delete(t.code);
    }
  }
  return out;
}
