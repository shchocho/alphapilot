"""코스피 30년: 깊이 빠질수록 더 사서 들고 있기(사다리). 지수 기준, 왕복 비용 0.33% 반영.

사다리: 1년 고점 대비 낙폭이 d1/d2/d3를 넘으면 계좌의 목표 비중을 w1/w2/w3로 올린다(줄이지 않는다).
청산: 규칙별. 계좌 손익 = 비중 × 지수 수익(나머지는 현금).
"""
import itertools
import numpy as np
import pandas as pd

k = pd.read_csv("kospi_daily.csv", parse_dates=["date"]).set_index("date").close
k = k[~k.index.duplicated()]
c = k.values
n = len(c)
hi = k.rolling(250, min_periods=200).max().values
dd = c / hi - 1
sma200 = k.rolling(200).mean().values
sma50 = k.rolling(50).mean().values
COST = 0.0033


def run(steps, exit_rule, max_days=None, verbose=False):
    """steps: [(낙폭, 누적 비중)], 반환: 사건별 표."""
    w, cost_basis, units, t_in = 0.0, 0.0, 0.0, None
    acct = 1.0  # 계좌(이 기법만)
    eq, events, low_pnl = [], [], 0.0
    cash = 1.0
    for t in range(250, n):
        if np.isnan(dd[t]):
            eq.append(cash + units * c[t]); continue
        target = max([wt for d, wt in steps if dd[t] <= -d], default=0.0)
        if target > w:  # 다음 날 종가 대신 그날 종가에 산다고 본다(지수라 차이 작음)
            add = (target - w) * (cash + units * c[t])
            units += add * (1 - COST / 2) / c[t]
            cash -= add
            cost_basis += add
            w = target
            if t_in is None:
                t_in, low_pnl = t, 0.0
        if units > 0:
            pnl = units * c[t] / cost_basis - 1
            low_pnl = min(low_pnl, pnl)
            out = {
                "sma200": c[t] > sma200[t],
                "sma50": c[t] > sma50[t] and t - t_in >= 20,
                "dd10": dd[t] > -0.10,
                "dd5": dd[t] > -0.05,
                "newhigh": dd[t] >= 0,
                "gain20": pnl >= 0.20,
                "gain30": pnl >= 0.30,
                "hold250": False,
            }[exit_rule] or (max_days is not None and t - t_in >= max_days)
            if out:
                proceeds = units * c[t] * (1 - COST / 2)
                events.append({"진입": k.index[t_in].date(), "청산": k.index[t].date(), "일수": t - t_in, "최대비중": w,
                               "투입대비": proceeds / cost_basis - 1, "투입대비 최저": low_pnl,
                               "계좌기여": (proceeds - cost_basis) / (cash + cost_basis)})
                cash += proceeds
                units = cost_basis = w = 0.0
                t_in = None
        eq.append(cash + units * c[t])
    open_ = None
    if units > 0:
        open_ = {"진입": k.index[t_in].date(), "청산": "보유중", "일수": n - 1 - t_in, "최대비중": w,
                 "투입대비": units * c[-1] / cost_basis - 1, "투입대비 최저": low_pnl,
                 "계좌기여": (units * c[-1] - cost_basis) / (cash + cost_basis)}
    eq = np.array(eq)
    mdd = (eq / np.maximum.accumulate(eq) - 1).min()
    return pd.DataFrame(events), open_, eq[-1] - 1, mdd


LADDERS = {
    "한번에 -20%→30%": [(0.20, 0.30)],
    "사다리 20/30/40→10/20/30%": [(0.20, 0.10), (0.30, 0.20), (0.40, 0.30)],
    "사다리 15/25/35→10/20/30%": [(0.15, 0.10), (0.25, 0.20), (0.35, 0.30)],
    "사다리 20/30/40→10/25/40%": [(0.20, 0.10), (0.30, 0.25), (0.40, 0.40)],
    "깊을 때만 -30%→30%": [(0.30, 0.30)],
}
EXITS = ("sma200", "dd10", "newhigh", "gain20", "gain30")
print(f"자료 {k.index[0].date()} ~ {k.index[-1].date()}, 그냥 들고 있기 {c[-1] / c[250] - 1:+.0%}\n")
print(f"{'사다리':28s} {'청산':8s} 사건 승률 투입대비평균 최악사건 투입최저(중간) 평균일수 계좌누적 계좌MDD")
for (ln, steps), ex in itertools.product(LADDERS.items(), EXITS):
    ev, op, tot, mdd = run(steps, ex)
    if len(ev) == 0:
        continue
    print(f"{ln:28s} {ex:8s} {len(ev):3d} {(ev['투입대비'] > 0).mean():4.0%} {ev['투입대비'].mean():+8.1%} {ev['투입대비'].min():+8.1%}"
          f" {ev['투입대비 최저'].min():+8.1%}({ev['투입대비 최저'].median():+.0%}) {ev['일수'].mean():6.0f} {tot:+7.1%} {mdd:+6.1%}"
          + (f"  [보유중 {op['투입대비']:+.1%}]" if op else ""))

print("\n사건별: 사다리 20/30/40→10/20/30%, 200일선 회복 청산")
ev, op, tot, mdd = run(LADDERS["사다리 20/30/40→10/20/30%"], "sma200")
pd.set_option("display.width", 200)
print(ev.to_string(index=False, formatters={x: "{:+.1%}".format for x in ("투입대비", "투입대비 최저", "계좌기여")} | {"최대비중": "{:.0%}".format}))
print("보유중:", op)
