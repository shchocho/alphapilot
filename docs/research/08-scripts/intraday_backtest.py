"""실험 9: 계좌 단위 장중 백테스트. 지금 방식(evening) 대 매시 결정 + 15분 뒤 매수(hourly).

두 방식을 같은 틀에서 돌린다. 다른 것은 '언제 어떻게 사느냐'뿐이다.
- 공통: 3,000만 원, 서버 위험 한도(4종목 등), 국면 관문, 회로차단기, 규칙 위원회. 저녁(장 마감 뒤) 사이클은 엔진의
  prepare_cycle·rules_decisions·finalize_cycle 그대로다(보유 점검·청산 규칙·다음 날 계획).
  손절·목표가는 둘 다 1시간봉으로 시간 순서대로 본다. 산 봉 안에서는 그 봉 종가가 손절가 이하일 때만 손절(엔진의 돌파 진입일 규칙).
  1시간봉이 없는 종목·날은 두 방식 모두 사지 않는다(보유 종목 손절은 일봉으로 본다).
- evening(지금): 저녁 계획 그대로. 시가형은 9시 시가, 돌파형은 그날 1시간봉 고가가 기준가에 닿는 순간 기준가(시가부터 넘으면 시가).
- confirm(절반): 시가형은 evening처럼 9시 시가, 돌파형만 hourly처럼 정각 확인 + 15분 뒤 매수. 장중 재평가는 없다.
- hourly(제안): 저녁 계획 중 돌파형만 남긴다. 10~15시 정각에 지금 가격이 기준가 이상(추격 한도 안)이면 15분 뒤 가격에 산다.
  시가형(VCP 돌파 확인·CANSLIM·모멘텀 버스트)은 매시 정각에 오늘 봉으로 후보를 다시 뽑고(cache_candidates.py),
  엔진과 같은 순위·리스크 게이트·규칙 위원회로 수량을 정해 15분 뒤 가격에 산다. 장중 결정의 국면은 전날 장 마감 국면이고,
  회로차단기는 그 시각의 평가 자산으로 다시 계산한다.
"""
from __future__ import annotations

import json
import pickle
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import hourly_study as hs  # noqa: E402

from app.backtest.metrics import max_drawdown  # noqa: E402
from app.committee.seats import blend  # noqa: E402
from app.core.market_rules import CostModel, round_down_tick, round_up_tick  # noqa: E402
from app.core.models import Decision, Portfolio  # noqa: E402
from app.engine.core import (  # noqa: E402
    Candidate,
    CycleDraft,
    EngineConfig,
    EntryPrefilter,
    _gate_context,
    _Pending,
    finalize_cycle,
    prepare_cycle,
    rules_decisions,
)
from app.engine.sim import GAP_GUARD, _buy, _sell, end_of_day, execute_day  # noqa: E402
from app.risk.breakers import evaluate_breakers  # noqa: E402
from app.risk.exits import check_protective, stop_reason  # noqa: E402
from app.risk.gate import gate_buy  # noqa: E402
from app.techniques.registry import PLAN_PRIORITY  # noqa: E402

COSTS = CostModel()
T0_DAY = date(2024, 8, 26)  # 실험 3과 같은 시작(첫 저녁 사이클), 장중 매매는 다음 날부터


def _trigger(it, day_open: float) -> tuple[int, int, int | None]:
    """(기준가, 손절가, 추격 한도)."""
    if it.entry_type == "vb":
        trig = round_up_tick(day_open + (it.vb_k or 0.5) * (it.vb_range or 0.0))
        return trig, round_down_tick(trig - (it.vb_range or 0.0)), None
    return it.trigger or 0, it.stop or 0, it.chase_limit


