"""계좌 단위 실행 묶음: 앱의 백테스트(run_backtest)를 설정·기간·비용을 바꿔 가며 돌린다. 결과: backend/data/research/engine13.json

- 전체 구간: 2015-09-24(1년 준비 뒤 첫날) ~ 2026-12-08. 한 번 돌리고, 안 본 구간(~2024-08-23)과 본 구간(2024-08-26~)으로 잘라 읽는다.
- 2.3년 창: 새 계좌로 구간 5개를 따로 돌린다(연구 6~12가 본 2.3년이 평소와 얼마나 다른지).
- 비용·거래량 보정·시작일을 바꿔 본다.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import date
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))  # -I로 돌려도 옆 파일을 찾게
import common13 as c  # noqa: E402

import app.backtest.runner as runner  # noqa: E402
from app.core.market_rules import CostModel  # noqa: E402
from app.engine.core import EngineConfig  # noqa: E402
from app.risk.limits import RiskLimits  # noqa: E402
from app.techniques import registry  # noqa: E402

CASH = 30_000_000
ACC = "crash_accumulate"
TECH = {
    "서버 설정(기법 4개)": c.SERVER_TECH,
    "서버 + 하락 적립": (*c.SERVER_TECH, ACC),
    "서버 − 변동성 돌파": ("vcp", "turtle", "oversold_rebound"),
    "단기만: 변동성 돌파": ("volatility_breakout",),
    "스윙만: 과매도 반등+모멘텀 버스트": ("oversold_rebound", "momentum_burst"),
    "중기만: VCP+CANSLIM+터틀": ("vcp", "canslim_daily", "turtle"),
    "장기만: 하락 적립": (ACC,),
    "VCP만": ("vcp",),
    "CANSLIM만": ("canslim_daily",),
    "터틀만": ("turtle",),
    "모멘텀 버스트만": ("momentum_burst",),
    "과매도 반등만": ("oversold_rebound",),
}
WINDOWS = (
    (date(2015, 9, 24), date(2017, 12, 28)),
    (date(2018, 1, 2), date(2020, 3, 31)),
    (date(2020, 4, 1), date(2022, 6, 30)),
    (date(2022, 7, 1), date(2024, 8, 23)),
    (date(2024, 8, 26), c.END),
)


def jobs() -> list[dict]:
    out = [{"name": name, "limits": "server", "tech": tech} for name, tech in TECH.items()]
    out.append({"name": "기본 설정(기법 6개, 8종목)", "limits": "default", "tech": registry.DEFAULT_ENTRY_KEYS})
    for a, b in WINDOWS:
        out.append({"name": f"창 {a}~{b} 서버 설정", "limits": "server", "tech": c.SERVER_TECH, "start": a, "end": b})
        out.append({"name": f"창 {a}~{b} 기본 설정", "limits": "default", "tech": registry.DEFAULT_ENTRY_KEYS, "start": a, "end": b})
    for slip, tax in ((0.001, 0.0020), (0.002, 0.0020), (0.0005, 0.0030)):
        out.append({"name": f"비용: 슬리피지 {slip:.2%}, 매도세 {tax:.2%}", "limits": "server", "tech": c.SERVER_TECH, "slip": slip, "tax": tax})
    out.append({"name": "거래량 보정 안 함", "limits": "server", "tech": c.SERVER_TECH, "fix": False})
    for a in (date(2024, 8, 12), date(2024, 8, 19), date(2024, 9, 2), date(2024, 9, 9), date(2024, 9, 23)):
        out.append({"name": f"시작일 {a} 서버 설정", "limits": "server", "tech": c.SERVER_TECH, "start": a})
    return out


_MARKETS: dict = {}


def run(job: dict) -> dict:
    fix = job.get("fix", True)
    if fix not in _MARKETS:
        _MARKETS[fix] = c.load(fix_volume=fix)
    market, regs = _MARKETS[fix]
    limits = c.SERVER_LIMITS if job["limits"] == "server" else RiskLimits()
    costs = CostModel(slippage_rate=job.get("slip", 0.0005), sell_tax_rate=job.get("tax", 0.0020))
    cfg = EngineConfig(limits=limits, costs=costs, enabled_techniques=tuple(job["tech"]), max_candidates=8)
    t0 = time.time()
    res = runner.run_backtest(market, regs, cfg, start=job.get("start"), end=job.get("end"), initial_cash=CASH)
    return {
        "name": job["name"], "limits": job["limits"], "tech": list(job["tech"]),
        "dates": [d.isoformat() for d in res.dates], "equity": [round(e) for e in res.equity],
        "benchmark": [round(b) for b in res.benchmark], "exposure": [round(x, 4) for x in res.exposure],
        "fills": [{"day": f.day.isoformat(), "code": f.code, "name": f.name, "side": f.side, "qty": f.qty, "price": f.price,
                   "reason": f.reason, "technique": f.technique, "pnl": f.pnl, "pnl_pct": f.pnl_pct, "hold": f.hold_days} for f in res.fills],
        "holdings": res.holdings, "halted_on": res.halted_on.isoformat() if res.halted_on else None, "sec": round(time.time() - t0, 1),
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    t0 = time.time()
    todo = jobs()
    print("실행", len(todo), "개", flush=True)
    results = []
    with Pool(7) as pool:
        for r in pool.imap_unordered(run, todo):
            results.append(r)
            print(f"  [{len(results)}/{len(todo)}] {r['name']}: {r['equity'][-1] / CASH - 1:+.1%} ({r['sec']:.0f}초, 누적 {time.time() - t0:.0f}초)", flush=True)
    order = {j["name"]: k for k, j in enumerate(todo)}
    results.sort(key=lambda r: order[r["name"]])
    (c.DATA / "engine13.json").write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
    print(f"끝 {time.time() - t0:.0f}초")
