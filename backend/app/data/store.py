"""일봉 캐시(SQLite)와 갱신 로직."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

import pandas as pd
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from app.core import clock
from app.data.provider import DailyBarProvider, DataProviderError, clean_bars, empty_bars
from app.store.db import BarRow

log = logging.getLogger(__name__)

FULL_HISTORY_BARS = 800
_OVERLAP_BARS = 6
_ADJUSTMENT_TOLERANCE = 0.005  # 겹치는 봉의 종가가 0.5% 넘게 다르면 수정주가가 바뀐 것으로 본다
REBASE_MIN = 0.05  # 이보다 크게 바뀌면 액면분할·무상증자로 보고 보유 수량과 단가도 옮긴다(작은 차이는 배당·공급자 차이일 수 있다)


@dataclass(slots=True)
class RefreshReport:
    updated: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
    refetched: list[str] = field(default_factory=list)  # 수정주가 변경으로 전체를 다시 받은 종목
    rebased: dict[str, float] = field(default_factory=dict)  # 그중 액면분할처럼 값이 크게 바뀐 종목 → 새 값 ÷ 옛 값

    @property
    def ok(self) -> bool:
        return not self.failed


class BarStore:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    def load(self, code: str) -> pd.DataFrame:
        with self._sf() as s:
            rows = s.execute(
                select(BarRow.d, BarRow.o, BarRow.h, BarRow.l, BarRow.c, BarRow.v)
                .where(BarRow.code == code)
                .order_by(BarRow.d)
            ).all()
        if not rows:
            return empty_bars()
        frame = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])
        frame["date"] = pd.to_datetime(frame["date"])
        return clean_bars(frame.set_index("date"))

    def load_many(self, codes: Iterable[str]) -> dict[str, pd.DataFrame]:
        wanted = list(codes)
        with self._sf() as s:
            rows = s.execute(
                select(BarRow.code, BarRow.d, BarRow.o, BarRow.h, BarRow.l, BarRow.c, BarRow.v)
                .where(BarRow.code.in_(wanted))
                .order_by(BarRow.code, BarRow.d)
            ).all()
        out: dict[str, pd.DataFrame] = {}
        if not rows:
            return out
        frame = pd.DataFrame(rows, columns=["code", "date", "open", "high", "low", "close", "volume"])
        frame["date"] = pd.to_datetime(frame["date"])
        for code, group in frame.groupby("code", sort=False):
            out[str(code)] = clean_bars(group.drop(columns="code").set_index("date"))
        return out

    def last_dates(self) -> dict[str, str]:
        with self._sf() as s:
            rows = s.execute(select(BarRow.code, func.max(BarRow.d)).group_by(BarRow.code)).all()
        return {code: last for code, last in rows}

    def replace(self, code: str, bars: pd.DataFrame) -> None:
        with self._sf() as s, s.begin():
            s.execute(delete(BarRow).where(BarRow.code == code))
            self._insert(s, code, bars)

    def upsert(self, code: str, bars: pd.DataFrame) -> None:
        with self._sf() as s, s.begin():
            self._insert(s, code, bars)

    @staticmethod
    def _insert(session: Session, code: str, bars: pd.DataFrame) -> None:
        if bars.empty:
            return
        payload = [
            {"code": code, "d": idx.strftime("%Y-%m-%d"), "o": float(r.open), "h": float(r.high),
             "l": float(r.low), "c": float(r.close), "v": int(r.volume)}
            for idx, r in zip(bars.index, bars.itertuples(index=False), strict=True)
        ]
        # SQLite 변수 한도 때문에 나눠 넣는다.
        for start in range(0, len(payload), 400):
            chunk = payload[start : start + 400]
            chunk_stmt = sqlite_insert(BarRow).values(chunk)
            chunk_stmt = chunk_stmt.on_conflict_do_update(
                index_elements=[BarRow.code, BarRow.d],
                set_={"o": chunk_stmt.excluded.o, "h": chunk_stmt.excluded.h, "l": chunk_stmt.excluded.l,
                      "c": chunk_stmt.excluded.c, "v": chunk_stmt.excluded.v},
            )
            session.execute(chunk_stmt)


def refresh_bars(
    provider: DailyBarProvider,
    store: BarStore,
    codes: Iterable[str],
    *,
    full_history: int = FULL_HISTORY_BARS,
    on_progress: Callable[[int, int, str], None] | None = None,
    retry: bool = True,
) -> RefreshReport:
    """캐시에 없는 봉만 받아 채운다.

    이미 받은 구간과 겹치는 봉의 종가가 달라졌으면(액면분할·권리락 등으로 수정주가가 바뀐 경우)
    그 종목은 전체 기간을 다시 받는다.
    장이 끝나기 전에 받은 오늘 봉은 버린다. 저장하면 덜 끝난 봉이 그날 종가가 되고, 오늘 일봉이 이미 있다고 보아 장중 손절 감시가 꺼진다.
    """
    report = RefreshReport()
    wanted = list(codes)
    last = store.last_dates()
    now = clock.now_kst()
    today = pd.Timestamp(now.date())

    def fetch(code: str, count: int) -> pd.DataFrame:
        bars = provider.daily_bars(code, count)
        return bars if now.time() >= clock.MARKET_CLOSE else bars[bars.index < today]

    for i, code in enumerate(wanted):
        if on_progress:
            on_progress(i, len(wanted), code)
        try:
            if code not in last:
                bars = fetch(code, full_history)
                if bars.empty:
                    report.failed[code] = "봉이 없습니다"
                    continue
                store.replace(code, bars)
                report.updated.append(code)
                continue

            gap_days = max(0, (today - pd.Timestamp(last[code])).days)
            count = min(full_history, gap_days + _OVERLAP_BARS + 2)
            fresh = fetch(code, count)
            if fresh.empty:
                report.failed[code] = "봉이 없습니다"
                continue
            cached = store.load(code)
            overlap = fresh.index.intersection(cached.index)
            if len(overlap) > 0:
                drift = (fresh.loc[overlap, "close"] / cached.loc[overlap, "close"] - 1).abs().max()
                if drift > _ADJUSTMENT_TOLERANCE:
                    full = fetch(code, full_history)
                    store.replace(code, full)
                    report.refetched.append(code)
                    ratio = float(fresh.loc[overlap[0], "close"] / cached.loc[overlap[0], "close"])
                    if abs(ratio - 1) > REBASE_MIN:
                        report.rebased[code] = ratio
                    continue
            new_rows = fresh[fresh.index > cached.index[-1]] if not cached.empty else fresh
            if new_rows.empty:
                # 마지막 봉이 장중 값으로 저장됐을 수 있으니 겹치는 마지막 봉은 덮어쓴다.
                store.upsert(code, fresh.tail(1))
                report.unchanged.append(code)
            else:
                store.upsert(code, fresh[fresh.index >= cached.index[-1]] if not cached.empty else fresh)
                report.updated.append(code)
        except DataProviderError as exc:
            log.warning("일봉 갱신 실패 %s: %s", code, exc)
            report.failed[code] = str(exc)
    if retry and 0 < len(report.failed) <= len(wanted) // 2:  # 잠깐 막힌 종목은 한 바퀴 돈 뒤 한 번 더 묻는다. 절반 넘게 실패했으면 공급자가 막힌 것이다
        again = refresh_bars(provider, store, list(report.failed), full_history=full_history, retry=False)
        report.failed = again.failed
        report.updated += again.updated
        report.unchanged += again.unchanged
        report.refetched += again.refetched
        report.rebased |= again.rebased
    return report
