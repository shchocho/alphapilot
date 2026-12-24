/** 승인 대기 카드. 엔진이 둔 수(검은 돌)라 진한 테두리로 결정할 일임을 보인다. 단추 이름에 결과(수량·금액)를 그대로 쓴다. */

import { ArrowRight, Check, CircleAlert, X } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { toast } from "sonner";
import { Badge, Button, cx, DisclosureIcon, Stone, SUMMARY } from "@/components/ui";
import { api, ApiError, errorMessage } from "@/lib/api";
import { dayLabel, deadlineText, labelOf, num, pct, sentence, wonAbout } from "@/lib/format";
import { CONVICTION, entryText } from "@/lib/labels";
import { notifyError, refreshAll, useStatus } from "@/lib/queries";
import type { IntentCard, Votes } from "@/lib/types";

export function votesText(votes: Votes | undefined): string {
  if (!votes) return "";
  const parts = [
    votes.bullish ? `긍정 ${votes.bullish}` : "",
    votes.bearish ? `부정 ${votes.bearish}` : "",
    votes.neutral ? `중립 ${votes.neutral}` : "",
    votes.abstain ? `기권 ${votes.abstain}` : "",
  ].filter(Boolean);
  return parts.join(" · ");
}

export type Outcome = "approved" | "rejected";

/**
 * 결정한 카드를 그 자리에 남겨 둔다.
 * 카드가 바로 사라지면 다음 카드의 승인 단추가 마우스 아래로 올라와, 연달아 누르면 의도하지 않은 주문을 승인하게 된다.
 */
export function useStableCards(cards: IntentCard[]) {
  const [kept, setKept] = useState<IntentCard[]>(cards);
  const [outcomes, setOutcomes] = useState<Record<string, Outcome>>({});

  useEffect(() => {
    setKept((prev) => {
      const live = new Map(cards.map((c) => [c.id, c]));
      // 서버 목록에서 빠졌는데 내가 결정한 것도 아니면(기한 만료 등) 지운다.
      const base = prev.filter((c) => live.has(c.id) || outcomes[c.id]).map((c) => live.get(c.id) ?? c);
      const known = new Set(base.map((c) => c.id));
      return [...base, ...cards.filter((c) => !known.has(c.id))];
    });
  }, [cards, outcomes]);

  const onDecided = useCallback((id: string, outcome: Outcome) => setOutcomes((prev) => ({ ...prev, [id]: outcome })), []);
  return { kept, outcomes, onDecided };
}

interface Props {
  card: IntentCard;
  outcome?: Outcome;
  onDecided?: (id: string, outcome: Outcome) => void;
  /** 판단 상세 화면처럼 이미 그 판단을 보고 있는 곳에서는 "회의 보기" 링크를 뺀다. */
  showDecisionLink?: boolean;
  /** 관제처럼 여러 장이 쌓이는 곳: 수량·금액·기한·단추만 보이고 나머지는 "자세히"에 접는다. */
  compact?: boolean;
}

/** 계획 하나만 보이는 곳(종목 상세, 판단 상세)에서 바로 결정하는 카드. 결정한 뒤에도 그 자리에 결과를 남긴다. */
export function SingleApproval({ card, showDecisionLink = true }: { card: IntentCard; showDecisionLink?: boolean }) {
  const [outcome, setOutcome] = useState<Outcome | undefined>(undefined);
  return <ApprovalCard card={card} outcome={outcome} onDecided={(_, next) => setOutcome(next)} showDecisionLink={showDecisionLink} />;
}

