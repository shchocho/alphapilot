"""해별 결과를 한 표로. 해마다 새 계좌이므로 해별 수익률을 이어 곱해 본다."""
import json, sys
from pathlib import Path
import numpy as np
d = Path("../data/years")
pre = sys.argv[1] if len(sys.argv) > 1 else "y"
rs = {int(p.stem[len(pre):]): json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob(pre + "20??.json"))}
ys = sorted(rs)
print("해       ", " ".join(f"{y%100:>6}" for y in ys), "   곱(전체)  곱(16-20)  곱(21-26)  최악MDD  평균MDD  매수일%  매수/년")
print("코스피   ", " ".join(f"{rs[y]['kospi']*100:6.1f}" for y in ys), f"{(np.prod([1+rs[y]['kospi'] for y in ys])-1)*100:9.1f}")
names = list(rs[ys[0]]["variants"])
base = None
for n in names:
    v = {y: rs[y]["variants"][n] for y in ys if n in rs[y]["variants"]}
    r = [v[y]["ret"] for y in ys]
    if base is None: base = r
    f = lambda sel: (np.prod([1 + v[y]["ret"] for y in ys if sel(y)]) - 1) * 100
    win = sum(a > b + 1e-9 for a, b in zip(r, base))
    print(f"{n:<14}", " ".join(f"{x*100:6.1f}" for x in r), f"{f(lambda y: True):9.1f} {f(lambda y: y <= 2020):9.1f} {f(lambda y: y > 2020):9.1f}"
          f" {min(v[y]['mdd'] for y in ys)*100:8.1f} {np.mean([v[y]['mdd'] for y in ys])*100:8.1f} {sum(v[y]['buy_days'] for y in ys)/sum(v[y]['days'] for y in ys)*100:7.1f} {np.mean([v[y]['buys'] for y in ys]):7.1f}  이긴 해 {win}/{len(ys)}")
print()
for n in names[:4]:
    tot = {}
    for y in ys:
        for k, (c, w, p) in rs[y]["variants"][n]["by"].items():
            t = tot.setdefault(k, [0, 0, 0.0, []]); t[0] += c; t[1] += w; t[2] += p; t[3].append((y, round(p*100, 1)))
    print(n, {k: (v[0], f"승률 {v[1]/max(1,v[0])*100:.0f}%", f"합 {v[2]*100:.1f}%") for k, v in tot.items()})
print("정지한 해:", {n: [y for y in ys if rs[y]["variants"][n]["halted"]] for n in names if any(rs[y]["variants"][n]["halted"] for y in ys)})
