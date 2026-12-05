"""코스피 지수 스윙(며칠 보유) 30년 검증. 값은 문헌 그대로(Connors RSI(2) 등), 고르지 않았다.

비용: 지수 ETF 기준 왕복 0.13%(수수료 0.015%×2, 슬리피지 0.05%×2, ETF는 매도세 없음).
체결 두 가지: 종가형(신호일 종가에 사고, 청산 신호일 종가에 판다) / 시가형(다음 날 시가에 사고 판다, 엔진 방식).
"""
import numpy as np
import pandas as pd

k = pd.read_csv("kospi_daily.csv", parse_dates=["date"]).drop_duplicates("date").set_index("date")
o, c = k.open.values, k.close.values
n = len(c)
COST = 0.0013
d = pd.Series(c).diff()
up, dn = d.clip(lower=0), -d.clip(upper=0)
rsi2 = (100 - 100 / (1 + up.ewm(alpha=1 / 2, adjust=False).mean() / dn.ewm(alpha=1 / 2, adjust=False).mean())).values
sma5 = pd.Series(c).rolling(5).mean().values
sma20 = pd.Series(c).rolling(20).mean().values
sma200 = pd.Series(c).rolling(200).mean().values
sd20 = pd.Series(c).rolling(20).std().values
dates = k.index


def run(entry, exit_, fill="close", max_hold=20):
    trades, t = [], 200
    while t < n - 2:
        if not entry(t):
            t += 1
            continue
        e = t if fill == "close" else t + 1
        px = c[e] if fill == "close" else o[e]
        x = None
        for u in range(t + 1, min(t + 1 + max_hold, n)):
            if exit_(u, t) or u == t + max_hold:
                x = u
                break
        if x is None:
            break
        xe = x if fill == "close" else x + 1
        if xe >= n:
            break
        sx = c[xe] if fill == "close" else o[xe]
        trades.append({"day": dates[t], "ret": sx / px - 1 - COST, "hold": xe - e, "bear": c[t] < sma200[t]})
        t = xe + (0 if fill == "close" else 0) + 1
    return pd.DataFrame(trades)


R = {
    "RSI(2)<10 → 종가>5일선 청산": (lambda t: rsi2[t] < 10, lambda u, t: c[u] > sma5[u]),
    "  + 200일선 위만(Connors 원본)": (lambda t: rsi2[t] < 10 and c[t] > sma200[t], lambda u, t: c[u] > sma5[u]),
    "  + 200일선 아래만": (lambda t: rsi2[t] < 10 and c[t] < sma200[t], lambda u, t: c[u] > sma5[u]),
    "3일 연속 하락 → 종가>5일선 청산": (lambda t: c[t] < c[t - 1] < c[t - 2] < c[t - 3], lambda u, t: c[u] > sma5[u]),
    "볼린저 하단(20,2) 아래 → 20일선 청산": (lambda t: c[t] < sma20[t] - 2 * sd20[t], lambda u, t: c[u] > sma20[u]),
    "−3% 넘게 빠진 날 → 2일 보유": (lambda t: c[t] / c[t - 1] - 1 <= -0.03, lambda u, t: u - t >= 2),
}
ERAS = {"97~07": ("1997", "2007"), "08~16": ("2008", "2016"), "17~24": ("2017", "2024"), "25~26": ("2025", "2026")}
years = (dates[-1] - dates[200]).days / 365.25
bh = c[-1] / c[200]
print(f"사서 들고 있기: 총 {bh - 1:+.0%}, 연 {bh ** (1 / years) - 1:+.1%} (시장에 있는 시간 100%)")
res = {}
for fill in ("close", "open"):
    print(f"\n===== {'종가형' if fill == 'close' else '시가형(다음 날 시가 체결)'}")
    for name, (en, ex) in R.items():
        tr = run(en, ex, fill)
        res[(fill, name)] = tr
        gw, gl = tr.ret[tr.ret > 0].sum(), -tr.ret[tr.ret < 0].sum()
        tot = (1 + tr.ret).prod()
        era = " ".join(f"{e} {tr[(tr.day >= a) & (tr.day <= b + '-12-31')].ret.mean():+.2%}" for e, (a, b) in ERAS.items())
        print(f"{name:30s} {len(tr):4d}건 거래당 {tr.ret.mean():+.2%} 승률 {np.mean(tr.ret > 0):.0%} PF {gw / gl:.2f} "
              f"보유 {tr.hold.mean():.1f}일 | 총 {tot - 1:+.0%} 연 {tot ** (1 / years) - 1:+.1%} 시장에 {tr.hold.sum() / (n - 200):.0%} "
              f"| 하락장(200일선 아래) {tr[tr.bear].ret.mean():+.2%} ({tr.bear.sum()}건) 상승장 {tr[~tr.bear].ret.mean():+.2%} | {era}")
pd.to_pickle(res, "index_swing.pkl")
tr = res[("open", "RSI(2)<10 → 종가>5일선 청산")]
print("\n2026년 9월~ 시가형 RSI(2) 거래:")
print(tr[tr.day >= "2026-09-01"].assign(ret=lambda x: x.ret.map("{:+.2%}".format)).to_string(index=False))
