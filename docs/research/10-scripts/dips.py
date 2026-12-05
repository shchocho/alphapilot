"""내려가는 구간에 사는 장중 기법들(15분 결정). itest.run(rule, ...)으로 돌린다.

청산 hold: "close"(그날 종가) | "next_open"(다음 날 시가) | "next_close"(다음 날 종가) | ("t", n15)(n칸 뒤 시가)
"""
from __future__ import annotations

import numpy as np

import itest as T

FIRST_K, LAST_K = 1, 21  # 결정 칸: 09:15~10:00 칸 이후 ~ 14:15 칸까지(마지막 결정 14:30)


def _exit(dy, j, entry, hold, stop_pct=None, target_pct=None, vwap=False):
    stop = entry * (1 - stop_pct) if stop_pct else None
    target = entry * (1 + target_pct) if target_pct else None
    if hold == "close":
        return T.walk_exit(dy, j, entry, stop=stop, target=target, vwap_exit=vwap)
    if isinstance(hold, tuple):
        return T.walk_exit(dy, j, entry, stop=stop, target=target, until5=min(len(T.SLOT5), j + 3 * hold[1]), vwap_exit=vwap)
    px, why, t = T.walk_exit(dy, j, entry, stop=stop, target=target, vwap_exit=vwap)
    if why != "close":  # 그날 손절·목표에 걸렸으면 그대로
        return px, why, t
    feat = T.G["market"].stocks[dy.code]
    if dy.i + 1 >= len(feat.close):
        return None
    return (float(feat.open[dy.i + 1]) if hold == "next_open" else float(feat.close[dy.i + 1])), hold, 999


def _trade(dy, k, hold, **ex):
    e = T.entry_after(dy, k)
    if e is None:
        return None
    j, entry = e
    out = _exit(dy, j, entry, hold, **ex)
    if out is None:
        return None
    px, why, t = out
    return {"k": k, "time": T.slot_time(k), "entry": entry, "exit": px, "why": why}


def drop_from_open(dy, *, drop=0.03, confirm=False, hold="close", once=True, **ex):
    """15분봉 종가가 시가 대비 drop 이상 빠지면 산다. confirm: 그 다음 칸이 직전 칸 고가 위에서 끝나야 산다(반전 확인)."""
    a, out = dy.a15, []
    armed = None
    for k in range(FIRST_K, LAST_K + 1):
        c = a[k, 3]
        if np.isnan(c):
            continue
        if armed is None and c <= dy.open * (1 - drop):
            armed = k
            if not confirm:
                tr = _trade(dy, k, hold, **ex)
                return [tr] if tr else []
            continue
        if confirm and armed is not None and k > armed and c > a[k - 1, 1]:
            tr = _trade(dy, k, hold, **ex)
            return [tr] if tr else []
    return out


def drop_from_prev(dy, *, drop=0.05, confirm=False, hold="close", **ex):
    """전날 종가 대비(갭 포함) drop 이상 빠진 15분봉에서 산다."""
    a = dy.a15
    armed = None
    for k in range(0, LAST_K + 1):
        c = a[k, 3]
        if np.isnan(c):
            continue
        if armed is None and c <= dy.prev_close * (1 - drop):
            armed = k
            if not confirm:
                tr = _trade(dy, k, hold, **ex)
                return [tr] if tr else []
            continue
        if confirm and armed is not None and k > armed and c > a[k - 1, 1]:
            tr = _trade(dy, k, hold, **ex)
            return [tr] if tr else []
    return []


def rsi_n(closes: np.ndarray, n: int) -> float:
    d = np.diff(closes)
    if len(d) < n:
        return np.nan
    up, dn = np.clip(d, 0, None), np.clip(-d, 0, None)
    au, ad = up[:n].mean(), dn[:n].mean()
    for x, y in zip(up[n:], dn[n:]):
        au, ad = (au * (n - 1) + x) / n, (ad * (n - 1) + y) / n
    return 100.0 if ad == 0 else 100 - 100 / (1 + au / ad)


def rsi15(dy, *, n=3, th=10.0, min_drop=0.0, hold="close", **ex):
    """15분봉 RSI(n)이 th 아래(전날 마지막 봉들을 앞에 붙여 계산). min_drop: 시가 대비 이만큼은 빠져 있어야 한다."""
    prev = T.G["days_by_code"].get((dy.code, T.G["prev_day"].get(dy.day)))
    head = prev.a15[:, 3][~np.isnan(prev.a15[:, 3])][-12:] if prev is not None else np.array([])
    a = dy.a15
    for k in range(FIRST_K, LAST_K + 1):
        closes = np.concatenate([head, a[: k + 1, 3][~np.isnan(a[: k + 1, 3])]])
        if len(closes) < n + 2:
            continue
        if rsi_n(closes, n) < th and a[k, 3] <= dy.open * (1 - min_drop):
            tr = _trade(dy, k, hold, **ex)
            return [tr] if tr else []
    return []


def below_vwap(dy, *, dist=0.03, hold="close", **ex):
    """15분봉 종가가 그때까지 VWAP보다 dist 이상 아래."""
    a = dy.a15
    for k in range(FIRST_K, LAST_K + 1):
        c = a[k, 3]
        if np.isnan(c):
            continue
        v = T.vwap_upto(dy, 3 * k + 2)
        if v > 0 and c <= v * (1 - dist):
            tr = _trade(dy, k, hold, **ex)
            return [tr] if tr else []
    return []


