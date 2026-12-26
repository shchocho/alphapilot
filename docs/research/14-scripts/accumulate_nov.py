"""2026년 11~12월: 국면이 닫혀 있어도 장기 관점(하락 적립)으로 샀다면.

엔진을 그대로 돌린다(코드는 안 고친다. 설정값만 실행할 때 바꿔 넣는다).
기준은 하락 적립만 켠 새 계좌 3천만 원. 예산 사다리와 시작일을 바꿔 본다.
"""
import dataclasses
import sys
from datetime import date
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))  # -I로 돌려도 옆 파일을 찾게
import common13 as c  # noqa: E402

import app.backtest.runner as runner  # noqa: E402
from app.core.market_rules import CostModel  # noqa: E402
from app.engine.core import EngineConfig  # noqa: E402
from app.techniques import accumulate  # noqa: E402
from app.techniques.params import DEFAULT_PARAMS  # noqa: E402

CASH = 30_000_000
FROM = date(2026, 11, 2)
KEY = accumulate.ACCUMULATE_KEY
P = DEFAULT_PARAMS.accumulate
market, regs = c.load()
cal = market.calendar
k = market.indexes["KOSPI"]
last = k.index_of(c.END)

print("===== 날짜별: 코스피, 1년 고점 대비 낙폭, 그날의 적립 예산(코드 기본 사다리), 국면 점수 =====")
for i, d in enumerate(cal):
    if d < FROM or d > c.END:
        continue
    t = k.index_of(d)
    dd = accumulate.drawdown_on(market, d, P)
    print(f"  {d:%m-%d} 코스피 {float(k.close[t]):>6,.0f} ({float(k.close[t]) / float(k.close[t - 1]) - 1:+.1%}) 고점 대비 {dd:+.1%} 예산 {accumulate.budget_for(dd, P) * 100:g}% "
          f"국면 {regs[i].score:.0f}점 {'열림' if regs[i].allow_new_buys else '닫힘'}")
t0 = k.index_of(FROM)
print(f"  기간 코스피: {float(k.close[t0 - 1]):,.0f}(10월 마지막 종가) → {float(k.close[last]):,.0f} ({float(k.close[last]) / float(k.close[t0 - 1]) - 1:+.1%}), "
      f"기간 중 가장 낮은 종가 {min(float(x) for x in k.close[t0:last + 1]):,.0f}")

LADDERS = {
    "코드 기본 사다리(5·10·15%)": P.ladder,
    "12번 보고서 원안(10·20·30%)": ((0.20, 0.10), (0.30, 0.20), (0.40, 0.30)),
    "계좌 전부(100%)": ((0.20, 1.00),),
}


def run(label: str, ladder, start: date, tech: tuple[str, ...] = (KEY,), detail: bool = True) -> None:
    params = dataclasses.replace(DEFAULT_PARAMS, accumulate=dataclasses.replace(P, ladder=ladder))
    cfg = EngineConfig(limits=c.SERVER_LIMITS, costs=CostModel(), params=params, enabled_techniques=tech, max_candidates=8)
    res = runner.run_backtest(market, regs, cfg, start=start, end=c.END, initial_cash=CASH)
    buys = [f for f in res.fills if f.side == "buy"]
    sells = [f for f in res.fills if f.side == "sell"]
    spent = sum(f.qty * f.price for f in buys)
    # 같은 날 같은 금액으로 코스피를 샀다면(그날 시가 → 마지막 종가)
    index_pnl = sum(f.qty * f.price * (float(k.close[last]) / float(k.open[k.index_of(f.day)]) - 1) for f in buys)
    held_pnl = sum(h["pnl"] for h in res.holdings)
    worst = min(range(len(res.equity)), key=lambda j: res.equity[j])
    assert not sells or tech != (KEY,), "하락 적립만 켠 계좌는 이 기간에 팔지 않아야 한다(코스피가 회복하지 않았다)"
    print(f"\n== {label} · 시작 {start} == 매수 {len(buys)}건({len({f.day for f in buys})}일에 걸쳐), 매도 {len(sells)}건, 넣은 돈 {spent:,.0f}원(계좌의 {spent / CASH:.1%}), "
          f"12/8 평가손익 {held_pnl:+,.0f}원(넣은 돈의 {held_pnl / spent if spent else 0:+.1%}), 계좌 {res.equity[-1] / CASH - 1:+.2%}, "
          f"가장 나빴던 날 {res.dates[worst]} 계좌 {res.equity[worst] / CASH - 1:+.2%}, 같은 날 같은 금액으로 코스피를 샀다면 {index_pnl:+,.0f}원({index_pnl / spent if spent else 0:+.1%})")
    if not detail:
        return
    for f in buys:
        print(f"   {f.day} 매수 {f.name} {f.qty}주 × {f.price:,.0f}원 = {f.qty * f.price:,.0f}원 [{f.technique}]")
    for h in sorted(res.holdings, key=lambda h: h["opened_on"]):
        print(f"   보유: {h['name']} {h['qty']}주 [{h['technique']}] {h['opened_on']} 매수 {h['avg_price']:,.0f} → {h['price']:,.0f}원 ({h['pnl_pct']:+.1%}, {h['pnl']:+,.0f}원)")
    if res.rejected:
        why: dict[str, int] = {}
        for r in res.rejected:
            reason = str(r.get("reason") if isinstance(r, dict) else getattr(r, "reason", r))[:60]
            why[reason] = why.get(reason, 0) + 1
        print("   주문이 안 나간 이유(많은 순):", sorted(why.items(), key=lambda x: -x[1])[:4])