def run(mode: str, cfg: EngineConfig, cache: dict | None, initial_cash: int = 30_000_000, t0_day: date = T0_DAY) -> dict:
    market, regs, hb = hs.G["market"], hs.G["regs"], hs.G["hb"]
    cal = market.calendar
    t0, t1 = cal.index(t0_day), len(cal) - 1
    pf = Portfolio(cash=initial_cash, peak_equity=float(initial_cash))
    prefilter = EntryPrefilter(market, cfg.params, cfg.enabled_techniques)
    kospi = market.indexes["KOSPI"]
    history: list[tuple[date, float]] = []
    exits: list[tuple[date, str, float]] = []
    todays: list = []
    last_price: dict[str, float] = {}
    out = {"dates": [], "equity": [], "bench": [], "exposure": [], "fills": [], "buys": []}

    def daily_bar(code, day):
        feat = market.stocks.get(code)
        i = feat.index_of(day) if feat is not None else None
        return feat.bar(i) if i is not None else None

    def sell(pos, raw, day, reason):
        f = _sell(pf, pos, raw, day, reason, COSTS)
        out["fills"].append(f)
        exits.append((day, f.reason, float(f.pnl or 0)))
        return f

    def record_buy(f, day, hour, kind):
        out["fills"].append(f)
        out["buys"].append({"day": day.isoformat(), "hour": hour, "code": f.code, "technique": f.technique, "kind": kind})

    for t in range(t0, t1 + 1):
        day = cal[t]
        next_day = cal[t + 1] if t + 1 < len(cal) else day
        # 1) 장 시작: 시가 매도(청산 규칙·위원회 매도·다음 날 시가 청산 예약)
        sells = [it for it in todays if it.side == "sell"]
        sell_codes = {it.code for it in sells} | {c for c, p in pf.positions.items() if p.exit_on_next_open and p.opened_on < day}
        sbars = {c: b for c in sell_codes if (b := daily_bar(c, day)) is not None}
        res = execute_day(day, pf, sells, sbars, COSTS)
        for f in res.fills:
            out["fills"].append(f)
            exits.append((day, f.reason, float(f.pnl or 0)))
        sold_today = {f.code for f in res.fills}

        # 2) 오늘 살 계획
        buys = [it for it in todays if it.side == "buy" and day_ok(hb, it.code, day)]
        if mode == "hourly":
            buys = [it for it in buys if it.entry_type in ("trigger", "vb")]
        waiting = {it.code: it for it in buys}
        bought_bar: dict[str, int] = {}
        buys_today = 0

        def fill_intent(it, raw, k, hour, kind, stop):
            nonlocal buys_today
            f, _ = _buy(pf, it, raw, day, "entry_" + kind, COSTS, stop)
            if f is not None:
                bought_bar[it.code] = k
                buys_today += 1
                record_buy(f, day, hour, kind)

        # 3) 시간 순서: 9시 봉(k=0) ~ 15시 봉(k=6)
        for k in range(7):
            hour = 9 + k
            for code, it in list(waiting.items()):
                arr = hb[code][day]
                o = float(arr[0, 0])
                if it.entry_type == "open":  # 저녁 계획의 시가형(evening·confirm): 9시 시가
                    if k == 0:
                        limit = it.chase_limit if it.chase_limit is not None else it.est_price * (1 + GAP_GUARD)
                        if not (limit and o > limit):
                            fill_intent(it, o, -1, 9, "open", it.stop or 0)
                        del waiting[code]
                    continue
                trig, stop, chase = _trigger(it, o)
                if trig <= 0:
                    del waiting[code]
                    continue
                if mode == "evening":  # 기준가에 닿는 순간 기준가(시가부터 넘으면 시가)
                    if k == 0 and o >= trig:
                        if not (chase is not None and o > chase):
                            fill_intent(it, o, -1, 9, it.entry_type, stop)
                        del waiting[code]
                    elif float(arr[k, 1]) >= trig:
                        fill_intent(it, float(trig), k, hour, it.entry_type, stop)
                        del waiting[code]
                elif hour >= 10:  # confirm·hourly: 정각 가격이 기준가 이상(추격 한도 안)이면 15분 뒤에 산다
                    px = float(arr[k - 1, 3])
                    if px < trig or (chase is not None and px > chase):
                        continue
                    fill_intent(it, hs.fills(code, day, hour)["f15"], k, hour, it.entry_type, stop)
                    del waiting[code]
            # hourly: 시가형은 매시 정각에 다시 결정한다
            if mode == "hourly" and hour >= 10 and cache is not None and regs[t - 1].allow_new_buys:
                for it, raw in hourly_cycle(t, hour, k, cfg, cache, pf, history, exits, set(waiting), sold_today | set(bought_bar), buys_today):
                    fill_intent(it, raw, k, hour, "open", it.stop or 0)
            # 보호 청산(이 봉 안)
            for code in list(pf.positions):
                pos = pf.positions[code]
                arr = hb.get(code, {}).get(day)
                if arr is None:
                    if k == 0 and (b := daily_bar(code, day)) is not None and code not in bought_bar:
                        hit = check_protective(pos, b.open, b.high, b.low)
                        if hit:
                            sell(pos, hit[1], day, hit[0])
                    continue
                kb = bought_bar.get(code)
                if kb is not None and kb > k:
                    continue
                if kb == k:
                    if float(arr[k, 3]) <= pos.stop:
                        sell(pos, float(arr[k, 3]), day, stop_reason(pos))
                    continue
                hit = check_protective(pos, float(arr[k, 0]), float(arr[k, 1]), float(arr[k, 2]))
                if hit:
                    sell(pos, hit[1], day, hit[0])

        # 4) 장 마감: 추적 손절·보유 일수, 자산 기록, 저녁 사이클
        bars = {c: b for c in pf.positions if (b := daily_bar(c, day)) is not None}
        for c, b in bars.items():
            last_price[c] = b.close
        end_of_day(day, pf, bars)
        equity = pf.equity(last_price)
        pf.peak_equity = max(pf.peak_equity, equity)
        out["dates"].append(day)
        out["equity"].append(equity)
        out["bench"].append(float(kospi.close[t]))
        out["exposure"].append(pf.exposure(last_price))
        draft = prepare_cycle(day, next_day, market, regs[t], pf, cfg, equity_history=history, recent_exits=exits[-10:],
                              prefilter=prefilter, previous_day=cal[t - 1])
        history.append((day, equity))
        if draft.breaker.rebase_peak:
            pf.peak_equity = draft.equity
        entries, holds = rules_decisions(draft)
        todays = finalize_cycle(draft, entries, holds, pf, cfg).intents
    return out


