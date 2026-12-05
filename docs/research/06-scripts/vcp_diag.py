"""VCP 점검 항목별 통과율: 어떤 조건이 신호를 막나."""
from collections import Counter
import numpy as np
from common import load
from app.techniques import trend
from app.techniques.params import DEFAULT_PARAMS
m, regs = load()
p = DEFAULT_PARAMS.vcp
cnt, n, depth_last, n_contr = Counter(), 0, [], Counter()
for code, feat in m.stocks.items():
    for i in range(252, len(feat), 3):
        r = trend.vcp(m, code, i, p)
        if r.state == "insufficient":
            continue
        n += 1
        ok = {c.key: c.passed for c in r.checks}
        for k, v in ok.items():
            cnt[k] += v
        pattern = ok["contractions"] and ok["first_depth"] and ok["tightening"]
        cnt["pattern(수축3항목)"] += pattern
        cnt["pattern+dryup"] += pattern and ok["dryup"]
        cnt["pattern+dryup+pivot"] += pattern and ok["dryup"] and ok["pivot_distance"]
        cnt["passed(위험8%포함)"] += r.passed
        pairs, _ = trend.find_contractions(feat, i, p)
        n_contr[len(pairs)] += 1
        if pairs:
            hp, lp = pairs[-1][1], pairs[-1][3]
            depth_last.append((hp - lp) / hp)
print("평가 수", n)
for k, v in cnt.items():
    print(f"  {k:24s} {v / n:6.1%}")
print("최근 120봉 안 수축(고점→저점) 개수 분포:", dict(sorted(n_contr.items())))
d = np.array(depth_last)
print(f"마지막 수축 깊이: 중앙 {np.median(d):.1%}, 10% 분위 {np.percentile(d, 10):.1%}, 8% 이하 비율 {np.mean(d <= 0.08):.1%}")
atr_pct = np.nanmedian(np.concatenate([f.f['atr14'][252:] / f.close[252:] for f in m.stocks.values()]))
print(f"ATR14/주가 중앙값 {atr_pct:.1%} → 지그재그 최소 스윙 1.5×ATR ≈ {1.5 * atr_pct:.1%}")
