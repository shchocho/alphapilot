"""15분 결정 장중 기법 신호 단위 검증 틀.

데이터: m5_clean.pkl(야후 5분봉, 서버 가격에 맞춤, 9/8~12/4), bt/bars.csv(서버 일봉) → 앱 build_market 지표·국면.
결정: 15분봉(09:00~15:00 시작, 25칸)이 끝난 시점. 매수는 다음 5분봉 시가(지연 없음에 가깝다).
청산: 손절·목표는 산 뒤 5분봉 고가·저가로 시간 순서대로 본다(같은 봉에 둘 다면 손절 먼저). 장 마감 청산은 서버 종가(동시호가).
비용: 앱 CostModel과 같다(수수료 0.015%×2, 매도세 0.20%, 슬리피지 0.05%×2 → 왕복 약 0.33%).
"""
from __future__ import annotations

import pickle
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[2] / "backend"))  # 저장소의 backend
sys.path.insert(0, str(HERE.parent / "06-scripts"))  # common.py와 bars.csv(서버 일봉)

COMM, TAX, SLIP = 0.00015, 0.0020, 0.0005
SLOT5 = [f"{h:02d}:{m:02d}" for h in range(9, 16) for m in range(0, 60, 5) if (h, m) <= (15, 0)]  # 73
N15 = 25  # 15분 칸: k번째 칸 = 5분봉 3k~3k+2 (마지막 칸은 15:00 봉 하나)
WINDOWS = {"전체": (date(2026, 9, 8), date(2026, 12, 4)), "9월": (date(2026, 9, 8), date(2026, 9, 30)),
           "10월": (date(2026, 10, 1), date(2026, 10, 31)), "11/1~11/19": (date(2026, 11, 1), date(2026, 11, 19)),
           "11/20~12/4": (date(2026, 11, 20), date(2026, 12, 4))}


def slot_time(k: int) -> str:
    return SLOT5[3 * k]


def net_return(buy: float, sell: float) -> float:
    b, s = buy * (1 + SLIP), sell * (1 - SLIP)
    return (s * (1 - COMM - TAX) - b * (1 + COMM)) / (b * (1 + COMM))


@dataclass
class Day:
    code: str
    day: date
    a5: np.ndarray  # (73, 5) 시·고·저·종·거래량
    a15: np.ndarray  # (25, 5)
    open: float
    close: float
    prev_close: float
    i: int  # 일봉 인덱스(그날)


G: dict = {}


def to15(a5: np.ndarray) -> np.ndarray:
    out = np.full((N15, 5), np.nan)
    for k in range(N15):
        b = a5[3 * k : 3 * k + 3]
        ok = ~np.isnan(b[:, 0])
        if not ok.any():
            continue
        b = b[ok]
        out[k] = (b[0, 0], b[:, 1].max(), b[:, 2].min(), b[-1, 3], np.nansum(b[:, 4]))
    # 빈 칸은 앞 칸 종가로 채운다(거래 없음)
    for k in range(1, N15):
        if np.isnan(out[k, 0]) and not np.isnan(out[k - 1, 3]):
            c = out[k - 1, 3]
            out[k] = (c, c, c, c, 0.0)
    return out


def init() -> None:
    if G:
        return
    from common import SERVER_LIMITS, load

    market, regs = load()
    G["market"], G["regs"], G["limits"] = market, {r.day: r for r in regs}, SERVER_LIMITS
    cal = market.calendar
    G["prev_day"] = {cal[t]: cal[t - 1] for t in range(1, len(cal))}
    m5 = pickle.load(open(HERE / "m5_clean.pkl", "rb"))
    days: dict[date, dict[str, Day]] = {}
    idx: dict[str, Day] = {}
    for code, dd in m5.items():
        feat = market.stocks.get(code) or market.indexes.get(code)
        if feat is None:
            continue
        for day, a5 in dd.items():
            i = feat.index_of(day)
            if i is None or i == 0:
                continue
            dy = Day(code, day, a5, to15(a5), float(feat.open[i]), float(feat.close[i]), float(feat.close[i - 1]), i)
            if code in market.stocks:
                days.setdefault(day, {})[code] = dy
            else:
                idx[(code, day)] = dy
    G["days"], G["idx"] = dict(sorted(days.items())), idx


