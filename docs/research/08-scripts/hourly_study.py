"""실험 8: 매시 정각에 결정하고 15분 뒤에 사면 어땠나 (제안 방식), 기법별 신호 성적.

지금 방식(전날 장 마감 뒤 결정 → 다음 날 시가·돌파 매수)은 실험 2의 trades.csv와 비교한다.

- 결정 시각: 10·11·12·13·14·15시. 그 시각까지 끝난 1시간봉으로 오늘 봉(시가·고가·저가·현재가·예상 거래량)을 만든다.
- 종가 확인형(VCP 돌파 확인·CANSLIM·모멘텀 버스트): 오늘 봉을 넣어 기법을 다시 평가한다. 통과하면 산다.
- 돌파 대기형(터틀·VCP 돌파 전·변동성 돌파): 전날 장 마감 계획의 기준가를 현재가가 넘었으면 산다(추격 한도 안).
- 체결: 15분 뒤 가격. 1시간봉 안의 15분 지점은 시가·종가 사이 직선 보간(시가~종가를 아는 브라운 다리의 기댓값),
  마지막 15시 봉(15:00~15:30)은 절반 지점. 비교로 '바로(+0분)'와 '1시간 뒤(+60분)' 체결도 같이 잰다.
- 산 뒤: 그날 남은 1시간봉으로 손절·목표가를 보고, 다음 날부터는 엔진과 같은 일봉 규칙(sim.execute_day·end_of_day·exit_signals).
결과: trades_hourly.csv
"""
from __future__ import annotations

import csv
import math
import multiprocessing as mp
import pickle
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
BT = HERE.parent / "06-scripts"
sys.path.insert(0, str(BT))

from common import load  # noqa: E402  (06-scripts/bars.csv: 서버 일봉)

from app.core.market_rules import CostModel, round_down_tick, round_up_tick  # noqa: E402
from app.core.models import Intent, Portfolio  # noqa: E402
from app.data.provider import clean_bars  # noqa: E402
from app.engine.core import exit_signals  # noqa: E402
from app.engine.sim import _buy, _sell, end_of_day, execute_day  # noqa: E402
from app.indicators.features import build_market  # noqa: E402
from app.techniques import momentum, registry, trend  # noqa: E402
from app.techniques.params import DEFAULT_PARAMS as P  # noqa: E402

HOURS = (10, 11, 12, 13, 14, 15)
WINDOW = 320  # 특징 계산에 쓰는 일봉 수(252일 고저·200일선에 충분)
MIN_VALUE20 = 3_000_000_000
MAX_DAYS = 60
COSTS = CostModel()
START, END = date(2024, 8, 27), date(2026, 12, 4)
OPEN_TYPES = (trend.VCP_KEY, momentum.CANSLIM_KEY, momentum.BURST_KEY)
TRIGGER_TYPES = (momentum.TURTLE_KEY, trend.VCP_KEY, momentum.VOLBREAK_KEY)
FILLS = ("f0", "f15", "f60")

G: dict = {}


def volume_share(hb: dict) -> dict[int, float]:
    """h시까지 끝난 봉의 누적 거래량이 야후 9~14시 합에서 차지하는 비율(중앙값)."""
    cum = [arr[:6, 4].cumsum() / arr[:6, 4].sum() for code, days in hb.items() if code not in ("KOSPI", "KOSDAQ")
           for arr in days.values() if arr[:6, 4].sum() > 0]
    med = np.median(np.array(cum), axis=0)  # 야후 9~14시 합 대비 누적 비율
    return {h: float(med[h - 10]) for h in HOURS}


def init() -> None:
    market, regs = load()
    G["market"], G["regs"] = market, regs
    G["hb"], G["vf"] = pickle.load(open(HERE / "hourly_clean.pkl", "rb"))  # prep_hourly.py
    G["share"] = volume_share(G["hb"])
    raw = pd.read_csv(BT / "bars.csv", dtype={"code": str})
    raw["date"] = pd.to_datetime(raw["date"])
    G["daily"] = {c: clean_bars(g.drop(columns="code").set_index("date")) for c, g in raw.groupby("code")}


def day_bars(code: str, day: date):
    return G["hb"].get(code, {}).get(day)


def partial_row(code: str, day: date, h: int) -> dict | None:
    """h시까지 끝난 1시간봉으로 만든 오늘 봉(거래량은 하루 예상치). 없으면 None."""
    arr = day_bars(code, day)
    if arr is None:
        return None
    done = arr[: h - 9]
    vol = float(done[:, 4].sum()) / max(G["share"][h], 1e-6) * G["vf"][code][day]  # 하루 예상 거래량(서버 단위)
    return {"open": float(arr[0, 0]), "high": float(done[:, 1].max()), "low": float(done[:, 2].min()),
            "close": float(done[-1, 3]), "volume": int(vol)}


