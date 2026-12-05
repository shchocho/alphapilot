"""좌석 평균≥0 규칙을 나머지 시작일 2개(2024-12-02, 2025-04-01)에서도 확인."""
import multiprocessing as mp
from datetime import date
from multiprocessing import Pool
import filter_rules as F

if __name__ == "__main__":
    mp.set_start_method("spawn", force=True)
    jobs = [("+ 좌석 평균≥0", l, s) for s in (date(2024, 12, 2), date(2025, 4, 1)) for l in F.SETS]
    with Pool(4, maxtasksperchild=1) as pool:
        for r in pool.imap(F.job, jobs):
            m = r["mr"]
            print(f"{r['start']} {r['set']} 수익 {r['ret']:+6.1%} MDD {r['mdd']:+6.1%} 실현 {r['realized'] / 1e4:+,.0f}만 평가 {r['unreal'] / 1e4:+,.0f}만 | 폭락 {m['폭락'][0]}건 {m['폭락'][1] / 1e4:+.0f}만 | 구간 매수 {len(r['win'])}건", flush=True)
