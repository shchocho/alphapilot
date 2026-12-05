"""실험 1: 국면 관문이 3년 동안 얼마나 자주 열렸고, 열린 날/닫힌 날 뒤 시장이 어땠나."""
import numpy as np
from common import load

m, regs = load()
k = m.indexes["KOSPI"]
cal = m.calendar
n = len(cal)
start = 252  # 시장 폭(200일선)이 유효해지는 시점부터
allow = np.array([r.allow_new_buys for r in regs])
score = np.array([r.score for r in regs])
close = k.close
fwd = {h: np.array([close[t + h] / close[t] - 1 if t + h < n else np.nan for t in range(n)]) for h in (5, 20)}
print(f"구간 {cal[start]} ~ {cal[-1]} ({n - start}거래일)")
print(f"코스피 {close[start]:.0f} → {close[-1]:.0f} ({close[-1] / close[start] - 1:+.1%})")
sl = slice(start, n)
print(f"매수 허용일 {allow[sl].sum()} / {n - start} ({allow[sl].mean():.0%}), 평균 점수 {score[sl].mean():.1f}")
for y in sorted({d.year for d in cal[start:]}):
    ix = [t for t in range(start, n) if cal[t].year == y]
    yr = close[ix[-1]] / close[ix[0]] - 1
    print(f"  {y}: 허용 {allow[ix].mean():5.0%}  평균점수 {score[ix].mean():5.1f}  코스피 {yr:+.1%}")
for h in (5, 20):
    a = fwd[h][sl][allow[sl]]; b = fwd[h][sl][~allow[sl]]
    a, b = a[~np.isnan(a)], b[~np.isnan(b)]
    print(f"다음 {h}일 코스피 수익: 허용일 평균 {a.mean():+.2%} (n={len(a)}) / 금지일 평균 {b.mean():+.2%} (n={len(b)})")
# 연속 금지 구간
runs, cur, s0 = [], 0, None
for t in range(start, n):
    if not allow[t]:
        if cur == 0: s0 = t
        cur += 1
    else:
        if cur: runs.append((cur, cal[s0], cal[t - 1], close[t - 1] / close[s0] - 1))
        cur = 0
if cur: runs.append((cur, cal[s0], cal[n - 1], close[n - 1] / close[s0] - 1))
runs.sort(reverse=True)
print("가장 긴 매수 금지 구간:")
for r in runs[:6]:
    print(f"  {r[0]:3d}거래일 {r[1]} ~ {r[2]}  그동안 코스피 {r[3]:+.1%}")
# 반등 뒤 언제 다시 켜졌나: 저점 대비 코스피가 얼마나 오른 뒤 허용됐나
print("구성요소 상한 점검: 추세 70·분산일 100·주기 75(FTD)여도 폭 15·참여 10이면 점수 =",
      round((0.25 * 70 + 0.20 * 100 + 0.15 * 15 + 0.15 * 10 + 0.10 * 75) / 0.85, 1))
print("        추세 90·분산일 100·주기 80(상승추세)여도 폭 15·참여 10이면 점수 =",
      round((0.25 * 90 + 0.20 * 100 + 0.15 * 15 + 0.15 * 10 + 0.10 * 80) / 0.85, 1))
# 저점 이후 경과
low_t = int(np.argmin(close[start:])) + start
print(f"기간 최저 {cal[low_t]} {close[low_t]:.0f}")
