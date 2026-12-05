"""반등 기법 변형을 4개 프로세스로 한꺼번에 돌린다. 사용: python grid.py <이름> → grid_<이름>.json"""
import json
import sys
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import mr_engine as E

BASE = {"signal": "rsi2", "th": 10, "exit": "sma5", "hold": 5, "stop": 0.075, "where": "bear", "cap": "regime"}


def v(**kw):
    return {**BASE, **kw}


GRIDS = {
    "a": [  # RSI(2) 가족: 노출·문턱·청산·보유일·손절·어디서
        ("기준(반등 없음)", None),
        ("RSI2<10 약세장 노출=국면", v()),
        ("RSI2<10 약세장 노출30%", v(cap=0.3)),
        ("RSI2<10 약세장 노출50%", v(cap=0.5)),
        ("RSI2<5", v(th=5, cap=0.3)),
        ("RSI2<20", v(th=20, cap=0.3)),
        ("청산 RSI2>70", v(exit="rsi70", cap=0.3)),
        ("청산 첫 상승 마감", v(exit="up1", cap=0.3)),
        ("보유 10일", v(hold=10, cap=0.3)),
        ("보유 3일", v(hold=3, cap=0.3)),
        ("손절 5%", v(stop=0.05, cap=0.3)),
        ("갭상승 3% 넘으면 안 삼", v(chase=0.03, cap=0.3)),
        ("RSI2<10 늘(상승장 포함)", v(where="always", cap=0.3)),
        ("RSI2<10 + 200일선 위", v(trend200=True, cap=0.3)),
        ("RSI2<10 + 당일 하락", v(down1=True, cap=0.3)),
        ("반등만(돌파 끔) 노출100%", ("only", v(where="always", cap=1.0))),
    ],
    "b": [  # 다른 과매도 신호 (약세장만, 노출 30%)
        ("누적RSI2(2일)<35", v(signal="crsi2", th=35, cap=0.3)),
        ("IBS<0.2 + 당일 하락", v(signal="ibs", th=0.2, down1=True, exit="ibs80", cap=0.3)),
        ("IBS<0.2 청산 5일선", v(signal="ibs", th=0.2, down1=True, cap=0.3)),
        ("이격도(20일선)<92%", v(signal="disparity", th=0.92, cap=0.3)),
        ("이격도<92% 청산 20일선", v(signal="disparity", th=0.92, exit="sma20", hold=10, cap=0.3)),
        ("이격도<88%", v(signal="disparity", th=0.88, cap=0.3)),
        ("볼린저 하단(−2σ)", v(signal="bb", th=-2.0, cap=0.3)),
        ("볼린저 하단 청산 20일선", v(signal="bb", th=-2.0, exit="sma20", hold=10, cap=0.3)),
        ("더블7(7일 최저 종가)", v(signal="double7", th=0, exit="hi7", hold=10, cap=0.3)),
    ],
}
WIDE = dict(stop=0.20, max_stop=0.21, risk=0.025)  # 비상 손절 −20%, 종목당 약 12.5%
GRIDS["c"] = [
    ("[단독] RSI2<10 비상손절", ("only", v(where="always", cap=1.0, **WIDE))),
    ("RSI2<10 약세장 비상손절 노출30%", v(cap=0.3, **WIDE)),
    ("RSI2<10 약세장 비상손절 노출50%", v(cap=0.5, **WIDE)),
    ("RSI2<10 늘 비상손절 노출30%", v(where="always", cap=0.3, **WIDE)),
    ("RSI2<10 + 변동성 꺾임", v(volgate=True, cap=0.3, **WIDE)),
    ("5일 낙폭 하위10% 5일 보유", v(signal="rev5", th=0.1, exit="none", cap=0.3, **WIDE)),
    ("5일 낙폭 하위10% + 변동성 꺾임", v(signal="rev5", th=0.1, exit="none", volgate=True, cap=0.3, **WIDE)),
    ("[단독] 5일 낙폭 하위10%", ("only", v(signal="rev5", th=0.1, exit="none", where="always", cap=1.0, **WIDE))),
    ("ConnorsRSI<15 지정가−4%", v(signal="crsi", th=15, limit=0.04, exit="crsi50", hold=7, cap=0.3, **WIDE)),
    ("ConnorsRSI<15 지정가−6%", v(signal="crsi", th=15, limit=0.06, exit="crsi50", hold=7, cap=0.3, **WIDE)),
    ("[단독] ConnorsRSI<15 지정가−4%", ("only", v(signal="crsi", th=15, limit=0.04, exit="crsi50", hold=7, where="always", cap=1.0, **WIDE))),
    ("RSI3<10 변동성상위 저가−1% 지정가", v(signal="rsi3", th=10, limit=0.01, limit_base="low", exit="up1", cap=0.3, **WIDE)),
    ("[단독] RSI3<10 저가−1% 지정가", ("only", v(signal="rsi3", th=10, limit=0.01, limit_base="low", exit="up1", where="always", cap=1.0, **WIDE))),
    ("터틀 수프(20일 신저가 되돌림)", v(signal="soup", th=0, stop=0.075, cap=0.3)),
    ("이격도<90% 청산 20일선", v(signal="disparity", th=0.90, exit="sma20", cap=0.3, **WIDE)),
]

