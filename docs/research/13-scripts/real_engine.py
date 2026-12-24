"""실제 엔진을 2016~2026년에 이어서 돌린다: 계좌 하나를 해마다 새로 만들지 않고 끝까지 끌고 간다.

사용: python real_engine.py <backend 사본 폴더> <결과.json> <변형...>   변형 = 시작자금:ETF몫  (예: 30000000:0.7)
- 종목 유니버스는 해마다 전년 거래대금 상위 150(상장폐지 종목 포함) + 들고 있거나 주문해 둔 종목
- ETF 7종은 앱이 쓰는 코드로 넣는다. 상장 전 구간은 같은 자산의 옛 상품을 이어 붙인다(값은 앱 상품 수준으로 맞춤)
"""
import json, sys, time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENGINE, OUT, VARIANTS = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]
sys.path.insert(0, str(ENGINE))
import numpy as np, pandas as pd  # noqa: E402

from app.backtest import metrics  # noqa: E402
from app.core.market_rules import CostModel  # noqa: E402
from app.core.models import Portfolio, StockInfo  # noqa: E402
from app.data.provider import clean_bars  # noqa: E402
from app.engine.core import EngineConfig, EntryPrefilter, finalize_cycle, prepare_cycle, rules_decisions  # noqa: E402
from app.engine.sim import end_of_day, execute_day  # noqa: E402
from app.indicators.features import build_market  # noqa: E402
from app.regime.regime import compute_regime  # noqa: E402
from app.risk.limits import RiskLimits  # noqa: E402

LIMITS = json.loads('{"max_positions": 4, "max_position_pct": 0.2, "max_sector_pct": 0.3, "max_heat_pct": 0.06, "min_cash_pct": 0.1,'
    ' "max_order_value_pct": 0.2, "max_orders_per_day": 20, "daily_loss_limit_pct": 0.02, "weekly_loss_limit_pct": 0.05,'
    ' "monthly_loss_limit_pct": 0.08, "drawdown_reduce_pct": 0.05, "drawdown_half_pct": 0.1, "drawdown_block_pct": 0.15,'
    ' "drawdown_halt_pct": 0.2, "consecutive_stops_pause": 2, "risk_per_trade_pct": 0.01, "min_buy_conviction": "low",'
    ' "max_stop_pct": 0.08, "max_cost_to_risk": 0.3, "min_reward_to_risk": 1.0, "min_avg_value": 3000000000,'
    ' "max_adv_pct": 0.01, "price_recheck_pct": 0.015}')
ALL5 = ("vcp", "turtle", "volatility_breakout", "oversold_rebound", "crash_accumulate")
# 앱 코드: (이름, 자산, 앱 상품의 연구 자료 코드 또는 None, 옛 상품, 옛 상품만 있을 때 맞출 값)
ETF = {"069500": ("KODEX 200", "한국 주식 대형", "069500", None, 0), "229200": ("KODEX 코스닥150", "한국 주식 코스닥", "229200", None, 0),
       "379810": ("KODEX 미국나스닥100", "미국 주식 기술", None, "133690", 24275), "360750": ("TIGER 미국S&P500", "미국 주식 대형", "360750", "143850", 0),
       "411060": ("ACE KRX금현물", "금", "411060", "132030", 0), "148070": ("KIWOOM 국고채10년", "한국 국채", "148070", None, 0),
       "261240": ("KODEX 미국달러선물", "미국 달러", "261240", None, 0)}

z = np.load(ROOT / "data" / "panel.npz"); DAYS, CODES, CUBE = z["days"], [str(c) for c in z["codes"]], z["cube"]
IX = {c: i for i, c in enumerate(CODES)}
LISTING = json.loads((ROOT / "data" / "long" / "_listing.json").read_text(encoding="utf-8"))

