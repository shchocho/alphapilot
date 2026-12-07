import multiprocessing as mp
import sys
from datetime import date
from multiprocessing import Pool

import acc_engine as A

H = {"stop": 0.50, "recover": 0.10, "sel": "value", "noseat": True, "exempt": True}
VARIANTS = {
    "H1 대형주 5%씩 5/10/15 따로자리": {**H, "ladder": [(0.20, 0.05), (0.30, 0.10), (0.40, 0.15)], "risk": 0.025},
    "H2 대형주 10%씩 10/20/30 따로자리": {**H, "ladder": [(0.20, 0.10), (0.30, 0.20), (0.40, 0.30)], "risk": 0.05},
    "H3 많이빠진 10%씩 10/20/30": {**H, "ladder": [(0.20, 0.10), (0.30, 0.20), (0.40, 0.30)], "risk": 0.05, "sel": "deep"},
    "H4 대형주 -30%부터 10/20": {**H, "ladder": [(0.30, 0.10), (0.40, 0.20)], "risk": 0.05},
    "H5 좌석 좋은 종목 10/20/30": {**H, "ladder": [(0.20, 0.10), (0.30, 0.20), (0.40, 0.30)], "risk": 0.05, "sel": "rs", "noseat": False},
    "H7 H2에 국면 닫힌 날만 매수": {**H, "ladder": [(0.20, 0.10), (0.30, 0.20), (0.40, 0.30)], "risk": 0.05, "closed_only": True},
}
if __name__ == "__main__":
    mp.set_start_method("spawn", force=True)
    starts = (date(2024, 8, 26), date(2025, 8, 1), date(2026, 11, 19), date(2026, 12, 1))
    jobs = [(n, v, s) for n, v in VARIANTS.items() for s in starts]
    with Pool(6, maxtasksperchild=4) as pool:
        for r in pool.imap(A.run, jobs):
            A.show(r, detail="-v" in sys.argv and r["start"] in (date(2024, 8, 26), date(2026, 12, 1)) and r["acc_buys"] > 0)
