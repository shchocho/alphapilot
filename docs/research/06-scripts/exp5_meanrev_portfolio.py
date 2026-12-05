"""실험 5: RSI(2) 과매도 반등을 한도가 있는 포트폴리오로 굴리면 (단순 모형, 엔진 밖).

- 장 마감 뒤 RSI2 < 10, 거래대금 30억↑ 종목을 RSI2 낮은 순으로 → 다음 날 시가 매수
- 슬롯 N개, 슬롯 크기 = 자산 × 노출 ÷ N (노출은 국면 허용일 100%, 금지일 opt)
- 청산: 종가 > 5일선이면 다음 날 시가, 최대 5거래일, 비용 왕복 약 0.33%
"""
from __future__ import annotations

import math
import sys

import numpy as np

from common import load
from app.indicators import core as ind

COMM, TAX, SLIP = 0.00015, 0.002, 0.0005
market, regs = load()
cal = market.calendar
T = len(cal)
allow = np.array([r.allow_new_buys for r in regs])
codes = list(market.stocks)
pos_of = {d: k for k, d in enumerate(cal)}


def wide(getter):
    a = np.full((len(codes), T), np.nan)
    for j, c in enumerate(codes):
        f = market.stocks[c]
        ix = [pos_of[x.astype("datetime64[D]").astype(object)] for x in f.dates]
        a[j, ix] = getter(f)
    return a


O, C = wide(lambda f: f.open), wide(lambda f: f.close)
V20, RSI2 = wide(lambda f: f.f["value20"]), wide(lambda f: f.f["rsi2"])
SMA5, SMA200 = wide(lambda f: ind.sma(f.close, 5)), wide(lambda f: f.f["sma200"])
kospi = market.indexes["KOSPI"].close


def run(slots: int, blocked_exposure: float, need200: bool, t0: int, t1: int):
    cash, held = 1.0, {}  # j -> (shares, entry_t)
    curve, trades, trade_days = [], [], 0
    pending: list[int] = []
    for t in range(t0, t1 + 1):
        # 시가: 청산 예약 → 매수
        sold = []
        for j, (sh, et, flag, cost) in list(held.items()):
            if flag and not math.isnan(O[j, t]):
                px = O[j, t] * (1 - SLIP)
                cash += sh * px * (1 - COMM - TAX)
                trades.append(sh * px * (1 - COMM - TAX) / cost - 1)
                del held[j]
                sold.append(j)
        equity = cash + sum(sh * (C[j, t - 1] if not math.isnan(C[j, t - 1]) else 0) for j, (sh, *_ ) in held.items())
        exposure = 1.0 if allow[t - 1] else blocked_exposure
        slot_value = equity * exposure / slots
        bought = 0
        for j in pending:
            if len(held) >= slots or j in held or math.isnan(O[j, t]):
                continue
            px = O[j, t] * (1 + SLIP)
            cost = slot_value
            if cost > cash or cost <= 0:
                break
            sh = cost / (px * (1 + COMM))
            cash -= cost
            held[j] = (sh, t, False, cost)
            bought += 1
        trade_days += bool(bought or sold)
        # 종가: 청산 조건 확인, 다음 날 후보
        for j, (sh, et, flag, cost) in list(held.items()):
            if math.isnan(C[j, t]):
                continue
            if C[j, t] > SMA5[j, t] or t - et >= 4:
                held[j] = (sh, et, True, cost)
        m = (V20[:, t] >= 3e9) & (RSI2[:, t] < 10)
        if need200:
            m &= C[:, t] > SMA200[:, t]
        cand = np.where(m)[0]
        pending = list(cand[np.argsort(RSI2[cand, t])])
        equity = cash + sum(sh * (C[j, t] if not math.isnan(C[j, t]) else 0) for j, (sh, *_ ) in held.items())
        curve.append(equity)
    curve = np.array(curve)
    years = (t1 - t0) / 252
    peak = np.maximum.accumulate(curve)
    tr = np.array(trades)
    return {
        "ret": curve[-1] - 1, "cagr": curve[-1] ** (1 / years) - 1 if years > 0 else 0, "mdd": (curve / peak - 1).min(),
        "trades": len(tr), "win": (tr > 0).mean() if len(tr) else float("nan"), "avg": tr.mean() if len(tr) else float("nan"),
        "trade_day_pct": trade_days / (t1 - t0 + 1), "kospi": kospi[t1] / kospi[t0] - 1,
    }


start = 253
crash0 = next(t for t, d in enumerate(cal) if d.isoformat() >= "2026-10-01")
mid = next(t for t, d in enumerate(cal) if d.isoformat() >= "2025-09-01")
windows = {"전체": (start, T - 1), "앞쪽(24.08~25.08)": (start, mid - 1), "뒤쪽(25.09~26.12)": (mid, T - 1), "폭락기(26.10~)": (crash0, T - 1)}
for need200 in (False, True):
    for slots in (5,):
        for be in (1.0, 0.3, 0.0):
            for wname, (a, b) in windows.items():
                r = run(slots, be, need200, a, b)
                print(f"200일선{'O' if need200 else 'X'} 슬롯{slots} 금지일노출{be:.0%} {wname:16s} 수익 {r['ret']:+7.1%} (연 {r['cagr']:+6.1%}) MDD {r['mdd']:+6.1%} "
                      f"거래 {r['trades']:4d} 승률 {r['win']:.0%} 평균 {r['avg']:+.2%} 거래한 날 {r['trade_day_pct']:.0%} | 코스피 {r['kospi']:+.1%}", flush=True)
