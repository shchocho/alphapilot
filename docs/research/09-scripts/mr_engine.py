"""과매도 반등(평균 회귀) 기법을 엔진에 임시로 끼워 계좌 단위로 돌린다. 저장소 코드는 바꾸지 않고 실행 중에만 덮어쓴다.

끼우는 곳:
- registry.evaluate_all / best_plan: 반등 기법 결과(key "mr")를 더하고, 국면이 막은 날에는 반등 기법만 후보로 낸다.
- EntryPrefilter._mask: 반등 신호가 난 (종목, 날짜)도 통과시킨다.
- rules_committee.decide_entry: 반등 기법은 좌석 투표·국면 거부권을 건너뛰고 '보통' 확신으로 산다.
- gate_buy: 반등 주문만 국면 관문을 건너뛴다. 노출 상한은 VARIANT["cap"]으로 정한다. 나머지 한도·회로차단기는 그대로.
- exit_signals: 반등 포지션의 청산 규칙(5일선 회복 등).
- rules_decisions: 반등 포지션은 좌석 점검으로 팔지 않는다(기법의 청산 규칙·손절·보유일 한도로만 판다).
"""
from __future__ import annotations

import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))  # 저장소의 backend
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "06-scripts"))  # common.py와 bars.csv(서버 일봉)

import numpy as np

import app.backtest.runner as runner
import app.engine.core as core
from app.backtest.metrics import max_drawdown
from app.committee import rules_committee
from app.core.market_rules import CostModel, round_up_tick
from app.core.models import Decision, EntryPlan, TechniqueResult
from app.techniques import registry
from app.indicators import core as ind
from app.core.market_rules import round_down_tick
from common import SERVER_LIMITS, load  # 06-scripts/bars.csv(서버 일봉 사본)

MR_KEY, MR_NAME = "mr", "과매도 반등"
SERVER_TECH = ("vcp", "turtle", "volatility_breakout")
VARIANT: dict | None = None  # None이면 반등 기법 없음(기준선)
BLOCKED: set[date] = set()  # 국면이 신규 매수를 막은 날
VOLGATE: set[date] = set()  # 코스피 변동성이 높았다가 가라앉기 시작한 날(VKOSPI 대신 실현 변동성으로 근사)
XS: dict[date, dict[str, np.ndarray]] = {}  # 날짜별 유동성 종목 단면(5일 수익률·ATR%)
_Q: dict = {}

_orig = {
    "evaluate_all": registry.evaluate_all, "best_plan": registry.best_plan, "mask": core.EntryPrefilter._mask,
    "decide_entry": rules_committee.decide_entry, "gate_buy": core.gate_buy, "exit_signals": core.exit_signals,
    "rules_decisions": runner.rules_decisions, "execute_day": runner.execute_day,
}


def _roll(x: np.ndarray, n: int, fn) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        w = np.lib.stride_tricks.sliding_window_view(x, n)
        out[n - 1:] = fn(w, axis=1)
    return out


def add_features(market) -> None:
    """반등 기법에 필요한 지표를 종목별로 더한다."""
    for feat in market.stocks.values():
        c, h, l = feat.close.astype(float), feat.high.astype(float), feat.low.astype(float)
        f = feat.f
        f["sma5"] = _roll(c, 5, np.mean)
        f["std20"] = _roll(c, 20, np.std)
        rng = h - l
        with np.errstate(invalid="ignore", divide="ignore"):
            f["ibs"] = np.where(rng > 0, (c - l) / rng, 0.5)
        f["cmin7"] = _roll(c, 7, np.min)  # 오늘 포함 7일 최저 종가
        f["cmax7"] = _roll(c, 7, np.max)
        r = f["rsi2"]
        f["crsi2"] = r + np.concatenate([[np.nan], r[:-1]])  # 2일 누적 RSI(2)
        f["rsi3"] = ind.rsi(c, 3)
        # ConnorsRSI(3,2,100) = (RSI(종가,3) + RSI(연속 상승·하락 일수,2) + 1일 수익률의 100일 백분위) / 3
        d = np.sign(np.diff(c, prepend=np.nan))
        streak = np.zeros(len(c))
        for k in range(1, len(c)):
            streak[k] = (streak[k - 1] + 1 if streak[k - 1] > 0 else 1) if d[k] > 0 else (streak[k - 1] - 1 if streak[k - 1] < 0 else -1) if d[k] < 0 else 0
        r1 = f["ret1"]
        prank = np.full(len(c), np.nan)
        for k in range(100, len(c)):
            w = r1[k - 100:k]
            prank[k] = 100.0 * np.mean(w < r1[k])
        f["crsi"] = (f["rsi3"] + ind.rsi(streak, 2) + prank) / 3
        f["ret5"] = ind.pct_change(c, 5)
        f["atrp"] = f["atr20"] / c
        # 직전 20일 저가가 며칠 전이었나(터틀 수프: 4일 이상 전이어야 한다)
        age = np.full(len(c), np.nan)
        if len(l) > 21:
            w = np.lib.stride_tricks.sliding_window_view(l, 20)[:-1]  # i-20..i-1
            age[20:] = 20 - np.argmin(w, axis=1)
        f["lo20_age"] = age


