"""조사 보고서 1·2위 기법과 기준선(5분봉 결정).

- 기준선: 모든 종목 09:05 시가 매수 → 종가(또는 다음 날 시가) 매도.
- 투매 반전(Zawadowski·Andor·Kertész 2006을 옮김): 최근 1~12개 5분봉(≤60분) 하락이 −drop 이상이고,
  지난 20거래일 그 종목의 같은 길이 평균 절대 수익의 mult배 이상이면 이벤트. 09:05~14:20만, 종목당 하루 첫 이벤트.
- 갭 하락 확인 반등: −5% < 갭 ≤ −1.5%, 09:30~11:00 사이 15분봉 종가가 그날 VWAP과 시가 위로 올라오면 산다.
"""
from __future__ import annotations

from datetime import date

import numpy as np

import itest as T

LAST_EVENT5 = T.SLOT5.index("14:20")


def _absmove_table() -> None:
    """종목·날짜별 '지난 20거래일 w봉 평균 절대 수익'(w=1..12). 그날은 쓰지 않는다."""
    if "absmove" in T.G:
        return
    per: dict[str, list[tuple[date, np.ndarray]]] = {}
    for day, stocks in T.G["days"].items():
        for code, dy in stocks.items():
            c = dy.a5[:, 3]
            m = np.full(12, np.nan)
            for w in range(1, 13):
                r = c[1 + w :] / c[1:-w] - 1  # 09:00 봉(동시호가 포함)은 뺀다
                r = r[~np.isnan(r)]
                if len(r):
                    m[w - 1] = np.abs(r).mean()
            per.setdefault(code, []).append((day, m))
    table = {}
    for code, xs in per.items():
        for n, (day, _) in enumerate(xs):
            past = [m for _, m in xs[max(0, n - 20) : n]]
            if len(past) >= 10:
                table[(code, day)] = np.nanmean(np.vstack(past), axis=0)
    T.G["absmove"] = table


def baseline(dy, *, at="09:05", hold="close"):
    j = T.SLOT5.index(at)
    if np.isnan(dy.a5[j, 0]):
        return []
    entry = float(dy.a5[j, 0])
    if hold == "close":
        return [{"k": j, "time": at, "entry": entry, "exit": dy.close, "why": "close"}]
    feat = T.G["market"].stocks[dy.code]
    if dy.i + 1 >= len(feat.close):
        return []
    return [{"k": j, "time": at, "entry": entry, "exit": float(feat.open[dy.i + 1]), "why": hold}]


def capitulation(dy, *, drop=0.04, mult=8.0, rel=None, confirm=False, exit_after=12, target_frac=None, stop_atr=None,
                 hold="time"):
    """hold: "time"(exit_after봉 뒤 시가) | "close" | "next_open". target_frac: 하락폭의 이 비율 되돌림 목표.
    rel: 코스피 같은 창 수익을 빼고 판정(종목만의 투매). confirm: 직전 봉 저가를 깨지 않은 첫 양봉 다음 시가에 산다."""
    _absmove_table()
    am = T.G["absmove"].get((dy.code, dy.day))
    if am is None:
        return []
    kd = T.G["idx"].get(("KOSPI", dy.day)) if rel is not None else None
    c, a = dy.a5[:, 3], dy.a5
    for t in range(2, LAST_EVENT5 + 1):
        if np.isnan(c[t]):
            continue
        hit = None
        for w in range(1, 13):
            if t - w < 1 or np.isnan(c[t - w]):
                continue
            r = c[t] / c[t - w] - 1
            if kd is not None:
                if np.isnan(kd.a5[t, 3]) or np.isnan(kd.a5[t - w, 3]):
                    continue
                r -= kd.a5[t, 3] / kd.a5[t - w, 3] - 1
            if r <= -drop and -r >= mult * am[w - 1]:
                hit = (w, r, float(np.nanmax(a[t - w : t + 1, 1])))
                break
        if hit is None:
            continue
        w, r, peak = hit
        j = t + 1
        if confirm:
            j = None
            for u in range(t + 1, min(t + 13, len(T.SLOT5) - 1)):
                if not np.isnan(a[u, 3]) and a[u, 3] > a[u, 0] and a[u, 2] >= a[u - 1, 2]:
                    j = u + 1
                    break
            if j is None:
                return []
        while j < len(T.SLOT5) and np.isnan(a[j, 0]):
            j += 1
        if j >= len(T.SLOT5):
            return []
        entry = float(a[j, 0])
        low = float(np.nanmin(a[t - w : j, 2]))
        target = entry + target_frac * (peak - low) if target_frac else None
        stop = None
        if stop_atr:
            atr5 = np.nanmean(a[1:t + 1, 1] - a[1:t + 1, 2])
            stop = low - stop_atr * atr5
        if hold == "next_open":
            px, why, _ = T.walk_exit(dy, j, entry, stop=stop, target=target)
            if why == "close":
                feat = T.G["market"].stocks[dy.code]
                if dy.i + 1 >= len(feat.close):
                    return []
                px, why = float(feat.open[dy.i + 1]), "next_open"
        else:
            until = j + exit_after if hold == "time" else None
            px, why, _ = T.walk_exit(dy, j, entry, stop=stop, target=target, until5=until)
        return [{"k": t, "time": T.SLOT5[t], "entry": entry, "exit": px, "why": why, "w": w, "drop": r}]
    return []


def gap_confirm(dy, *, lo=-0.05, hi=-0.015, start="09:30", end="11:00", hold="close", target="half", stop_pct=0.015):
    gap = dy.open / dy.prev_close - 1
    if not (lo < gap <= hi):
        return []
    k0, k1 = T.SLOT5.index(start) // 3, T.SLOT5.index(end) // 3
    a = dy.a15
    for k in range(k0 - 1, k1):  # 칸 k가 끝난 시각이 start~end
        c = a[k, 3]
        if np.isnan(c):
            continue
        v = T.vwap_upto(dy, 3 * k + 2)
        if c > dy.open and v > 0 and c > v:
            e = T.entry_after(dy, k)
            if e is None:
                return []
            j, entry = e
            tgt = None
            if target == "half":
                tgt = max(entry * 1.003, dy.open + 0.5 * (dy.prev_close - dy.open))
            elif target == "prev":
                tgt = dy.prev_close
            stop = min(float(np.nanmin(dy.a5[: j, 2])), entry * (1 - stop_pct)) if stop_pct else None
            px, why, _ = T.walk_exit(dy, j, entry, stop=stop, target=tgt)
            if hold == "next_open" and why == "close":
                feat = T.G["market"].stocks[dy.code]
                if dy.i + 1 >= len(feat.close):
                    return []
                px, why = float(feat.open[dy.i + 1]), "next_open"
            return [{"k": k, "time": T.slot_time(k), "entry": entry, "exit": px, "why": why, "gap": gap}]
    return []