def capitulation(dy, *, drop=0.03, vol_mult=2.0, hold="close", **ex):
    """시가 대비 drop 이상 빠진 상태에서 15분 거래량이 그날 앞선 칸 평균의 vol_mult배를 넘고, 그 칸이 아래꼬리로 끝나면(종가가 칸 중간 위) 산다."""
    a = dy.a15
    for k in range(2, LAST_K + 1):
        o, h, l, c, v = a[k]
        if np.isnan(c) or c > dy.open * (1 - drop):
            continue
        past = a[1:k, 4]  # 09:00 칸은 동시호가 거래량이 빠져 있어 뺀다
        past = past[past > 0]
        if len(past) == 0 or v < vol_mult * past.mean():
            continue
        if h > l and (c - l) / (h - l) >= 0.5:
            tr = _trade(dy, k, hold, **ex)
            return [tr] if tr else []
    return []


def gap_down(dy, *, gap=0.03, at=0, hold="close", **ex):
    """갭이 −gap 이하면 at번째 15분 칸이 끝난 뒤 산다(at=-1: 시가에 바로)."""
    if dy.open > dy.prev_close * (1 - gap):
        return []
    if at < 0:
        j, entry = 0, dy.open
        px, why, t = T.walk_exit(dy, 0, entry) if hold == "close" else (None, None, None)
        if hold != "close":
            out = _exit(dy, 0, entry, hold, **ex)
            if out is None:
                return []
            px, why, t = out
        return [{"k": -1, "time": "09:00", "entry": entry, "exit": px, "why": why}]
    tr = _trade(dy, at, hold, **ex)
    return [tr] if tr else []


def _index_init():
    if "days_by_code" not in T.G:
        T.G["days_by_code"] = {(c, d): dy for d, s in T.G["days"].items() for c, dy in s.items()}


def _kospi_from_open(day, k) -> float:
    kd = T.G["idx"].get(("KOSPI", day))
    if kd is None or np.isnan(kd.a15[k, 3]):
        return np.nan
    return kd.a15[k, 3] / kd.open - 1


def relative_dip(dy, *, rel=0.03, mkt_floor=None, mkt_turn=False, confirm=False, hold="close", **ex):
    """시가 대비 수익이 코스피보다 rel 이상 나쁘면 산다(종목만의 과한 하락).
    mkt_floor: 코스피가 시가 대비 이보다 더 빠져 있으면 사지 않는다(시장 폭락 날 피하기).
    mkt_turn: 코스피 15분봉 종가가 직전 칸 고가 위에서 끝난 칸에서만 산다(시장 반등 확인)."""
    a = dy.a15
    kd = T.G["idx"].get(("KOSPI", dy.day))
    if kd is None:
        return []
    armed = None
    for k in range(FIRST_K, LAST_K + 1):
        c = a[k, 3]
        m = _kospi_from_open(dy.day, k)
        if np.isnan(c) or np.isnan(m):
            continue
        if mkt_floor is not None and m <= -mkt_floor:
            continue
        cond = (c / dy.open - 1) - m <= -rel
        if mkt_turn and not (kd.a15[k, 3] > kd.a15[k - 1, 1]):
            cond = False
        if armed is None and cond:
            armed = k
            if not confirm:
                tr = _trade(dy, k, hold, **ex)
                return [tr] if tr else []
            continue
        if confirm and armed is not None and k > armed and c > a[k - 1, 1]:
            tr = _trade(dy, k, hold, **ex)
            return [tr] if tr else []
    return []


def dip_on_market_turn(dy, *, drop=0.03, mkt_drop=0.01, hold="close", **ex):
    """종목이 시가 대비 drop 이상 빠져 있고, 코스피가 시가 대비 mkt_drop 이상 빠졌다가 15분봉이 직전 칸 고가 위로 끝난 첫 칸에서 산다."""
    kd = T.G["idx"].get(("KOSPI", dy.day))
    if kd is None:
        return []
    a, was_down = dy.a15, False
    for k in range(FIRST_K, LAST_K + 1):
        kc = kd.a15[k, 3]
        if np.isnan(kc) or np.isnan(a[k, 3]):
            continue
        if kc <= kd.open * (1 - mkt_drop):
            was_down = True
        if was_down and kc > kd.a15[k - 1, 1] and a[k, 3] <= dy.open * (1 - drop):
            tr = _trade(dy, k, hold, **ex)
            return [tr] if tr else []
    return []


def late_dip(dy, *, drop=0.03, at=21, hold="next_open", **ex):
    """at번째 칸(21 = 14:15 칸, 14:30 결정)에 시가 대비 drop 이상 빠져 있으면 산다. 다음 날 청산용."""
    c = dy.a15[at, 3]
    if np.isnan(c) or c > dy.open * (1 - drop):
        return []
    tr = _trade(dy, at, hold, **ex)
    return [tr] if tr else []


def market_dip(dy, *, drop=0.02, hold="close", beta_top=None, **ex):
    """코스피 5분봉이 시가 대비 drop 이상 빠진 첫 15분 칸에서 모든 종목을 산다(바스켓)."""
    kd = T.G["idx"].get(("KOSPI", dy.day))
    if kd is None:
        return []
    for k in range(FIRST_K, LAST_K + 1):
        c = kd.a15[k, 3]
        if not np.isnan(c) and c <= kd.open * (1 - drop):
            tr = _trade(dy, k, hold, **ex)
            return [tr] if tr else []
    return []