def build_cross_section(market) -> None:
    rows: dict[date, dict[str, list]] = {}
    for feat in market.stocks.values():
        f = feat.f
        for i in range(len(feat)):
            if not (f["value20"][i] >= SERVER_LIMITS.min_avg_value):
                continue
            d = rows.setdefault(feat.day(i), {"ret5": [], "atrp": []})
            d["ret5"].append(f["ret5"][i]); d["atrp"].append(f["atrp"][i])
    for d, x in rows.items():
        XS[d] = {k: np.array([y for y in v if not np.isnan(y)]) for k, v in x.items()}
    k = market.indexes["KOSPI"]
    r = k.f["ret1"]
    rv20 = _roll(r, 20, np.std); rv5 = _roll(r, 5, np.std)
    for t in range(272, len(r)):
        past = rv20[t - 252:t]
        if np.mean(past < rv20[t]) >= 0.8 and rv5[t] < rv20[t]:
            VOLGATE.add(k.day(t))


def _xs_q(day: date, key: str, q: float) -> float:
    if (day, key, q) not in _Q:
        a = XS.get(day, {}).get(key)
        _Q[(day, key, q)] = float(np.quantile(a, q)) if a is not None and len(a) >= 20 else np.nan
    return _Q[(day, key, q)]


# ---- 신호: (통과, 점수 0~100) ----
def signal(feat, i: int, v: dict) -> tuple[bool, float]:
    f, c = feat.f, float(feat.close[i])
    kind, th = v["signal"], v["th"]
    val = {
        "rsi2": lambda: float(f["rsi2"][i]),
        "crsi2": lambda: float(f["crsi2"][i]),
        "ibs": lambda: float(f["ibs"][i]),
        "disparity": lambda: c / float(f["sma20"][i]),
        "bb": lambda: (c - float(f["sma20"][i])) / float(f["std20"][i]) if f["std20"][i] > 0 else np.nan,
        "double7": lambda: c - float(f["cmin7"][i]),  # 0이면 7일 최저 종가
        "rev5": lambda: float(f["ret5"][i]),
        "crsi": lambda: float(f["crsi"][i]),
        "rsi3": lambda: float(f["rsi3"][i]),
        "soup": lambda: float(feat.low[i]) - float(f["lo20"][i]),  # 음수면 20일 신저가
    }[kind]()
    if np.isnan(val):
        return False, 0.0
    if kind == "double7":
        ok = val <= 0 and float(f["rsi2"][i]) < v.get("rsi_cap", 101)
        return ok, 100 - float(f["rsi2"][i])
    if v.get("volgate") and feat.day(i) not in VOLGATE:
        return False, 0.0
    if kind == "rev5":
        cut = _xs_q(feat.day(i), "ret5", th)
        return (not np.isnan(cut) and val <= cut), min(100.0, max(0.0, -val * 500))
    if kind == "soup":
        ok = val < 0 and float(f["lo20_age"][i]) >= 4
        return ok, min(100.0, 100 - float(f["rsi2"][i]))
    ok = val < th
    if kind == "crsi":
        prev = float(feat.close[i - 1])
        ok = ok and float(feat.low[i]) <= prev * (1 - v.get("drop", 0.02)) and float(f["ibs"][i]) <= 0.25
    if kind == "rsi3":
        med = _xs_q(feat.day(i), "atrp", 0.5)
        ok = ok and not np.isnan(med) and float(f["atrp"][i]) >= med
    if v.get("trend200") and not (c > float(f["sma200"][i])):
        ok = False
    if v.get("down1") and not (float(f["ret1"][i]) < 0):
        ok = False
    depth = {"crsi": 100 - val, "rsi3": 100 - val, "rsi2": 100 - val, "crsi2": 100 - val / 2, "ibs": 100 * (1 - val), "disparity": min(100.0, (1 - val) * 500),
             "bb": min(100.0, -val * 25)}[kind]
    return ok, float(depth)


