"""장기 일봉(네이버) 정리: 날짜×종목 표로 맞추고, 액면분할·병합 때 거래량이 수정되지 않은 것을 고친다.

네이버 일봉은 가격만 수정주가다. 거래량은 그날 값 그대로라 가격×거래량(거래대금)이 분할 배수만큼 틀린다.
거래정지(거래량 0) 앞뒤의 거래량 중앙값 비율이 3배 넘게 바뀌고, 그 배수로 되돌린 가격이 옛 호가단위에 맞으면 분할로 본다.
"""
import json, sys
from pathlib import Path
import numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC, OUT = ROOT / "data" / "long", ROOT / "data" / "panel.npz"
CUT = 20261223  # 오늘(12/24)은 장중이라 뺀다
STEPS = np.array([2, 2.5, 3, 4, 5, 8, 10, 20, 25, 50, 100])

def old_tick(p, kosdaq):  # 2023년 전 호가단위. 분할 전 가격이 이 격자에 있었는지 보는 데만 쓴다
    if kosdaq:
        return np.select([p < 1000, p < 5000, p < 10000, p < 50000], [1, 5, 10, 50], 100)
    return np.select([p < 1000, p < 5000, p < 10000, p < 50000, p < 100000, p < 500000], [1, 5, 10, 50, 100, 500], 1000)

def on_grid(p, kosdaq):
    t = old_tick(p, kosdaq)
    return np.mean(np.abs(p / t - np.round(p / t)) < 0.02) if len(p) else 0.0

def fix_volume(c, v, kosdaq):
    """(고친 거래량, [(위치, 배수)]). 배수는 분할이면 1보다 크다(분할 전 거래량에 곱한다)."""
    v = v.astype(float).copy(); events = []
    zero = v <= 0
    i, n = 0, len(v)
    while i < n:
        if not zero[i]:
            i += 1; continue
        j = i
        while j < n and zero[j]:
            j += 1
        before, after = v[max(0, i - 60):i], v[j:j + 60]
        before, after = before[before > 0], after[after > 0]
        if 1 <= j - i <= 45 and len(before) >= 15 and len(after) >= 15:
            r = np.median(after[:30]) / np.median(before[-30:])
            if r > 2.2 or r < 1 / 2.2:
                seg = c[max(0, i - 60):i]
                near = [s for s in STEPS if abs(np.log(s) - abs(np.log(r))) < np.log(2.5)]
                if r > 1 and j - i >= 2 and on_grid(seg, kosdaq) < 0.8:  # 분할: 수정 가격은 격자를 벗어나고 배수를 곱하면 맞는다(못 찾은 분할은 그 전 거래대금이 작게 잡힐 뿐이다)
                    fits = [s for s in near if on_grid(seg * s, kosdaq) > 0.95]
                    if fits:
                        k = min(fits, key=lambda s: abs(np.log(s) - np.log(r)))
                        v[:i] *= k; events.append((i, float(k)))
                elif r < 1 / 2.2 and j - i >= 5:  # 병합: 배수로 나눈 값이 모두 정수이고 옛 격자에 맞는다
                    fits = [s for s in near if on_grid(seg / s, kosdaq) > 0.95 and np.mean(np.abs(seg / s - np.round(seg / s)) < 0.02) > 0.97]
                    if fits:
                        k = min(fits, key=lambda s: abs(np.log(s) + np.log(r)))
                        v[:i] /= k; events.append((i, 1 / float(k)))
        i = j
    return v, events

def main():
    listing = json.loads((SRC / "_listing.json").read_text(encoding="utf-8"))
    kospi = np.load(SRC / "KOSPI.npy"); days = kospi[kospi[:, 0] <= CUT, 0].astype(int)
    pos = {d: i for i, d in enumerate(days)}
    codes, cols, splits = [], [], {}
    extra = [p.stem for p in SRC.glob("*.npy") if p.stem not in listing]
    for code in [*listing, *extra]:
        f = SRC / f"{code}.npy"
        if not f.exists():
            continue
        a = np.load(f); a = a[(a[:, 0] <= CUT) & (a[:, 4] > 0)]
        if len(a) < 60:
            continue
        o, h, l, c, v = (a[:, k].copy() for k in range(1, 6))
        halted = (o <= 0) | (h <= 0) | (l <= 0)
        for x in (o, h, l):
            x[halted] = c[halted]
        v[halted] = 0
        h, l = np.maximum.reduce([o, h, l, c]), np.minimum.reduce([o, h, l, c])
        if code in listing:
            v, ev = fix_volume(c, v, listing[code]["market"] == "KOSDAQ")
            if ev:
                splits[code] = [(int(a[i, 0]), k) for i, k in ev]
        m = np.full((5, len(days)), np.nan, dtype=np.float32)
        idx = np.array([pos.get(int(d), -1) for d in a[:, 0]])
        good = idx >= 0
        for r, x in enumerate((o, h, l, c, v)):
            m[r, idx[good]] = x[good]
        codes.append(code); cols.append(m)
    cube = np.stack(cols)  # 종목 × 5 × 날짜
    np.savez(OUT, days=days, codes=np.array(codes), cube=cube)
    (ROOT / "data" / "splits.json").write_text(json.dumps(splits, ensure_ascii=False), encoding="utf-8")
    names = {k: v["name"] for k, v in listing.items()}
    print("날짜", len(days), days[0], days[-1], "종목", len(codes), "크기", cube.shape)
    print("분할·병합으로 고친 종목", len(splits), "분할", sum(k > 1 for e in splits.values() for _, k in e), "병합", sum(k < 1 for e in splits.values() for _, k in e))
    for c in ("005930", "035720", "035420", "090430", "000100", "263750", "004090", "005380", "247540", "086520", "035510", "000660", "010620", "005490"):
        print(names.get(c), splits.get(c))

if __name__ == "__main__":
    main()
