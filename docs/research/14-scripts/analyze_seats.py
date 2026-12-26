"""좌석(관점)이 같은 달 안에서 좋은 거래를 가려냈는지. 국면 효과를 빼려고 국면이 열린 날만, 달마다 위·아래 절반을 비교한다."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))
import common13 as c  # noqa: E402

from app.core.market_rules import round_down_tick  # noqa: E402

pd.set_option("display.width", 250, "display.max_columns", 40)
CUT = "2024-08-23"
NAMES = {"volatility_breakout": "변동성 돌파", "oversold_rebound": "과매도 반등", "momentum_burst": "모멘텀 버스트", "vcp": "VCP 돌파",
         "canslim_daily": "CANSLIM", "turtle": "터틀 돌파"}
ORDER = list(NAMES)
df = pd.read_csv(c.DATA / "signals13.csv", dtype={"code": str}, parse_dates=["signal_day"])
tr = df[df.filled == 1].copy()
tr["month"] = tr.signal_day.dt.to_period("M")
COLS = {"seat_trend": "추세", "seat_breakout": "돌파", "seat_growth": "성장·수급", "seat_momentum": "모멘텀", "seat_overheat": "과열·눌림",
        "seat_risk": "리스크", "blend": "좌석 종합", "score": "기법 점수"}


def split(x: pd.DataFrame, col: str) -> str:
    diffs = []
    for _, m in x.groupby("month"):
        v = m[col]
        if v.notna().sum() < 10:
            continue
        med = v.median()
        hi, lo = m[v > med].ret, m[v <= med].ret
        if len(hi) < 5:  # 값이 몇 가지뿐이고 중앙값이 최댓값인 좌석(과열·리스크): 중앙값 이상 / 미만으로 나눈다
            hi, lo = m[v >= med].ret, m[v < med].ret
        if len(hi) >= 5 and len(lo) >= 5:
            diffs.append(hi.mean() - lo.mean())
    if len(diffs) < 12:
        return "–"
    d = np.array(diffs)
    return f"{d.mean() * 100:+.2f} (t {d.mean() / (d.std(ddof=1) / np.sqrt(len(d))):+.1f})"


for per, part in (("안 본 9년", tr[tr.signal_day <= CUT]), ("본 2.3년", tr[tr.signal_day > CUT])):
    print(f"\n===== 좌석 값이 높은 절반 − 낮은 절반, 거래당 평균 %p · {per} · 국면 열린 날만 · 달마다 비교해 평균 (t가 ±2를 넘어야 믿을 만하다) =====")
    o = part[part.allow == 1]
    print(pd.DataFrame({NAMES[k]: {lab: split(o[o.technique == k], col) for col, lab in COLS.items()} for k in ORDER}).T.to_string())

oos = tr[tr.signal_day <= CUT]
print("\n===== 좌석 값 분포 (안 본 9년, 국면 열린 날 체결 신호): 중앙값 / 0보다 큰 비율 % =====")
o = oos[oos.allow == 1]
print(pd.DataFrame({NAMES[k]: {lab: f"{o[o.technique == k][col].median():+.2f} / {(o[o.technique == k][col] > 0).mean() * 100:.0f}%" for col, lab in COLS.items() if col != "score"} for k in ORDER}).T.to_string())

print("\n===== 리스크 거부권(리스크 좌석 −0.6 이하): 막힌 신호와 통과한 신호의 거래당 평균 % (안 본 9년, 국면 열린 날) =====")
for k in ORDER:
    x = o[o.technique == k]
    veto, ok = x[x.seat_risk <= -0.6], x[x.seat_risk > -0.6]
    if len(veto) >= 20:
        print(f"   {NAMES[k]}: 거부권에 막힘 {len(veto):,}건({len(veto) / len(x) * 100:.0f}%) 평균 {veto.ret.mean() * 100:+.2f}% / 통과 {len(ok):,}건 평균 {ok.ret.mean() * 100:+.2f}%")

print("\n===== 확신 등급(좌석 종합으로 정함)별 거래당 평균 % (안 본 9년, 엔진이 살 신호) =====")
e = o[o.would_buy == 1].assign(conv=lambda d: pd.cut(d.blend, [0.25, 0.30, 0.45, 0.60, 2], labels=["낮음 0.25~", "보통 0.30~", "높음 0.45~", "매우 높음 0.60~"], right=False))
print((e.pivot_table(index="technique", columns="conv", values="ret", aggfunc="mean", observed=False).reindex(ORDER).rename(index=NAMES) * 100).round(2).to_string())
print(e.pivot_table(index="technique", columns="conv", values="ret", aggfunc="count", observed=False).reindex(ORDER).rename(index=NAMES).fillna(0).astype(int).to_string())

print("\n===== 과매도 반등 지정가: 저가가 지정가와 딱 같았던(체결이 불확실한) 거래 =====")
market, _ = c.load()
x = df[(df.technique == "oversold_rebound") & (df.filled == 1) & ((df.allow == 1) | (df.blend >= 0))].copy()
exact = []
for r in x.itertuples():
    feat = market.stocks[r.code]
    i = feat.index_of(r.signal_day.date())
    exact.append(float(feat.low[i + 1]) >= round_down_tick(float(feat.low[i]) * 0.99))
x["exact"] = exact
for per, part in (("안 본 9년", x[x.signal_day <= CUT]), ("본 2.3년", x[x.signal_day > CUT])):
    thru = part[~part.exact]
    print(f"   {per}: 전체 {len(part):,}건 평균 {part.ret.mean() * 100:+.2f}% / 딱 닿기만 한 것 {int(part.exact.sum())}건 평균 {part[part.exact].ret.mean() * 100:+.2f}% / "
          f"지정가를 한 호가라도 뚫은 것 {len(thru):,}건 평균 {thru.ret.mean() * 100:+.2f}%, 승률 {(thru.ret > 0).mean() * 100:.0f}%")