def spliced(own, old, level):
    if own is None:
        m = CUBE[IX[old]].astype(float).copy(); k = level / m[3][~np.isnan(m[3])][-1]
        m[:4] = np.round(m[:4] * k); m[4] = m[4] / k
        return m
    m = CUBE[IX[own]].astype(float).copy()
    if old:
        first = int(np.argmax(~np.isnan(m[3]))); p = CUBE[IX[old]].astype(float)
        k = m[3, first] / p[3, first]
        m[:4, :first] = np.round(p[:4, :first] * k); m[4, :first] = p[4, :first] / k
    return m
ETF_CUBE = {c: spliced(own, old, level) for c, (_, _, own, old, level) in ETF.items()}

def frame(days, m):
    good = ~np.isnan(m[3])
    df = pd.DataFrame({k: m[r, good].astype(float) for r, k in enumerate(("open", "high", "low", "close"))}, index=pd.to_datetime(days[good].astype(str)))
    df["volume"] = np.nan_to_num(m[4, good]).astype("int64"); df.index.name = "date"
    return clean_bars(df)

def universe(year, n=150):
    t0 = int(np.searchsorted(DAYS, year * 10000)); lo = max(0, t0 - 245)
    close, vol = CUBE[:, 3, lo:t0], CUBE[:, 4, lo:t0]
    with np.errstate(all="ignore"):
        value = np.nanmean(close * vol, axis=1)
    last = CUBE[:, 3, max(0, t0 - 1)]
    ok = np.array([c in LISTING for c in CODES]) & ~np.isnan(last) & ((~np.isnan(close)).sum(axis=1) >= min(200, (t0 - lo) * 0.8)) & (np.nan_to_num(last) >= 1000)
    return t0, [CODES[i] for i in np.argsort(-np.where(ok, value, -1)) if ok[i]][:n]

def market_for(year, extra):
    t0, codes = universe(year)
    t1 = min(len(DAYS), int(np.searchsorted(DAYS, (year + 1) * 10000)) + 1)  # 다음 해 첫 거래일까지(다음 거래일을 알기 위해)
    cut = slice(max(0, t0 - 300), t1); d = DAYS[cut]
    codes = codes + [c for c in extra if c not in codes and c not in ETF]
    bars = {c: frame(d, CUBE[IX[c]][:, cut]) for c in codes}
    info = {c: StockInfo(code=c, name=LISTING[c]["name"], market=LISTING[c]["market"], sector=c) for c in codes}
    if HAS_ETF:
        for c, (name, asset, *_r) in ETF.items():
            if (~np.isnan(ETF_CUBE[c][3, cut])).any():
                bars[c] = frame(d, ETF_CUBE[c][:, cut]); info[c] = StockInfo(code=c, name=name, market="ETF", sector=asset)
    return build_market(bars, {k: frame(d, CUBE[IX[k]][:, cut]) for k in ("KOSPI", "KOSDAQ")}, info)

