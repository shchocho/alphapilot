"""종목 모멘텀(그때 알 수 있던 거래대금 상위 종목, 상장폐지 포함). 월말에 고르고 다음 거래일 시가에 바꾼다."""
import json, numpy as np, warnings
warnings.filterwarnings("ignore")
z = np.load("../data/panel.npz"); days = z["days"]; codes = np.array([str(c) for c in z["codes"]]); cube = z["cube"].astype(np.float32)
L = json.load(open("../data/long/_listing.json", encoding="utf-8")); stock = np.array([c in L for c in codes])
kospi = cube[list(codes).index("KOSPI"), 3].astype(float)
O, H, C, V = (cube[stock, k].astype(np.float32) for k in (0, 1, 3, 4)); T = len(days); N = C.shape[0]
val = np.nan_to_num(C * V); cs = np.cumsum(val, axis=1)
FEE, TAX, SLIP = 0.00015, 0.002, 0.0015  # 소형 주문이라도 호가 차를 넉넉히 본다
ME = [t for t in range(T - 1) if days[t] // 100 != days[t + 1] // 100]
last = np.array([np.where(~np.isnan(C[i]))[0][-1] if (~np.isnan(C[i])).any() else -1 for i in range(N)])
Cf = C.copy()
for t in range(1, T):
    m = np.isnan(Cf[:, t]); Cf[m, t] = Cf[m, t - 1]
def uni(t, n):
    v = (cs[:, t] - cs[:, t - 245]) / 245; ok = ~np.isnan(C[:, t]) & (C[:, t] >= 1000) & ~np.isnan(C[:, t - 245]) & (V[:, t] > 0)
    v = np.where(ok, v, -1); return np.argsort(-v)[:n]
sma200 = np.array([kospi[max(0, t - 199):t + 1].mean() for t in range(T)])
def sig(kind, t, u):
    if kind == "12-1": return Cf[u, t - 21] / Cf[u, t - 252] - 1
    if kind == "6-1": return Cf[u, t - 21] / Cf[u, t - 126] - 1
    if kind == "3m": return Cf[u, t] / Cf[u, t - 63] - 1
    if kind == "52고": return Cf[u, t] / np.nanmax(H[u, t - 251:t + 1], axis=1)
    if kind == "저변동": r = np.diff(np.log(Cf[u, t - 120:t + 1]), axis=1); return -np.nanstd(r, axis=1)
def run(kind, k, n, filt, start=20160104):
    t0 = int(np.searchsorted(days, start)); cash, q, eq, tr = 1.0, {}, [], 0
    me = set(ME); plan = None
    def choose(t):
        if filt and kospi[t] <= sma200[t]: return []
        u = uni(t, n); s = sig(kind, t, u); s = np.where(np.isnan(s), -9, s); return [int(i) for i in u[np.argsort(-s)[:k]]]
    plan = choose(t0 - 1)
    for t in range(t0, T):
        if plan is not None:
            px = lambda i: float(O[i, t]) if not np.isnan(O[i, t]) and O[i, t] > 0 else float(Cf[i, t])
            total = cash + sum(x * px(i) for i, x in q.items())
            for i in list(q):
                if i not in plan: cash += q.pop(i) * px(i) * (1 - SLIP) * (1 - FEE - TAX); tr += 1
            for i in plan:
                if i not in q and not np.isnan(O[i, t]):
                    amt = min(total / k, cash); 
                    if amt > 1e-6: q[i] = amt / (px(i) * (1 + SLIP) * (1 + FEE)); cash -= amt; tr += 1
            plan = None
        for i in list(q):  # 상장폐지: 마지막 봉 종가에 정리
            if last[i] == t and t < T - 1: cash += q.pop(i) * float(C[i, t]) * (1 - SLIP) * (1 - FEE - TAX)
        eq.append(cash + sum(x * float(Cf[i, t]) for i, x in q.items()))
        if t in me: plan = choose(t)
    e = np.array(eq); d = days[t0:]; dd = (e / np.maximum.accumulate(e) - 1).min(); h = int(np.searchsorted(d, 20210101))
    yr = []; p = 1.0
    for y in range(2016, 2027):
        m = np.where(d // 10000 == y)[0]; yr.append(e[m[-1]] / p - 1); p = e[m[-1]]
    e2 = e[h:] / e[h - 1]
    print(f"{kind:>5} 상위{k:<2} 후보{n:<3} {'필터' if filt else '    '} 누적 {(e[-1]-1)*100:6.0f}% 연 {(e[-1]**(246/len(e))-1)*100:5.1f}% MDD {dd*100:5.0f}% | 앞 {(e[h-1]-1)*100:5.0f}% 뒤 {(e2[-1]-1)*100:5.0f}% | 거래 {tr:4d} |", " ".join(f"{x*100:5.0f}" for x in yr), flush=True)
for kind in ("12-1", "6-1", "3m", "52고", "저변동"):
    for k in (5, 20):
        for filt in (False, True): run(kind, k, 150, filt)
