import multiprocessing as mp
import sys
from datetime import date
from multiprocessing import Pool

import acc_engine as A

L3 = [(0.20, 0.10), (0.30, 0.20), (0.40, 0.30)]
BASE = {"ladder": L3, "stop": 0.25, "risk": 0.025, "recover": 0.10, "sel": "deep", "noseat": True}
VARIANTS = {
    "지금(기준)": None,
    "A 많이빠진·손절25·10/20/30": BASE,
    "A2 같음+좌석거름": {**BASE, "noseat": False},
    "B 거래대금": {**BASE, "sel": "value"},
    "C 상대강도": {**BASE, "sel": "rs"},
    "D 손절40·위험2(5%씩)": {**BASE, "stop": 0.40, "risk": 0.02},
    "E 손절35·위험3.5(10%씩)": {**BASE, "stop": 0.35, "risk": 0.035},
}
if __name__ == "__main__":
    mp.set_start_method("spawn", force=True)
    starts = (date(2024, 8, 26), date(2025, 8, 1), date(2026, 11, 19), date(2026, 12, 1))
    jobs = [(n, v, s) for n, v in VARIANTS.items() for s in starts]
    with Pool(5, maxtasksperchild=4) as pool:
        for r in pool.imap(A.run, jobs):
            A.show(r, detail="-v" in sys.argv and r["start"] in (date(2024, 8, 26), date(2026, 12, 1)) and r["acc_buys"] > 0)