export function ApprovalCard({ card, outcome, onDecided, showDecisionLink = true, compact = false }: Props) {
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [moved, setMoved] = useState(false); // 계획한 가격과 지금 가격이 많이 달라 한 번 더 묻는 중
  // 엔진이 돌지 않을 때 승인한 매수는 주문할 때가 되면 취소된다(손절·청산 매도는 그대로 나간다)
  const state = useStatus().data?.state;
  const idle = state !== undefined && state !== "running" && card.side === "buy";
  const sideWord = card.side === "buy" ? "매수" : "매도";
  const amount = card.amount ?? card.qty * card.est_price;

  const decide = async (approve: boolean) => {
    setBusy(approve ? "approve" : "reject");
    setError(null);
    try {
      await api.post(`/api/intents/${card.id}/decide`, { approve, note: "", accept_price: moved });
      onDecided?.(card.id, approve ? "approved" : "rejected");
      toast.success(approve ? `${card.name} ${sideWord} 계획을 승인했습니다${idle ? "" : `. ${dayLabel(card.trade_date)}에 주문이 나갑니다`}` : `${card.name} ${sideWord} 계획을 거절했습니다`);
    } catch (e) {
      const priceMoved = e instanceof ApiError && e.code === "price_moved";
      setMoved(priceMoved);
      if (e instanceof ApiError && e.code === "ended") notifyError(e); // 이미 끝난 계획은 곧 목록에서 빠져 카드 안의 글도 함께 사라진다
      // 실패는 사라지는 알림 대신 카드 안에 남긴다(가격이 허용 폭을 넘었다 등, 다시 누르기 전에 읽어야 한다)
      if (!(e instanceof ApiError && e.code === "cancelled")) {
        // 무엇을 못 했는지 + 서버가 준 이유(마침표는 하나만)
        const why = sentence(errorMessage(e));
        setError(priceMoved ? why : `${approve ? "승인" : "거절"}하지 못했습니다. ${why} 계획 내용을 다시 확인한 뒤 누르세요.`);
      }
    } finally {
      setBusy(null);
      refreshAll();
    }
  };

  const votes = votesText(card.votes);
  const rows: [string, React.ReactNode][] = [];
  if (card.expires_at && !compact) rows.push(["승인 기한", deadlineText(card.expires_at)]);
  rows.push(["예상 가격", `${num(card.est_price)}원`]);
  if (card.stop) rows.push(["손절 가격", <>{num(card.stop)}원{card.risk_pct ? <span className="font-normal text-ink-secondary"> ({pct(-card.risk_pct, 1)})</span> : null}</>]);
  if (card.target) rows.push(["목표 가격", `${num(card.target)}원`]);
  if (card.technique_name) rows.push(["기법", card.technique_name]);

  const details = (
    <>
      <dl className="num mt-3 space-y-1 text-body-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-3">
            <dt className="shrink-0 text-ink-muted">{label}</dt>
            <dd className="min-w-0 truncate text-right font-semibold text-ink">{value}</dd>
          </div>
        ))}
      </dl>
      {(card.thesis || card.reason) && <p className="mt-3 line-clamp-3 text-body-sm text-ink-secondary">{card.thesis || card.reason}</p>}
      {(votes || card.conviction || card.gate_summary) && (
        <p className="mt-2 text-label text-ink-muted">
          {card.conviction && <>확신 {card.conviction_label ?? labelOf(CONVICTION, card.conviction)}</>}
          {card.conviction && votes && " · "}
          {votes && <>위원 의견 {votes}</>}
          {card.gate_summary && (
            <>
              <br />
              리스크 점검: {card.gate_summary}
            </>
          )}
        </p>
      )}
    </>
  );

  const decisionLink = card.decision_id && showDecisionLink && (
    <Link to={`/committee/${card.decision_id}`} className={cx("mt-2 inline-flex min-h-11 items-center gap-1 text-body-sm font-semibold", outcome ? "text-ink-secondary" : "text-accent")}>
      회의 보기
      <ArrowRight aria-hidden className="size-4" />
    </Link>
  );

  return (
    <article className={cx("rounded-lg border p-4 transition-colors duration-(--duration-base)", outcome ? "border-divider bg-surface" : "border-border bg-surface")} aria-label={`${card.name} ${sideWord} 계획`}>
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        {outcome ? (
          <Badge tone={outcome === "approved" ? "success" : "neutral"}>
            {outcome === "approved" ? <Check aria-hidden className="size-3" /> : <X aria-hidden className="size-3" />}
            {outcome === "approved" ? "승인함" : "거절함"}
          </Badge>
        ) : (
          <span className="flex items-center gap-1.5 text-label font-semibold text-ink">
            <Stone kind="black" size="xs" />
            {sideWord} 계획
          </span>
        )}
        <h3 className="text-h6 font-bold text-ink">
          <Link to={`/stocks/${card.code}`} className="no-underline hover:underline">
            {card.name}
          </Link>
        </h3>
        <span className="num text-label text-ink-muted">{card.code}</span>
      </div>

      <p className="num mt-2 text-h5 font-bold text-ink">
        {sideWord} {num(card.qty)}주 · {wonAbout(amount)}
      </p>
      <p className="num text-body-sm text-ink-secondary">
        {dayLabel(card.trade_date)} · {entryText(card)}
      </p>
      {compact && card.expires_at && !outcome && <p className="num mt-1 text-body-sm font-semibold text-ink">{deadlineText(card.expires_at)}까지 승인</p>}

      {outcome ? (
        <p role="status" className="mt-3 text-body-sm text-ink-secondary">
          {outcome === "rejected"
            ? "거절했습니다. 이 계획은 주문으로 나가지 않습니다."
            : idle
              ? `승인했습니다. ${dayLabel(card.trade_date)} 전에 엔진을 켜야 주문이 나갑니다.`
              : `승인했습니다. ${dayLabel(card.trade_date)}에 조건이 맞으면 주문이 나갑니다.`}
        </p>
      ) : (
        <>
          {!compact && details}

          <div className="mt-4 flex flex-wrap items-center gap-2">
            <Button variant="primary" busy={busy === "approve"} disabled={busy !== null} onClick={() => void decide(true)} className="num min-w-0 flex-1">
              {moved ? `그래도 승인 · ${num(card.qty)}주` : `${sideWord} 승인 · ${num(card.qty)}주 · ${wonAbout(amount)}`}
            </Button>
            <Button busy={busy === "reject"} disabled={busy !== null} onClick={() => void decide(false)}>
              거절
            </Button>
          </div>
          {idle && <p className="mt-2 text-label text-ink-secondary">엔진이 돌지 않는 동안에는 승인해도 사지 않습니다. 먼저 위쪽에서 엔진을 켜세요.</p>}
          {error && (
            <p role="alert" className="mt-2 flex items-start gap-1 text-label text-danger">
              <CircleAlert aria-hidden className="mt-px size-4 shrink-0" />
              <span>{error}</span>
            </p>
          )}
          {compact && (
            <details className="group/disclosure mt-1">
              <summary className={SUMMARY}>
                <DisclosureIcon />
                자세히
              </summary>
              {details}
              {decisionLink}
            </details>
          )}
        </>
      )}
      {!compact && decisionLink}
    </article>
  );
}