def partial_market(day: date, h: int):
    ts = pd.Timestamp(day)
    bars, idx = {}, {}
    for code, frame in G["daily"].items():
        if ts not in frame.index:
            continue
        row = partial_row(code, day, h)
        if row is None:
            continue
        k = frame.index.get_loc(ts)
        past = frame.iloc[max(0, k - WINDOW) : k]
        cur = pd.DataFrame([row], index=pd.DatetimeIndex([ts]))
        (idx if code in ("KOSPI", "KOSDAQ") else bars)[code] = pd.concat([past, cur]).astype(past.dtypes.to_dict())
    if "KOSPI" not in idx:
        return None
    info = G["market"].info
    return build_market(bars, idx, {c: info[c] for c in bars if c in info})


def price_at(code: str, day: date, h: int) -> float | None:
    """h시 정각 가격 = h-1시 봉의 종가."""
    arr = day_bars(code, day)
    return None if arr is None else float(arr[h - 10, 3])


def fills(code: str, day: date, h: int) -> dict[str, float] | None:
    """f0: 바로, f15: 15분 뒤(봉 안 직선 보간, 15시 봉은 30분짜리라 절반 지점), f60: 그 봉 종가."""
    arr = day_bars(code, day)
    if arr is None:
        return None
    o, hi, lo, c = (float(v) for v in arr[h - 9, :4])
    frac = 0.5 if h == 15 else 0.25
    return {"f0": o, "f15": min(max(o + frac * (c - o), lo), hi), "f60": c}


def day_signals(t: int) -> list[dict]:
    """t번째 거래일(오늘)의 시간별 신호. 같은 종목·기법은 그날 첫 시각만."""
    market = G["market"]
    cal = market.calendar
    day, prev = cal[t], t - 1
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    liquid = []
    for code, feat in market.stocks.items():
        i = feat.index_of(cal[prev])
        if i is None:
            continue
        v20 = float(feat.f["value20"][i])
        if not math.isnan(v20) and v20 >= MIN_VALUE20:
            liquid.append((code, i))
    # 전날 장 마감 계획(돌파 대기형)
    waiting = []
    for code, i in liquid:
        res = registry.evaluate_all(market, code, i, P)
        for key in TRIGGER_TYPES:
            r = res[key]
            if r.passed and r.plan is not None and r.plan.entry_type in ("trigger", "vb"):
                waiting.append((code, key, r.plan))
    for h in HOURS:
        pm = partial_market(day, h)
        if pm is not None:
            for code, _ in liquid:
                feat = pm.stocks.get(code)
                j = feat.index_of(day) if feat is not None else None
                if j is None:
                    continue
                tt = trend.trend_template(pm, code, j, P.trend)
                evals = {
                    trend.VCP_KEY: trend.vcp(pm, code, j, P.vcp, tt),
                    momentum.CANSLIM_KEY: momentum.canslim_daily(pm, code, j, P.canslim),
                    momentum.BURST_KEY: momentum.momentum_burst(pm, code, j, P.burst),
                }
                for key, r in evals.items():
                    if (code, key) in seen or not (r.passed and r.plan is not None and r.plan.entry_type == "open"):
                        continue
                    seen.add((code, key))
                    out.append(_row(t, h, code, key, r.plan, "open", r.plan.stop))
        for code, key, plan in waiting:
            if (code, key) in seen:
                continue
            px = price_at(code, day, h)
            if px is None:
                continue
            if plan.entry_type == "vb":
                d_open = float(market.stocks[code].open[market.stocks[code].index_of(day)])
                trigger = round_up_tick(d_open + (plan.vb_k or 0.5) * (plan.vb_range or 0.0))
                stop, chase = round_down_tick(trigger - (plan.vb_range or 0.0)), None
            else:
                trigger, stop, chase = plan.trigger or 0, plan.stop, plan.chase_limit
            if trigger <= 0 or px < trigger or (chase is not None and px > chase):
                continue
            seen.add((code, key))
            out.append(_row(t, h, code, key, plan, plan.entry_type, stop))
    return out


def _row(t: int, h: int, code: str, key: str, plan, kind: str, stop: float) -> dict:
    return {"t": t, "h": h, "code": code, "technique": key, "kind": kind, "stop": float(stop), "plan": plan,
            "allow": int(G["regs"][t - 1].allow_new_buys)}


