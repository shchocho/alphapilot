"""엔진에 넣은 '좌석 평균≥0' 규칙이 실험(filter_rules·seat_more)과 같은 결과를 내는지: 패치 없이 엔진 그대로."""
import multiprocessing as mp
from datetime import date
from multiprocessing import Pool
import filter_rules as F

if __name__ == "__main__":
    mp.set_start_method("spawn", force=True)
    starts = (date(2024, 8, 26), date(2024, 12, 2), date(2025, 4, 1), date(2025, 8, 1), date(2026, 11, 19))
    jobs = [("지금", l, s) for s in starts for l in F.SETS]
    with Pool(4, maxtasksperchild=1) as pool:
        for r in pool.imap(F.job, jobs):
            m = r["mr"]
            print(f"{r['start']} {r['set']} 수익 {r['ret']:+6.1%} MDD {r['mdd']:+6.1%} 실현 {r['realized'] / 1e4:+,.0f}만 평가 {r['unreal'] / 1e4:+,.0f}만"
                  f" | 폭락 {m['폭락'][0]}건 {m['폭락'][1] / 1e4:+.0f}만 | 구간 매수 {len(r['win'])}건", flush=True)
