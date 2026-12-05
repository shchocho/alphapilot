"""코스피 1997~2026: 1년 고점보다 크게 빠졌을 때 사서 오래 들면? 지수 기준(배당·비용 없음)."""
import numpy as np
import pandas as pd

k = pd.read_csv("kospi_daily.csv", parse_dates=["date"]).set_index("date").close
k = k[~k.index.duplicated()]
c = k.values
dd = k / k.rolling(250, min_periods=200).max() - 1
H = (60, 120, 250, 500)


def fwd(t):
    return {h: (c[t + h] / c[t] - 1) if t + h < len(c) else np.nan for h in H}


base = pd.DataFrame([fwd(t) for t in range(250, len(c))])
print("모든 날 사서 들고 있기(기준): " + " | ".join(f"{h}일 평균 {base[h].mean():+.1%} 플러스 {(base[h] > 0).mean():.0%}" for h in H))
for th in (0.20, 0.30, 0.40):
    x = pd.DataFrame([fwd(t) for t in range(250, len(c)) if dd.iloc[t] <= -th])
    print(f"고점 −{th:.0%} 이하인 날마다 사기({len(x)}일): " + " | ".join(f"{h}일 평균 {x[h].mean():+.1%} 플러스 {(x[h] > 0).mean():.0%}" for h in H))

print("\n사건별: 1년 고점 대비 처음 −20%를 깬 날 산다(고점 −10% 위로 회복하면 새 사건)")
armed, rows = True, []
for t in range(250, len(c)):
    if dd.iloc[t] > -0.10:
        armed = True
    if armed and dd.iloc[t] <= -0.20:
        armed = False
        f = fwd(t)
        after = c[t:]
        lo_i = int(np.argmin(after[: 500]))
        rec = next((j for j in range(1, len(after)) if after[j] >= c[t]), None)
        bottom30 = next((j for j in range(len(after)) if c[t + j] <= k.iloc[: t + 1].tail(250).max() * 0.7), None)
        rows.append({"날": k.index[t].date(), "코스피": round(c[t]), "더 빠진 최저": after[: 500].min() / c[t] - 1,
                     "최저까지": lo_i, "본전 회복": rec, **{f"{h}일": f[h] for h in H}})
r = pd.DataFrame(rows)
pd.set_option("display.width", 200)
fmt = {c_: (lambda v: f"{v:+.0%}" if pd.notna(v) else "-") for c_ in ["더 빠진 최저", *[f"{h}일" for h in H]]}
print(r.to_string(index=False, formatters=fmt))
