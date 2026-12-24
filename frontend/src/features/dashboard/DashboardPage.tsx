/** 관제: "지금 내가 끼어들어야 하나?"에 먼저 답하고, 그다음에 오늘의 기보(둔 수·두지 않은 수)와 형세 판단을 보여준다. */

import { Link } from "react-router-dom";
import { DataTableToggle, TimeChart } from "@/components/charts";
import { Badge, cx, Delta, Empty, ErrorState, Panel, SkeletonRows, Stone, TD, TDR, TH, THR } from "@/components/ui";
import { errorMessage } from "@/lib/api";
import { dayDots, dayLabel, deadlineText, num, pct, won, wonExact, wonShort, wonSigned } from "@/lib/format";
import { entryText, ETF_KEY, EXIT_RULE, exitPlanText, heldText, REGIME_CLOSED } from "@/lib/labels";
import { useDashboard, useStatus } from "@/lib/queries";
import type { Buying, Dashboard, IntentCard, PositionRow, RegimeFull, Status } from "@/lib/types";
import { ApprovalCard, useStableCards } from "../auto/ApprovalCard";
import { Passbook } from "./Passbook";

export default function DashboardPage() {
  const dashboard = useDashboard();
  const status = useStatus();

  if (dashboard.isPending) return <SkeletonRows rows={8} label="관제 화면을 불러오는 중" />;
  if (!dashboard.data) return <ErrorState message={errorMessage(dashboard.error)} onRetry={() => void dashboard.refetch()} />;
  return <DashboardView d={dashboard.data} status={status.data} />;
}

function DashboardView({ d, status }: { d: Dashboard; status: Status | undefined }) {
  // 글 순서(승인 → 사지 않는 이유 → 형세 판단 → 기보·자산 추이 → 감시)가 좁은 화면의 보는 순서다.
  // 넓은 화면(1400px 이상)에서는 왼쪽(기보·자산 추이)이 네 행을 차지하고, 오른쪽 열에 나머지가 차례로 쌓인다.
  // 1400px보다 좁으면 오른쪽 열(380px)이 기보의 내용 칸을 너무 줄여서 한 줄로 쌓는다.
  const stable = useStableCards(d.pending);
  const hasApprovals = stable.kept.length > 0 || d.plans.length > 0;

  return (
    <div className="space-y-4">
      <Verdict d={d} status={status} />
      <div className="grid gap-4 min-[1400px]:grid-cols-[minmax(0,1fr)_calc(var(--spacing)*95)] min-[1400px]:grid-rows-[auto_auto_auto_1fr]">
        {/* 오른쪽 열의 행은 자동 배치: 왼쪽이 1~4행을 차지하므로 col-start-2 항목이 글 순서대로 놓인다 */}
        {hasApprovals && <Approvals pendingCount={d.pending.length} stable={stable} plans={d.plans} className="min-[1400px]:col-start-2" />}
        {d.buying && d.buying.reasons.length > 0 && <BuyingPanel buying={d.buying} className="min-[1400px]:col-start-2 min-[1400px]:self-start" />}
        {d.regime && <RegimePanel regime={d.regime} history={d.regime_history ?? []} floor={d.regime_floor ?? 50} split={(d.risk.stock_share ?? 1) < 1} className="min-[1400px]:col-start-2 min-[1400px]:self-start" />}
        <div className="min-w-0 space-y-4 min-[1400px]:col-start-1 min-[1400px]:row-span-4 min-[1400px]:row-start-1">
          <Passbook book={d.passbook} />
          <EquityPanel d={d} sim={status?.env !== "mock" && status?.env !== "live"} />
        </div>
        <Watch positions={d.watch} used={d.risk.positions} max={d.risk.max_positions} className="min-[1400px]:col-start-2 min-[1400px]:self-start" />
      </div>
    </div>
  );
}

// ── 판정 문장과 한도 계기 ───────────────────────────────────────────────

