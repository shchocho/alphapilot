"""실험 9 결과 요약: 두 방식의 창별 표와 매수 시각 분포(intraday_backtest.py가 쓴 json)."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).parent

rows, buys = [], []
for tag in ("evening", "confirm", "hourly"):
    rows += json.loads((HERE / f"intraday_portfolio_{tag}.json").read_text(encoding="utf-8"))
    buys += json.loads((HERE / f"intraday_buys_{tag}.json").read_text(encoding="utf-8"))

ORDER = {"evening": 0, "confirm": 1, "hourly": 2}
for r in sorted(rows, key=lambda r: (r["config"], r["window"], ORDER[r["mode"]])):
    print(f"{r['config']:12s} {r['window']:16s} {r['mode']:8s} 수익 {r['ret']:+7.1%} MDD {r['mdd']:+6.1%} "
          f"매수 {r['buys']:4d}건 {r['buy_days']:3d}/{r['days']}일({r['buy_days'] / r['days']:.0%}) "
          f"승률 {r['win']:.0%} PF {r['pf']:.2f} 노출 {r['exposure']:.0%}")

print("\n매수 시각 분포(설정·방식별)")
for (cfg, mode), n in sorted(Counter((b["config"], b["mode"]) for b in buys).items(), key=lambda x: (x[0][0], ORDER[x[0][1]])):
    hours = Counter(b["hour"] for b in buys if b["config"] == cfg and b["mode"] == mode)
    kinds = Counter(b["kind"] for b in buys if b["config"] == cfg and b["mode"] == mode)
    techs = Counter(b["technique"] for b in buys if b["config"] == cfg and b["mode"] == mode)
    print(f"{cfg:12s} {mode:8s} {n:4d}건  시각 {dict(sorted(hours.items()))}  종류 {dict(kinds)}  기법 {dict(techs)}")