def day_ok(hb: dict, code: str, day: date) -> bool:
    return day in hb.get(code, {})


def hourly_cycle(t, hour, k, cfg, cache, pf, history, exits, pending_codes, exclude, orders_today):
    """매시 정각 결정: 미리 계산한 후보로 엔진과 같은 순위·게이트·위원회를 거쳐 (주문, 15분 뒤 가격)을 돌려준다."""
    market, regs, hb = hs.G["market"], hs.G["regs"], hs.G["hb"]
    day = market.calendar[t]
    regime = regs[t - 1]
    prices = {}
    for code in pf.positions:
        arr = hb.get(code, {}).get(day)
        prices[code] = float(arr[k - 1, 3]) if arr is not None else pf.positions[code].avg_price
    equity = pf.equity(prices)
    breaker = evaluate_breakers(history, day, equity, max(pf.peak_equity, equity), exits[-10:], cfg.limits,
                                previous_trading_day=market.calendar[t - 1], holding=bool(pf.positions))
    if breaker.new_buys_blocked:
        return []
    found = []
    for row in cache.get((t, hour), []):
        code = row["code"]
        if code in pf.positions or code in pending_codes or code in exclude or not day_ok(hb, code, day):
            continue
        primary = next((row["results"][key] for key in PLAN_PRIORITY if key in cfg.enabled_techniques and key in row["results"]), None)
        if primary is None:
            continue
        found.append((0.6 * primary.score + 0.4 * (blend(row["seats"]) + 1.0) * 50.0, code, primary, row))
    if not found:
        return []
    found.sort(key=lambda x: (-x[0], x[1]))
    pending = _Pending(codes=set(pending_codes))
    cands = []
    for rank, code, primary, row in found[: cfg.max_candidates]:
        info = market.info[code]
        ctx = _gate_context(pf, prices, equity, regime, breaker, cfg, row["value20"], pending, orders_today)
        max_qty = {c: gate_buy(Decision(code, info.name, "entry", "BUY", c), primary.plan, info, ctx, cfg.limits).qty
                   for c in ("low", "medium", "high", "very_high")}
        if max(max_qty.values()) < 1:
            continue
        cands.append(Candidate(info, f"{day:%y%m%d}{hour}-{code}", rank, row["close"], row["results"], primary, row["seats"],
                               primary.plan, max_qty, row["value20"], None))
    draft = CycleDraft(day=day, next_day=day, regime=regime, breaker=breaker, equity=equity, prices=prices, candidates=cands,
                       holdings=[], ranked_out=[], precheck_blocked=[])
    entries, _ = rules_decisions(draft)
    cycle = finalize_cycle(draft, entries, {}, pf, cfg, pending_codes=frozenset(pending_codes), orders_today=orders_today)
    picks = []
    for it in cycle.intents:
        if it.side != "buy":
            continue
        raw = hs.fills(it.code, day, hour)["f15"]
        if it.chase_limit is not None and raw > it.chase_limit:
            continue
        picks.append((it, raw))
    return picks


WINDOWS = {
    "전체(24.08~26.12)": (date(2024, 8, 26), date(2026, 12, 4)),
    "2025년": (date(2025, 1, 1), date(2025, 12, 31)),
    "26년 1~9월": (date(2026, 1, 1), date(2026, 9, 30)),
    "폭락기(26.10~12)": (date(2026, 10, 1), date(2026, 12, 4)),
}


