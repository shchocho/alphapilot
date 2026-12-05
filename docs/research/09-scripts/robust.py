"""시작일 4가지로 다시 돌리고, 반등 거래를 국면(막힌 날/열린 날)·구간별로 나눈다."""
import json, sys
from datetime import date
from multiprocessing import Pool
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import numpy as np
import mr_engine as E
from grid import R3, CR

STARTS = [None, date(2024, 12, 2), date(2025, 4, 1), date(2025, 8, 1)]
CONFIGS = [
    ("기준(서버 설정)", E.SERVER_TECH, None),
    ("서버+RSI3 늘 노출30%", E.SERVER_TECH, {**R3, "where": "always", "cap": 0.3}),
    ("서버+RSI3 약세장 노출50%", E.SERVER_TECH, {**R3, "cap": 0.5}),
    ("서버+CRSI 늘 노출30%", E.SERVER_TECH, {**CR, "where": "always", "cap": 0.3}),
    ("[단독] RSI3", (), {**R3, "where": "always", "cap": 1.0}),
]


def job(arg):
    (label, tech, var), start = arg
    r = E.run(label, tech, var, start=start)
    w = r["windows"]["전체"]
    return {"label": label, "start": str(start or "2024-08-26"), "ret": w["ret"], "kospi": w["kospi"], "mdd": w["mdd"],
            "buy_days": w["buy_days"], "days": w["days"], "pf": w["pf"], "mr_trades": w["mr_trades"], "mr_avg": w["mr_avg"]}


def breakdown():
    """단독 RSI3의 반등 거래를 매수 신호일의 국면별·구간별로 나눈다."""
    from app.core.market_rules import CostModel
    from app.engine.core import EngineConfig
    m, regs = E.setup()
    E.VARIANT = {**R3, "where": "always", "cap": 1.0}
    cfg = EngineConfig(limits=E.SERVER_LIMITS, costs=CostModel(), enabled_techniques=(), max_candidates=8)
    res = E.runner.run_backtest(m, regs, cfg, initial_cash=30_000_000)
    buys = {f.chain_id: f for f in res.fills if f.side == "buy"}
    rows = []
    for s in (f for f in res.fills if f.side == "sell"):
        b = buys[s.chain_id]
        feat = m.stocks[b.code]
        sig_day = feat.day(feat.index_of(b.day) - 1)  # 신호는 매수 전날 종가
        rows.append((sig_day, sig_day in E.BLOCKED, s.pnl_pct, b, s))
    def stat(xs):
        a = np.array([x[2] for x in xs]); return f"{len(a):3d}건 평균 {a.mean():+.2%} 승률 {np.mean(a > 0):.0%}" if len(a) else "0건"
    print("국면이 막은 날 신호:", stat([r for r in rows if r[1]]))
    print("국면이 연 날 신호:  ", stat([r for r in rows if not r[1]]))
    for name, (d0, d1) in {"24.09~25.04 약세": (date(2024, 9, 1), date(2025, 4, 30)), "25.05~26.06 강세": (date(2025, 5, 1), date(2026, 6, 30)),
                           "26.07~09 조정": (date(2026, 7, 1), date(2026, 9, 30)), "26.10~12 폭락": (date(2026, 10, 1), date(2026, 12, 4))}.items():
        print(f"{name:18s}", stat([r for r in rows if d0 <= r[0] <= d1]))
    print("--- 11/20~12/4 체결")
    for r in rows:
        if r[0] >= date(2026, 11, 13):
            b, s = r[3], r[4]
            print(f"{b.day} 매수 {b.name} {b.price:,} → {s.day} {s.reason} {s.price:,} ({s.pnl_pct:+.1%})")


if __name__ == "__main__":
    if sys.argv[1:] == ["breakdown"]:
        breakdown(); sys.exit()
    with Pool(4) as pool:
        out = list(pool.imap(job, [(c, s) for c in CONFIGS for s in STARTS]))
    for o in out:
        print(f"{o['label']:22s} {o['start']} 수익 {o['ret']:+6.1%} (코스피 {o['kospi']:+6.1%}) MDD {o['mdd']:+6.1%} 매수일 {o['buy_days']/o['days']:.0%} PF {o['pf']:.2f} 반등 {o['mr_trades']}건 {o['mr_avg']:+.2%}")
    (Path(__file__).parent / "robust.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