def liquid(code: str, i: int) -> bool:
    """전날까지 20일 평균 거래대금이 매수 기준(30억) 이상."""
    v = float(G["market"].stocks[code].f["value20"][i - 1])
    return not np.isnan(v) and v >= G["limits"].min_avg_value


def regime_open(day: date) -> bool:
    """그날 아침 기준 국면(전날 장 마감 국면)이 매수를 허용하나."""
    r = G["regs"].get(G["prev_day"].get(day))
    return bool(r and r.allow_new_buys)


def entry_after(dy: Day, k: int) -> tuple[int, float] | None:
    """15분 칸 k가 끝난 뒤 첫 5분봉(인덱스, 시가)."""
    for j in range(3 * k + 3, len(SLOT5)):
        if not np.isnan(dy.a5[j, 0]):
            return j, float(dy.a5[j, 0])
    return None


def walk_exit(dy: Day, j: int, entry: float, *, stop: float | None = None, target: float | None = None,
              until5: int | None = None, vwap_exit: bool = False) -> tuple[float, str, int]:
    """5분봉 j부터 시간 순서로 손절·목표·VWAP·시간 청산을 본다. 없으면 장 마감 종가. 반환 (가격, 사유, 청산 5분봉)."""
    pv = vol = 0.0
    for t in range(0, len(SLOT5)):
        b = dy.a5[t]
        if np.isnan(b[0]):
            continue
        tp = (b[1] + b[2] + b[3]) / 3
        pv += tp * b[4]
        vol += b[4]
        if t < j:
            continue
        if until5 is not None and t >= until5:
            return float(b[0]), "time", t
        if stop is not None and b[2] <= stop:
            return min(stop, float(b[0])), "stop", t
        if target is not None and b[1] >= target:
            return max(target, float(b[0])), "target", t
        if vwap_exit and vol > 0 and t > j and b[1] >= pv / vol:
            return max(pv / vol, float(b[0])), "vwap", t
    return dy.close, "close", len(SLOT5)


def vwap_upto(dy: Day, j5: int) -> float:
    b = dy.a5[: j5 + 1]
    ok = ~np.isnan(b[:, 0]) & (b[:, 4] > 0)
    if not ok.any():
        return float("nan")
    tp = (b[ok, 1] + b[ok, 2] + b[ok, 3]) / 3
    return float((tp * b[ok, 4]).sum() / b[ok, 4].sum())


def summarize(trades: pd.DataFrame) -> pd.DataFrame:
    rows = {}
    for name, (a, b) in WINDOWS.items():
        x = trades[(trades.day >= a) & (trades.day <= b)]
        if x.empty:
            rows[name] = {"건수": 0}
            continue
        n = len(x)
        sd = x.net.std(ddof=1) if n > 1 else np.nan
        dm = x.groupby("day").net.mean()  # 날짜로 묶은 t: 같은 날 신호가 몰리면 독립이 아니다
        dt = dm.mean() / (dm.std(ddof=1) / np.sqrt(len(dm))) if len(dm) > 2 and dm.std(ddof=1) > 0 else np.nan
        rows[name] = {"건수": n, "거래일": x.day.nunique(), "총 평균": x.gross.mean(), "순 평균": x.net.mean(), "순 중앙": x.net.median(),
                      "승률": (x.net > 0).mean(), "t": x.net.mean() / (sd / np.sqrt(n)) if n > 1 and sd > 0 else np.nan,
                      "일평균 순(동일가중)": dm.mean(), "날짜 t": dt}
    return pd.DataFrame(rows).T


def run(rule, **kw) -> pd.DataFrame:
    """rule(dy, **kw) → [ {k, entry_j, entry, exit, why, ...} ] 를 모든 종목일에 돌린다."""
    init()
    out = []
    for day, stocks in G["days"].items():
        for code, dy in stocks.items():
            if not liquid(code, dy.i):
                continue
            for tr in rule(dy, **kw) or []:
                tr.update(code=code, day=day, gross=tr["exit"] / tr["entry"] - 1, net=net_return(tr["entry"], tr["exit"]),
                          regime=regime_open(day))
                out.append(tr)
    return pd.DataFrame(out)
