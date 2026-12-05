"""11/20~12/4의 장중 스윙이 실제로 어땠나(사후 기준). 날별·구간별로 요약한다."""
import pickle
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).parent
m5 = pickle.load(open(HERE / "m5_clean.pkl", "rb"))
d = pd.read_csv(HERE.parent / "06-scripts" / "bars.csv", dtype={"code": str})
d["date"] = pd.to_datetime(d["date"]).dt.date
d = d.sort_values(["code", "date"])
d["prev_close"] = d.groupby("code").close.shift(1)
dd = d.set_index(["code", "date"])
kospi = d[d.code == "KOSPI"].set_index("date")

rows = []
for code, days in m5.items():
    for day, a in days.items():
        if (code, day) not in dd.index:
            continue
        r = dd.loc[(code, day)]
        o, c, pc = float(r.open), float(r.close), float(r.prev_close)
        lo = np.nanmin(a[:, 2])
        k_lo = int(np.nanargmin(a[:, 2]))
        after_hi = max(np.nanmax(a[k_lo:, 1]), c)  # 저점 뒤 최고(장 마감 포함)
        # 사후 최선의 장중 매수→매도(봉 단위, 저가 매수·이후 고가 매도), 상한선
        lows, highs = a[:, 2], a[:, 1]
        best = 0.0
        run_min = np.inf
        for t in range(len(a)):
            if not np.isnan(highs[t]) and run_min < np.inf:
                best = max(best, highs[t] / run_min - 1)
            if not np.isnan(lows[t]):
                run_min = min(run_min, lows[t])
        rows.append({"code": code, "day": day, "gap": o / pc - 1, "oc": c / o - 1, "open_to_low": lo / o - 1,
                     "low_to_close": c / lo - 1, "low_to_after_hi": after_hi / lo - 1, "best": best, "low_slot": k_lo})
df = pd.DataFrame(rows)
df.to_pickle(HERE / "anatomy.pkl")


def summary(x: pd.DataFrame) -> dict:
    return {"종목일": len(x), "갭 평균": x.gap.mean(), "시가→종가 평균": x.oc.mean(), "시가→종가 +면": (x.oc > 0).mean(),
            "시가→저가 평균": x.open_to_low.mean(), "저가→종가 평균": x.low_to_close.mean(),
            "저가 뒤 3%+ 반등": (x.low_to_after_hi >= 0.03).mean(), "사후 최선 평균": x.best.mean(), "사후 최선 1%+": (x.best >= 0.01).mean()}


W = {"전체 9/8~12/4": (date(2026, 9, 8), date(2026, 12, 4)), "9월": (date(2026, 9, 8), date(2026, 9, 30)),
     "폭락기 10/1~11/19": (date(2026, 10, 1), date(2026, 11, 19)), "11/20~12/4": (date(2026, 11, 20), date(2026, 12, 4))}
print(pd.DataFrame({k: summary(df[(df.day >= a) & (df.day <= b)]) for k, (a, b) in W.items()}).round(4).to_string())

print("\n날별 (11/20~12/4)")
x = df[df.day >= date(2026, 11, 20)]
for day, g in x.groupby("day"):
    kr = kospi.loc[day]
    kp = kospi.close.shift(1).loc[day]
    print(f"{day} 코스피 갭 {kr.open / kp - 1:+.2%} 시가→종가 {kr.close / kr.open - 1:+.2%} | 종목 시가→종가 평균 {g.oc.mean():+.2%} "
          f"(+ {(g.oc > 0).mean():.0%}) 저가→종가 평균 {g.low_to_close.mean():+.2%} 저점 시각 중앙 {g.low_slot.median() * 5 // 60 + 9:.0f}시"
          f"{int(g.low_slot.median() * 5 % 60):02d}분 사후 최선 평균 {g.best.mean():+.2%}")
