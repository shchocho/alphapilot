"""한 해씩, 그때 알 수 있었던 종목(전년 거래대금 상위 150)만으로 실제 엔진을 돌린다. 상장폐지 종목도 들어간다.

사용: python year_engine.py <해> <결과 파일> [변형 이름...]
한 해의 끝에서 남은 보유는 마지막 종가로 평가한다. 해마다 새 계좌로 시작한다.
"""
import json, sys, time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "snapshot" / "backend"))
import numpy as np, pandas as pd  # noqa: E402

from app.backtest import metrics  # noqa: E402
from app.backtest.runner import run_backtest  # noqa: E402
from app.core.market_rules import CostModel, round_down_tick, round_up_tick  # noqa: E402
from app.core.models import StockInfo  # noqa: E402
from app.data.provider import clean_bars  # noqa: E402
from app.engine.core import EngineConfig  # noqa: E402
from app.indicators.features import build_market  # noqa: E402
from app.regime.regime import compute_regime  # noqa: E402
from app.risk.limits import RiskLimits  # noqa: E402
import app.techniques.oversold as oversold  # noqa: E402

LIMITS = json.loads('{"max_positions": 4, "max_position_pct": 0.2, "max_sector_pct": 0.3, "max_heat_pct": 0.06, "min_cash_pct": 0.1,'
    ' "max_order_value_pct": 0.2, "max_orders_per_day": 20, "daily_loss_limit_pct": 0.02, "weekly_loss_limit_pct": 0.05,'
    ' "monthly_loss_limit_pct": 0.08, "drawdown_reduce_pct": 0.05, "drawdown_half_pct": 0.1, "drawdown_block_pct": 0.15,'
    ' "drawdown_halt_pct": 0.2, "consecutive_stops_pause": 2, "risk_per_trade_pct": 0.01, "min_buy_conviction": "low",'
    ' "max_stop_pct": 0.08, "max_cost_to_risk": 0.3, "min_reward_to_risk": 1.0, "min_avg_value": 3000000000,'
    ' "max_adv_pct": 0.01, "price_recheck_pct": 0.015}')
VCP, TUR, VB, OS, ACC = "vcp", "turtle", "volatility_breakout", "oversold_rebound", "crash_accumulate"
ALL5 = (VCP, TUR, VB, OS, ACC)
# 이름: (기법, 시작 자금, 한도 덮어쓰기, 과매도 지정가 방식)
VARIANTS = {
    "지금(5기법)": (ALL5, 30_000_000, {}, None),
    "변동성돌파 뺌": ((VCP, TUR, OS, ACC), 30_000_000, {}, None),
    "과매도 종가-3%": (ALL5, 30_000_000, {}, 0.03),
    "둘 다": ((VCP, TUR, OS, ACC), 30_000_000, {}, 0.03),
    "과매도만": ((OS,), 30_000_000, {}, None),
    "과매도만 종가-3%": ((OS,), 30_000_000, {}, 0.03),
    "터틀만": ((TUR,), 30_000_000, {}, None),
    "VCP만": ((VCP,), 30_000_000, {}, None),
    "변동성돌파만": ((VB,), 30_000_000, {}, None),
    "적립만": ((ACC,), 30_000_000, {}, None),
    "지금 100만원": (ALL5, 1_000_000, {}, None),
    "둘 다 100만원": ((VCP, TUR, OS, ACC), 1_000_000, {}, 0.03),
}
_orig = oversold.round_down_tick

def panel():
    z = np.load(ROOT / "data" / "panel.npz")
    return z["days"], [str(c) for c in z["codes"]], z["cube"]

def universe(days, codes, cube, listing, year, n=150):
    """그해 첫 거래일 전 1년 평균 거래대금 상위 n. 종가 1,000원 이상, 봉 200개 이상."""
    t0 = int(np.searchsorted(days, year * 10000))
    lo = max(0, t0 - 245)
    close, vol = cube[:, 3, lo:t0], cube[:, 4, lo:t0]
    value = np.nanmean(close * vol, axis=1)
    alive = ~np.isnan(cube[:, 3, max(0, t0 - 1)])
    enough = (~np.isnan(close)).sum(axis=1) >= min(200, (t0 - lo) * 0.8)
    ok = np.array([c in listing for c in codes]) & alive & enough & (np.nan_to_num(cube[:, 3, max(0, t0 - 1)]) >= 1000)
    order = [i for i in np.argsort(-np.where(ok, value, -1)) if ok[i]][:n]
    return t0, order, value

