"""실제 엔진 검증 결과 요약: 수익률·연복리·최대 낙폭·앞뒤 절반·해마다·매수일 비율."""
import json, sys
from datetime import date

def mdd(xs):
    peak, worst = xs[0], 0.0
    for x in xs:
        peak = max(peak, x); worst = min(worst, x / peak - 1)
    return worst

for path in sys.argv[1:]:
    data = json.load(open(path, encoding="utf-8"))
    rows = data if isinstance(data, list) else data.get("variants") or list(data.values())
    for v in rows:
        d, e, c = v["dates"], v["equity"], v["cash"]
        years = (date.fromisoformat(d[-1]) - date.fromisoformat(d[0])).days / 365.25
        tot = e[-1] / c - 1
        cut = next(i for i, x in enumerate(d) if x >= "2021-01-01")
        a, b = e[:cut], e[cut - 1:]
        by = {}
        for x, y in zip(d, e): by[x[:4]] = y
        prev, per = c, []
        for y in sorted(by): per.append(f"{(by[y] / prev - 1) * 100:.0f}"); prev = by[y]
        print(f"\n{path.split('/')[-1]} 자금 {c:,} ETF {v['share']:.0%}: {d[0]}~{d[-1]}")
        print(f"  수익 {tot:+.1%} 연 {((e[-1] / c) ** (1 / years) - 1):.1%} 낙폭 {mdd([c] + e):.1%} | 앞 {a[-1] / c - 1:+.0%}/{mdd([c] + a):.0%} 뒤 {b[-1] / b[0] - 1:+.0%}/{mdd(b):.0%}")
        print("  해마다", " ".join(per))
        print(f"  매수일 {len(v['buy_days']) if isinstance(v['buy_days'], list) else v['buy_days']}/{len(d)} = {(len(v['buy_days']) if isinstance(v['buy_days'], list) else v['buy_days']) / len(d):.1%} (ETF만 {v['etf_buy_days'] if not isinstance(v['etf_buy_days'], list) else len(v['etf_buy_days'])}) 매수 {v['buys'] if not isinstance(v['buys'], list) else len(v['buys'])}건 정지 {v['halts']} 세금 {v['tax']:,.0f} 수수료 {v['fee']:,.0f}")
        print("  기법별", {k: (x[0], f"{x[1] / max(x[0], 1):.0%}", f"{x[2] / c:+.1%}") for k, x in v["by"].items()})
