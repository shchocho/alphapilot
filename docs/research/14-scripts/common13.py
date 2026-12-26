"""12년치 네이버 일봉으로 앱과 같은 Market·국면을 만든다 (06-scripts/common.py의 12년판).

네이버 일봉은 가격은 수정주가인데 거래량은 분할에 따라 고쳐진 곳과 안 고쳐진 곳이 섞여 있다.
야후 거래량(분할 뒤 주식 수 기준)과 맞대어, 분할 기록 사이 구간마다 배수를 구해 네이버 거래량에 곱한다.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))  # 저장소의 backend

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from app.data.provider import clean_bars  # noqa: E402
from app.data.universe import load_universe, universe_map  # noqa: E402
from app.indicators.features import build_market  # noqa: E402
from app.regime.regime import compute_regime  # noqa: E402
from app.risk.limits import RiskLimits  # noqa: E402

DATA = ROOT / "backend" / "data" / "research"
END = date(2026, 12, 8)  # 조사 기준일: 받은 날(12-09)은 장중이라 뺀다
# 서버 설정(docs/research/06-scripts/common.py와 같은 값)
SERVER_LIMITS = RiskLimits.model_validate(json.loads(
    '{"max_positions": 4, "max_position_pct": 0.2, "max_sector_pct": 0.3, "max_heat_pct": 0.06, "min_cash_pct": 0.1,'
    ' "max_order_value_pct": 0.2, "max_orders_per_day": 20, "daily_loss_limit_pct": 0.02, "weekly_loss_limit_pct": 0.05,'
    ' "monthly_loss_limit_pct": 0.08, "drawdown_reduce_pct": 0.05, "drawdown_half_pct": 0.1, "drawdown_block_pct": 0.15,'
    ' "drawdown_halt_pct": 0.2, "consecutive_stops_pause": 2, "risk_per_trade_pct": 0.01, "min_buy_conviction": "low",'
    ' "max_stop_pct": 0.08, "max_cost_to_risk": 0.3, "min_reward_to_risk": 1.0, "min_avg_value": 3000000000,'
    ' "max_adv_pct": 0.01, "price_recheck_pct": 0.015}'))
SERVER_TECH = ("vcp", "turtle", "volatility_breakout", "oversold_rebound")


def raw() -> pd.DataFrame:
    return pd.read_csv(DATA / "naver_daily.csv", dtype={"code": str}, parse_dates=["date"])


def volume_events(naver: pd.DataFrame | None = None) -> pd.DataFrame:
    """분할 기록마다 네이버 거래량에 곱할 배수를 정한다. 열: code, date, ratio, step, jump, factor.

    step = 그날 앞뒤의 (야후 거래량 ÷ 네이버 거래량) 비, jump = 네이버 거래량이 그날 앞뒤로 몇 배가 됐나.
    두 출처 모두 틀린 곳이 있어서(네이버가 안 고친 분할, 야후가 안 고친 분할이 섞여 있다) 한쪽을 믿지 않는다.
    분할 하나로 실제 거래가 몇 배씩 바뀌지는 않으므로, 세 가지 가운데 그날 앞뒤 거래량이 가장 매끄럽게 이어지는 것을 고른다:
    네이버 그대로(1) · 야후 수준(step) · 둘 다 안 고친 큰 분할(ratio).
    """
    naver = raw() if naver is None else naver
    yahoo = pd.read_csv(DATA / "yahoo_daily.csv", dtype={"code": str}, parse_dates=["date"])
    splits = pd.read_csv(DATA / "splits.csv", dtype={"code": str}, parse_dates=["date"])
    rows = []
    for ev in splits.itertuples():
        ratio = ev.numerator / ev.denominator
        if 0.77 < ratio < 1.3:  # 작은 무상증자(2~5%)는 그대로 둔다
            continue
        n = naver[naver.code == ev.code].set_index("date")["volume"]
        y = yahoo[yahoo.code == ev.code].set_index("date")["volume"]
        n = n[n > 0]
        q = (y / n).replace([np.inf, -np.inf], np.nan).dropna()
        q = q[q > 0]
        pre_q, post_q = q[q.index < ev.date].tail(60), q[q.index >= ev.date].head(60)
        pre_n, post_n = n[n.index < ev.date].tail(20), n[n.index >= ev.date].head(20)
        if len(pre_n) < 5 or len(post_n) < 5:
            continue  # 받은 기간 밖의 기록
        step = float(pre_q.median() / post_q.median()) if len(pre_q) >= 5 and len(post_q) >= 5 else 1.0
        jump = float(post_n.median() / pre_n.median())
        choices = {1.0: abs(np.log(jump))}
        if not 0.7 < step < 1.43:
            choices[step] = abs(np.log(jump / step))
        elif ratio >= 2.5 and jump > 2.5:
            choices[ratio] = abs(np.log(jump / ratio))
        factor = min(choices, key=choices.get)
        rows.append({"code": ev.code, "date": ev.date, "ratio": ratio, "step": step, "jump": jump, "factor": factor})
    return pd.DataFrame(rows, columns=["code", "date", "ratio", "step", "jump", "factor"])


def frames(start: date | None = None, end: date | None = END, fix_volume: bool = True) -> dict[str, pd.DataFrame]:
    df = raw()
    if fix_volume:
        ev = volume_events(df)
        for r in ev[ev.factor != 1.0].itertuples():
            m = (df.code == r.code) & (df.date < r.date)
            df.loc[m, "volume"] = (df.loc[m, "volume"] * r.factor).round().astype("int64")
    if start is not None:
        df = df[df.date >= pd.Timestamp(start)]
    if end is not None:
        df = df[df.date <= pd.Timestamp(end)]
    return {c: clean_bars(g.drop(columns="code").set_index("date")) for c, g in df.groupby("code")}


def load(start: date | None = None, end: date | None = END, fix_volume: bool = True):
    """(market, regimes). start~end 밖의 봉은 버린다(국면의 주기 계산이 첫 봉부터 이어지므로 시작일이 결과를 바꾼다)."""
    fr = frames(start, end, fix_volume)
    idx = {k: fr[k] for k in ("KOSPI", "KOSDAQ") if k in fr}
    bars = {s.code: fr[s.code] for s in load_universe() if s.code in fr}
    market = build_market(bars, idx, universe_map())
    return market, compute_regime(market)
