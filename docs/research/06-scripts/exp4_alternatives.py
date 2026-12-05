"""실험 4: 약세 국면에서도 쓸 수 있는 종목 고르기 후보를 단순 사건 연구로 본다 (다음 날 시가 진입, 비용 반영).

A. 상대강도 주도주: RS ≥ 85, 50일선 위, 52주 고가 −15% 이내 → 10거래일 보유
B. RSI(2) 과매도 반등(코너스): RSI2 < 10, 200일선 위 → 종가가 5일선 위로 오거나 5일 지나면 다음 날 시가 청산
B2. 같은 규칙, 200일선 조건 없음
C. 5일 낙폭 상위(단기 반전): 유동성 종목 중 5일 수익률 하위 5종목 → 5거래일 보유
비교 기준: 같은 날 진입·같은 기간 보유한 유동성 종목 전체 평균(초과수익).
"""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np

from common import load
from app.indicators import core as ind

COST = 2 * 0.00015 + 0.002 + 2 * 0.0005  # 왕복
MIN_VALUE20 = 3e9
market, regs = load()
cal = market.calendar
allow = np.array([r.allow_new_buys for r in regs])
start = 252
crash0 = next(t for t, d in enumerate(cal) if d.isoformat() >= "2026-10-01")

# 날짜 축으로 맞춘 넓은 배열
codes = list(market.stocks)
T = len(cal)
pos = {d: k for k, d in enumerate(cal)}


def wide(getter):
    a = np.full((len(codes), T), np.nan)
    for j, c in enumerate(codes):
        f = market.stocks[c]
        ix = [pos[d] for d in (x.astype("datetime64[D]").astype(object) for x in f.dates)]
        a[j, ix] = getter(c, f)
    return a


O = wide(lambda c, f: f.open)
C = wide(lambda c, f: f.close)
V20 = wide(lambda c, f: f.f["value20"])
SMA50 = wide(lambda c, f: f.f["sma50"])
SMA200 = wide(lambda c, f: f.f["sma200"])
SMA5 = wide(lambda c, f: ind.sma(f.close, 5))
HI252 = wide(lambda c, f: f.f["hi252"])
RSI2 = wide(lambda c, f: f.f["rsi2"])
RS = wide(lambda c, f: market.rs_pct[c])
liquid = V20 >= MIN_VALUE20


def hold_ret(j, t, n):
    """t일 신호 → t+1 시가 매수 → t+1+n 시가 매도 (없으면 NaN)."""
    a, b = t + 1, t + 1 + n
    if b >= T or math.isnan(O[j, a]) or math.isnan(O[j, b]):
        return np.nan
    return O[j, b] / O[j, a] - 1 - COST


def universe_avg(t, n):
    a, b = t + 1, t + 1 + n
    if b >= T:
        return np.nan
    r = O[:, b] / O[:, a] - 1 - COST
    m = liquid[:, t] & ~np.isnan(r)
    return float(np.mean(r[m])) if m.any() else np.nan


def report(name, trades):
    buckets = defaultdict(list)
    for t, r, ex in trades:
        if math.isnan(r):
            continue
        reg = "허용" if allow[t] else "금지"
        buckets["전체"].append((r, ex))
        buckets[f"국면 {reg}"].append((r, ex))
        if t >= crash0:
            buckets["폭락기(26.10~)"].append((r, ex))
    print(f"\n[{name}]")
    for k in ("전체", "국면 허용", "국면 금지", "폭락기(26.10~)"):
        xs = buckets.get(k, [])
        if not xs:
            print(f"  {k:12s} 없음")
            continue
        r = np.array([x[0] for x in xs]); e = np.array([x[1] for x in xs if not math.isnan(x[1])])
        days = len({t for t, rr, _ in trades if not math.isnan(rr) and ((k == "전체") or (k == "국면 허용" and allow[t]) or (k == "국면 금지" and not allow[t]) or (k.startswith("폭락") and t >= crash0))})
        print(f"  {k:12s} 거래 {len(r):5d}  신호일 {days:3d}  평균 {r.mean():+6.2%}  중앙 {np.median(r):+6.2%}  승률 {np.mean(r > 0):4.0%}  초과(대비 전체평균) {e.mean():+6.2%}")


# A. 상대강도 주도주
A = []
for t in range(start, T - 11):
    m = liquid[:, t] & (RS[:, t] >= 85) & (C[:, t] > SMA50[:, t]) & (C[:, t] >= HI252[:, t] * 0.85)
    for j in np.where(m)[0]:
        r = hold_ret(j, t, 10)
        A.append((t, r, r - universe_avg(t, 10)))
report("A. 상대강도 주도주 (RS≥85·50일선 위·고가 −15% 이내, 10일 보유)", A)

# B. RSI(2) 과매도 반등
def rsi2_trades(need200: bool):
    out = []
    for t in range(start, T - 7):
        m = liquid[:, t] & (RSI2[:, t] < 10)
        if need200:
            m &= C[:, t] > SMA200[:, t]
        for j in np.where(m)[0]:
            a = t + 1
            exit_t = None
            for s in range(a, min(T - 1, a + 5)):
                if C[j, s] > SMA5[j, s]:
                    exit_t = s + 1
                    break
            exit_t = exit_t or min(T - 1, a + 5)
            if math.isnan(O[j, a]) or math.isnan(O[j, exit_t]):
                continue
            r = O[j, exit_t] / O[j, a] - 1 - COST
            n = exit_t - a
            out.append((t, r, r - universe_avg(t, n) if n > 0 else np.nan))
    return out
report("B. RSI(2)<10 과매도 반등 + 200일선 위 (5일선 회복 시 청산, 최대 5일)", rsi2_trades(True))
report("B2. RSI(2)<10 과매도 반등, 200일선 조건 없음", rsi2_trades(False))

# C. 5일 낙폭 상위 5종목
Cc = []
for t in range(start + 5, T - 6):
    r5 = C[:, t] / C[:, t - 5] - 1
    m = liquid[:, t] & ~np.isnan(r5)
    idx = np.where(m)[0]
    if len(idx) < 20:
        continue
    worst = idx[np.argsort(r5[idx])[:5]]
    for j in worst:
        r = hold_ret(j, t, 5)
        Cc.append((t, r, r - universe_avg(t, 5)))
report("C. 5일 낙폭 상위 5종목 (5일 보유, 단기 반전)", Cc)

# 기준: 아무 종목이나 5일 보유
base = []
for t in range(start, T - 6):
    base.append((t, universe_avg(t, 5), 0.0))
report("기준: 유동성 종목 전체 동일가중 5일 보유", base)