print("\n############ 1. 11/2에 새 계좌를 열고 하락 적립만 켰다면 (예산 크기별) ############")
for name, ladder in LADDERS.items():
    run(f"하락 적립만 · {name}", ladder, FROM)

print("\n############ 2. 서버 설정에 하락 적립을 더했다면 (11/2 새 계좌, 코드 기본 사다리) ############")
run("서버 설정 + 하락 적립", P.ladder, FROM, (*c.SERVER_TECH, KEY))

print("\n############ 3. 시작일을 바꾸면 (하락 적립만, 코드 기본 사다리) ############")
for start in (date(2026, 11, 16), date(2026, 11, 30)):
    run("하락 적립만 · 코드 기본 사다리", P.ladder, start)

print("\n############ 4. 비교: 계좌 전부를 코스피로 샀다면 ############")
for start in (FROM, date(2026, 11, 16), date(2026, 11, 30)):
    t = k.index_of(start) + 1  # 엔진처럼 시작한 날 저녁에 정하고 다음 날 시가에 산다
    low = min(float(x) for x in k.close[t:last + 1])
    print(f"   {cal[cal.index(start) + 1]} 시가 {float(k.open[t]):,.0f}에 사서 12/8 종가까지: {float(k.close[last]) / float(k.open[t]) - 1:+.1%} (기간 중 가장 나빴던 종가 기준 {low / float(k.open[t]) - 1:+.1%})")

print("\n############ 5. 파는 조건까지 얼마나 남았나 ############")
win = k.close[last - P.lookback + 1 : last + 1].astype(float)
peak, peak_i = float(win.max()), last - P.lookback + 1 + int(win.argmax())
need = peak * (1 - P.recover)
print(f"   코스피 1년(250일) 고점 {peak:,.0f} ({k.day(peak_i)}), 12/8 종가 {float(k.close[last]):,.0f} (고점 대비 {float(k.close[last]) / peak - 1:+.1%})")
print(f"   파는 조건: 고점 −{P.recover * 100:g}% 안 = {need:,.0f} 이상. 12/8 종가에서 {need / float(k.close[last]) - 1:+.1%}")
print(f"   이 고점은 {peak_i + P.lookback - last}거래일 뒤 1년 창에서 빠진다(그 뒤에는 기준 고점이 낮아진다)")

print("\n############ 6. 시작일을 하루씩 옮기면 (하락 적립만, 코드 기본 사다리, 12/8 평가) ############")
rows = []
for start in [d for d in cal if FROM <= d < c.END]:
    cfg = EngineConfig(limits=c.SERVER_LIMITS, costs=CostModel(), enabled_techniques=(KEY,), max_candidates=8)
    res = runner.run_backtest(market, regs, cfg, start=start, end=c.END, initial_cash=CASH)
    buys = [f for f in res.fills if f.side == "buy"]
    spent = sum(f.qty * f.price for f in buys)
    pnl = sum(h["pnl"] for h in res.holdings)
    rows.append((start, len(buys), spent, pnl, res.equity[-1] / CASH - 1, min(res.equity) / CASH - 1))
    print(f"   시작 {start:%m-%d}: 매수 {len(buys)}건, 넣은 돈 {spent / 1e4:,.0f}만, 평가손익 {pnl / 1e4:+,.0f}만(넣은 돈의 {pnl / spent if spent else 0:+.1%}), 계좌 {res.equity[-1] / CASH - 1:+.2%}, 가장 나빴던 날 계좌 {min(res.equity) / CASH - 1:+.2%}")
rets = sorted(r[3] / r[2] for r in rows if r[2])
acct = sorted(r[4] for r in rows)
print(f"   요약: 시작일 {len(rows)}가지 중 12/8에 플러스 {sum(r[3] > 0 for r in rows)}가지. 넣은 돈 대비 {rets[0]:+.1%} ~ {rets[-1]:+.1%} (가운데 {rets[len(rets) // 2]:+.1%}), 계좌 {acct[0]:+.2%} ~ {acct[-1]:+.2%}")
