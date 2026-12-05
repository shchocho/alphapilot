"""11/19 현금 3천만 원으로 시작한 새 계좌에서 진입 방식별로 11/20~12/4에 무엇을 샀나."""
import json
import sys
from datetime import date
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import verify_entry as V

if __name__ == "__main__":
    import multiprocessing as mp
    mp.set_start_method("spawn", force=True)
    jobs = [(v, date(2026, 11, 19)) for v in V.VARIANTS] + [(v, s) for s in (date(2024, 12, 2), date(2025, 4, 1)) for v in
                                                               (V.VARIANTS[0], "종가−2% 지정가", "종가−3% 지정가")]
    out = []
    with Pool(4, maxtasksperchild=1) as pool:
        for r in pool.imap(V.job, jobs):
            out.append(r)
            w = r["windows"].get("전체", {})
            print(f"{r['variant']:16s} {r['start']} 수익 {w.get('ret', float('nan')):+6.1%} MDD {w.get('mdd', float('nan')):+6.1%} "
                  f"반등 {w.get('mr_trades')}건 평균 {w.get('mr_avg', float('nan')):+.2%}", flush=True)
            if r["start"] == "2026-11-19":
                print("   매수", [(b["day"][5:], b["code"], b["tech"][:8], b["px"]) for b in r["buys"]])
                print("   매도", [(s["day"][5:], s["code"], round((s["pct"] or 0) * 100, 1)) for s in r["sells"]], flush=True)
    (Path(__file__).parent / "verify_window.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
