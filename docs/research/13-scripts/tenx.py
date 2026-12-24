"""1년에 10배: 종목 하나에 몰았을 때, 그리고 ETF 추세 규칙의 1년 결과 분포."""
import json, numpy as np, warnings; warnings.filterwarnings("ignore")
from etf_hold import *
z = np.load("../data/panel.npz"); cs = np.array([str(c) for c in z["codes"]]); L = json.load(open("../data/long/_listing.json", encoding="utf-8"))
m = np.array([c in L for c in cs]); CC = z["cube"][m, 3].astype(np.float32); VV = z["cube"][m, 4].astype(np.float32); N = CC.shape[0]
val = np.cumsum(np.nan_to_num(CC * VV), axis=1); F = CC.copy()
for t in range(1, T):
    b = np.isnan(F[:, t]); F[b, t] = F[b, t - 1]
end, peak = [], []
for t in [x for x in month_end if days[x] >= 20160101 and x + 246 < T]:
    ok = ~np.isnan(CC[:, t]) & (CC[:, t] >= 1000) & ~np.isnan(CC[:, max(0, t - 245)]); v = np.where(ok, val[:, t] - val[:, t - 245], -1); u = np.argsort(-v)[:500]
    end += list(F[u, t + 246] / F[u, t]); peak += list(np.nanmax(F[u, t + 1:t + 247], axis=1) / F[u, t])
end, peak = np.array(end), np.array(peak)
print(f"거래대금 상위 500종목 × 매달 시작 = {len(end):,}건, 1년 뒤")
for x in (0.5, 1, 2, 3, 5, 10): print(f"  {x}배 이상으로 끝남 {np.mean(end >= x)*100:6.2f}%   중간에 한 번이라도 {np.mean(peak >= x)*100:6.2f}%")
print("  중앙값", f"{np.median(end):.2f}배", " 반토막 이하", f"{np.mean(end <= .5)*100:.1f}%")
stopped.clear(); d, e, _, _ = hold_sim(trend_top(ALL, 3), 3); r = np.concatenate([[e[0] - 1], np.diff(e) / e[:-1]])
rng = np.random.default_rng(7); B = 21; n = 246; out = []
for _ in range(20000):  # 21일 묶음으로 다시 뽑기
    s = rng.integers(0, len(r) - B, size=n // B + 1); out.append(np.prod(1 + np.concatenate([r[i:i + B] for i in s])[:n]))
out = np.array(out); print("ETF 추세 상위3, 1년:", "하위5%", f"{np.quantile(out,.05):.2f}배", "중앙", f"{np.median(out):.2f}배", "상위5%", f"{np.quantile(out,.95):.2f}배", "최고", f"{out.max():.2f}배", "손실 확률", f"{np.mean(out<1)*100:.0f}%", "10배", np.mean(out >= 10), "2배", np.mean(out >= 2))
g = np.log(np.median(out)); print("중앙 속도로 10배까지", f"{np.log(10)/g:.0f}년")
for add in (0, 200_000, 300_000, 500_000, 750_000):
    v, mths = 1_000_000.0, 0; mr = np.median(out) ** (1 / 12)
    while v < 1e7 and mths < 600: v = v * mr + add; mths += 1
    print(f"  매달 {add:,}원씩 더 넣으면 1,000만 원까지 {mths}개월 (넣은 돈 {1_000_000 + add*mths:,}원)")
