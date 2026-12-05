"""반등만 돌린 계좌 백테스트의 체결을 뜯어 본다: 청산 사유별 손익, 손절이 없었다면(사건 연구 방식) 같은 진입의 결과."""
import sys; from pathlib import Path; sys.path.insert(0, str(Path(__file__).parent))
from collections import defaultdict
import numpy as np
import mr_engine as E
from app.core.market_rules import CostModel
from app.engine.core import EngineConfig
m, regs = E.setup()
E.VARIANT = {**{"signal": "rsi2", "th": 10, "exit": "sma5", "hold": 5, "stop": 0.075, "where": "always", "cap": 1.0}}
cfg = EngineConfig(limits=E.SERVER_LIMITS, costs=CostModel(), enabled_techniques=(), max_candidates=8)
res = E.runner.run_backtest(m, regs, cfg, initial_cash=30_000_000)
sells = [f for f in res.fills if f.side == "sell"]
by = defaultdict(list)
for f in sells: by[f.reason].append(f.pnl_pct)
for k, v in by.items(): print(f"{k:16s} {len(v):4d}건 평균 {np.mean(v):+.2%}")
buys = {f.chain_id: f for f in res.fills if f.side == "buy"}
# 같은 진입을 손절 없이: 다음 날 시가 진입 → 종가 > 5일선인 날 다음 시가, 최대 5일
alt = []
for s in sells:
    b = buys.get(s.chain_id)
    feat = m.stocks[b.code]; i = feat.index_of(b.day)
    j = i
    while j < min(len(feat) - 1, i + 5):
        if float(feat.close[j]) > float(feat.f["sma5"][j]) and j > i - 1:
            break
        j += 1
    out = float(feat.open[j + 1]) if j + 1 < len(feat) else float(feat.close[j])
    alt.append(out / b.price - 1 - 0.0031)
print("엔진 실제 평균", f"{np.mean([s.pnl_pct for s in sells]):+.2%}", "| 같은 진입, 손절 없이", f"{np.mean(alt):+.2%}", "승률", f"{np.mean(np.array(alt) > 0):.0%}", "건수", len(alt))
# 고른 종목의 RSI2와 순위 영향: 그날 신호 종목 전체 평균 vs 고른 종목
print("최종 자산", round(res.equity[-1]), "평균 노출", f"{np.mean(res.exposure):.0%}")
