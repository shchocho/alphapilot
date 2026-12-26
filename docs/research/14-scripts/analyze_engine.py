"""engine13.json을 읽어 계좌 단위 표를 찍는다."""
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).parent))
import common13 as c  # noqa: E402

from app.backtest import metrics  # noqa: E402

pd.set_option("display.width", 250, "display.max_columns", 40, "display.float_format", lambda x: f"{x:,.2f}")
CUT = "2024-08-23"  # 이 날까지가 안 본 구간
runs = {r["name"]: r for r in json.loads((c.DATA / "engine13.json").read_text(encoding="utf-8"))}

# 유니버스 평균 지수(그날 봉이 있는 종목의 종가 수익률 평균). 지금 상장된 대형주만이라 실제보다 좋게 나온다
market, _ = c.load()
cal = [d.isoformat() for d in market.calendar]
wide = pd.DataFrame({code: pd.Series(f.close, index=[d.astype("M8[D]").astype(object).isoformat() for d in f.dates]) for code, f in market.stocks.items()}).reindex(cal)
UNI = (1 + wide.pct_change(fill_method=None).mean(axis=1).fillna(0)).cumprod()


def seg(dates: list[str], values: list[float], a: str | None, b: str | None) -> tuple[list[str], list[float]]:
    """a 다음 날부터 b까지. 시작값은 a일 값(없으면 첫 값)."""
    i0 = max((i for i, d in enumerate(dates) if a is not None and d <= a), default=0)
    i1 = max(i for i, d in enumerate(dates) if b is None or d <= b)
    return dates[i0 : i1 + 1], values[i0 : i1 + 1]


def stats(dates: list[str], values: list[float]) -> dict:
    ds = [date.fromisoformat(d) for d in dates]
    return {"수익%": (values[-1] / values[0] - 1) * 100, "연%": metrics.cagr(values) * 100, "낙폭%": min(metrics.drawdown_series(values)) * 100,
            "샤프": metrics.sharpe(metrics.daily_returns(values))}


def matched(r: dict, a: str | None, b: str | None) -> float:
    """같은 날 같은 비중으로 코스피를 들었다면(수익 %). 종목을 고른 값이 있었는지 본다."""
    d, bench = seg(r["dates"], r["benchmark"], a, b)
    _, expo = seg(r["dates"], r["exposure"], a, b)
    v = 1.0
    for i in range(1, len(d)):
        v *= 1 + expo[i - 1] * (bench[i] / bench[i - 1] - 1)
    return (v - 1) * 100


def row(r: dict, a: str | None, b: str | None) -> dict:
    d, e = seg(r["dates"], r["equity"], a, b)
    _, bench = seg(r["dates"], r["benchmark"], a, b)
    _, expo = seg(r["dates"], r["exposure"], a, b)
    s = stats(d, e)
    fills = [f for f in r["fills"] if d[0] < f["day"] <= d[-1]] if a else [f for f in r["fills"] if f["day"] <= d[-1]]
    sells = [f for f in fills if f["side"] == "sell"]
    pnl = [f["pnl"] or 0 for f in sells]
    lose = -sum(p for p in pnl if p < 0)
    buy_days = len({f["day"] for f in fills if f["side"] == "buy"})
    u = UNI.reindex(d)
    return {**s, "코스피%": (bench[-1] / bench[0] - 1) * 100, "코스피낙폭%": min(metrics.drawdown_series(bench)) * 100,
            "유니평균%": (u.iloc[-1] / u.iloc[0] - 1) * 100, "같은비중코스피%": matched(r, a, b), "평균노출%": float(np.mean(expo)) * 100,
            "매수한날%": buy_days / max(1, len(d) - 1) * 100, "매도건": len(sells), "승률%": (sum(p > 0 for p in pnl) / len(pnl) * 100) if pnl else float("nan"),
            "PF": (sum(p for p in pnl if p > 0) / lose) if lose > 0 else float("nan"),
            "보유일": float(np.mean([f["hold"] or 0 for f in sells])) if sells else float("nan")}


FULL = [n for n in runs if not n.startswith(("창 ", "비용", "거래량", "시작일"))]
for title, a, b in (("안 본 구간 2015-09-24 ~ 2024-08-23 (8.9년)", None, CUT), ("본 구간 2024-08-26 ~ 2026-12-08 (이어 달린 계좌)", CUT, None), ("전체 2015-09-24 ~ 2026-12-08 (11.2년)", None, None)):
    print(f"\n===== {title} · 3천만 원 =====")
    print(pd.DataFrame({n: row(runs[n], a, b) for n in FULL}).T.to_string())

