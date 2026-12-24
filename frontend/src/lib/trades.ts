/**
 * 산 체결마다 결과를 붙인다: 그 종목을 다 판 뒤의 수익률, 아직 남아 있으면 null(보유 중).
 * 체결은 날짜순이어야 한다. ETF는 더 사기도 하고 일부만 팔기도 하므로 남은 수량을 세고, 다 팔았을 때 그동안 산 줄을 함께 닫는다.
 */
export function buyOutcomes<T extends { side: string; code: string; qty: number; pnl_pct: number | null }>(trades: T[]): Map<T, number | null> {
  const open = new Map<string, { buys: T[]; left: number; sold: number; gain: number }>();
  const out = new Map<T, number | null>();
  for (const t of trades) {
    const lot = open.get(t.code) ?? { buys: [], left: 0, sold: 0, gain: 0 };
    if (t.side === "buy") {
      lot.buys.push(t);
      lot.left += t.qty;
      open.set(t.code, lot);
      out.set(t, null);
    } else {
      lot.left -= t.qty;
      lot.sold += t.qty;
      lot.gain += t.qty * (t.pnl_pct ?? 0); // 나눠 팔았으면 판 수량만큼 섞은 수익률
      if (lot.left > 0) continue;
      for (const buy of lot.buys) out.set(buy, lot.gain / lot.sold);
      open.delete(t.code);
    }
  }
  return out;
}
