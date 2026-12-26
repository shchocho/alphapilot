"""엔진이 살 신호의 수익이 몇 종목에 쏠렸는지, 리스크 거부권이 막은 터틀 신호가 어떤 거래였는지."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))
import common13 as c  # noqa: E402

CUT = "2024-08-23"
NAMES = {"volatility_breakout": "변동성 돌파", "oversold_rebound": "과매도 반등", "momentum_burst": "모멘텀 버스트", "vcp": "VCP 돌파",
         "canslim_daily": "CANSLIM", "turtle": "터틀 돌파"}
market, _ = c.load()
df = pd.read_csv(c.DATA / "signals13.csv", dtype={"code": str}, parse_dates=["signal_day"])
tr = df[(df.filled == 1) & (df.signal_day <= CUT)]
print("===== 엔진이 살 신호(안 본 9년): 종목별로 더한 수익이 얼마나 쏠렸나 =====")
for k in NAMES:
    x = tr[tr.technique == k]
    e = x[(x.allow == 1) | (x.blend >= 0)] if k == "oversold_rebound" else x[(x.allow == 1) & (x.would_buy == 1)]
    by = e.groupby("code").ret.sum().sort_values(ascending=False)
    top = [(market.info[code].name, round(v * 100)) for code, v in by.head(5).items()]
    wo = e[~e.code.isin(by.head(5).index)]
    print(f"   {NAMES[k]}: 종목 {len(by)}개 중 플러스 {int((by > 0).sum())}개({(by > 0).mean() * 100:.0f}%), 합계 {by.sum() * 100:+,.0f}%p, 상위 5종목 {by.head(5).sum() * 100:+,.0f}%p {top}, "
          f"상위 5종목을 빼면 거래당 {wo.ret.mean() * 100:+.2f}% ({len(wo):,}건)")

print("\n===== 리스크 거부권이 막은 터틀 신호 (안 본 9년, 국면 열린 날) =====")
t = tr[(tr.technique == "turtle") & (tr.allow == 1)]
for name, sub in (("막힘", t[t.seat_risk <= -0.6]), ("통과", t[t.seat_risk > -0.6])):
    by = sub.groupby("code").ret.sum().sort_values(ascending=False)
    print(f"   {name}: {len(sub):,}건, 평균 {sub.ret.mean() * 100:+.2f}%, 중앙 {sub.ret.median() * 100:+.2f}%, 승률 {(sub.ret > 0).mean() * 100:.0f}%, 가장 나쁜 거래 {sub.ret.min() * 100:+.1f}%, "
          f"표준편차 {sub.ret.std() * 100:.1f}%, 종목 {len(by)}개, 상위 3종목 {[(market.info[k].name, round(v * 100)) for k, v in by.head(3).items()]}, 해마다 평균 {dict((int(y), round(v * 100, 1)) for y, v in sub.groupby(sub.signal_day.dt.year).ret.mean().items())}")

print("\n===== 같은 날 같은 종목에 두 기법이 함께 통과했을 때 (우선순위 점검). 국면 열린 날 =====")
al = df[df.allow == 1]
PAIRS = [("canslim_daily", "turtle"), ("vcp", "turtle"), ("vcp", "canslim_daily"), ("turtle", "volatility_breakout"), ("momentum_burst", "volatility_breakout")]
for per, part in (("안 본 9년", al[al.signal_day <= CUT]), ("본 2.3년", al[al.signal_day > CUT])):
    for a, b in PAIRS:
        m = part[part.technique == a].merge(part[part.technique == b], on=["signal_day", "code"], suffixes=("_a", "_b"))
        if len(m) < 20:
            continue
        fa, fb = m[m.filled_a == 1], m[m.filled_b == 1]
        share = len(m) / max(1, (part.technique == b).sum()) * 100
        print(f"   {per} · {NAMES[a]}(우선) + {NAMES[b]}: 겹친 날 {len(m):,}건 ({NAMES[b]} 신호의 {share:.0f}%) · {NAMES[a]} 계획 체결 {len(fa):,}건 평균 {fa.ret_a.mean() * 100:+.2f}% 보유 중앙 {fa.hold_a.median():.0f}일 / "
              f"{NAMES[b]} 계획 체결 {len(fb):,}건 평균 {fb.ret_b.mean() * 100:+.2f}% 보유 중앙 {fb.hold_b.median():.0f}일")
