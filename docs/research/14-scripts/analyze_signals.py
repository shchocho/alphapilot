"""signals13.csv를 읽어 기법별·기간(보유 기간)별 표를 찍는다. 안 본 구간(~2024-08-23)과 본 구간(2024-08-26~)을 나눈다."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))
import common13 as c  # noqa: E402

pd.set_option("display.width", 250, "display.max_columns", 40, "display.float_format", lambda x: f"{x:,.2f}")
NAMES = {"volatility_breakout": "변동성 돌파", "oversold_rebound": "과매도 반등", "momentum_burst": "모멘텀 버스트",
         "vcp": "VCP 돌파", "canslim_daily": "CANSLIM", "turtle": "터틀 돌파"}
LABEL = {"volatility_breakout": "1일", "oversold_rebound": "1~5일", "momentum_burst": "3~5일", "vcp": "몇 주", "canslim_daily": "몇 주~몇 달", "turtle": "몇 주"}
ORDER = list(NAMES)
HS = (0, 1, 3, 5, 10, 20, 60)
df = pd.read_csv(c.DATA / "signals13.csv", dtype={"code": str}, parse_dates=["signal_day"])
df["period"] = np.where(df.signal_day <= "2024-08-23", "안 본 9년", "본 2.3년")
df["year"] = df.signal_day.dt.year
tr = df[df.filled == 1].copy()
tr["excess"] = tr.ret - tr.uni_ret


def pf(x: pd.Series) -> float:
    lose = -x[x < 0].sum()
    return x[x > 0].sum() / lose if lose > 0 else float("nan")


def rank_corr(a: pd.Series, b: pd.Series) -> float:
    """스피어만 순위 상관(scipy 없이: 순위끼리의 피어슨 상관)."""
    ok = a.notna() & b.notna()
    if ok.sum() <= 30 or a[ok].nunique() <= 1:
        return float("nan")
    return float(a[ok].rank().corr(b[ok].rank()))


def table(t: pd.DataFrame, sig: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for k in ORDER:
        x, s = t[t.technique == k], sig[sig.technique == k]
        if x.empty:
            continue
        yearly = x.groupby("year").ret.mean()
        rows.append({"기법": NAMES[k], "코드 표기": LABEL[k], "신호": len(s), "체결": len(x), "평균%": x.ret.mean() * 100, "중앙%": x.ret.median() * 100,
                     "승률%": (x.ret > 0).mean() * 100, "손익비PF": pf(x.ret), "초과%": x.excess.mean() * 100,
                     "보유 평균": x.hold.mean(), "보유 중앙": x.hold.median(), "보유 90%": x.hold.quantile(0.9),
                     "플러스 해": f"{int((yearly > 0).sum())}/{len(yearly)}"})
    return pd.DataFrame(rows).set_index("기법")


for per in ("안 본 9년", "본 2.3년"):
    print(f"\n===== 1. 기법별 거래 성적 · {per} (비용 뺀 값, 신호 하나당 거래 하나) =====")
    print(table(tr[tr.period == per], df[df.period == per]).to_string())

print("\n===== 2. 산 뒤 h일을 그냥 들고 있었다면 (안 본 9년, 평균 %, 비용 전). 위: 수익, 아래: 유니버스 평균을 뺀 초과 =====")
oos = tr[tr.period == "안 본 9년"]
for kind in ("f", "x"):
    rows = {}
    for k in ORDER:
        x = oos[oos.technique == k]
        rows[NAMES[k]] = [((x[f"f{h}"] - (x[f"u{h}"] if kind == "x" else 0)).mean() * 100) for h in HS]
    print(pd.DataFrame(rows, index=[f"{h}일" for h in HS]).T.to_string())
print("  같은 표, 본 2.3년(초과):")
ins = tr[tr.period == "본 2.3년"]
print(pd.DataFrame({NAMES[k]: [((ins[ins.technique == k][f"f{h}"] - ins[ins.technique == k][f"u{h}"]).mean() * 100) for h in HS] for k in ORDER}, index=[f"{h}일" for h in HS]).T.to_string())

print("\n===== 3. 해마다 거래당 평균 수익 % (괄호 없이 평균, 아래 표는 건수) =====")
print((tr.pivot_table(index="technique", columns="year", values="ret", aggfunc="mean").reindex(ORDER).rename(index=NAMES) * 100).to_string())
print(tr.pivot_table(index="technique", columns="year", values="ret", aggfunc="count").reindex(ORDER).rename(index=NAMES).fillna(0).astype(int).to_string())

print("\n===== 4. 국면 관문이 열린 날 / 닫힌 날의 신호 (안 본 9년, 거래당 평균 %, 건수) =====")
g = oos.groupby(["technique", "allow"]).ret.agg(["mean", "count", pf]).unstack()
g["mean"] *= 100
print(g.reindex(ORDER).rename(index=NAMES).to_string())

print("\n===== 5. 규칙 위원회가 '매수'라고 했을 신호 / 아닌 신호 (안 본 9년) =====")
g = oos.groupby(["technique", "would_buy"]).ret.agg(["mean", "count", pf]).unstack()
g["mean"] *= 100
print(g.reindex(ORDER).rename(index=NAMES).to_string())
print("  국면이 열린 날만:")
g = oos[oos.allow == 1].groupby(["technique", "would_buy"]).ret.agg(["mean", "count", pf]).unstack()
g["mean"] *= 100
print(g.reindex(ORDER).rename(index=NAMES).to_string())

print("\n===== 6. 좌석(관점) 값과 거래 수익의 순위 상관 (안 본 9년, 스피어만) =====")
seats = [col for col in tr.columns if col.startswith("seat_")] + ["blend", "score", "regime_score"]
rows = {}
for k in ORDER:
    x = oos[oos.technique == k]
    rows[NAMES[k]] = {s.replace("seat_", ""): rank_corr(x[s], x.ret) for s in seats}
print(pd.DataFrame(rows).T.to_string())
print("  좌석 종합(blend) 4분위별 거래당 평균 % (낮음→높음):")
rows = {}
for k in ORDER:
    x = oos[oos.technique == k]
    try:
        q = pd.qcut(x.blend, 4, labels=False, duplicates="drop")
        rows[NAMES[k]] = (x.groupby(q).ret.mean() * 100).round(2).tolist()
    except ValueError:
        rows[NAMES[k]] = []
for k, v in rows.items():
    print(f"   {k}: {v}")

print("\n===== 7. 청산 사유 비중 % (안 본 9년) =====")
print((oos.pivot_table(index="technique", columns="reason", values="ret", aggfunc="count").reindex(ORDER).rename(index=NAMES).fillna(0).pipe(lambda d: d.div(d.sum(axis=1), axis=0) * 100)).to_string())
print("\n청산 사유별 거래당 평균 %:")
print((oos.pivot_table(index="technique", columns="reason", values="ret", aggfunc="mean").reindex(ORDER).rename(index=NAMES) * 100).to_string())

print("\n===== 8. 한 종목 쏠림: 수익 합에서 상위 5종목이 차지하는 몫 (안 본 9년) =====")
for k in ORDER:
    x = oos[oos.technique == k]
    by = x.groupby("code").ret.sum().sort_values(ascending=False)
    print(f"   {NAMES[k]}: 수익 합 {x.ret.sum() * 100:,.0f}%p, 상위 5종목 {by.head(5).sum() * 100:,.0f}%p, 종목 {x.code.nunique()}개")

print("\n===== 9. 엔진이 실제로 살 신호만(국면 열림 + 규칙 위원회 매수): 거래 성적과 h일 보유 초과 % =====")
for per, part in (("안 본 9년", oos), ("본 2.3년", ins)):
    eng = part[(part.allow == 1) & (part.would_buy == 1)]
    print(f"  [{per}]")
    print(table(eng, eng).drop(columns=["신호"]).to_string())
    print(pd.DataFrame({NAMES[k]: [((eng[eng.technique == k][f"f{h}"] - eng[eng.technique == k][f"u{h}"]).mean() * 100) for h in HS] for k in ORDER}, index=[f"{h}일" for h in HS]).T.to_string())

print("\n===== 10. 과매도 반등: 국면(열림/닫힘) × 좌석 종합(0 이상/미만), 거래당 평균 % · 건수 · PF =====")
for per, part in (("안 본 9년", oos), ("본 2.3년", ins)):
    x = part[part.technique == "oversold_rebound"].assign(seat_ok=lambda d: np.where(d.blend >= 0, "좌석>=0", "좌석<0"), gate=lambda d: np.where(d.allow == 1, "국면 열림", "국면 닫힘"))
    g = x.groupby(["gate", "seat_ok"]).ret.agg(["mean", "count", pf])
    g["mean"] *= 100
    print(f"  [{per}]")
    print(g.to_string())

print("\n===== 11. 좌석별: 값이 높은 절반 − 낮은 절반의 거래당 평균 % 차이 (안 본 9년). 양수면 그 관점이 수익을 가려낸 것 =====")
rows = {}
for k in ORDER:
    x = oos[oos.technique == k]
    r = {}
    for s in seats:
        v = x[s]
        if v.notna().sum() < 100 or v.nunique() < 2:
            r[s.replace("seat_", "")] = np.nan
            continue
        med = v.median()
        hi, lo = x[v > med].ret, x[v <= med].ret
        r[s.replace("seat_", "")] = (hi.mean() - lo.mean()) * 100 if len(hi) > 30 and len(lo) > 30 else np.nan
    rows[NAMES[k]] = r
print(pd.DataFrame(rows).T.to_string())
print("  좌석이 기권한 비율 %:", {s.replace("seat_", ""): round(float(oos[s].isna().mean() * 100), 1) for s in seats if s.startswith("seat_")})

print("\n===== 12. 기간 묶음별 합계 (안 본 9년 → 본 2.3년) =====")
GROUPS = {"단기(1일)": ["volatility_breakout"], "스윙(2~5일)": ["oversold_rebound", "momentum_burst"], "중기(1주~1달)": ["vcp", "canslim_daily", "turtle"]}
for g, ks in GROUPS.items():
    for per, part in (("안 본 9년", oos), ("본 2.3년", ins)):
        x = part[part.technique.isin(ks)]
        print(f"   {g} · {per}: 체결 {len(x):,}건, 평균 {x.ret.mean() * 100:+.2f}%, 승률 {(x.ret > 0).mean() * 100:.0f}%, PF {pf(x.ret):.2f}, 초과 {x.excess.mean() * 100:+.2f}%, 보유 중앙 {x.hold.median():.0f}일")

print("\n===== 13. 과매도 반등을 엔진 규칙대로 거르면 (국면 열림: 모두 / 닫힘: 좌석 종합 0 이상만) =====")
for per, part in (("안 본 9년", oos), ("본 2.3년", ins)):
    x = part[(part.technique == "oversold_rebound") & ((part.allow == 1) | (part.blend >= 0))]
    yearly = x.groupby("year").ret.mean()
    print(f"   {per}: 체결 {len(x):,}건, 평균 {x.ret.mean() * 100:+.2f}%, 중앙 {x.ret.median() * 100:+.2f}%, 승률 {(x.ret > 0).mean() * 100:.0f}%, PF {pf(x.ret):.2f}, "
          f"보유 중앙 {x.hold.median():.0f}일, 플러스 해 {int((yearly > 0).sum())}/{len(yearly)}, 해마다 {dict((int(k), round(v * 100, 2)) for k, v in yearly.items())}")
print("\n===== 14. 터틀·CANSLIM·VCP: 엔진이 살 신호(국면 열림 + 위원회 매수)의 해마다 거래당 평균 % =====")
eng = tr[(tr.allow == 1) & (tr.would_buy == 1)]
print((eng.pivot_table(index="technique", columns="year", values="ret", aggfunc="mean").reindex(ORDER).rename(index=NAMES) * 100).to_string())
print(eng.pivot_table(index="technique", columns="year", values="ret", aggfunc="count").reindex(ORDER).rename(index=NAMES).fillna(0).astype(int).to_string())

print("\n===== 15. 달 단위로 묶어 본 확실함 (안 본 9년). 신호가 같은 날 몰리므로 달 평균으로 t값을 낸다. |t|가 2 넘으면 우연이라 보기 어렵다 =====")
tr["month"] = tr.signal_day.dt.to_period("M")
oos = tr[tr.period == "안 본 9년"]


def monthly(x: pd.DataFrame, col: str = "ret") -> str:
    m = x.groupby("month")[col].mean()
    if len(m) < 12:
        return f"달 {len(m)}개(부족)"
    t = m.mean() / (m.std(ddof=1) / np.sqrt(len(m)))
    return f"달 {len(m)}개, 플러스인 달 {(m > 0).mean() * 100:.0f}%, 달 평균 {m.mean() * 100:+.2f}%, t {t:+.1f}"


for k in ORDER:
    x = oos[oos.technique == k]
    e = x[(x.allow == 1) & (x.would_buy == 1)] if k != "oversold_rebound" else x[(x.allow == 1) | (x.blend >= 0)]
    print(f"   {NAMES[k]}: 모든 신호 [{monthly(x)}] / 엔진이 살 신호 [{monthly(e)}] / 엔진이 살 신호의 초과수익 [{monthly(e, 'excess')}]")
