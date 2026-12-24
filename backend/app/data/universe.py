"""유니버스(매매 대상 종목 목록).

1차 범위는 시가총액·거래대금 상위 종목을 묶은 고정 목록(`universe.csv`)이다.
업종 분류는 직접 붙인 거친 분류라서, 키움 종목 마스터(ka10099)를 연결하면 그쪽 업종명으로 바꾼다.
"""

from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path

from app.core.models import StockInfo

_CSV = Path(__file__).with_name("universe.csv")

# ETF 추세 분산(app/techniques/etf_trend.py)이 고르는 상품. market이 "ETF"인 것은 종목 순위·시장 폭·종목 발굴에서 뺀다.
# 같은 지수를 따르는 상품이 여럿이면 거래가 많고 한 주 값이 싼 것을 골랐다(작은 계좌도 비중을 맞추게). 2026-12-24 확인.
ETFS: tuple[StockInfo, ...] = (
    StockInfo("069500", "KODEX 200", "ETF", "한국 주식 대형"),
    StockInfo("229200", "KODEX 코스닥150", "ETF", "한국 주식 코스닥"),
    StockInfo("379810", "KODEX 미국나스닥100", "ETF", "미국 주식 기술"),
    StockInfo("360750", "TIGER 미국S&P500", "ETF", "미국 주식 대형"),
    StockInfo("411060", "ACE KRX금현물", "ETF", "금"),
    StockInfo("148070", "KIWOOM 국고채10년", "ETF", "한국 국채"),
    StockInfo("261240", "KODEX 미국달러선물", "ETF", "미국 달러"),
)


@lru_cache
def load_universe(path: Path | None = None) -> tuple[StockInfo, ...]:
    source = path or _CSV
    with source.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return tuple(StockInfo(code=r["code"], name=r["name"], market=r["market"], sector=r["sector"]) for r in rows)


def universe_map(path: Path | None = None) -> dict[str, StockInfo]:
    return {s.code: s for s in load_universe(path)}