def window(res: dict, d0: date, d1: date) -> dict:
    ix = [k for k, d in enumerate(res["dates"]) if d0 <= d <= d1]
    eq = [res["equity"][k] for k in ix]
    bm = [res["bench"][k] for k in ix]
    sells = [f for f in res["fills"] if f.side == "sell" and d0 <= f.day <= d1]
    buys = [f for f in res["fills"] if f.side == "buy" and d0 <= f.day <= d1]
    gw = sum(f.pnl for f in sells if (f.pnl or 0) > 0)
    gl = -sum(f.pnl for f in sells if (f.pnl or 0) < 0)
    return {"ret": eq[-1] / eq[0] - 1, "kospi": bm[-1] / bm[0] - 1, "mdd": max_drawdown([res["dates"][k] for k in ix], eq)["pct"],
            "buys": len(buys), "buy_days": len({f.day for f in buys}), "days": len(ix),
            "win": sum(1 for f in sells if (f.pnl or 0) > 0) / len(sells) if sells else float("nan"),
            "pf": gw / gl if gl > 0 else float("nan"), "exposure": sum(res["exposure"][k] for k in ix) / len(ix)}


CONFIGS = {"서버설정(3기법)": ("vcp", "turtle", "volatility_breakout"), "VCP+터틀": ("vcp", "turtle"),
           "5기법 전체": ("vcp", "canslim_daily", "momentum_burst", "turtle", "volatility_breakout")}
STARTS = (date(2024, 8, 26), date(2024, 12, 2), date(2025, 4, 1), date(2025, 8, 1))  # 시작일 바꿔 보기(robust)


def _cfg(label: str) -> EngineConfig:
    from common import SERVER_LIMITS  # 06-scripts/common.py와 같은 서버 위험 한도
    return EngineConfig(limits=SERVER_LIMITS, costs=COSTS, enabled_techniques=CONFIGS[label], max_candidates=8)


def _load_cache() -> dict | None:
    p = HERE / "candidates_hourly.pkl"
    return pickle.load(open(p, "rb")) if p.exists() else None


def _robust_init() -> None:
    hs.init()
    hs.G["cache"] = _load_cache()


def _robust_one(job: tuple[date, str, str]) -> dict:
    start, label, mode = job
    d0 = next(d for d in hs.G["market"].calendar if d >= start)
    res = run(mode, _cfg(label), hs.G["cache"], t0_day=d0)
    return {"start": d0.isoformat(), "config": label, "mode": mode, **window(res, d0, res["dates"][-1])}


def robust() -> None:
    """시작일을 바꿔도 방식 간 차이가 남는지(거래 수가 적어 경로 운을 본다)."""
    import multiprocessing as mp
    jobs = [(s, label, mode) for s in STARTS for label in ("서버설정(3기법)", "5기법 전체") for mode in ("evening", "confirm", "hourly")]
    with mp.Pool(4, initializer=_robust_init) as pool:
        rows = pool.map(_robust_one, jobs, chunksize=1)
    for r in rows:
        print(f"{r['start']} {r['config']:12s} {r['mode']:8s} 수익 {r['ret']:+7.1%} 코스피 {r['kospi']:+7.1%} MDD {r['mdd']:+6.1%} "
              f"매수 {r['buys']:4d}건/{r['buy_days']:3d}일(거래일 {r['days']}) 승률 {r['win']:.0%} PF {r['pf']:.2f}", flush=True)
    (HERE / "intraday_robust.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")


def main() -> None:
    if sys.argv[1:] == ["robust"]:
        robust()
        return
    hs.init()
    cache = _load_cache()
    only = sys.argv[1:] or ["evening", "confirm", "hourly"]
    rows, buys = [], []
    for label in CONFIGS:
        for mode in only:
            res = run(mode, _cfg(label), cache)
            for b in res["buys"]:
                buys.append({"config": label, "mode": mode, **b})
            for wname, (d0, d1) in WINDOWS.items():
                w = window(res, d0, d1)
                rows.append({"config": label, "mode": mode, "window": wname, **w})
                print(f"{label:12s} {mode:8s} {wname:16s} 수익 {w['ret']:+7.1%} 코스피 {w['kospi']:+7.1%} MDD {w['mdd']:+6.1%} "
                      f"매수 {w['buys']:4d}건/{w['buy_days']:3d}일(거래일 {w['days']}) 승률 {w['win']:.0%} PF {w['pf']:.2f} 평균노출 {w['exposure']:.0%}",
                      flush=True)
    tag = "_".join(only)
    (HERE / f"intraday_portfolio_{tag}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / f"intraday_buys_{tag}.json").write_text(json.dumps(buys, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