def follow(sig: dict, which: str) -> dict | None:
    """신호를 which 체결가로 사서 엔진 규칙대로 들고 간다."""
    market = G["market"]
    cal = market.calendar
    t, h, code, plan = sig["t"], sig["h"], sig["code"], sig["plan"]
    day = cal[t]
    feat, info = market.stocks[code], market.info[code]
    fl = fills(code, day, h)
    if fl is None:
        return None
    pf = Portfolio(cash=10**12, peak_equity=10**12)
    intent = Intent(
        id="x", chain_id="x", created_on=day, trade_date=day, code=code, name=info.name, side="buy", qty=100,
        entry_type="open", technique=sig["technique"], est_price=fl[which], stop=int(sig["stop"]), target=plan.target,
        trail_mult=plan.trail_mult, exit_on_next_open=plan.exit_on_next_open, max_hold_days=plan.max_hold_days,
        exit_rule=plan.exit_rule, sector=info.sector,
    )
    fill, _ = _buy(pf, intent, fl[which], day, "entry_hourly", COSTS, int(sig["stop"]))
    if fill is None:
        return None
    pos = pf.positions[code]
    arr = day_bars(code, day)
    # 체결 봉의 나머지 구간은 순서를 모르므로 그 봉 종가가 손절가 이하일 때만 손절로 본다(엔진의 돌파 진입일 규칙과 같다)
    if which != "f60" and float(arr[h - 9, 3]) <= pos.stop:
        s = _sell(pf, pos, float(arr[h - 9, 3]), day, "stop", COSTS)
        return {"ret": s.pnl_pct, "reason": "stop", "hold": 0}
    for b in arr[h - 8 :]:
        if float(b[2]) <= pos.stop:
            s = _sell(pf, pos, float(pos.stop), day, "stop", COSTS)
            return {"ret": s.pnl_pct, "reason": "stop", "hold": 0}
        if pos.target is not None and float(b[1]) >= pos.target:
            s = _sell(pf, pos, float(pos.target), day, "target", COSTS)
            return {"ret": s.pnl_pct, "reason": "target", "hold": 0}
    i = feat.index_of(day)
    end_of_day(day, pf, {code: feat.bar(i)})
    intents = []
    if exit_signals(pos, feat, i) and t + 1 < len(cal):
        intents = [Intent(id="s", chain_id="x", created_on=day, trade_date=cal[t + 1], code=code, name=info.name,
                          side="sell", qty=pos.qty, source="rule_exit")]
    for s_ in range(t + 1, min(len(cal), t + 1 + MAX_DAYS)):
        d = cal[s_]
        i = feat.index_of(d)
        bars = {code: feat.bar(i)} if i is not None else {}
        res = execute_day(d, pf, intents, bars, COSTS)
        end_of_day(d, pf, bars)
        for f in res.fills:
            if f.side == "sell":
                return {"ret": f.pnl_pct, "reason": f.reason, "hold": f.hold_days}
        intents = []
        p = pf.positions.get(code)
        if p is not None and i is not None and exit_signals(p, feat, i) and s_ + 1 < len(cal):
            intents = [Intent(id="s", chain_id="x", created_on=d, trade_date=cal[s_ + 1], code=code, name=info.name,
                              side="sell", qty=p.qty, source="rule_exit")]
    p = pf.positions.get(code)
    if p is None:
        return None
    last = float(feat.close[feat.last_index_on_or_before(cal[min(len(cal) - 1, t + MAX_DAYS)])])
    ret = (last * (1 - COSTS.sell_tax_rate - COSTS.slippage_rate)) / p.avg_price - 1
    return {"ret": ret, "reason": "open", "hold": p.days_held}


def work(t: int) -> list[dict]:
    rows = []
    cal = G["market"].calendar
    for sig in day_signals(t):
        row = {"day": cal[sig["t"]].isoformat(), "hour": sig["h"], "code": sig["code"], "technique": sig["technique"],
               "kind": sig["kind"], "allow": sig["allow"]}
        for which in FILLS:
            r = follow(sig, which)
            row[f"{which}_ret"] = round(r["ret"], 5) if r else ""
            row[f"{which}_reason"] = r["reason"] if r else ""
            row[f"{which}_hold"] = r["hold"] if r else ""
        rows.append(row)
    return rows


def main() -> None:
    init()
    cal = G["market"].calendar
    days = [t for t, d in enumerate(cal) if START <= d <= END]
    print("거래일", len(days), "예상 거래량 비율", {h: round(v, 3) for h, v in G["share"].items()}, flush=True)
    rows: list[dict] = []
    with mp.Pool(4, initializer=init) as pool:
        for n, part in enumerate(pool.imap_unordered(work, days, chunksize=4), 1):
            rows.extend(part)
            if n % 50 == 0:
                print(n, "/", len(days), "일, 신호", len(rows), flush=True)
    rows.sort(key=lambda r: (r["day"], r["hour"], r["code"], r["technique"]))
    with open(HERE / "trades_hourly.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print("완료, 신호", len(rows), flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1:  # 빠른 확인: python hourly_study.py 2025-03-04
        init()
        cal = G["market"].calendar
        t = cal.index(date.fromisoformat(sys.argv[1]))
        for r in work(t):
            print(r)
    else:
        main()
