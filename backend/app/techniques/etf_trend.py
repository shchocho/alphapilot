"""ETF 추세 분산: 서로 다르게 움직이는 ETF 7종 가운데 오르는 것만, 달마다 힘센 순서로 네 개까지 나눠 든다.

근거와 검증: docs/research/13-long-history-and-etf-trend.md (2016~2026년, 비용·세금 포함)
- 매달 마지막 거래일 종가로 고르고 다음 거래일 시가에 바꾼다. 날마다 고르면 잦은 매매로 성적이 나빠졌다.
- 종가가 200일 평균 위이고, 1·3·6·12개월 수익률 평균이 0보다 큰 것만 후보다. 후보가 네 개보다 적으면 빈 자리는 현금으로 둔다.
- 자리마다 ETF 몫의 1/4. 달마다 비중이 10% 넘게 어긋난 것만 다시 맞춘다.

계좌를 두 몫으로 나눈다: ETF 몫(share)은 이 규칙이, 나머지는 종목 기법이 쓴다. 두 몫은 서로의 돈을 쓰지 않는다(stock_book).
사지 못한 자리(승인을 놓침·추격 한도·손실 한도)는 그 달 안에 날마다 다시 계획한다. 일부만 산 자리는 다음 월말에 채운다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from app.core.market_rules import round_up_tick
from app.core.models import Intent, Portfolio
from app.data.universe import ETFS
from app.indicators.features import Market

ETF_KEY = "etf_trend"
NAME = "ETF 추세 분산"
SLOTS = 4
TREND_DAYS = 200
MOMENTUM_DAYS = (21, 63, 126, 252)
DRIFT = 0.10  # 비중이 이보다 덜 어긋나면 그대로 둔다
STOP_PCT = 0.50  # 비상 손절. 평소 청산은 월말 추세 판정이 맡는다(가까운 손절은 되사는 비용만 늘린다)
GAIN_TAX: dict[str, float] = {e.code: 0.0 if e.sector.startswith("한국 주식") else 0.154 for e in ETFS}  # 매도 이익에 붙는 배당소득세


@dataclass(frozen=True, slots=True)
class EtfScore:
    code: str
    name: str
    asset: str
    close: float
    above: float  # 200일 평균보다 얼마나 위인가(비율)
    momentum: float  # 1·3·6·12개월 수익률 평균
    rank: int | None  # 이번 달 목록에서 몇 번째인가. None이면 들지 않는다

    @property
    def reason(self) -> str:
        return f"200일 평균보다 {abs(self.above) * 100:.1f}% {'위' if self.above > 0 else '아래'}, 1~12개월 평균 수익 {self.momentum * 100:+.1f}%"


def signal_day(market: Market, day: date, next_day: date) -> date | None:
    """목록을 정한 날. 오늘이 이 달의 마지막 거래일이면 오늘, 아니면 지난달 마지막 거래일."""
    if next_day.month != day.month:
        return day
    return next((d for d in reversed(market.calendar) if d < day and d.month != day.month), None)


def scores(market: Market, day: date) -> list[EtfScore]:
    """그날 종가로 매긴 순위. 봉이 1년 치가 안 되는 ETF는 뺀다."""
    rows: list[tuple[float, float, str, str, str, float]] = []
    for etf in ETFS:
        feat = market.stocks.get(etf.code)
        i = feat.last_index_on_or_before(day) if feat is not None else None
        if feat is None or i is None or i < max(MOMENTUM_DAYS):
            continue
        close = float(feat.close[i])
        above = close / float(feat.close[i - TREND_DAYS + 1 : i + 1].mean()) - 1
        momentum = sum(close / float(feat.close[i - n]) - 1 for n in MOMENTUM_DAYS) / len(MOMENTUM_DAYS)
        rows.append((momentum, above, etf.code, etf.name, etf.sector, close))
    rows.sort(key=lambda r: (-r[0], r[2]))
    picked = [r[2] for r in rows if r[0] > 0 and r[1] > 0][:SLOTS]
    return [EtfScore(code, name, asset, close, above, momentum, picked.index(code) + 1 if code in picked else None)
            for momentum, above, code, name, asset, close in rows]


def stock_book(portfolio: Portfolio, prices: dict[str, float], equity: float, share: float) -> tuple[Portfolio, float]:
    """종목 기법이 쓸 몫만 떼어 낸 계좌와 그 자산. ETF 몫으로 비워 둔 현금은 빠진다."""
    stocks = {c: p for c, p in portfolio.positions.items() if p.technique != ETF_KEY}
    if share <= 0 and len(stocks) == len(portfolio.positions):
        return portfolio, equity
    mine = equity * (1 - share)
    held = sum(p.qty * prices.get(c, p.avg_price) for c, p in stocks.items())
    return Portfolio(cash=int(max(0.0, min(portfolio.cash, mine - held))), positions=stocks, peak_equity=portfolio.peak_equity), mine


def orders(day: date, next_day: date, market: Market, portfolio: Portfolio, prices: dict[str, float], equity: float, share: float,
           *, buys_blocked: str = "", pending_codes: frozenset[str] = frozenset()) -> tuple[list[Intent], list[EtfScore], bool]:
    """다음 거래일 시가에 낼 주문. 반환: (주문 계획, 순위표, 오늘 목록을 새로 정했는지).

    share가 0이면 들고 있는 것을 모두 판다. buys_blocked에 이유가 있으면 사지 않고 팔기만 한다(손실 한도).
    """
    held = {c: p for c, p in portfolio.positions.items() if p.technique == ETF_KEY}
    if share <= 0 and not held:
        return [], [], False
    base = signal_day(market, day, next_day)
    table = scores(market, base) if base is not None else []
    if share > 0 and not table:
        return [], [], False  # ETF 일봉이 없다: 가진 것을 까닭 없이 팔지 않는다
    fresh = base == day
    slot = equity * share / SLOTS
    want = {s.code: s for s in table if s.rank is not None} if share > 0 else {}
    names = {e.code: e for e in ETFS}
    out: list[Intent] = []

    def add(code: str, side: str, qty: int, reason: str, *, resize: bool) -> None:
        etf, price, pos = names[code], prices[code], held.get(code)
        chain = pos.chain_id if pos is not None and pos.chain_id else f"{day:%y%m%d}-{code}"
        out.append(Intent(
            id=f"{day:%y%m%d}-{code}-{'b' if side == 'buy' else 's'}", chain_id=chain, created_on=day, trade_date=next_day, code=code,
            name=etf.name, side=side, qty=qty, source="committee" if side == "buy" else "rule_exit", technique=ETF_KEY,  # type: ignore[arg-type]
            reason=reason, est_price=price, stop=round_up_tick(price * (1 - STOP_PCT)) if side == "buy" else None, sector=etf.sector, resize=resize))

    for code, pos in held.items():
        if code not in prices:
            continue
        if code not in want:
            row = next((s for s in table if s.code == code), None)
            add(code, "sell", pos.qty, "ETF 몫을 0으로 바꿔 팝니다" if share <= 0 else
                f"이번 달 목록에서 빠졌습니다: {row.reason if row else '일봉이 모자랍니다'}", resize=False)
        elif fresh and (extra := pos.qty - round(slot / prices[code])) > pos.qty * DRIFT:  # 살 때는 내림, 팔 때는 반올림: 한 주 차이로 사고팔기를 되풀이하지 않는다
            add(code, "sell", extra, "정한 크기보다 많이 들고 있어 줄입니다", resize=True)
    for code, row in want.items():
        if buys_blocked or code in pending_codes or code not in prices:
            continue
        have = held[code].qty if code in held else 0
        need = int(slot / prices[code]) - have
        if need >= 1 and (have == 0 or (fresh and need > have * DRIFT)):
            add(code, "buy", need, f"이번 달 {row.rank}번째: {row.reason}", resize=have > 0)
    return out, table, fresh
