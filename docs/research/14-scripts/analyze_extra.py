"""보고서에 쓸 추가 점검: 기법끼리 자리 다툼, 후보 순위 규칙, 좌석 문턱, VCP 청산 규칙, 11월 이후 체결."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))
import common13 as c  # noqa: E402

from app.techniques import registry  # noqa: E402

pd.set_option("display.width", 250, "display.max_columns", 40, "display.float_format", lambda x: f"{x:,.2f}")
CUT = "2024-08-23"
NAMES = {"volatility_breakout": "변동성 돌파", "oversold_rebound": "과매도 반등", "momentum_burst": "모멘텀 버스트", "vcp": "VCP 돌파",
         "canslim_daily": "CANSLIM", "turtle": "터틀 돌파", "crash_accumulate": "하락 적립"}
runs = {r["name"]: r for r in json.loads((c.DATA / "engine13.json").read_text(encoding="utf-8"))}
market, _ = c.load()


def pf(s: pd.Series) -> float:
    lose = -s[s < 0].sum()
    return float(s[s > 0].sum() / lose) if lose > 0 else float("nan")


print("===== A. 여러 기법을 함께 켠 계좌에서 기법별 실현 손익(만 원)과 매도 건수 =====")
for n in ["서버 설정(기법 4개)", "서버 − 변동성 돌파", "서버 + 하락 적립", "스윙만: 과매도 반등+모멘텀 버스트", "중기만: VCP+CANSLIM+터틀", "기본 설정(기법 6개, 8종목)"]:
    f = pd.DataFrame([x for x in runs[n]["fills"] if x["side"] == "sell"])
    f["구간"] = np.where(f.day <= CUT, "안 본", "본")
    g = f.groupby(["technique", "구간"]).pnl.agg(["sum", "count"]).unstack("구간")
    line = []
    for k in g.index:
        for per in ("안 본", "본"):
            s, cnt = g.get(("sum", per), pd.Series(dtype=float)).get(k, 0), g.get(("count", per), pd.Series(dtype=float)).get(k, 0)
            if cnt and not np.isnan(cnt):
                line.append(f"{NAMES.get(k, k)} {per} {s / 1e4:+,.0f}만({int(cnt)}건)")
    held = [(h["name"], NAMES.get(h["technique"], h["technique"]), h["opened_on"], f"{h['pnl'] / 1e4:+,.0f}만") for h in runs[n]["holdings"]]
    print(f" [{n}] " + " · ".join(line) + f" · 끝날 때 보유 {held}")

print("\n===== B. 같은 날 같은 비중으로 '유니버스 평균'을 들었다면 (수익 %). 살아남은 대형주 효과를 뺀 비교 =====")
cal = [d.isoformat() for d in market.calendar]
wide = pd.DataFrame({code: pd.Series(f.close, index=[d.astype("M8[D]").astype(object).isoformat() for d in f.dates]) for code, f in market.stocks.items()}).reindex(cal)
UR = wide.pct_change(fill_method=None).mean(axis=1).fillna(0)
rows = {}
for n, r in runs.items():
    if n.startswith(("창 ", "비용", "거래량", "시작일")):
        continue
    eq, ex = pd.Series(r["equity"], index=r["dates"]), pd.Series(r["exposure"], index=r["dates"])
    ur = UR.reindex(r["dates"])
    m = (1 + ex.shift(1).fillna(0) * ur).cumprod()
    rows[n] = {}
    for per, a, b in (("안 본", None, CUT), ("본", CUT, None)):
        e = eq[(eq.index <= b)] if b else eq[eq.index >= max(d for d in eq.index if d <= a)]
        mm = m.reindex(e.index)
        rows[n][f"{per} 계좌%"] = (e.iloc[-1] / e.iloc[0] - 1) * 100
        rows[n][f"{per} 같은비중 유니버스%"] = (mm.iloc[-1] / mm.iloc[0] - 1) * 100
        rows[n][f"{per} 차이%p"] = rows[n][f"{per} 계좌%"] - rows[n][f"{per} 같은비중 유니버스%"]
print(pd.DataFrame(rows).T.to_string())

print("\n===== C. 2015년부터 이어 달린 계좌의 2026-11-01 이후 체결 =====")
for n in ["서버 설정(기법 4개)", "기본 설정(기법 6개, 8종목)", "서버 + 하락 적립", "서버 − 변동성 돌파"]:
    late = [x for x in runs[n]["fills"] if x["day"] >= "2026-11-01"]
    print(f" [{n}] 매수 {sum(x['side'] == 'buy' for x in late)}건, 매도 {sum(x['side'] == 'sell' for x in late)}건:",
          [(x["day"], x["name"], x["side"], NAMES.get(x["technique"], x["technique"]), x["reason"], None if x["pnl_pct"] is None else f"{x['pnl_pct']:+.1%}") for x in late])

df = pd.read_csv(c.DATA / "signals13.csv", dtype={"code": str}, parse_dates=["signal_day"])
df["per"] = np.where(df.signal_day <= CUT, "안 본 9년", "본 2.3년")
PRI = {k: n for n, k in enumerate(registry.PLAN_PRIORITY)}

print("\n===== D. 후보 순위 규칙(점수 60% + 좌석 종합 40%, 하루 8자리) 점검 =====")
for label, enabled in (("서버 기법 4개", c.SERVER_TECH), ("기본 기법 6개", registry.DEFAULT_ENTRY_KEYS)):
    x = df[df.technique.isin(enabled)].copy()
    x = x[(x.allow == 1) | x.technique.isin(registry.REGIME_FREE)]  # 국면이 막은 날은 국면과 따로 움직이는 기법만
    x["pri"] = x.technique.map(PRI)
    x = x.sort_values(["signal_day", "code", "pri"]).drop_duplicates(["signal_day", "code"], keep="first")  # 종목당 계획 하나
    x = x[(x.allow == 1) | (x.blend >= 0)]
    x["rank"] = 0.6 * x.score + 0.4 * (x.blend + 1.0) * 50.0
    x = x.sort_values(["signal_day", "rank", "code"], ascending=[True, False, True])
    x["pos"] = x.groupby("signal_day").cumcount()
    x["n_day"] = x.groupby("signal_day").code.transform("size")
    x["buyable"] = (x.would_buy == 1) | x.technique.isin(registry.REGIME_FREE)
    x["top8"] = x.pos < 8
    for per, part in x.groupby("per", sort=False):
        days = part.groupby("signal_day").n_day.first()
        t8 = part[part.top8]
        print(f" [{label} · {per}] 신호 있는 날 {len(days):,}일, 그중 8자리를 넘친 날 {(days > 8).mean() * 100:.0f}% (하루 후보 중앙 {days.median():.0f}개, 가장 많은 날 {days.max()}개)")
        print(f"    8자리 안: {len(t8):,}개, 그중 위원회가 안 사서 자리만 차지한 것 {(~t8.buyable).mean() * 100:.0f}%")
        mix = t8.technique.map(NAMES).value_counts(normalize=True).mul(100).round(0).to_dict()
        mix_all = part.technique.map(NAMES).value_counts(normalize=True).mul(100).round(0).to_dict()
        print(f"    8자리 안 기법 비율 % {mix} / 전체 후보 비율 % {mix_all}")
        b = part[part.buyable & (part.filled == 1)]
        for name, sub in (("8자리 안", b[b.top8]), ("밀려남", b[~b.top8])):
            if len(sub):
                print(f"    살 수 있는 신호 · {name}: 체결 {len(sub):,}건, 평균 {sub.ret.mean() * 100:+.2f}%, 승률 {(sub.ret > 0).mean() * 100:.0f}%, PF {pf(sub.ret):.2f}")
        crowded = b[b.n_day > 8]
        for k, sub in crowded.groupby("technique"):
            i8, o8 = sub[sub.top8], sub[~sub.top8]
            if len(i8) > 30 and len(o8) > 30:
                print(f"      넘친 날만 · {NAMES[k]}: 8자리 안 {i8.ret.mean() * 100:+.2f}% ({len(i8):,}건) / 밀려남 {o8.ret.mean() * 100:+.2f}% ({len(o8):,}건)")

tr = df[df.filled == 1]
oos = tr[tr.per == "안 본 9년"]
ORDER = ["volatility_breakout", "oversold_rebound", "momentum_burst", "vcp", "canslim_daily", "turtle"]

print("\n===== E. 좌석 종합 점수 구간별 거래당 평균 % (안 본 9년, 국면 열린 날만). 지금 매수 문턱은 +0.25 =====")
bins = [-2, 0, 0.15, 0.25, 0.35, 0.5, 2]
labels = ["0 미만", "0~0.15", "0.15~0.25", "0.25~0.35", "0.35~0.5", "0.5 이상"]
o = oos[oos.allow == 1].assign(b=lambda d: pd.cut(d.blend, bins, labels=labels, right=False))
m = o.pivot_table(index="technique", columns="b", values="ret", aggfunc="mean", observed=False).reindex(ORDER).rename(index=NAMES) * 100
n = o.pivot_table(index="technique", columns="b", values="ret", aggfunc="count", observed=False).reindex(ORDER).rename(index=NAMES)
print(m.to_string())
print(n.fillna(0).astype(int).to_string())

print("\n===== F. 국면 점수 구간별 거래당 평균 % (안 본 9년). 지금 매수 허용 문턱은 50 =====")
rb = [0, 30, 40, 50, 60, 70, 101]
rl = ["30 미만", "30~40", "40~50", "50~60", "60~70", "70 이상"]
o = oos.assign(b=lambda d: pd.cut(d.regime_score, rb, labels=rl, right=False))
print((o.pivot_table(index="technique", columns="b", values="ret", aggfunc="mean", observed=False).reindex(ORDER).rename(index=NAMES) * 100).to_string())
print(o.pivot_table(index="technique", columns="b", values="ret", aggfunc="count", observed=False).reindex(ORDER).rename(index=NAMES).fillna(0).astype(int).to_string())
print("  국면 점수와 매수 허용이 어긋난 신호 비율 %:", round(float(((oos.regime_score >= 50) != (oos.allow == 1)).mean() * 100), 1))

print("\n===== G. 50일선 아래에서 산 추세 거래 (청산 규칙이 '종가가 50일선 아래면 판다'인 기법) =====")
for k in ("vcp", "canslim_daily"):
    x = tr[tr.technique == k].copy()
    below = []
    for r in x.itertuples():
        feat = market.stocks[r.code]
        i = feat.index_of(r.signal_day.date())
        below.append(bool(feat.close[i] < feat.f["sma50"][i]))
    x["below"] = below
    for per, part in x.groupby("per", sort=False):
        for flag, sub in part.groupby("below"):
            print(f"   {NAMES[k]} · {per} · 신호 날 종가가 50일선 {'아래' if flag else '위'}: {len(sub):,}건, 평균 {sub.ret.mean() * 100:+.2f}%, 보유 중앙 {sub.hold.median():.0f}일, "
                  f"규칙 청산 {(sub.reason == 'rule_exit').mean() * 100:.0f}%, 엔진이 살 신호 {((sub.allow == 1) & (sub.would_buy == 1)).mean() * 100:.0f}%")

print("\n===== H. 보유 기간 분포(거래일): 4분위와 90% =====")
q = tr.groupby(["per", "technique"]).hold.quantile([0.25, 0.5, 0.75, 0.9]).unstack().reindex(ORDER, level=1).rename(index=NAMES, level=1)
print(q.to_string())
print("  60일 상한까지 들고 간 비율 %:", (tr.assign(cap=tr.reason == "open").groupby("technique").cap.mean().reindex(ORDER).rename(index=NAMES) * 100).round(1).to_dict())