def frame(days, m):
    good = ~np.isnan(m[3])
    df = pd.DataFrame({k: m[r, good].astype(float) for r, k in enumerate(("open", "high", "low", "close"))}, index=pd.to_datetime(days[good].astype(str)))
    df["volume"] = np.nan_to_num(m[4, good]).astype("int64")
    df.index.name = "date"
    return clean_bars(df)

def market_for(year, n=150, tail=0):
    days, codes, cube = panel()
    listing = json.loads((ROOT / "data" / "long" / "_listing.json").read_text(encoding="utf-8"))
    t0, order, _ = universe(days, codes, cube, listing, year, n)
    t1 = int(np.searchsorted(days, (year + 1) * 10000)) + tail
    lo = max(0, t0 - 300)
    ix = {c: i for i, c in enumerate(codes)}
    cut = slice(lo, t1)
    bars = {codes[i]: frame(days[cut], cube[i][:, cut]) for i in order}
    index = {k: frame(days[cut], cube[ix[k]][:, cut]) for k in ("KOSPI", "KOSDAQ")}
    info = {codes[i]: StockInfo(code=codes[i], name=listing[codes[i]]["name"], market=listing[codes[i]]["market"], sector=codes[i]) for i in order}
    dead = sum(1 for i in order if listing[codes[i]]["delisted"])
    return build_market(bars, index, info), date(year, 1, 1), dead

def run(year, names):
    t = time.time()
    market, start, dead = market_for(year)
    regs = compute_regime(market)
    out = {"year": year, "stocks": len(market.stocks), "delisted_later": dead, "prep_sec": round(time.time() - t, 1), "variants": {}}
    k = [i for i, d in enumerate(market.calendar) if d >= start]
    kospi = market.indexes["KOSPI"].close
    out["kospi"] = float(kospi[k[-1]] / kospi[k[0]] - 1)
    for name in names:
        tech, cash, lim, anchor = VARIANTS[name]
        t = time.time()
        if anchor is None:
            oversold.round_down_tick = _orig
            oversold_fn = None
        else:
            oversold_fn = anchor
        cfg = EngineConfig(limits=RiskLimits.model_validate({**LIMITS, **lim}), costs=CostModel(), enabled_techniques=tech, max_candidates=8)
        with anchored(oversold_fn):
            res = run_backtest(market, regs, cfg, start=start, initial_cash=cash)
        buys = [f for f in res.fills if f.side == "buy"]
        by = {}
        for f in res.fills:
            if f.side == "sell":
                b = by.setdefault(f.technique, [0, 0, 0.0]); b[0] += 1; b[1] += (f.pnl or 0) > 0; b[2] += f.pnl or 0
        out["variants"][name] = {
            "ret": res.equity[-1] / cash - 1, "mdd": min(metrics.drawdown_series(res.equity)), "days": len(res.dates),
            "buy_days": len({f.day for f in buys}), "buys": len(buys), "halted": str(res.halted_on) if res.halted_on else None,
            "by": {k: [v[0], v[1], round(v[2] / cash, 4)] for k, v in by.items()}, "sec": round(time.time() - t, 1),
            "curve": [round(e / cash, 5) for e in res.equity], "dates": [d.isoformat() for d in res.dates],
        }
    return out

class anchored:
    """과매도 반등의 지정가를 '저가 −1%' 대신 '종가 × (1 − x)'로 바꿔 끼운다(연구용)."""
    def __init__(self, x): self.x = x
    def __enter__(self):
        if self.x is None: return
        import app.techniques.oversold as reg
        self.reg, self.old = reg, reg.oversold_rebound
        x = self.x
        def patched(market, code, i, p):
            r = self.old(market, code, i, p)
            if r.plan is not None:
                limit = round_down_tick(float(market.stocks[code].close[i]) * (1 - x))
                r.plan.trigger = limit; r.plan.reference_price = float(limit); r.plan.stop = round_up_tick(limit * (1 - p.stop_pct))
            return r
        reg.oversold_rebound = patched
    def __exit__(self, *a):
        if self.x is not None: self.reg.oversold_rebound = self.old

if __name__ == "__main__":
    year, path = int(sys.argv[1]), Path(sys.argv[2])
    names = sys.argv[3:] or list(VARIANTS)
    path.write_text(json.dumps(run(year, names), ensure_ascii=False), encoding="utf-8")
    print(year, "끝", flush=True)
