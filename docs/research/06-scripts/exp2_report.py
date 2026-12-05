import pandas as pd, numpy as np
df = pd.read_csv("trades.csv", dtype={"code": str})
df["signal_day"] = pd.to_datetime(df["signal_day"])
NAME = {"vcp": "VCP 돌파", "canslim_daily": "CANSLIM", "momentum_burst": "모멘텀 버스트", "turtle": "터틀 돌파", "volatility_breakout": "변동성 돌파"}
def stats(g):
    f = g[g.filled == 1]
    r = f.ret.astype(float)
    win = r[r > 0].sum(); loss = -r[r < 0].sum()
    return pd.Series({"신호": len(g), "체결": len(f), "체결률": len(f) / len(g) if len(g) else np.nan,
                      "평균": r.mean(), "중앙": r.median(), "승률": (r > 0).mean(), "PF": win / loss if loss > 0 else np.nan,
                      "평균보유": pd.to_numeric(f.hold, errors="coerce").mean(), "신호일수": g.signal_day.nunique()})
pd.set_option("display.width", 200); pd.set_option("display.float_format", lambda x: f"{x:.3f}")
print("== 기법별 전체 (2024-08-26 ~ 2026-12-03 신호, 국면 무시, 비용 포함)")
print(df.groupby("technique").apply(stats).rename(index=NAME))
print("\n== 기법 × 국면(허용/금지)")
print(df.groupby(["technique", "allow"]).apply(stats).rename(index=NAME))
crash = df[df.signal_day >= "2026-10-01"]
print("\n== 폭락기(2026-10-01~) 기법별")
print(crash.groupby("technique").apply(stats).rename(index=NAME))
last = df[df.signal_day >= "2026-11-27"]
print("\n== 서버가 막은 기간(11-27~12-03 신호) 기법별")
print(last.groupby("technique").apply(stats).rename(index=NAME))
print("\n== 연도별 (서버 3기법)")
s3 = df[df.technique.isin(["vcp", "turtle", "volatility_breakout"])].copy()
s3["y"] = s3.signal_day.dt.year
print(s3.groupby(["technique", "y"]).apply(stats).rename(index=NAME))
print("\n== 하루 평균 신호 수(유동성 통과, 서버 3기법, 같은 종목 중복 제거)")
d = s3.groupby("signal_day").code.nunique()
print(d.describe())
print("\n== 청산 사유 분포(체결된 것)")
print(df[df.filled == 1].groupby(["technique", "reason"]).size().unstack(fill_value=0).rename(index=NAME))