def mr_result(market, code: str, i: int) -> TechniqueResult:
    v = VARIANT
    feat = market.stocks[code]
    if i < 30 or np.isnan(float(feat.f["sma20"][i])):
        return TechniqueResult(MR_KEY, MR_NAME, False, 0.0, state="insufficient")
    blocked = feat.day(i) in BLOCKED
    if v["where"] == "bear" and not blocked:
        return TechniqueResult(MR_KEY, MR_NAME, False, 0.0)
    ok, score = signal(feat, i, v)
    if not ok:
        return TechniqueResult(MR_KEY, MR_NAME, False, score)
    c = float(feat.close[i])
    common = dict(trail_mult=None, max_hold_days=v["hold"], exit_rule="mr_" + v["exit"])
    if v["signal"] == "soup":  # 직전 20일 저가 위로 되돌아오면 산다(역지정가). 손절은 신호일 저가 아래
        trig = round_up_tick(float(feat.f["lo20"][i]))
        stop = max(round_down_tick(float(feat.low[i]) * 0.995), round_up_tick(trig * (1 - v["stop"])))
        plan = EntryPlan(entry_type="trigger", trigger=trig, stop=stop, reference_price=float(trig), **common)
    elif v.get("limit") is not None:  # 지정가: 종가(또는 저가)보다 limit만큼 아래에 걸어 둔다
        base = float(feat.low[i]) if v.get("limit_base") == "low" else c
        lim = round_down_tick(base * (1 - v["limit"]))
        plan = EntryPlan(entry_type="limit", trigger=lim, stop=round_up_tick(lim * (1 - v["stop"])), reference_price=float(lim), **common)  # type: ignore[arg-type]
    else:
        plan = EntryPlan(entry_type="open", stop=round_up_tick(c * (1 - v["stop"])), reference_price=c,
                         chase_limit=None if v.get("chase") is None else round_up_tick(c * (1 + v["chase"])), **common)
    return TechniqueResult(MR_KEY, MR_NAME, True, score, state="actionable", plan=plan, notes=["blocked"] if blocked else [])


def evaluate_all(market, code, i, p=registry.DEFAULT_PARAMS):
    out = _orig["evaluate_all"](market, code, i, p)
    if VARIANT is not None:
        out[MR_KEY] = mr_result(market, code, i)
    return out


def best_plan(results, enabled=registry.ENTRY_KEYS):
    base = _orig["best_plan"](results, enabled)
    mr = results.get(MR_KEY)
    if VARIANT is None or mr is None or not mr.passed:
        return base
    # 국면이 막은 날에는 돌파 기법이 어차피 관문에서 막히므로 반등만 후보로 낸다(후보 8자리를 빼앗지 않게)
    if "blocked" in mr.notes:
        return mr
    return base or mr  # 평소에는 돌파가 우선


def _mask(market, code, feat, p, enabled):
    m = _orig["mask"](market, code, feat, p, enabled)
    if VARIANT is None:
        return m
    v = VARIANT
    extra = np.array([signal(feat, i, v)[0] if i >= 30 else False for i in range(len(feat))], dtype=bool)
    return m | extra


