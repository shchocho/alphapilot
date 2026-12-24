/**
 * 자동매매. 탭 둘:
 *  - 자동 발굴: 승인 대기 → 얼마나 맡길지(자동화 단계) → 누가 판단할지 → 어떤 기법을 쓸지 → ETF 몫 → 시뮬레이션 진행
 *  - 내 종목 운용: 총액을 바구니로 나눠 내가 고른 종목을 위원회가 바구니별로 심의(sleeves/)
 */

import { FastForward, RotateCcw, StepForward } from "lucide-react";
import { lazy, Suspense, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { Button, Check, cx, Empty, ErrorState, Field, Modal, Notice, PageHeader, Panel, RadioRow, SkeletonRows, Stone, Tabs, TD, TDR, TextInput, TH, THR } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { dayDots, dayLabel, num, pct, won, wonShort } from "@/lib/format";
import { notifyError, refreshAll, useSaveEngine, usePending, useSettings, useStatus } from "@/lib/queries";
import type { IntentCard, SettingsView } from "@/lib/types";
import { ApprovalCard, useStableCards } from "./ApprovalCard";

const SleevesView = lazy(() => import("./sleeves/SleevesView"));

type AutoTab = "find" | "sleeves";
const TABS: { value: AutoTab; label: string }[] = [
  { value: "find", label: "자동 발굴" },
  { value: "sleeves", label: "내 종목 운용" },
];

const LEVEL_TEXT: Record<number, string> = {
  0: "새 계획은 알려 주기만 하고 주문하지 않습니다. 보유 종목의 손절·익절과 청산 규칙 매도는 그대로 나갑니다.",
  1: "새로 사는 주문은 모두 내가 승인해야 나갑니다. 위원회가 정한 매도도 승인을 기다립니다. 손절·익절과 청산 규칙 매도는 승인 없이 나갑니다. 처음에는 이 단계를 권합니다.",
  2: "아래 한도 이하의 매수는 자동으로 나갑니다. 한도를 넘는 매수는 승인을 기다립니다. 매도는 금액과 상관없이 자동으로 나갑니다.",
  3: "리스크 점검을 통과한 계획은 모두 자동으로 나갑니다. 충분히 지켜본 뒤에만 쓰세요.",
};

const MIN_CASH = 100_000; // 서버 EngineSettings.sim_initial_cash의 하한과 같다

interface DayResult {
  day: string;
  fills: number;
  equity: number;
  halted: boolean;
  candidates?: number;
  buys?: number;
  sells?: number;
  regime?: string;
}

export default function AutoPage() {
  const [params, setParams] = useSearchParams();
  const tab: AutoTab = params.get("tab") === "sleeves" ? "sleeves" : "find";
  return (
    <div>
      <PageHeader
        title="자동매매"
        lead={
          tab === "find"
            ? "엔진에 얼마나 맡길지 정하는 곳입니다. 어떤 단계에서도 리스크 점검과 손절은 꺼지지 않습니다."
            : "총 투입 금액을 바구니로 나누고, 내가 고른 종목을 바구니마다 위원회가 심의해 모으기와 매수·매도 타이밍을 알려 줍니다."
        }
      />
      <div className="mb-4">
        <Tabs label="자동매매 보기" value={tab} onChange={(value) => setParams(value === "find" ? {} : { tab: value }, { replace: true })} items={TABS} />
      </div>
      <div role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`}>
        {tab === "find" ? (
          <FindTab />
        ) : (
          <Suspense fallback={<SkeletonRows rows={8} label="내 종목 운용을 불러오는 중" />}>
            <SleevesView />
          </Suspense>
        )}
      </div>
    </div>
  );
}

function FindTab() {
  const settings = useSettings();
  const pending = usePending();

  if (settings.isPending) return <SkeletonRows rows={8} label="자동매매 설정을 불러오는 중" />;
  if (!settings.data) return <ErrorState message={errorMessage(settings.error)} onRetry={() => void settings.refetch()} />;
  return (
    <AutoView
      view={settings.data}
      cards={pending.data?.cards ?? EMPTY_CARDS}
      // 목록을 못 받은 것을 '0건'으로 보이지 않게 한다. 놓치면 계획이 기한이 지나 사라진다
      failed={pending.isError && !pending.data ? <ErrorState message={`승인 대기 목록을 받지 못했습니다. ${errorMessage(pending.error)}`} onRetry={() => void pending.refetch()} /> : null}
    />
  );
}

const EMPTY_CARDS: IntentCard[] = [];

function AutoView({ view, cards, failed }: { view: SettingsView; cards: IntentCard[]; failed: ReactNode }) {
  const { kept, outcomes, onDecided } = useStableCards(cards);
  const behind = (useStatus().data?.behind_days ?? 0) > 0;
  // key: 밀린 날을 다 처리하면 자리가 바뀐다. 같은 판넬로 이어져야 방금 처리한 결과가 남는다
  const simulation = view.engine.env === "sim" && <SimulationPanel key="simulation" view={view} />;

  return (
    <div>
      <div className="space-y-4">
        <section aria-labelledby="pending-title">
          <h2 id="pending-title" className="mb-2 text-h6 font-bold text-ink">
            승인 대기{failed ? "" : ` ${cards.length}건`}
          </h2>
          {failed ? (
            failed
          ) : kept.length === 0 ? (
            <Panel>
              <Empty title="승인을 기다리는 주문 계획이 없습니다">장이 끝난 뒤 살 종목이 정해지면 다음 거래일 주문 계획이 여기에 올라옵니다.</Empty>
            </Panel>
          ) : (
            <div className="grid gap-3 md:grid-cols-2 2xl:grid-cols-3">
              {kept.map((card) => (
                <ApprovalCard key={card.id} card={card} outcome={outcomes[card.id]} onDecided={onDecided} />
              ))}
            </div>
          )}
        </section>

        {/* 처리하지 않은 거래일이 있으면 새 계획이 나오지 않으므로 맨 위로 올린다 */}
        {behind && simulation}

        <div className="grid gap-4 xl:grid-cols-2">
          <AutomationPanel view={view} />
          <div className="space-y-4">
            <DeciderPanel view={view} />
            <TechniquePanel view={view} />
          </div>
        </div>

        <EtfPanel view={view} />

        {!behind && simulation}
      </div>
    </div>
  );
}

function AutomationPanel({ view }: { view: SettingsView }) {
  const { save, busy } = useSaveEngine();
  const engine = view.engine;
  const [limit, setLimit] = useState(String(engine.auto_max_order_value));
  useEffect(() => setLimit(String(engine.auto_max_order_value)), [engine.auto_max_order_value]);
  const limitValue = Number(limit.replace(/\D/g, ""));
  // 고르기와 저장을 나눈다. 라디오는 화살표 키로 옮겨 다니기만 해도 바뀌므로, 바뀔 때마다 저장하면 지나친 단계까지 저장된다.
  const [level, setLevel] = useState(engine.automation_level);
  useEffect(() => setLevel(engine.automation_level), [engine.automation_level]);
  const picked = view.options.automation.find((option) => option.value === level);

  return (
    <Panel title="자동화 단계">
      <form
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          if (picked) void save({ automation_level: picked.value }, `자동화 단계를 '${picked.label}'으로 바꿨습니다`);
        }}
      >
        <fieldset disabled={busy} className="space-y-2">
          <legend className="sr-only">자동화 단계 고르기</legend>
          {view.options.automation.map((option) => {
            const on = level === option.value;
            return (
              <label key={option.value} className={cx("flex cursor-pointer gap-3 rounded-md border p-3 transition-colors duration-(--duration-fast)", on ? "border-ink bg-surface-sunken" : "border-divider hover:border-border")}>
                <input
                  type="radio"
                  name="automation"
                  className="mt-1 size-5 shrink-0 accent-accent"
                  checked={on}
                  onChange={() => setLevel(option.value)}
                />
                <span className="min-w-0">
                  <span className="block text-h6 font-semibold text-ink">
                    {option.value}단계 · {option.label}
                    {engine.automation_level === option.value && <span className="ml-2 text-label font-medium text-ink-muted">지금 단계</span>}
                  </span>
                  <span className="block text-body-sm text-ink-secondary">{LEVEL_TEXT[option.value]}</span>
                </span>
              </label>
            );
          })}
        </fieldset>
        {level !== engine.automation_level && (
          <div className="mt-3 flex flex-wrap items-center justify-end gap-2">
            <Button onClick={() => setLevel(engine.automation_level)} disabled={busy}>
              취소
            </Button>
            <Button type="submit" variant="primary" busy={busy}>
              {level}단계로 바꾸기
            </Button>
          </div>
        )}
      </form>
      <form
        className="mt-4 flex flex-wrap items-end gap-2"
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          void save({ auto_max_order_value: limitValue }, `자동 주문 한도를 ${won(limitValue)}으로 바꿨습니다`);
        }}
      >
        <Field label="한 건 자동 주문 한도(원)" hint={`2단계에서 씁니다 · 지금 ${wonShort(engine.auto_max_order_value)}`} className="min-w-0 flex-1">
          {(p) => <TextInput {...p} inputMode="numeric" value={num(limitValue)} onChange={(e) => setLimit(e.target.value)} className="num" />}
        </Field>
        <Button type="submit" busy={busy} disabled={limitValue <= 0 || limitValue === engine.auto_max_order_value} className="mb-5">
          한도 저장
        </Button>
      </form>
      {engine.resume_check_required && <Notice tone="warning">위쪽 안내에서 확인할 때까지, 고른 단계와 상관없이 새 계획은 승인을 기다립니다. 이미 승인된 주문은 그대로 나갑니다.</Notice>}
    </Panel>
  );
}

const DECIDER_TEXT: Record<SettingsView["engine"]["decider"], string[]> = {
  ai: [
    "강세·약세 연구원이 토론하고, 리스크 검토자가 점검하고, 위원장이 결론을 냅니다.",
    "AI가 답하지 못하거나 예산을 넘으면 그 종목은 사지 않고 보류합니다.",
    "과매도 반등·하락 적립·ETF는 AI를 거치지 않고 규칙으로만 삽니다.",
  ],
  rules: ["위원 의견의 평균이 기준을 넘으면 삽니다.", "AI 비용이 들지 않고, 같은 자료면 결과도 늘 같습니다."],
  hybrid: [
    "평소에는 규칙으로 정합니다.",
    "규칙으로 정하기 어려울 때만 AI에게 한 번 묻습니다. 점수가 기준에 가깝거나, 위원 의견이 갈리거나, 리스크 경고가 있거나, 보유 종목이 손실 중일 때입니다.",
    "AI가 사지 말자거나 팔자고 하면 따릅니다.",
    "AI가 사자거나 더 들고 가자고 하면 AI 확신이 보통 이상일 때만 따릅니다.",
    "AI가 답하지 못하면 규칙대로 합니다.",
  ],
};

function DeciderPanel({ view }: { view: SettingsView }) {
  const { save, busy } = useSaveEngine();
  const engine = view.engine;
  // 자동화 단계와 같은 이유로 고르기와 저장을 나눈다
  const [choice, setChoice] = useState(engine.decider);
  useEffect(() => setChoice(engine.decider), [engine.decider]);
  return (
    <Panel title="누가 최종 판단을 내리나">
      <form
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          void save({ decider: choice }, choice === "ai" ? "AI 위원회가 판단합니다" : choice === "hybrid" ? "규칙이 판단하고 애매할 때만 AI에게 묻습니다" : "규칙 위원회가 판단합니다");
        }}
        className="flex flex-wrap items-center justify-between gap-2"
      >
        <RadioRow
          legend="판단 주체"
          name="decider"
          disabled={busy}
          value={choice}
          onChange={setChoice}
          options={[
            { value: "ai", label: "AI 위원회" },
            { value: "rules", label: "규칙 위원회" },
            { value: "hybrid", label: "규칙 + AI 분기" },
          ]}
        />
        {choice !== engine.decider && (
          <span className="flex gap-2">
            <Button onClick={() => setChoice(engine.decider)} disabled={busy}>
              취소
            </Button>
            <Button type="submit" variant="primary" busy={busy}>
              바꾸기
            </Button>
          </span>
        )}
      </form>
      <ul className="mt-3 list-disc space-y-1 pl-5 text-body-sm text-ink-secondary">
        {DECIDER_TEXT[choice].map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
      {choice === "hybrid" && !view.ai.configured && (
        <div className="mt-3">
          <Notice tone="warning">서버에 AI 키(ANTHROPIC_API_KEY)가 없어 AI에게 묻지 못합니다. 키를 넣기 전에는 규칙 위원회와 똑같이 움직입니다.</Notice>
        </div>
      )}
      {choice === "ai" && !view.ai.configured && (
        <div className="mt-3">
          <Notice tone="warning">서버에 AI 키(ANTHROPIC_API_KEY)가 없습니다. AI가 판단할 매수는 모두 보류합니다. 키를 넣기 전에는 규칙 위원회를 고르세요.</Notice>
        </div>
      )}
    </Panel>
  );
}

function TechniquePanel({ view }: { view: SettingsView }) {
  const { save, busy } = useSaveEngine();
  const enabled = new Set(view.engine.enabled_techniques);
  const toggle = (key: string, name: string) => {
    const next = new Set(enabled);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    if (next.size === 0) {
      toast.error("기법을 하나는 켜 두어야 합니다");
      return;
    }
    void save({ enabled_techniques: view.options.techniques.map((t) => t.key).filter((k) => next.has(k)) }, `${name} 기법을 ${next.has(key) ? "켰습니다" : "껐습니다"}`);
  };
  return (
    <Panel title="쓸 진입 기법">
      <fieldset disabled={busy}>
        <legend className="sr-only">자동매매에 쓸 진입 기법</legend>
        {view.options.techniques.map((t) => (
          <Check key={t.key} checked={enabled.has(t.key)} onChange={() => toggle(t.key, t.name)} label={t.name} hint={`${t.summary} · 보유 ${t.holding}`} />
        ))}
      </fieldset>
      <p className="mt-2 text-label text-ink-muted">트렌드 템플릿은 위원회의 추세 의견에 항상 쓰입니다. 하루에 심의하는 후보는 점수 순으로 최대 {view.engine.max_candidates}개입니다.</p>
    </Panel>
  );
}

/** ETF 추세 분산: 계좌에서 ETF에 쓸 몫과 이번 달 순위. */
function EtfPanel({ view }: { view: SettingsView }) {
  const { save, busy } = useSaveEngine();
  const now = String(Math.round(view.engine.etf_share * 100));
  const [share, setShare] = useState(now);
  useEffect(() => setShare(now), [now]);
  const value = Number(share);
  const valid = share !== "" && value <= 100;
  const etf = view.etf;

  return (
    <Panel title="ETF 추세 분산">
      <div className="grid gap-x-8 gap-y-4 xl:grid-cols-[minmax(0,22rem)_minmax(0,1fr)]">
        <div>
          <ul className="list-disc space-y-1 pl-5 text-body-sm text-ink-secondary">
            <li>계좌를 두 몫으로 나눕니다. ETF 몫은 이 규칙이, 나머지는 위의 진입 기법이 씁니다.</li>
            <li>오르는 ETF만 평균 수익(1·3·6·12개월)이 높은 순서로 네 개까지, 같은 금액씩 듭니다. 오르는 것이 없으면 그 자리는 현금으로 둡니다.</li>
            <li>한 달에 한 번, 마지막 거래일 종가로 다시 고릅니다.</li>
          </ul>
          <form
            className="mt-4 flex flex-wrap items-end gap-2"
            onSubmit={(event: FormEvent) => {
              event.preventDefault();
              void save({ etf_share: value / 100 }, `ETF 몫을 ${value}%로 바꿨습니다`);
            }}
          >
            <Field label="ETF 몫(%)" hint={`0이면 쓰지 않습니다 · 지금 ${now}%`} error={valid ? null : "0에서 100 사이로 넣으세요"} className="min-w-0 flex-1">
              {(p) => <TextInput {...p} inputMode="numeric" value={share} onChange={(e) => setShare(e.target.value.replace(/\D/g, "").slice(0, 3))} className="num" />}
            </Field>
            <Button type="submit" busy={busy} disabled={!valid || share === now} className="mb-5">
              몫 저장
            </Button>
          </form>
          {/* 근거: docs/research/13-long-history-and-etf-trend.md. 앱과 같은 엔진으로 100만 원 계좌를 11년 이어서 돌린 값 */}
          <div className="num mt-3 text-label text-ink-muted">
            <p>ETF 몫별 2016~2026년 검증(100만 원, 비용·세금 포함)</p>
            <ul className="my-1 list-disc pl-5">
              <li>0%: 연 0.6%, 최대 낙폭 −30%</li>
              <li>70%: 연 9.5%, 최대 낙폭 −15%</li>
              <li>100%: 연 12.1%, 최대 낙폭 −21%</li>
            </ul>
            <p>0%와 100%는 낙폭이 −20%를 넘은 때가 있습니다. 앱은 그때 엔진을 세우는데, 이 숫자는 세우지 않고 이어 간 계산입니다.</p>
            <p className="mt-1">앞으로도 같다는 뜻은 아닙니다.</p>
          </div>
        </div>
        {etf ? (
          <div className="min-w-0">
            <div className="overflow-x-auto">
              <table className="w-full">
                <caption className="sr-only">ETF 순위. 검은 돌은 이번 달에 드는 것, 흰 돌은 들지 않는 것</caption>
                <thead>
                  <tr>
                    <th scope="col" className={TH}>
                      순위
                    </th>
                    <th scope="col" className={TH}>
                      ETF
                    </th>
                    <th scope="col" className={cx(THR, "hidden sm:table-cell")}>
                      200일 평균 대비
                    </th>
                    <th scope="col" className={THR}>
                      평균 수익
                    </th>
                    <th scope="col" className={THR}>
                      보유
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {etf.rows.map((r) => (
                    <tr key={r.code}>
                      <td className={TD}>
                        <span className="flex items-center gap-2">
                          <Stone kind={r.rank ? "black" : "white"} n={r.rank ?? undefined} size="sm" />
                          <span className={r.rank ? "sr-only" : "text-label text-ink-muted"}>{r.rank ? `${r.rank}위` : "쉼"}</span>
                        </span>
                      </td>
                      <td className={TD}>
                        <Link to={`/stocks/${r.code}`} className="font-semibold text-ink no-underline hover:underline sm:whitespace-nowrap">
                          {r.name}
                        </Link>
                        <span className="block text-label whitespace-nowrap text-ink-muted">{r.asset}</span>
                      </td>
                      <td className={cx(TDR, "hidden sm:table-cell")}>{pct(r.above, 1)}</td>
                      <td className={TDR}>{pct(r.momentum, 1)}</td>
                      <td className={TDR}>{r.held > 0 ? `${num(r.held)}주` : "–"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="num mt-2 text-label text-ink-muted">
              {dayLabel(etf.picked_on)} 종가로 고른 목록입니다. 다음에 고르는 날은 {dayLabel(etf.next_pick)}입니다.
            </p>
          </div>
        ) : (
          <Empty title="ETF 일봉이 아직 없습니다">다음에 일봉을 갱신할 때 받아옵니다. 그때까지 ETF 몫은 쓰지 않습니다.</Empty>
        )}
      </div>
    </Panel>
  );
}

function SimulationPanel({ view }: { view: SettingsView }) {
  const status = useStatus().data;
  const [typed, setDays] = useState<string | null>(null);
  const days = typed ?? String(Math.max(1, Math.min(250, status?.behind_days ?? 1))); // 손대지 않으면 밀린 날 전부
  const [autoApprove, setAutoApprove] = useState(false);
  const [busy, setBusy] = useState<"one" | "many" | null>(null);
  const [results, setResults] = useState<DayResult[]>([]);
  const [resetOpen, setResetOpen] = useState(false);
  const dayCount = Math.max(1, Math.min(250, Number(days) || 1));
  const pendingNow = status?.pending_approvals ?? 0;

  const advance = async (count: number, auto: boolean, mode: "one" | "many") => {
    setBusy(mode);
    try {
      const out = await api.post<{ days: DayResult[] }>("/api/engine/advance", { days: count, auto_approve: auto });
      setResults(out.days);
      const last = out.days[out.days.length - 1];
      toast.success(out.days.length === 1 ? `${dayLabel(last.day)}을 처리했습니다` : `${out.days.length}거래일을 처리했습니다(${dayLabel(last.day)}까지)`);
    } catch (e) {
      notifyError(e);
    } finally {
      setBusy(null);
      refreshAll();
    }
  };

  return (
    <Panel
      title="시뮬레이션 진행"
      actions={
        <Button size="sm" icon={<RotateCcw aria-hidden className="size-4" />} onClick={() => setResetOpen(true)} disabled={busy !== null}>
          처음부터 다시
        </Button>
      }
    >
      <p className="text-body-sm text-ink-secondary">
        과거 일봉으로 하루씩 진행합니다. 그날 종가로 판단하고 다음 거래일에 주문하므로, 미래의 가격은 판단에 쓰이지 않습니다. 수수료·세금·체결 오차도 뺍니다.
      </p>
      <p className="num mt-2 text-body-sm text-ink">
        {status?.sim_day ? <>지금까지 {dayLabel(status.sim_day)}까지 처리했습니다.</> : <>아직 시작하지 않았습니다{view.sim_start ? ` (시작일 ${dayDots(view.sim_start)})` : ""}.</>}
        {status && status.behind_days > 0 ? (
          <>
            {" "}
            일봉이 있는 거래일이 {num(status.behind_days)}일 더 남았습니다. {status.following ? "엔진이 저절로 이어서 처리합니다." : "저절로 넘어가지 않으니 아래에서 처리하세요."}
          </>
        ) : status?.sim_day ? (
          <> 최신 일봉까지 모두 처리했습니다. 다음 거래일은 장이 끝난 뒤 엔진이 저절로 처리합니다.</>
        ) : null}
      </p>
      {status && status.state !== "running" && (
        <div className="mt-3">
          <Notice tone="warning">엔진이 {status.state_label} 상태라 새 매수 계획은 만들지 않습니다. 위쪽에서 엔진을 켠 뒤 진행하세요.</Notice>
        </div>
      )}

      {/* 두 방법을 패널 안의 상자로 다시 감싸지 않고, 구분선 하나로 나눈다(카드 안 카드 없음) */}
      <div className="mt-4 grid gap-4 border-t border-divider pt-4 lg:grid-cols-2 lg:gap-6">
        <div>
          <h3 className="text-body-sm font-bold text-ink">하루씩</h3>
          <p className="mt-1 text-body-sm text-ink-secondary">다음 거래일 하루를 처리합니다. 승인하지 않은 계획은 이때 사라집니다. 사고 싶은 계획은 위에서 먼저 승인하세요.</p>
          {/* 이 화면의 primary는 승인 카드의 승인 단추다. 시뮬레이션 진행은 보조 행동으로 둔다. */}
          <Button className="mt-3" busy={busy === "one"} disabled={busy !== null} icon={<StepForward aria-hidden className="size-4" />} onClick={() => void advance(1, false, "one")}>
            다음 거래일 처리
          </Button>
        </div>
        <form
          className="border-t border-divider pt-4 lg:border-t-0 lg:border-l lg:pt-0 lg:pl-6"
          onSubmit={(event) => {
            event.preventDefault();
            void advance(dayCount, autoApprove, "many");
          }}
        >
          <h3 className="text-body-sm font-bold text-ink">여러 날 이어서</h3>
          <div className="mt-2 flex flex-wrap items-end gap-3">
            <Field label="거래일 수" hint="1~250" className="w-28">
              {(p) => <TextInput {...p} inputMode="numeric" value={days} onChange={(e) => setDays(e.target.value.replace(/\D/g, "").slice(0, 3))} className="num" />}
            </Field>
            <Button type="submit" busy={busy === "many"} disabled={busy !== null} icon={<FastForward aria-hidden className="size-4" />} className="mb-5">
              {dayCount}거래일 이어서 처리
            </Button>
          </div>
          <Check checked={autoApprove} onChange={(e) => setAutoApprove(e.target.checked)} label="승인 대기 계획을 자동으로 승인" hint="지난 구간을 한 번에 돌려 볼 때 켭니다. 끄면 승인하지 않은 계획은 사라집니다." />
          {/* 위쪽에 아직 보지 않은 승인 카드가 있으면, 이어서 처리가 그 카드까지 승인한다는 것을 단추 옆에 바로 적는다 */}
          {autoApprove && pendingNow > 0 && (
            <p className="num text-label text-ink-secondary">
              지금 승인을 기다리는 {pendingNow}건도 자동으로 승인됩니다. 직접 보고 고르려면 위의 카드에서 먼저 결정하세요.
            </p>
          )}
        </form>
      </div>

      {busy !== null && (
        <p role="status" className="num mt-3 text-body-sm text-ink-secondary">
          {status?.busy || "처리하고 있습니다"}. AI 위원회를 쓰면 하루에 수십 초가 걸릴 수 있습니다.
        </p>
      )}

      {results.length > 0 && (
        <div className="mt-4 max-h-80 overflow-auto rounded-md border border-divider">
          <table className="w-full">
            <caption className="sr-only">방금 처리한 거래일별 결과</caption>
            <thead>
              <tr>
                <th scope="col" className={TH}>
                  거래일
                </th>
                <th scope="col" className={TH}>
                  시장 국면
                </th>
                <th scope="col" className={THR}>
                  후보
                </th>
                <th scope="col" className={THR}>
                  매수 결정
                </th>
                <th scope="col" className={THR}>
                  매도 결정
                </th>
                <th scope="col" className={THR}>
                  체결
                </th>
                <th scope="col" className={THR}>
                  평가 금액
                </th>
              </tr>
            </thead>
            <tbody>
              {[...results].reverse().map((r) => (
                <tr key={r.day}>
                  <td className={cx(TD, "num")}>
                    <Link to={`/committee?day=${r.day}`} className="text-ink no-underline hover:underline" aria-label={`${dayDots(r.day)} 심의 보기`}>
                      {dayDots(r.day)}
                    </Link>
                    {r.halted && <span className="ml-2 font-semibold text-danger">엔진 정지</span>}
                  </td>
                  <td className={TD}>{r.regime ?? ""}</td>
                  <td className={TDR}>{r.candidates ?? 0}</td>
                  <td className={TDR}>{r.buys ?? 0}</td>
                  <td className={TDR}>{r.sells ?? 0}</td>
                  <td className={TDR}>{r.fills}</td>
                  <td className={TDR}>{won(r.equity)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="border-t border-divider px-3 py-2 text-label text-ink-muted">
            거래일을 누르면 그날 심의를 봅니다. 체결은 <Link to="/portfolio?tab=ledger">포트폴리오 장부</Link>에 적혀 있습니다.
          </p>
        </div>
      )}
      <ResetDialog open={resetOpen} onOpenChange={setResetOpen} view={view} onDone={() => setResults([])} />
    </Panel>
  );
}

function ResetDialog({ open, onOpenChange, view, onDone }: { open: boolean; onOpenChange: (open: boolean) => void; view: SettingsView; onDone: () => void }) {
  const [start, setStart] = useState(view.sim_start ?? "");
  const [cash, setCash] = useState(String(view.engine.sim_initial_cash));
  const [busy, setBusy] = useState(false);
  const cashValue = Number(cash.replace(/\D/g, ""));

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      await api.post("/api/settings/sim-reset", { start: start || null, initial_cash: cashValue });
      toast.success("시뮬레이션을 처음으로 되돌렸습니다. 엔진은 정지 상태입니다");
      onDone();
      onOpenChange(false);
    } catch (e) {
      notifyError(e);
    } finally {
      setBusy(false);
      refreshAll();
    }
  };

  return (
    <Modal
      open={open}
      onOpenChange={onOpenChange}
      title="시뮬레이션 처음부터 다시"
      description="시뮬레이션의 보유 종목·주문 계획·체결 내역·위원회 기록·자산 추이를 지우고 시작 자금으로 돌아갑니다. 지운 기록은 되살릴 수 없습니다. 장부에는 지난 실행의 줄이 그대로 남고, 백테스트 결과와 설정도 그대로 둡니다."
    >
      <form onSubmit={submit} className="space-y-4">
        <Field label="시작일" hint={`비워 두면 가장 최근 거래일부터 시작합니다${view.data.day ? ` · 일봉은 ${dayDots(view.data.day)}까지 있습니다` : ""}`}>
          {(p) => <TextInput {...p} type="date" value={start} max={view.data.day ?? undefined} onChange={(e) => setStart(e.target.value)} className="num" />}
        </Field>
        <Field label="시작 자금(원)" hint="10만 원 이상" error={cashValue < MIN_CASH ? "10만 원 이상이어야 합니다" : null}>
          {(p) => <TextInput {...p} inputMode="numeric" value={num(cashValue)} onChange={(e) => setCash(e.target.value)} className="num" />}
        </Field>
        <div className="flex justify-end gap-2">
          <Button onClick={() => onOpenChange(false)} disabled={busy}>
            취소
          </Button>
          <Button type="submit" variant="danger" busy={busy} disabled={cashValue < MIN_CASH}>
            기록을 지우고 다시 시작
          </Button>
        </div>
      </form>
    </Modal>
  );
}