function verdictOf(d: Dashboard, status: Status | undefined): { text: string; sub: string } {
  const broker = d.buying?.reasons.find((r) => r.key === "broker"); // 키를 거부당하면 어떤 주문도 나가지 않으니 맨 앞에 둔다
  if (broker) return { text: broker.text, sub: broker.detail };
  if (status?.last_error) return { text: "엔진에 문제가 생겼습니다", sub: "위 안내를 읽어 보세요. 잠깐 끊긴 것이면 엔진이 다시 시도합니다. 주문은 계속 나갈 수 있습니다." };
  if (d.pending.length > 0) {
    // 가장 이른 승인 기한을 적는다(ISO 문자열이라 글자 순서가 시각 순서다)
    const first = d.pending.map((c) => c.expires_at).filter((e): e is string => Boolean(e)).sort()[0];
    const by = first ? `${deadlineText(first)}까지 승인하지 않으면 계획은 사라집니다.` : "기한이 지나면 계획은 사라집니다.";
    return { text: `승인을 기다리는 주문 계획이 ${d.pending.length}건 있습니다`, sub: `승인한 계획만 주문으로 나갑니다. ${by}` };
  }
  const reasons = d.buying?.reasons ?? [];
  const todo = reasons.find((r) => r.act); // 내가 풀어 줄 수 있는 것이 있으면 그것부터
  if (todo) return { text: todo.text, sub: todo.detail };
  if (d.risk.daily_used >= 0.8) return { text: `오늘 손실이 한도의 ${pct(d.risk.daily_used, 0, false)}에 닿았습니다`, sub: "한도에 닿으면 새로 사지 않습니다. 손절·익절은 그대로 작동합니다." };
  return { text: "지금 할 일은 없습니다", sub: reasons[0] ? `${reasons[0].text}. ${reasons[0].detail}` : "엔진이 정한 규칙대로 지켜보고 있습니다." };
}

function Verdict({ d, status }: { d: Dashboard; status: Status | undefined }) {
  const v = verdictOf(d, status);
  const a = d.account;
  const r = d.risk;
  // 시장 국면 상한은 종목 몫에만 걸린다: ETF를 많이 들었다고 위험으로 보이지 않게 종목 쪽만 상한과 견준다
  const split = (r.stock_share ?? 1) < 1;
  const etf = r.etf_pct ?? 0;
  const stocks = Math.max(0, a.exposure - etf);
  const room = (r.stock_share ?? 1) * (r.exposure_cap ?? 1);
  return (
    <section aria-labelledby="verdict-title">
      <div className="flex flex-wrap items-end justify-between gap-x-10 gap-y-4 pt-2 pb-5">
        <div className="min-w-0">
          <h1 id="verdict-title" className="text-h3 font-bold text-ink lg:text-h2">
            {v.text}
          </h1>
          <p className="mt-1 max-w-reading text-body-sm text-ink-secondary">{v.sub}</p>
          <p className="num mt-2 text-body-sm text-ink-secondary">
            {d.source_label} · {dayLabel(d.as_of)} 기준 · 오늘 손익{" "}
            <Delta value={a.day_pnl} className="font-semibold">
              {wonSigned(a.day_pnl)} ({pct(a.day_pct)})
            </Delta>{" "}
            · 평가 금액 <span className="font-semibold text-ink">{won(a.equity)}</span> · 누적 <Delta value={a.total_return}>{pct(a.total_return)}</Delta>
            {a.withdrawn ? <> (넣은 돈 {won(a.initial_cash)} 대비, 뺀 돈 {won(a.withdrawn)} 포함)</> : a.deposits ? <> (넣은 돈 {won(a.initial_cash)} 대비)</> : null}
          </p>
          {d.regime && (
            <p className="num mt-1 flex items-center gap-1.5 text-body-sm text-ink-secondary min-[1400px]:hidden">
              <Stone kind={d.regime.allow_new_buys ? "black" : "white"} size="xs" />
              형세 <span className="font-semibold text-ink">{d.regime.label} {num(d.regime.score)}</span> · {d.regime.allow_new_buys ? "신규 매수 열림" : REGIME_CLOSED}
            </p>
          )}
        </div>
        {d.funnel && <TodayMoves funnel={d.funnel} />}
      </div>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 rounded-lg border border-divider bg-surface px-4 py-3 lg:grid-cols-[1.7fr_1fr_1fr_1fr] lg:px-5">
        <Gauge
          lead
          label="오늘 손실 한도"
          used={r.daily_used}
          value={`${pct(r.daily_used, 0, false)} 사용`}
          hint={`${a.day_pnl < 0 ? `오늘 ${wonShort(-a.day_pnl)} 잃음 · ` : ""}한도 ${wonShort(r.daily_limit_amount)} (하루 ${pct(r.daily_limit_pct, 1, false)}) · 다 쓰면 새 매수 중단`}
        />
        <Gauge
          label="손절 시 잃는 금액"
          used={r.heat_limit_pct ? r.heat_pct / r.heat_limit_pct : 0}
          value={pct(r.heat_pct, 1, false)}
          hint={`${split && r.stock_share ? "종목 몫" : "계좌"}의 ${pct(r.heat_limit_pct, 0, false)}까지 · 모든 손절이 한꺼번에 걸릴 때`}
        />
        <Gauge
          label="투자 비중"
          used={room ? stocks / room : stocks}
          value={pct(a.exposure, 0, false)}
          hint={`${split ? `ETF ${pct(etf, 0, false)} · 종목 ${pct(stocks, 0, false)} (국면 상한 ${pct(room, 0, false)}) · ` : r.exposure_cap !== null ? `시장 국면 상한 ${pct(r.exposure_cap, 0, false)} · ` : ""}현금 ${wonShort(a.cash)}`}
        />
        <Gauge label="고점 대비 낙폭" used={r.drawdown_halt_pct ? Math.abs(r.drawdown_pct) / r.drawdown_halt_pct : 0} value={pct(r.drawdown_pct, 1)} hint={`${pct(-r.drawdown_halt_pct, 0)}에 닿으면 엔진 정지`} />
      </dl>
    </section>
  );
}