R3 = v(signal="rsi3", th=10, limit=0.01, limit_base="low", exit="up1", **WIDE)
CR = v(signal="crsi", th=15, limit=0.04, exit="crsi50", hold=7, **WIDE)
GRIDS["d"] = [  # 두 후보의 민감도(단독, 늘, 노출 100%)와 서버 설정에 넣는 방식
    *[(f"[단독] RSI3 {k}", ("only", {**R3, "where": "always", "cap": 1.0, **kw})) for k, kw in (
        ("기본", {}), ("RSI3<5", {"th": 5}), ("RSI3<20", {"th": 20}), ("저가−0.5%", {"limit": 0.005}), ("저가−2%", {"limit": 0.02}),
        ("종가−3%", {"limit": 0.03, "limit_base": "close"}), ("청산 5일선", {"exit": "sma5"}), ("보유 3일", {"hold": 3}), ("보유 10일", {"hold": 10}),
        ("체결 보수(0.2%)", {"fill_pen": 0.002}), ("손절 7.5%", {"stop": 0.075, "max_stop": 0.08, "risk": 0.01}))],
    *[(f"[단독] CRSI {k}", ("only", {**CR, "where": "always", "cap": 1.0, **kw})) for k, kw in (
        ("CRSI<10", {"th": 10}), ("CRSI<25", {"th": 25}), ("지정가−3%", {"limit": 0.03}), ("지정가−6%", {"limit": 0.06}),
        ("청산 CRSI70", {"exit": "crsi70"}), ("급락조건 없음", {"drop": -1.0}), ("체결 보수(0.2%)", {"fill_pen": 0.002}))],
    ("서버+RSI3 늘 노출30%", {**R3, "where": "always", "cap": 0.3}),
    ("서버+RSI3 약세장 노출50%", {**R3, "cap": 0.5}),
    ("서버+CRSI 늘 노출30%", {**CR, "where": "always", "cap": 0.3}),
    ("서버+CRSI 약세장 노출50%", {**CR, "cap": 0.5}),
]


def job(item):
    label, spec = item
    tech = E.SERVER_TECH
    if isinstance(spec, tuple):
        tech, spec = (), spec[1]
    return E.run(label, tech, spec)


if __name__ == "__main__":
    name = sys.argv[1]
    with Pool(4) as pool:
        out = []
        for r in pool.imap(job, GRIDS[name]):
            out.append(r)
            w, c = r["windows"]["전체"], r["windows"].get("폭락기(10/1~12/4)", {})
            print(f"{r['label']:24s} 전체 {w['ret']:+6.1%} MDD {w['mdd']:+6.1%} 매수일 {w['buy_days']:3d}({w['buy_days']/w['days']:.0%}) PF {w['pf']:.2f}"
                  f" | 반등 {w['mr_trades']:3d}건 승률 {w['mr_win']:.0%} 평균 {w['mr_avg']:+.2%}"
                  f" | 폭락기 {c.get('ret', float('nan')):+.1%} 반등 {c.get('mr_trades', 0)}건 평균 {c.get('mr_avg', float('nan')):+.2%}", flush=True)
    (Path(__file__).parent / f"grid_{name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
