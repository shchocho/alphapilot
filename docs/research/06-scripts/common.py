"""서버에서 받은 일봉 CSV로 앱과 같은 Market·국면을 만든다(분석용, 저장소 밖)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))  # 저장소의 backend

import pandas as pd

from app.data.provider import clean_bars
from app.data.universe import load_universe, universe_map
from app.indicators.features import build_market
from app.regime.regime import compute_regime
from app.risk.limits import RiskLimits

SERVER_LIMITS = RiskLimits.model_validate(json.loads(
    '{"max_positions": 4, "max_position_pct": 0.2, "max_sector_pct": 0.3, "max_heat_pct": 0.06, "min_cash_pct": 0.1,'
    ' "max_order_value_pct": 0.2, "max_orders_per_day": 20, "daily_loss_limit_pct": 0.02, "weekly_loss_limit_pct": 0.05,'
    ' "monthly_loss_limit_pct": 0.08, "drawdown_reduce_pct": 0.05, "drawdown_half_pct": 0.1, "drawdown_block_pct": 0.15,'
    ' "drawdown_halt_pct": 0.2, "consecutive_stops_pause": 2, "risk_per_trade_pct": 0.01, "min_buy_conviction": "low",'
    ' "max_stop_pct": 0.08, "max_cost_to_risk": 0.3, "min_reward_to_risk": 1.0, "min_avg_value": 3000000000,'
    ' "max_adv_pct": 0.01, "price_recheck_pct": 0.015}'))

HERE = Path(__file__).parent


def load():
    df = pd.read_csv(HERE / "bars.csv", dtype={"code": str})
    df["date"] = pd.to_datetime(df["date"])
    frames = {c: clean_bars(g.drop(columns="code").set_index("date")) for c, g in df.groupby("code")}
    idx = {k: frames[k] for k in ("KOSPI", "KOSDAQ") if k in frames}
    bars = {s.code: frames[s.code] for s in load_universe() if s.code in frames}
    market = build_market(bars, idx, universe_map())
    return market, compute_regime(market)
