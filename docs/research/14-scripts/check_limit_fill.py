"""과매도 반등의 지정가 체결 가정 점검: 백테스트는 저가가 지정가에 닿기만 해도 샀다고 본다.
실제로는 살짝 닿고 튀어 오른 날에 못 살 수 있다. 저가가 지정가를 얼마나 뚫었는지로 나눠 본다."""
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))
import common13 as c  # noqa: E402

from app.core.market_rules import round_down_tick  # noqa: E402

market, _ = c.load()
df = pd.read_csv(c.DATA / "signals13.csv", dtype={"code": str}, parse_dates=["signal_day"])
x = df[(df.technique == "oversold_rebound") & (df.filled == 1) & ((df.allow == 1) | (df.blend >= 0))].copy()
depth = []
for r in x.itertuples():
    feat = market.stocks[r.code]
    i = feat.index_of(r.signal_day.date())
    limit = round_down_tick(float(feat.low[i]) * 0.99)
    depth.append(float(feat.low[i + 1]) / limit - 1)
x["depth"] = depth
x["bucket"] = pd.cut(x.depth, [-1, -0.02, -0.01, -0.003, 0.0001], labels=["2% 넘게 뚫음", "1~2% 뚫음", "0.3~1% 뚫음", "닿기만 함(0.3% 안)"])
for per, part in (("안 본 9년", x[x.signal_day <= "2024-08-23"]), ("본 2.3년", x[x.signal_day > "2024-08-23"])):
    print(f"[{per}] 엔진 규칙대로 거른 과매도 반등 체결 {len(part)}건, 평균 {part.ret.mean() * 100:+.2f}%")
    g = part.groupby("bucket", observed=True).ret.agg(["count", "mean", lambda s: (s > 0).mean()])
    g.columns = ["건수", "평균%", "승률%"]
    g["평균%"] *= 100
    g["승률%"] *= 100
    print(g.round(2).to_string())
    strict = part[part.depth <= -0.003]
    print(f"   닿기만 한 날을 못 샀다고 치면: {len(strict)}건, 평균 {strict.ret.mean() * 100:+.2f}%, 승률 {(strict.ret > 0).mean() * 100:.0f}%, PF {strict.ret[strict.ret > 0].sum() / -strict.ret[strict.ret < 0].sum():.2f}")