def decide_entry(code, name, seats, technique_name):
    if VARIANT is not None and technique_name == MR_NAME:
        return Decision(code, name, "entry", "BUY", VARIANT.get("conviction", "medium"), thesis="과매도 반등 신호", source="rules")
    return _orig["decide_entry"](code, name, seats, technique_name)


def gate_buy(decision, plan, info, ctx, limits):
    if VARIANT is not None and plan.exit_rule and plan.exit_rule.startswith("mr_"):
        cap = VARIANT["cap"]
        new_cap = ctx.exposure_cap if cap == "regime" else max(ctx.exposure_cap, float(cap))
        ctx = replace(ctx, allow_new_buys=True, exposure_cap=new_cap)
        # 반등 기법은 손절을 멀리 두고(비상 손절) 거래당 위험을 키워 비중을 맞춘다: 비중 ≈ risk / stop
        limits = limits.model_copy(update={"max_stop_pct": VARIANT.get("max_stop", limits.max_stop_pct),
                                           "risk_per_trade_pct": VARIANT.get("risk", limits.risk_per_trade_pct)})
    return _orig["gate_buy"](decision, plan, info, ctx, limits)


def exit_signals(pos, feat, i):
    rule = pos.exit_rule or ""
    if not rule.startswith("mr_"):
        return _orig["exit_signals"](pos, feat, i)
    f, c = feat.f, float(feat.close[i])
    hit = {
        "mr_sma5": lambda: c > float(f["sma5"][i]),
        "mr_rsi70": lambda: float(f["rsi2"][i]) > 70,
        "mr_hi7": lambda: c >= float(f["cmax7"][i]),
        "mr_sma20": lambda: c > float(f["sma20"][i]),
        "mr_ibs80": lambda: float(f["ibs"][i]) > 0.8,
        "mr_up1": lambda: c > float(feat.close[i - 1]),  # 첫 상승 마감
        "mr_crsi50": lambda: float(f["crsi"][i]) >= 50,
        "mr_crsi70": lambda: float(f["crsi"][i]) >= 70,
        "mr_none": lambda: False,  # 보유일 한도로만 판다
    }[rule]()
    return ["반등 청산 규칙 충족"] if hit else []


def execute_day(day, portfolio, intents, bars, costs):
    """지정가 매수(entry_type "limit", 가격은 trigger 칸): 그날 저가가 지정가 이하이면 min(시가, 지정가)에 산다."""
    keep, missed = [], []
    for it in intents:
        if it.side == "buy" and it.entry_type == "limit":
            bar = bars.get(it.code)
            pen = (VARIANT or {}).get("fill_pen", 0.0)  # 보수적 체결: 지정가보다 pen만큼 더 내려가야 체결로 본다
            if bar is None or bar.volume <= 0 or bar.low > it.trigger * (1 - pen):
                missed.append((it, "지정가에 닿지 않았습니다"))
                continue
            bars = {**bars, it.code: replace(bar, open=min(bar.open, it.trigger))}
            it = replace(it, entry_type="open", trigger=None, chase_limit=None)
        keep.append(it)
    res = _orig["execute_day"](day, portfolio, keep, bars, costs)
    res.skipped.extend(missed)
    return res


def rules_decisions(draft):
    entries, holds = _orig["rules_decisions"](draft)
    mr_codes = {h.info.code for h in draft.holdings if (h.position.exit_rule or "").startswith("mr_")}
    return entries, {k: v for k, v in holds.items() if k not in mr_codes}


def install() -> None:
    registry.evaluate_all = evaluate_all
    registry.best_plan = best_plan
    core.EntryPrefilter._mask = staticmethod(_mask)
    rules_committee.decide_entry = decide_entry
    core.gate_buy = gate_buy
    core.exit_signals = exit_signals
    runner.rules_decisions = rules_decisions
    runner.execute_day = execute_day
    core.ENTRY_KIND_LABEL["limit"] = "지정가 매수"