class Account:
    def __init__(self, spec):
        cash, share = spec.split(":"); self.spec, self.cash, self.share = spec, int(cash), float(share)
        kw = {"etf_share": self.share} if HAS_ETF else {}
        self.cfg = EngineConfig(limits=RiskLimits.model_validate(LIMITS), costs=CostModel(), enabled_techniques=TECHS, max_candidates=8, **kw)
        self.p = Portfolio(cash=self.cash, peak_equity=float(self.cash)); self.todays, self.history, self.exits, self.last = [], [], [], {}
        self.dates, self.equity, self.fills, self.halts, self.sec = [], [], [], [], 0.0
        self.blocked, self.rebases = 0, []

    def year(self, market, regimes, year):
        began = time.time(); cal = market.calendar; pre = EntryPrefilter(market, self.cfg.params, TECHS)
        for t, day in enumerate(cal):
            if day.year != year: continue
            nxt = cal[t + 1] if t + 1 < len(cal) else date(year + 1, 1, 1) if day.month == 12 and day.day > 28 else day
            bars = {}
            for code in set(self.p.positions) | {it.code for it in self.todays}:
                feat = market.stocks.get(code); i = feat.index_of(day) if feat is not None else None
                if i is not None: bars[code] = feat.bar(i); self.last[code] = bars[code].close
            res = execute_day(day, self.p, self.todays, bars, self.cfg.costs); end_of_day(day, self.p, bars)
            self.fills.extend(res.fills)
            self.exits.extend((day, "etf_trend" if f.technique == "etf_trend" else f.reason, float(f.pnl or 0)) for f in res.fills if f.side == "sell")
            eq = self.p.equity(self.last); self.p.peak_equity = max(self.p.peak_equity, eq)
            self.dates.append(day); self.equity.append(eq)
            draft = prepare_cycle(day, nxt, market, regimes[t], self.p, self.cfg, equity_history=self.history, recent_exits=self.exits[-10:],
                                  prefilter=pre, previous_day=cal[t - 1])
            self.history.append((day, eq))
            if draft.breaker.rebase_peak: self.p.peak_equity = draft.equity
            if draft.breaker.halt_engine: self.halts.append(day.isoformat())
            self.blocked += draft.breaker.new_buys_blocked and -draft.breaker.drawdown_pct >= LIMITS["drawdown_block_pct"]
            self.rebases += [day.isoformat()] if draft.breaker.rebase_peak else []
            entries, holds = rules_decisions(draft)
            self.todays = finalize_cycle(draft, entries, holds, self.p, self.cfg).intents
        self.sec += time.time() - began

    def report(self):
        buys = [f for f in self.fills if f.side == "buy"]; by = {}
        for f in self.fills:
            if f.side == "sell":
                b = by.setdefault(f.technique, [0, 0, 0]); b[0] += 1; b[1] += (f.pnl or 0) > 0; b[2] += f.pnl or 0
        return {"cash": self.cash, "share": self.share, "dates": [d.isoformat() for d in self.dates], "equity": [round(e) for e in self.equity],
                "buy_days": len({f.day for f in buys}), "etf_buy_days": len({f.day for f in buys if f.technique == "etf_trend"}), "buys": len(buys),
                "by": by, "halts": self.halts, "blocked_days": self.blocked, "rebases": self.rebases, "sec": round(self.sec, 1), "tax": sum(f.tax for f in self.fills), "fee": sum(f.fee for f in self.fills),
                "open": [[p.code, p.name, p.technique, p.qty, round(p.avg_price), self.last.get(c)] for c, p in self.p.positions.items()]}

HAS_ETF = "etf_share" in EngineConfig.__dataclass_fields__
if __import__("os").environ.get("NO_AFFORD"):  # 비교용: 살 수 있는 후보만 심의하는 규칙을 끈다
    import app.engine.core as _core
    _core._affordable = lambda *_a: True
import os  # noqa: E402
TECHS = tuple(os.environ["TECHS"].split(",")) if os.environ.get("TECHS") else ALL5
if os.environ.get("ANCHOR"):  # 비교용: 과매도 반등의 지정가를 '저가 −1%' 대신 '종가 × (1 − x)'로 바꾼다
    import app.techniques.oversold as _o
    from app.core.market_rules import round_down_tick, round_up_tick
    _old, _x = _o.oversold_rebound, float(os.environ["ANCHOR"])
    def _patched(market, code, i, p):
        r = _old(market, code, i, p)
        if r.plan is not None:
            limit = round_down_tick(float(market.stocks[code].close[i]) * (1 - _x))
            r.plan.trigger = limit; r.plan.reference_price = float(limit); r.plan.stop = round_up_tick(limit * (1 - p.stop_pct))
        return r
    _o.oversold_rebound = _patched
accounts = [Account(v) for v in VARIANTS]
for year in range(2016, 2027):
    t = time.time()
    extra = sorted({c for a in accounts for c in (*a.p.positions, *(it.code for it in a.todays))})
    market = market_for(year, extra); regimes = compute_regime(market)
    prep = time.time() - t
    for a in accounts: a.year(market, regimes, year)
    print(year, f"준비 {prep:.0f}초", " ".join(f"{a.spec}={a.equity[-1] / a.cash - 1:+.1%}" for a in accounts), flush=True)
    OUT.write_text(json.dumps({a.spec: a.report() for a in accounts}, ensure_ascii=False), encoding="utf-8")
print("끝", metrics.__name__, flush=True)