/** 오늘의 수: 가장 최근 장후 심의에서 살핀 종목 → 신호 → 후보 → 주문 계획. */
function TodayMoves({ funnel }: { funnel: NonNullable<Dashboard["funnel"]> }) {
  const [scanned, signalled, candidates, orders] = funnel.counts;
  const steps: [string, number][] = [["살핀 종목", scanned], ["신호", signalled], ["후보", candidates], ["주문 계획", orders]];
  return (
    <div className="min-w-0">
      <p className="num text-label text-ink-muted">{dayLabel(funnel.day)} 장후 심의</p>
      <dl className="mt-1 flex">
        {steps.map(([label, value], i) => (
          <div key={label} className={cx("min-w-0 pr-5", i > 0 && "border-l border-divider pl-5")}>
            <dt className="text-label text-ink-muted">{label}</dt>
            <dd className="num font-mono text-h3 leading-tight text-ink">{num(value)}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/** 한도 계기. lead는 첫 화면에서 가장 먼저 읽혀야 하는 계기(오늘 손실 한도)로, 글자와 막대를 한 단계 키운다. */
function Gauge({ label, used, value, hint, lead = false }: { label: string; used: number; value: string; hint: string; lead?: boolean }) {
  const ratio = Math.max(0, Math.min(1, Number.isFinite(used) ? used : 0));
  // DESIGN.md: 50% 이상은 주의, 80% 이상은 위험 배지
  const level = ratio >= 0.8 ? "위험" : "주의";
  return (
    <div className={cx("min-w-0", lead && "col-span-2 lg:col-span-1")}>
      <dt className={cx("text-ink-muted", lead ? "text-body-sm font-semibold" : "text-label")}>{label}</dt>
      <dd className={cx("num mt-1 flex items-baseline gap-2 font-semibold text-ink", lead ? "text-h3" : "text-h6")}>
        {value}
        {ratio >= 0.5 && <Badge tone={ratio >= 0.8 ? "danger" : "warning"}>{level}</Badge>}
      </dd>
      <dd aria-hidden className={cx("mt-2 overflow-hidden rounded-full bg-divider", lead ? "h-2" : "h-1")}>
        <span className={cx("block h-full rounded-full transition-[width] duration-(--duration-base)", ratio >= 0.8 ? "bg-danger" : ratio >= 0.5 ? "bg-warning" : "bg-ink")} style={{ width: `${ratio > 0 ? Math.max(ratio * 100, 3) : 0}%` }} />
      </dd>
      <dd className="num mt-1 text-label text-ink-muted">{hint}</dd>
    </div>
  );
}

// ── 승인 대기와 예정된 주문 ─────────────────────────────────────────────

function Approvals({ pendingCount, stable, plans, className }: { pendingCount: number; stable: ReturnType<typeof useStableCards>; plans: IntentCard[]; className?: string }) {
  const { kept, outcomes, onDecided } = stable;
  return (
    <section className={cx("space-y-3", className)} aria-labelledby="approvals-title">
      {kept.length > 0 && (
        <>
          <h2 id="approvals-title" className="text-h6 font-bold text-ink">
            승인 대기 {pendingCount}건
          </h2>
          {/* 한 줄로 쌓는 화면에서는 카드를 두 장씩, 오른쪽 열(1400px 이상)에서는 한 장씩 */}
          <div className="grid gap-3 md:max-[1399px]:grid-cols-2">
            {kept.slice(0, 4).map((card) => (
              <ApprovalCard key={card.id} card={card} outcome={outcomes[card.id]} onDecided={onDecided} compact />
            ))}
          </div>
          {kept.length > 4 && (
            <Link to="/auto" className="inline-flex min-h-11 items-center text-body-sm font-semibold text-accent">
              나머지 {kept.length - 4}건 모두 보기
            </Link>
          )}
        </>
      )}
      {plans.length > 0 && (
        <div className="rounded-lg border border-divider bg-surface p-4">
          <h2 id={kept.length === 0 ? "approvals-title" : undefined} className="text-h6 font-bold text-ink">
            다음 거래일에 나갈 주문 {plans.length}건
          </h2>
          <ul className="mt-2 space-y-2">
            {plans.map((p) => (
              <li key={p.id} className="text-body-sm">
                <span className="font-semibold text-ink">{p.side === "buy" ? "매수" : "매도"}</span>{" "}
                <Link to={`/stocks/${p.code}`} className="font-semibold text-ink no-underline hover:underline">
                  {p.name}
                </Link>{" "}
                <span className="num text-ink-secondary">
                  {num(p.qty)}주 · {dayLabel(p.trade_date)}
                </span>
                <span className="num block text-label text-ink-muted">{entryText(p)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

// ── 새로 사지 않는 이유 ─────────────────────────────────────────────────

/** 사용자가 풀어 주거나 더 볼 수 있는 이유가 가리키는 화면 */
const REASON_LINK: Record<string, [string, string]> = {
  broker: ["/settings", "설정에서 키 바꾸기"],
  behind: ["/auto", "자동매매에서 처리하기"],
  approval: ["/auto", "자동화 단계 보기"],
  ai: ["/auto", "판단 주체 보기"],
  candidates: ["/committee", "위원회에서 까닭 보기"],
};

function BuyingPanel({ buying, className }: { buying: Buying; className?: string }) {
  return (
    <Panel className={className} title="새로 사지 않는 이유" bodyClassName="">
      <p className="num border-b border-divider px-4 py-3 text-body-sm text-ink-secondary">
        {buying.last_buy ? <>마지막으로 산 날은 {dayLabel(buying.last_buy)}입니다.</> : "아직 산 적이 없습니다."} 최근 {buying.window}거래일 가운데 <span className="font-semibold text-ink">{buying.buy_days}일</span> 샀습니다.
      </p>
      <ul>
        {buying.reasons.map((r) => {
          const link = REASON_LINK[r.key];
          return (
            <li key={r.key} className="flex gap-3 border-b border-divider px-4 py-3">
              <Stone kind="white" size="xs" className="mt-1.5" />
              <div className="min-w-0">
                <p className="num text-body-sm font-semibold text-ink">{r.text}</p>
                <p className="num mt-0.5 text-body-sm text-ink-secondary">{r.detail}</p>
                {link && (
                  <Link to={link[0]} className="inline-flex min-h-11 items-center text-body-sm font-semibold text-accent">
                    {link[1]}
                  </Link>
                )}
              </div>
            </li>
          );
        })}
      </ul>
      {/* 근거: docs/research/13-long-history-and-etf-trend.md, 실제 엔진으로 돌린 2016~2026년 */}
      <p className="num px-4 py-3 text-label text-ink-muted">이 규칙은 원래 자주 사지 않습니다. 2016~2026년 검증(ETF 몫 70%)에서 산 날은 거래일의 16~20%였습니다.</p>
    </Panel>
  );
}

// ── 감시 중인 조건 ──────────────────────────────────────────────────────

function Watch({ positions, used, max, className }: { positions: PositionRow[]; used: number; max: number; className?: string }) {
  // 최대 보유 종목 수는 종목 기법만 센다. ETF와 하락 적립은 몫이 따로다
  const etf = positions.filter((p) => p.technique === ETF_KEY).length;
  const crash = positions.length - used - etf;
  return (
    <Panel
      className={className}
      title={
        <>
          감시 중인 조건{" "}
          <span className="num text-body-sm font-normal text-ink-muted">
            종목 {used}/{max}
            {etf > 0 && ` · ETF ${etf}`}
            {crash > 0 && ` · 하락 적립 ${crash}`}
          </span>
        </>
      }
      bodyClassName=""
    >
      {positions.length === 0 ? (
        <Empty title="보유 종목이 없습니다">매수가 체결되면 종목마다 손절·목표 가격까지 남은 거리를 여기서 지켜봅니다.</Empty>
      ) : (
        <ul>
          {positions.map((p) => (
            <WatchItem key={p.code} p={p} />
          ))}
        </ul>
      )}
    </Panel>
  );
}

function WatchItem({ p }: { p: PositionRow }) {
  const etf = p.technique === ETF_KEY;
  // 손절가(왼쪽 끝)와 목표가(오른쪽 끝) 사이에서 현재가가 어디쯤인지 보여준다.
  const high = p.target ?? Math.max(p.price, p.avg_price) * 1.06;
  const span = high - p.stop || 1;
  const at = (price: number) => `${Math.max(0, Math.min(100, ((price - p.stop) / span) * 100))}%`;
  return (
    <li className="border-b border-divider px-4 py-3 last:border-b-0">
      <div className="flex items-baseline justify-between gap-3">
        <Link to={`/stocks/${p.code}`} className="min-w-0 truncate text-h6 font-semibold text-ink no-underline hover:underline">
          {p.name}
        </Link>
        <Delta value={p.pnl} className="text-body-sm font-semibold">
          {pct(p.pnl_pct)}
        </Delta>
      </div>
      <p className="num text-label text-ink-muted">
        {num(p.qty)}주 · 평균 {num(p.avg_price)}원 · 현재 {num(p.price)}원 · {heldText(p.days_held)}
      </p>
      {etf ? (
        // ETF는 값이 아니라 달마다 매기는 순위로 판다. 비상 손절가(−50%)를 가까운 손절처럼 그리지 않는다
        <p className="num mt-2 text-label text-ink-secondary">달마다 마지막 거래일에 다시 고릅니다. 200일 평균 아래로 내려가거나 순위에서 밀리면 팝니다. 비상 손절 {num(p.stop)}원.</p>
      ) : (
        <>
          <div aria-hidden className="relative mt-3 h-1 rounded-full bg-divider">
            <span className="absolute top-1/2 h-3 w-px -translate-y-1/2 bg-ink-muted" style={{ left: at(p.avg_price) }} />
            <span className="absolute top-1/2 size-3 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-surface bg-ink" style={{ left: at(p.price) }} />
          </div>
          <p className="num mt-2 flex justify-between gap-3 text-label text-ink-secondary">
            <span>
              손절 {num(p.stop)}원{p.stop_distance !== null && <> ({pct(-p.stop_distance, 1)})</>}
            </span>
            <span className="text-right">
              {exitPlanText(p)}
              {p.target && p.target_distance !== null && <> ({pct(p.target_distance, 1)})</>}
            </span>
          </p>
        </>
      )}
      {p.exit_rule && <p className="mt-1 text-label text-ink-muted">{EXIT_RULE[p.exit_rule] ?? p.exit_rule}</p>}
    </li>
  );
}

// ── 자산 추이와 시장 국면 ───────────────────────────────────────────────

function EquityPanel({ d, sim }: { d: Dashboard; sim: boolean }) {
  const curve = d.curve;
  const hasBenchmark = curve.some((c) => c.benchmark !== null);
  return (
    <Panel title="자산 추이">
      {curve.length < 2 ? (
        <Empty title="아직 그릴 기록이 없습니다" action={sim && <Link to="/auto">자동매매에서 거래일 진행하기</Link>}>
          거래일이 이틀 지나면 내 계좌와 코스피를 같은 금액으로 놓고 비교합니다.{sim ? "" : " 기다리면 저절로 쌓입니다."}
        </Empty>
      ) : (
        <>
          <TimeChart
            dates={curve.map((c) => c.d)}
            series={[
              { name: "내 계좌", color: "var(--data-1)", values: curve.map((c) => c.equity) },
              ...(hasBenchmark ? [{ name: "코스피에 같은 금액을 넣었다면", color: "var(--data-2)", values: curve.map((c) => c.benchmark), dashed: true }] : []),
            ]}
            format={(v) => won(v)}
            tickFormat={(v) => wonExact(v)}
            baseline={{ value: curve[0].equity, label: `첫날 ${wonExact(curve[0].equity)}` }}
            label={`${dayDots(curve[0].d)}부터 ${dayDots(curve[curve.length - 1].d)}까지 내 계좌 평가 금액 추이. 시작 ${won(curve[0].equity)}, 지금 ${won(curve[curve.length - 1].equity)}.`}
          />
          <DataTableToggle>
            <table className="w-full">
              <thead>
                <tr>
                  <th scope="col" className={TH}>
                    날짜
                  </th>
                  <th scope="col" className={THR}>
                    내 계좌
                  </th>
                  {hasBenchmark && (
                    <th scope="col" className={THR}>
                      코스피 환산
                    </th>
                  )}
                </tr>
              </thead>
              <tbody>
                {curve
                  .slice(-30)
                  .reverse()
                  .map((c) => (
                    <tr key={c.d}>
                      <td className={cx(TD, "num")}>{dayDots(c.d)}</td>
                      <td className={TDR}>{won(c.equity)}</td>
                      {hasBenchmark && <td className={TDR}>{c.benchmark !== null ? won(c.benchmark) : ""}</td>}
                    </tr>
                  ))}
              </tbody>
            </table>
          </DataTableToggle>
        </>
      )}
    </Panel>
  );
}

/** 해설: 국면 점수와 항목에서 오늘의 매수 규칙을 문장으로 푼다. 막힌 날의 예외(과매도 반등은 위원 의견 평균 0 이상만)는 엔진 규칙 그대로다. */
function commentary(regime: RegimeFull, history: NonNullable<Dashboard["regime_history"]>, floor: number, split: boolean): string[] {
  const lines: string[] = [];
  // 지금 상태가 시작된 날: 기록을 거슬러 올라가며 허용 여부가 바뀐 지점을 찾는다
  let run = 0;
  for (let i = history.length - 1; i >= 0 && history[i].allow_new_buys === regime.allow_new_buys; i--) run++;
  const since = run > 0 && run < history.length ? history[history.length - run].day : null;
  if (regime.allow_new_buys) {
    lines.push(`형세 점수 ${num(regime.score)}점으로 기준 ${num(floor)}점 이상이라 신규 매수를 허용합니다. 종목에는 ${split ? "종목 몫" : "계좌"}의 ${pct(regime.exposure_cap, 0, false)}까지 씁니다.`);
    lines.push("돌파형 매수는 10~15시 정각에 기준가 위인지 확인하고, 15분 뒤 가격에 삽니다.");
  } else {
    const weakest = [...regime.components].sort((x, y) => x.score - y.score)[0];
    lines.push(`형세 점수 ${num(regime.score)}점으로 기준 ${num(floor)}점보다 낮아 종목을 새로 사지 않습니다.${weakest ? ` 가장 약한 항목은 ${weakest.name}(${weakest.detail})입니다.` : ""}`);
    lines.push("이런 날에도 과매도 반등은 위원 의견 평균이 0 이상이면 삽니다. 하락 적립을 켰다면 정해 둔 예산 안에서 삽니다." + (split ? " ETF는 달마다 따로 고릅니다." : ""));
  }
  const state = regime.allow_new_buys ? "열려" : "막혀";
  if (since) lines.push(`${dayLabel(since)}부터 ${num(run)}거래일째 ${state} 있습니다.`);
  else if (run === history.length && run > 1) lines.push(`최근 ${num(run)}거래일 내내 ${state} 있었습니다.`);
  return lines;
}

/** 최근 20거래일 형세 점수와 신규 매수 기준선. 아래 돌 줄은 그날 신규 매수가 열렸는지(검은 돌) 막혔는지(흰 돌)다. */
function ScoreHistory({ history, floor }: { history: NonNullable<Dashboard["regime_history"]>; floor: number }) {
  const n = history.length;
  if (n < 2) return null;
  const W = 340;
  const H = 96;
  const x = (i: number) => 8 + (i * (W - 16)) / (n - 1);
  const y = (v: number) => 6 + (1 - Math.max(0, Math.min(100, v)) / 100) * (H - 12);
  const points = history.map((h, i) => (h.score === null ? null : `${x(i).toFixed(1)},${y(h.score).toFixed(1)}`)).filter(Boolean).join(" ");
  const last = history[n - 1];
  const open = history.filter((h) => h.allow_new_buys).length;
  return (
    <figure className="mt-3">
      <svg viewBox={`0 0 ${W} ${H}`} className="block h-auto w-full" role="img" aria-label={`최근 ${n}거래일 형세 점수. ${dayLabel(history[0].day)} ${num(history[0].score ?? 0)}점에서 ${dayLabel(last.day)} ${num(last.score ?? 0)}점. 신규 매수 기준 ${num(floor)}점. ${n}일 중 ${open}일 열림.`}>
        {history.map((h, i) => (
          <line key={h.day} x1={x(i)} x2={x(i)} y1={0} y2={H} stroke="var(--grid-line)" strokeWidth={1} />
        ))}
        <line x1={0} x2={W} y1={y(floor)} y2={y(floor)} stroke="var(--border)" strokeWidth={1} strokeDasharray="4 3" />
        {/* 기준선 글자는 왼쪽 시작에: 오른쪽 끝은 마지막 점수 점과 겹친다. 점수 선이 없는 쪽(위나 아래)에 두고, 바탕색 테두리로 격자선 위에서도 읽힌다 */}
        <text x={4} y={y(floor) + ((history[0].score ?? 0) >= floor ? 13 : -4)} textAnchor="start" fontSize={11} fill="var(--ink-muted)" stroke="var(--surface)" strokeWidth={3} paintOrder="stroke">
          기준 {num(floor)}
        </text>
        <polyline points={points} fill="none" stroke="var(--ink)" strokeWidth={1.75} strokeLinejoin="round" />
        {last.score !== null && <circle cx={x(n - 1)} cy={y(last.score)} r={3.5} fill="var(--ink)" />}
      </svg>
      <div aria-hidden className="relative mt-1 h-3">
        <span className="absolute inset-x-2 top-1/2 h-px bg-border" />
        {history.map((h, i) => (
          <Stone key={h.day} kind={h.allow_new_buys ? "black" : "white"} size="xs" className="absolute top-0 -translate-x-1/2" style={{ left: `${(x(i) / W) * 100}%` }} />
        ))}
      </div>
      <figcaption className="num mt-1 flex justify-between text-caption text-ink-muted">
        <span>{dayDots(history[0].day)}</span>
        <span className="flex items-center gap-3">
          <span className="flex items-center gap-1">
            <Stone kind="black" size="xs" />
            열림
          </span>
          <span className="flex items-center gap-1">
            <Stone kind="white" size="xs" />
            막힘
          </span>
        </span>
        <span>{dayDots(last.day)}</span>
      </figcaption>
    </figure>
  );
}

function RegimePanel({ regime, history, floor, split, className }: { regime: RegimeFull; history: NonNullable<Dashboard["regime_history"]>; floor: number; split: boolean; className?: string }) {
  // 중간 폭(768~1399px)에서는 판넬이 화면 폭을 다 쓰므로 왼쪽(점수·추이·해설)과 오른쪽(다섯 항목)으로 나눈다
  return (
    <Panel
      className={className}
      bodyClassName="p-3 sm:p-4 md:max-[1399px]:grid md:max-[1399px]:grid-cols-2 md:max-[1399px]:gap-x-8"
      title={
        <>
          형세 판단{" "}
          <span className="num text-body-sm font-normal text-ink-muted">
            {dayLabel(regime.day)}
          </span>
        </>
      }
    >
      <div>
        <p className="num flex flex-wrap items-baseline gap-x-2 text-ink">
          <span className="font-mono text-h3 leading-none">{num(regime.score)}</span>
          <span className="text-body-sm text-ink-muted">/100</span>
          <span className="text-h6 font-bold">{regime.label}</span>
          <span className="flex items-center gap-1.5 text-body-sm text-ink-secondary">
            <Stone kind={regime.allow_new_buys ? "black" : "white"} size="xs" />
            {regime.allow_new_buys ? "신규 매수 열림" : REGIME_CLOSED}
          </span>
        </p>
        <ScoreHistory history={history} floor={floor} />
      </div>
      <ul className="mt-4 divide-y divide-divider border-t border-divider md:max-[1399px]:col-start-2 md:max-[1399px]:row-span-2 md:max-[1399px]:row-start-1 md:max-[1399px]:mt-0">
        {regime.components.map((c) => (
          <li key={c.key} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 py-2">
            <span className="text-body-sm font-semibold text-ink">
              {c.name} <span className="num text-label font-normal text-ink-muted">비중 {pct(c.weight, 0, false)}</span>
            </span>
            <span className="num font-mono text-body-sm text-ink">{num(c.score)}</span>
            <span aria-hidden className="col-span-2 mt-1 block h-1.5 overflow-hidden rounded-full bg-surface-sunken">
              <span className="block h-full rounded-full bg-ink" style={{ width: `${Math.max(0, Math.min(100, c.score))}%` }} />
            </span>
            <span className="num col-span-2 mt-1 text-label text-ink-muted">{c.detail}</span>
          </li>
        ))}
      </ul>
      <div>
        <section aria-labelledby="regime-note" className="mt-3 rounded-md bg-accent-subtle px-3 py-2.5">
          <h3 id="regime-note" className="text-label font-bold text-accent">
            해설
          </h3>
          {commentary(regime, history, floor, split).map((line) => (
            <p key={line} className="num mt-1 text-body-sm text-ink">
              {line}
            </p>
          ))}
        </section>
        <p className="num mt-3 text-label text-ink-muted">
          매도 압력: {regime.dist_label} · 시장 흐름: {regime.cycle_label}
          {regime.missing.length > 0 && <> · 빠진 자료: {regime.missing.join(", ")}</>}
        </p>
      </div>
    </Panel>
  );
}