# ---- 실행·측정 ----
WINDOWS = {
    "전체": (date(2024, 8, 26), date(2026, 12, 4)),
    "2025년": (date(2025, 1, 1), date(2025, 12, 31)),
    "26년1~9월": (date(2026, 1, 1), date(2026, 9, 30)),
    "폭락기(10/1~12/4)": (date(2026, 10, 1), date(2026, 12, 4)),
    "11/20~12/4": (date(2026, 11, 20), date(2026, 12, 4)),
    "앞쪽(24.08~25.08)": (date(2024, 8, 26), date(2025, 8, 31)),
    "뒤쪽(25.09~26.12)": (date(2025, 9, 1), date(2026, 12, 4)),
}


def window(res, d0: date, d1: date) -> dict | None:
    ix = [k for k, d in enumerate(res.dates) if d0 <= d <= d1]
    if len(ix) < 2:
        return None
    k0 = max(0, ix[0] - 1)  # 구간 첫날 수익도 넣으려고 전날 종가에서 잰다
    eq = [res.equity[k] for k in [k0, *ix]]
    bm = [res.benchmark[k] for k in [k0, *ix]]
    buys = [f for f in res.fills if f.side == "buy" and d0 <= f.day <= d1]
    sells = [f for f in res.fills if f.side == "sell" and d0 <= f.day <= d1]
    mr_sells = [f for f in sells if f.technique == MR_KEY]

    def pf(xs):
        gw = sum(f.pnl for f in xs if (f.pnl or 0) > 0)
        gl = -sum(f.pnl for f in xs if (f.pnl or 0) < 0)
        return gw / gl if gl > 0 else float("nan")

    return {
        "ret": eq[-1] / eq[0] - 1, "kospi": bm[-1] / bm[0] - 1,
        "mdd": max_drawdown([res.dates[k] for k in ix], [res.equity[k] for k in ix])["pct"],
        "buys": len(buys), "buy_days": len({f.day for f in buys}), "days": len(ix),
        "win": sum(1 for f in sells if (f.pnl or 0) > 0) / len(sells) if sells else float("nan"),
        "pf": pf(sells),
        "mr_buys": sum(1 for f in buys if f.technique == MR_KEY), "mr_trades": len(mr_sells),
        "mr_win": sum(1 for f in mr_sells if (f.pnl or 0) > 0) / len(mr_sells) if mr_sells else float("nan"),
        "mr_avg": float(np.mean([f.pnl_pct for f in mr_sells if f.pnl_pct is not None])) if mr_sells else float("nan"),
        "mr_pf": pf(mr_sells),
        "exposure": float(np.mean([res.exposure[k] for k in ix])),
    }


_MARKET = None


def setup():
    """일봉을 읽고 지표를 더하고 덮어쓰기를 설치한다. 프로세스마다 한 번."""
    global _MARKET, REGS
    if _MARKET is None:
        market, regs = load()
        add_features(market)
        BLOCKED.update(r.day for r in regs if not r.allow_new_buys)
        build_cross_section(market)
        install()
        _MARKET, REGS = market, regs
    return _MARKET, REGS


def run(label: str, tech: tuple[str, ...], variant: dict | None, start: date | None = None) -> dict:
    global VARIANT
    from app.engine.core import EngineConfig
    market, regs = setup()
    VARIANT = variant
    cfg = EngineConfig(limits=SERVER_LIMITS, costs=CostModel(), enabled_techniques=tuple(tech), max_candidates=8)
    res = runner.run_backtest(market, regs, cfg, start=start, initial_cash=30_000_000)
    wins = {}
    for name, (d0, d1) in WINDOWS.items():
        if start is not None and d0 < start:
            d0 = start
        w = window(res, d0, d1)
        if w:
            wins[name] = w
    trades = [{"day": f.day.isoformat(), "side": f.side, "code": f.code, "name": f.name, "price": f.price, "qty": f.qty,
               "reason": f.reason, "tech": f.technique, "pnl_pct": f.pnl_pct, "hold": f.hold_days}
              for f in res.fills if f.day >= date(2026, 10, 1)]
    return {"label": label, "variant": variant, "start": start.isoformat() if start else None, "windows": wins,
            "late_fills": trades, "halted_on": res.halted_on.isoformat() if res.halted_on else None, "sec": round(res.elapsed_sec)}