print("\n===== 해마다 수익 % =====")
years = sorted({d[:4] for d in runs[FULL[0]]["dates"]})
tab = {}
for n in ["서버 설정(기법 4개)", "기본 설정(기법 6개, 8종목)", "서버 + 하락 적립", "단기만: 변동성 돌파", "스윙만: 과매도 반등+모멘텀 버스트", "중기만: VCP+CANSLIM+터틀", "장기만: 하락 적립"]:
    s = pd.Series(runs[n]["equity"], index=runs[n]["dates"])
    tab[n] = {y: (s[s.index.str.startswith(y)].iloc[-1] / (s[s.index < y].iloc[-1] if (s.index < y).any() else 30_000_000) - 1) * 100 for y in years}
s = pd.Series(runs[FULL[0]]["benchmark"], index=runs[FULL[0]]["dates"])
tab["코스피"] = {y: (s[s.index.str.startswith(y)].iloc[-1] / (s[s.index < y].iloc[-1] if (s.index < y).any() else s.iloc[0]) - 1) * 100 for y in years}
u = UNI.reindex(runs[FULL[0]]["dates"])
tab["유니버스 평균"] = {y: (u[u.index.str.startswith(y)].iloc[-1] / (u[u.index < y].iloc[-1] if (u.index < y).any() else u.iloc[0]) - 1) * 100 for y in years}
print(pd.DataFrame(tab).T.to_string())

print("\n===== 2.3년 창 5개 (새 계좌 3천만 원) =====")
print(pd.DataFrame({n: row(r, None, None) for n, r in runs.items() if n.startswith("창 ")}).T[["수익%", "낙폭%", "코스피%", "코스피낙폭%", "유니평균%", "같은비중코스피%", "평균노출%", "매수한날%", "매도건", "PF"]].to_string())

print("\n===== 비용·거래량 보정·시작일을 바꾸면 =====")
base = runs["서버 설정(기법 4개)"]
print(pd.DataFrame({n: row(r, None, None) for n, r in runs.items() if n.startswith(("비용", "거래량")) or n == "서버 설정(기법 4개)"}).T[["수익%", "연%", "낙폭%", "매도건", "PF"]].to_string())
print(pd.DataFrame({n: row(r, None, None) for n, r in runs.items() if n.startswith("시작일") or n == "창 2024-08-26~2026-12-08 서버 설정"}).T[["수익%", "낙폭%", "코스피%", "매도건", "PF"]].to_string())

print("\n===== 서버 설정: 기법별 실현 손익(원)과 건수, 구간별 =====")
f = pd.DataFrame([x for x in base["fills"] if x["side"] == "sell"])
f["구간"] = np.where(f.day <= CUT, "안 본", "본")
print(f.pivot_table(index="technique", columns="구간", values="pnl", aggfunc=["sum", "count", "mean"]).to_string())
print("청산 사유:", f.groupby("reason").pnl.agg(["count", "sum"]).to_dict("index"))
top = f.sort_values("pnl", ascending=False).head(5)
print(f"실현 손익 합 {f.pnl.sum():,}원, 상위 5건 {top.pnl.sum():,}원:", [(r.day, r.name_, r.technique, f"{r.pnl:+,}") for r in top.rename(columns={"name": "name_"}).itertuples()])
print("끝날 때 보유:", [(h["name"], h["technique"], h["opened_on"], f"{h['pnl']:+,}") for h in base["holdings"]])

print("\n===== 하락 적립 체결 (장기만 실행) =====")
acc = runs["장기만: 하락 적립"]
a = pd.DataFrame(acc["fills"])
if not a.empty:
    s = a[a.side == "sell"]
    print("매수", int((a.side == "buy").sum()), "건 / 매도", len(s), "건")
    if not s.empty:
        s = s.assign(month=s.day.str[:7])
        print(s.groupby("month").agg(건수=("pnl", "count"), 평균수익률=("pnl_pct", "mean"), 손익합=("pnl", "sum"), 평균보유일=("hold", "mean"), 사유=("reason", lambda x: ",".join(sorted(set(x))))).to_string())
    b = a[a.side == "buy"].assign(month=lambda d: d.day.str[:7])
    print("매수한 달:", b.groupby("month").size().to_dict())
    print("끝날 때 보유:", [(h["name"], h["opened_on"], f"{h['pnl_pct']:+.1%}") for h in acc["holdings"]])
