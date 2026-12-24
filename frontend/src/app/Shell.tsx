/** 앱 틀: 돌 검정 메뉴 레일(넓은 화면)·하단 탭(좁은 화면), 상단 상태 띠, 엔진 켜기·멈추기. */

import * as RD from "@radix-ui/react-dialog";
import * as Menu from "@radix-ui/react-dropdown-menu";
import { Bot, ChevronDown, Ellipsis, FlaskConical, Gavel, LayoutDashboard, LogOut, Monitor, Moon, Pause, Play, Settings, Square, Sun, Telescope, TriangleAlert, Users, Wallet, type LucideIcon } from "lucide-react";
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import { toast } from "sonner";
import { Badge, Button, cx, ErrorState, Field, Modal, Notice, Spinner, Stone, TextInput, type Tone } from "@/components/ui";
import { api, ApiError, errorMessage } from "@/lib/api";
import { dayLabel, duration, num, pct, sentence } from "@/lib/format";
import { REGIME_CLOSED } from "@/lib/labels";
import { notifyError, refreshAll, retryStale, useLiveEvents, useStaleData, useStatus } from "@/lib/queries";
import { useElevated } from "@/lib/stepup";
import { useTheme, type ThemeChoice } from "@/lib/theme";
import type { Status } from "@/lib/types";
import { useAuth } from "./AuthGate";

interface NavItem {
  to: string;
  label: string;
  short: string;
  icon: LucideIcon;
}

const NAV: NavItem[] = [
  { to: "/", label: "관제", short: "관제", icon: LayoutDashboard },
  { to: "/discover", label: "종목 발굴", short: "발굴", icon: Telescope },
  { to: "/committee", label: "AI 위원회", short: "위원회", icon: Gavel },
  { to: "/auto", label: "자동매매", short: "자동매매", icon: Bot },
  { to: "/portfolio", label: "포트폴리오", short: "보유", icon: Wallet },
  { to: "/backtest", label: "백테스트", short: "백테스트", icon: FlaskConical },
  { to: "/settings", label: "설정", short: "설정", icon: Settings },
];
const TABS = ["/", "/discover", "/auto", "/portfolio"];
const ADMIN_NAV: NavItem = { to: "/admin", label: "회원 관리", short: "회원", icon: Users };

/** 관리자에게만 회원 관리를 설정 바로 위에 보인다. */
function useNav(): NavItem[] {
  const { user } = useAuth();
  return user?.role === "admin" ? [...NAV.slice(0, -1), ADMIN_NAV, NAV[NAV.length - 1]] : NAV;
}

const ROLE_LABEL = { admin: "관리자", viewer: "보기 전용" } as const;

const PHASE_LABEL: Record<Status["session"]["phase"], string> = {
  closed: "휴장",
  pre_open: "장 시작 전",
  regular: "장중",
  closing_auction: "종가 동시호가",
  after_close: "장 마감",
};

export function Shell({ children }: { children: ReactNode }) {
  const status = useStatus();
  const stale = useStaleData();
  useLiveEvents(true);
  const s = status.data;

  return (
    <div className="min-h-dvh bg-canvas">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-(--z-modal) focus:rounded-md focus:bg-surface-raised focus:px-3 focus:py-2 focus:text-body-sm focus:font-semibold">
        본문으로 건너뛰기
      </a>
      <Rail status={s} />
      <div className="lg:pl-50">
        <StatusBar status={s} offline={status.isError} />
        <main id="main" tabIndex={-1} className="mx-auto max-w-wide px-4 pt-4 pb-24 outline-none lg:px-6 lg:pb-10">
          {status.isError && (
            <div className="mb-4">
              <ErrorState
                message={
                  s
                    ? `서버와 연결이 끊겼습니다. 지금 보이는 값은 ${new Date(status.dataUpdatedAt).toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false })}에 받은 것입니다. 20초마다 다시 연결합니다.`
                    : "서버에 연결하지 못했습니다. 20초마다 다시 연결합니다."
                }
                onRetry={() => void status.refetch()}
              />
            </div>
          )}
          {stale && !status.isError && (
            <div className="mb-4">
              <Notice tone="warning" action={<Button size="sm" variant="outline" onClick={retryStale}>다시 받기</Button>}>
                이 화면의 값 일부를 새로 받지 못했습니다. 지금 보이는 값은 조금 전 것일 수 있습니다. 20초마다 다시 받습니다.
              </Notice>
            </div>
          )}
          {s && <GlobalNotices status={s} />}
          {children}
        </main>
      </div>
      <TabBar pending={s?.pending_approvals ?? 0} />
    </div>
  );
}

// ── 내비게이션(넓은 화면) ───────────────────────────────────────────────
// 돌 검정 200px 레일. 지금 있는 곳은 흰 알약(흰 돌 색)으로 표시한다. 레일 위에서는 포커스 링도 밝은 색으로 바꾼다.

function Rail({ status }: { status: Status | undefined }) {
  const { logout, user } = useAuth();
  const nav = useNav();
  return (
    <aside className="fixed inset-y-0 left-0 z-(--z-sticky) hidden w-50 flex-col bg-rail text-on-rail [--focus:var(--stone-white)] lg:flex">
      <div className="flex h-12 items-center gap-2 px-5">
        {/* 레일은 두 테마 모두 어두우므로 돌의 잉크·판 색을 레일 기준으로 바꿔 쓴다 */}
        <span aria-hidden className="flex [--ink:var(--stone-white)] [--surface:var(--rail)]">
          <Stone kind="black" size="xs" />
          <Stone kind="white" size="xs" className="-ml-1" />
        </span>
        <p className="text-h6 font-semibold text-stone-white">AlphaPilot</p>
      </div>
      <nav aria-label="주 메뉴" className="flex-1 space-y-1 p-3">
        {nav.map((item) => (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.to === "/"}
            className={({ isActive }) =>
              cx(
                "flex h-10 items-center gap-3 rounded-md px-3 text-body-sm no-underline transition-colors duration-(--duration-fast)",
                isActive ? "bg-stone-white font-semibold text-stone-white-ink" : "font-medium text-on-rail hover:bg-on-rail/15 hover:text-stone-white",
              )
            }
          >
            <item.icon aria-hidden className="size-5 shrink-0" />
            <span className="flex-1">{item.label}</span>
            {item.to === "/auto" && (status?.pending_approvals ?? 0) > 0 && (
              <span className="num grid h-5 min-w-5 place-items-center rounded-full bg-stone-white px-1 text-caption font-semibold text-stone-white-ink">
                <span aria-hidden>{status?.pending_approvals}</span>
                <span className="sr-only">승인 대기 {status?.pending_approvals}건</span>
              </span>
            )}
          </NavLink>
        ))}
      </nav>
      <div className="space-y-3 border-t border-on-rail/20 p-3">
        {status && (
          <p className="num px-3 text-caption text-on-rail">
            {status.broker.auth_error
              ? "키움이 앱키를 거부함"
              : status.env !== "sim"
                ? `키움 ${status.env_label} 환경`
                : status.broker.mock_keys || status.broker.live_keys
                  ? "키움 키 등록됨 · 지금은 가상 계좌"
                  : "증권사 연결 전 · 가상 계좌"}
            {status.data_day && (
              <>
                <br />
                일봉 {dayLabel(status.data_day)}까지 · {status.data_source === "naver" ? "네이버 금융" : status.data_source === "sample" ? "견본 데이터" : status.data_source === "kiwoom" ? "키움증권" : status.data_source}
                {status.quotes_at && (
                  <>
                    <br />
                    현재가 {dayLabel(status.quotes_at)} {status.quotes_at.slice(11, 16)} 기준
                  </>
                )}
              </>
            )}
          </p>
        )}
        <ThemeSwitch onRail />
        {user && (
          <p className="truncate px-3 text-caption text-on-rail">
            <span className="font-semibold text-stone-white">{user.username}</span> · {ROLE_LABEL[user.role]}
          </p>
        )}
        <button type="button" onClick={() => void logout()} className="flex h-10 w-full items-center gap-3 rounded-md px-3 text-body-sm font-medium text-on-rail transition-colors duration-(--duration-fast) hover:bg-on-rail/15 hover:text-stone-white">
          <LogOut aria-hidden className="size-5" />
          로그아웃
        </button>
      </div>
    </aside>
  );
}

function ThemeSwitch({ onRail = false }: { onRail?: boolean }) {
  const [theme, setTheme] = useTheme();
  const options: { value: ThemeChoice; label: string; icon: LucideIcon }[] = [
    { value: "system", label: "기기 설정", icon: Monitor },
    { value: "light", label: "밝게", icon: Sun },
    { value: "dark", label: "어둡게", icon: Moon },
  ];
  return (
    <div role="group" aria-label="화면 밝기" className="grid grid-cols-3 gap-1">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={theme === o.value}
          aria-label={o.label}
          title={o.label}
          onClick={() => setTheme(o.value)}
          className={cx(
            "tap grid h-8 place-items-center rounded-md border transition-colors duration-(--duration-fast)",
            onRail
              ? theme === o.value
                ? "border-stone-white bg-stone-white text-stone-white-ink"
                : "border-on-rail/30 text-on-rail hover:bg-on-rail/15 hover:text-stone-white"
              : theme === o.value
                ? "border-ink bg-secondary text-ink"
                : "border-divider text-ink-secondary hover:bg-secondary hover:text-ink",
          )}
        >
          <o.icon aria-hidden className="size-4" />
        </button>
      ))}
    </div>
  );
}

// ── 상태 띠 ─────────────────────────────────────────────────────────────

// 거래 환경 표시: 시뮬레이션은 잉크 배지, 모의투자는 외곽선, 실전은 경고색 + 아이콘
const MODE_TONE: Record<Status["env"], Tone> = { sim: "neutral", mock: "outline", live: "warning" };
// 엔진 상태도 기보의 돌로: 가동 중이면 검은 돌(두는 중), 일시정지·정지면 흰 돌(두지 않음)
const STATE_STONE: Record<Status["state"], "black" | "white"> = { running: "black", paused: "white", stopped: "white" };

function StatusBar({ status, offline }: { status: Status | undefined; offline: boolean }) {
  const { readOnly } = useAuth();
  const cut = (
    <span className="flex shrink-0 items-center gap-2 text-body-sm font-semibold text-ink">
      <TriangleAlert aria-hidden className="size-4 text-danger" />
      연결 끊김
    </span>
  );
  if (!status) {
    return (
      <div className="sticky top-0 z-(--z-sticky) flex h-12 items-center border-b border-divider bg-canvas px-4">
        {offline ? cut : <div className="skeleton h-5 w-56" />}
      </div>
    );
  }
  const used = Math.max(0, Math.min(1, status.risk.daily_used));
  return (
    <div className="sticky top-0 z-(--z-sticky) flex h-12 items-center gap-x-3 border-b border-divider bg-canvas px-4 text-body-sm lg:gap-x-4 lg:px-6 xl:gap-x-5">
      <Badge tone={MODE_TONE[status.env]} className="shrink-0 font-semibold">
        {status.env === "live" && <TriangleAlert aria-hidden className="size-4 text-warning" />}
        {status.env_label}
      </Badge>

      {/* 엔진 상태는 띠에서 가장 늦게 잘려야 한다. 짧은 상태 이름은 줄이지 않고, 길 수 있는 처리 중 문구만 말줄임한다. */}
      {offline ? (
        cut
      ) : (
        <span className={cx("flex items-center gap-2 font-semibold text-ink", status.busy ? "min-w-0" : "shrink-0")} aria-live="polite">
          {status.busy ? <Spinner className="shrink-0 text-ink-secondary" /> : <Stone kind={STATE_STONE[status.state]} size="xs" />}
          <span className="truncate" title={status.busy || undefined}>
            {status.busy || status.state_label}
          </span>
        </span>
      )}

      {/* 자리가 모자라면 기준일 글자가 먼저 말줄임된다(엔진 상태·한도·멈추기는 줄이지 않는다) */}
      <span className="num hidden min-w-0 truncate text-ink-secondary md:inline">
        {status.env === "sim" ? (
          status.sim_day ? (
            <>
              기준일 {dayLabel(status.sim_day)}
              {status.quotes_at && <> · 현재가 {status.quotes_at.slice(11, 16)}</>}
            </>
          ) : (
            <>아직 시작 전</>
          )
        ) : (
          <>
            {PHASE_LABEL[status.session.phase]}
            {status.session.seconds_to_close !== null && <> · 마감까지 {duration(status.session.seconds_to_close)}</>}
          </>
        )}
      </span>

      {status.regime && (
        // 형세: 검은 돌 = 신규 매수 열림, 흰 돌 = 막힘. 1400px 미만에서는 기준일을 자르지 않도록 숨기고 관제 제목 아래 줄이 대신한다
        <span className="num hidden shrink-0 items-center gap-2 text-ink-secondary min-[1400px]:flex">
          <Stone kind={status.regime.allow_new_buys ? "black" : "white"} size="xs" />
          <span>
            형세 {status.regime.label} <span className="font-semibold text-ink">{Math.round(status.regime.score)}</span> ·{" "}
            {status.regime.allow_new_buys ? <>신규 매수 열림 · 비중 상한 {pct(status.regime.exposure_cap, 0, false)}</> : REGIME_CLOSED}
          </span>
        </span>
      )}

      <span className="flex-1" />

      <span className="hidden shrink-0 items-center gap-2 text-ink-secondary lg:flex" title="손실이 한도에 닿으면 새로 사지 않습니다">
        {/* 1024~1279px(내비가 있는 좁은 넓이)에서는 줄인 이름으로 기준일 자리를 남긴다 */}
        <span className="xl:hidden">손실 한도</span>
        <span className="hidden xl:inline">오늘 손실 한도</span>
        {/* 트랙은 divider 색: 다크에서 sunken은 바탕보다 어두워 트랙이 사라진다 */}
        <span aria-hidden className="block h-1 w-16 overflow-hidden rounded-full bg-divider">
          <span className={cx("block h-full rounded-full", used >= 0.8 ? "bg-danger" : used >= 0.5 ? "bg-warning" : "bg-ink")} style={{ width: `${Math.max(used * 100, used > 0 ? 6 : 0)}%` }} />
        </span>
        <span className="num font-semibold text-ink">{pct(used, 0, false)} 사용</span>
      </span>

      {status.pending_approvals > 0 && (
        <Link to="/auto" className="num hidden h-8 shrink-0 items-center rounded-md border border-border bg-surface px-3 text-label font-semibold text-ink no-underline transition-colors duration-(--duration-fast) hover:text-accent sm:flex">
          승인 대기 {status.pending_approvals}건
        </Link>
      )}

      {readOnly ? (
        <span title="주문 승인·엔진·설정은 관리자만 바꿀 수 있습니다">
          <Badge tone="outline">보기 전용</Badge>
        </span>
      ) : (
        <EngineControl status={status} />
      )}
    </div>
  );
}

function EngineControl({ status }: { status: Status }) {
  const elevated = useElevated();
  const [busy, setBusy] = useState(false);
  const [liquidateOpen, setLiquidateOpen] = useState(false);
  const [stopOpen, setStopOpen] = useState(false);

  /** 실패하면 그 오류를 돌려준다. 단추는 알림으로, 대화상자는 창 안에 보인다. */
  const act = async (path: string, done: string, body: unknown = {}): Promise<unknown> => {
    setBusy(true);
    try {
      await elevated(() => api.post(path, body));
      toast.success(done);
      refreshAll();
      return null;
    } catch (e) {
      return e;
    } finally {
      setBusy(false);
    }
  };
  const tap = async (path: string, done: string) => {
    const error = await act(path, done);
    if (error) notifyError(error);
  };
  const stop = () => act("/api/engine/stop", status.open_plans > 0 ? `정지했습니다. 계획 ${num(status.open_plans)}건을 취소했습니다` : "정지했습니다");

  // 키보드로 옮겨 간 항목은 채움(1.2:1)만으로는 안 보여서 포커스 링을 함께 그린다. 마우스로 가리킬 때는 채움만.
  const item = "flex min-h-11 cursor-pointer flex-col justify-center rounded-md px-3 py-2 outline-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus focus-visible:outline-solid data-[highlighted]:bg-secondary";

  // 엔진 켜기·멈추기는 누르면 서로 자리를 바꾼다. 누른 단추가 사라질 때 포커스가 <body>로 빠지지 않게,
  // 이 묶음 안에 포커스가 있었으면 상태가 바뀐 뒤 남은 단추로 옮긴다.
  const box = useRef<HTMLDivElement>(null);
  const hadFocus = useRef(false);
  const openingDialog = useRef(false);
  // 처리 중(busy)에는 누른 단추가 비활성이 되어 포커스를 잃으므로, 처리가 끝났을 때도 한 번 더 본다(실패해 상태가 그대로인 경우 포함).
  useEffect(() => {
    if (busy) return;
    if (hadFocus.current && (document.activeElement === null || document.activeElement === document.body)) box.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus();
  }, [status.state, busy]);

  return (
    <div
      ref={box}
      className="flex shrink-0 items-center gap-2"
      onFocus={() => {
        hadFocus.current = true;
      }}
      onBlur={(event) => {
        // 사용자가 다른 곳으로 옮긴 경우만 잊는다. 메뉴는 포털에 그려지므로 메뉴로 가는 것도 이 묶음 안으로 본다.
        const from = event.target;
        const next = event.relatedTarget as Node | null;
        if (next) {
          if (!box.current?.contains(next) && !(next instanceof Element && next.closest("[role=menu], [role=dialog]"))) hadFocus.current = false;
        } else {
          // 빈 곳을 눌러 포커스가 풀린 경우(단추는 그대로 있다)는 잊고, 누른 단추가 사라지거나 처리 중이라 비활성이 되어 풀린 경우는 기억한다
          window.setTimeout(() => {
            if (from.isConnected && !(from instanceof HTMLButtonElement && from.disabled)) hadFocus.current = false;
          }, 0);
        }
      }}
    >
      {/* 상태 띠의 조작은 모든 화면에 붙어 있어 secondary로 둔다. 화면마다 primary는 그 화면의 행동(승인 등)에 남긴다. */}
      {status.state !== "running" && (
        <Button size="sm" busy={busy} icon={<Play aria-hidden className="size-4" />} onClick={() => void tap("/api/engine/start", "엔진을 켰습니다")}>
          {status.state === "paused" ? "다시 가동" : "엔진 켜기"}
        </Button>
      )}
      {status.state !== "stopped" && (
        <Menu.Root>
          <Menu.Trigger asChild>
            <Button size="sm" disabled={busy} icon={<Square aria-hidden className="size-4" />}>
              멈추기
              <ChevronDown aria-hidden className="size-4" />
            </Button>
          </Menu.Trigger>
          <Menu.Portal>
            <Menu.Content
              align="end"
              sideOffset={8}
              // 대화상자로 넘어갈 때는 메뉴가 포커스를 단추로 되가져가지 않는다(그러면 대화상자의 확인 칸이 포커스를 잃는다)
              onCloseAutoFocus={(event) => {
                if (openingDialog.current) {
                  event.preventDefault();
                  openingDialog.current = false;
                }
              }}
              className="z-(--z-dropdown) w-72 rounded-lg bg-surface-raised p-1 text-body-sm shadow-2 data-[state=open]:enter-fade"
            >
              {status.state === "running" && (
                <Menu.Item className={item} onSelect={() => void tap("/api/engine/pause", "일시정지했습니다. 새로 사지 않습니다")}>
                  <span className="flex items-center gap-2 font-semibold text-ink">
                    <Pause aria-hidden className="size-4" />
                    일시정지
                  </span>
                  <span className="text-label text-ink-muted">새로 사지 않습니다. 승인한 매수도 주문할 때가 되면 취소됩니다. 손절·익절은 계속 작동합니다.</span>
                </Menu.Item>
              )}
              <Menu.Item
                className={item}
                onSelect={() => {
                  if (status.open_plans === 0) {
                    void stop().then((error) => error && notifyError(error));
                    return;
                  }
                  openingDialog.current = true;
                  setStopOpen(true);
                }}
              >
                <span className="flex items-center gap-2 font-semibold text-ink">
                  <Square aria-hidden className="size-4" />
                  정지
                </span>
                <span className="text-label text-ink-muted">아직 안 나간 계획을 모두 취소합니다. 매도 계획도 취소됩니다. 손절·익절은 계속 작동합니다.</span>
              </Menu.Item>
              <Menu.Separator className="my-1 h-px bg-divider" />
              <Menu.Item
                className={item}
                onSelect={() => {
                  openingDialog.current = true;
                  setLiquidateOpen(true);
                }}
              >
                <span className="flex items-center gap-2 font-semibold text-danger">
                  <TriangleAlert aria-hidden className="size-4" />
                  전량 매도 후 정지
                </span>
                <span className="text-label text-ink-muted">보유 종목을 모두 팔고 정지합니다. 장중에는 바로 팝니다.</span>
              </Menu.Item>
            </Menu.Content>
          </Menu.Portal>
        </Menu.Root>
      )}
      <ConfirmDialog
        open={stopOpen}
        onOpenChange={setStopOpen}
        returnFocus={() => box.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")}
        title="엔진 정지"
        description={`아직 안 나간 계획 ${num(status.open_plans)}건을 모두 취소합니다. 매도 계획도 취소됩니다. 취소한 계획은 되살릴 수 없습니다. 손절·익절은 계속 작동합니다.`}
        action={`계획 ${num(status.open_plans)}건 취소하고 정지`}
        onConfirm={stop}
      />
      <ConfirmDialog
        open={liquidateOpen}
        onOpenChange={setLiquidateOpen}
        returnFocus={() => box.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")}
        title="전량 매도 후 정지"
        description={
          status.env === "sim"
            ? "보유한 종목을 모두 다음 거래일 시가에 팔고 엔진을 정지합니다. 누른 뒤에는 되돌릴 수 없습니다."
            : "보유한 종목을 모두 팔고 엔진을 정지합니다. 장중에 누르면 1분쯤 안에 시장가로 팝니다. 장이 끝난 뒤에는 다음 거래일 장이 열릴 때 팝니다. 누른 뒤에는 되돌릴 수 없습니다."
        }
        phrase="전량 매도"
        action="전량 매도하고 정지"
        onConfirm={(text) => act("/api/engine/liquidate", "전량 매도를 예약하고 정지했습니다", { confirm: text })}
      />
    </div>
  );
}

interface ConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  action: string;
  /** 있으면 이 문구를 그대로 입력해야 누를 수 있다 */
  phrase?: string;
  /** 실패하면 오류를 돌려준다. 그동안 창은 열려 있다 */
  onConfirm: (text: string) => Promise<unknown>;
  returnFocus: () => HTMLElement | null | undefined;
}

function ConfirmDialog({ open, onOpenChange, title, description, action, phrase, onConfirm, returnFocus }: ConfirmDialogProps) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const ready = !phrase || text.trim() === phrase;
  const change = (next: boolean) => {
    if (busy) return;
    if (!next) {
      setText("");
      setError("");
    }
    onOpenChange(next);
  };
  return (
    <Modal open={open} onOpenChange={change} title={title} returnFocus={returnFocus} description={description}>
      <form
        className="space-y-4"
        onSubmit={async (event) => {
          event.preventDefault();
          if (!ready) return;
          setBusy(true);
          setError("");
          const failed = await onConfirm(text.trim());
          setBusy(false);
          if (failed) {
            if (!(failed instanceof ApiError && failed.code === "cancelled")) setError(errorMessage(failed));
            return;
          }
          setText("");
          onOpenChange(false);
        }}
      >
        {phrase && <Field label={`확인하려면 '${phrase}'라고 입력하세요`}>{(p) => <TextInput {...p} value={text} onChange={(e) => setText(e.target.value)} autoComplete="off" data-autofocus />}</Field>}
        {error && <ErrorState message={error} />}
        <div className="flex flex-wrap justify-end gap-2">
          <Button onClick={() => change(false)} disabled={busy}>
            그대로 두기
          </Button>
          <Button type="submit" variant="danger" busy={busy} disabled={!ready}>
            {action}
          </Button>
        </div>
      </form>
    </Modal>
  );
}

// ── 전체 안내 ───────────────────────────────────────────────────────────

function GlobalNotices({ status }: { status: Status }) {
  const { readOnly } = useAuth();
  const elevated = useElevated();
  const [busy, setBusy] = useState(false);
  const run = async (path: string, done: string) => {
    setBusy(true);
    try {
      await elevated(() => api.post(path));
      toast.success(done);
      refreshAll();
    } catch (e) {
      notifyError(e);
    } finally {
      setBusy(false);
    }
  };
  const notices: ReactNode[] = [];
  if (status.last_error) {
    notices.push(
      <Notice key="error" tone="danger">
        <strong className="font-semibold">엔진에 문제가 생겼습니다.</strong> {sentence(status.last_error)} 고쳐지면 이 안내는 사라집니다. 언제 났는지는 <Link to="/portfolio?tab=ledger">장부</Link>의 '오류' 줄에 있습니다.
      </Notice>,
    );
  }
  if (status.broker.auth_error) {
    notices.push(
      <Notice key="broker" tone={status.env === "sim" ? "warning" : "danger"}>
        <strong className="font-semibold">키움이 앱키를 거부했습니다.</strong>{" "}
        {status.env === "sim"
          ? "시뮬레이션은 네이버 금융 일봉으로 계속합니다. 장중 현재가를 받지 못해 돌파 매수는 그날 일봉으로 판정합니다."
          : "주문을 내지 못하고 잔고와 현재가도 읽지 못합니다. 손절도 나가지 않으니 보유 종목은 키움 앱에서 직접 확인하세요."}{" "}
        키움에서 키를 다시 발급받아 <Link to="/settings">설정</Link>에 넣으세요.
      </Notice>,
    );
  } else if (status.env === "mock" && status.broker.live_keys && status.broker.quote_auth_error) {
    notices.push(
      <Notice key="quotes" tone="warning">
        <strong className="font-semibold">키움이 시세를 받는 실전 앱키를 거부했습니다.</strong> 주문과 잔고는 모의투자 키로 계속하고, 보유 종목의 손절도 그대로 나갑니다. 새로 살 종목의 현재가를 받지 못해 돌파 매수는 나가지 않습니다.{" "}
        <Link to="/settings">설정</Link>에서 실전 키를 고치거나 지우세요. 지우면 모의투자 키로 시세를 받습니다.
      </Notice>,
    );
  }
  if (status.resume_check_required) {
    notices.push(
      <Notice
        key="resume"
        tone="warning"
        action={
          !readOnly && (
            <Button size="sm" busy={busy} onClick={() => void run("/api/engine/confirm-resume", "확인했습니다. 설정한 자동화 단계로 돌아갑니다")}>
              확인하고 자동 주문 재개
            </Button>
          )
        }
      >
        {status.resume_reason?.kind === "mismatch" ? (
          <>
            <strong className="font-semibold">키움 잔고와 장부가 맞는지 확인이 필요합니다.</strong> {sentence(status.resume_reason.problems.join(" / "))} 키움 앱에서 보유 수량과 현금을 확인하세요. 확인할 때까지 새 계획은 승인을 기다립니다.
          </>
        ) : (
          <>
            <strong className="font-semibold">서버가 다시 시작됐습니다.</strong> 확인할 때까지 새 계획은 승인을 기다립니다. 이미 승인된 주문과 손절·청산 매도는 그대로 나갑니다. 모두 멈추려면 위쪽 '멈추기'에서 정지를 누르세요.
          </>
        )}
      </Notice>,
    );
  }
  if (!status.has_data) {
    notices.push(
      <Notice
        key="data"
        tone="warning"
        action={
          !readOnly && (
            <Button size="sm" busy={busy || Boolean(status.busy)} onClick={() => void run("/api/engine/refresh-data", "일봉을 갱신했습니다")}>
              일봉 받아오기
            </Button>
          )
        }
      >
        일봉 데이터가 아직 없습니다. 받아오면 종목 발굴과 시뮬레이션을 시작할 수 있습니다.
      </Notice>,
    );
  }
  if (status.decider !== "rules" && (!status.ai.configured || status.ai.spent_today_usd >= status.ai.budget_usd)) {
    const cause = status.ai.configured ? `오늘 AI 예산 $${status.ai.budget_usd}를 다 썼습니다.` : "서버에 AI 키가 없습니다.";
    notices.push(
      <Notice key="ai" tone="warning">
        <strong className="font-semibold">{cause}</strong>{" "}
        {status.decider === "ai" ? "AI가 판단할 매수는 보류합니다. 과매도 반등·하락 적립·ETF처럼 규칙으로만 사는 것은 그대로 삽니다." : "AI에게 묻지 않고 규칙대로 정합니다."}{" "}
        {status.ai.configured ? (
          <>
            예산은 <Link to="/settings">설정</Link>에서 바꿉니다.
          </>
        ) : (
          <>
            서버에 키를 넣거나 <Link to="/auto">자동매매</Link>에서 규칙 위원회로 바꾸세요.
          </>
        )}
      </Notice>,
    );
  }
  if (notices.length === 0) return null;
  return <div className="mb-4 space-y-2">{notices}</div>;
}

// ── 하단 탭(좁은 화면) ──────────────────────────────────────────────────

function TabBar({ pending }: { pending: number }) {
  const [open, setOpen] = useState(false);
  const location = useLocation();
  const { logout } = useAuth();
  const nav = useNav();
  const tabs = nav.filter((n) => TABS.includes(n.to));
  const more = nav.filter((n) => !TABS.includes(n.to));
  const moreActive = more.some((n) => location.pathname.startsWith(n.to));
  // 하단 탭은 화면 가장자리에 붙어 있어 링을 안쪽으로 그린다(바깥에 그리면 화면 밖으로 4px 나가 잘린다)
  const tab = "relative flex min-h-14 flex-1 flex-col items-center justify-center gap-1 text-caption transition-colors duration-(--duration-fast) focus-visible:-outline-offset-2";

  return (
    <>
      <nav aria-label="주 메뉴" className="fixed inset-x-0 bottom-0 z-(--z-sticky) flex border-t border-divider bg-canvas pb-[env(safe-area-inset-bottom)] lg:hidden">
        {tabs.map((item) => (
          <NavLink key={item.to} to={item.to} end={item.to === "/"} className={({ isActive }) => cx(tab, "no-underline", isActive ? "font-semibold text-ink" : "font-medium text-ink-muted")}>
            <item.icon aria-hidden className="size-5" />
            {item.short}
            {item.to === "/auto" && pending > 0 && (
              <span className="num absolute top-1 left-1/2 ml-2 grid h-5 min-w-5 place-items-center rounded-full bg-ink px-1 text-caption font-semibold text-surface">
                <span aria-hidden>{pending}</span>
                <span className="sr-only">승인 대기 {pending}건</span>
              </span>
            )}
          </NavLink>
        ))}
        <button type="button" onClick={() => setOpen(true)} aria-haspopup="dialog" className={cx(tab, moreActive ? "font-semibold text-ink" : "font-medium text-ink-muted")}>
          <Ellipsis aria-hidden className="size-5" />
          더보기
        </button>
      </nav>
      <RD.Root open={open} onOpenChange={setOpen}>
        <RD.Portal>
          <RD.Overlay className="fixed inset-0 z-(--z-overlay) bg-scrim data-[state=open]:enter-fade" />
          <RD.Content className="fixed inset-x-0 bottom-0 z-(--z-modal) rounded-t-xl bg-surface-raised p-3 pb-[calc(env(safe-area-inset-bottom)+var(--space-3))] shadow-3 data-[state=open]:enter-sheet">
            <RD.Title className="px-2 pb-2 text-body-sm font-semibold text-ink-secondary">더보기</RD.Title>
            <RD.Description className="sr-only">나머지 화면과 화면 밝기, 로그아웃</RD.Description>
            {more.map((item) => (
              <NavLink key={item.to} to={item.to} onClick={() => setOpen(false)} className={({ isActive }) => cx("flex h-12 items-center gap-3 rounded-md px-3 text-body-sm no-underline", isActive ? "bg-secondary font-semibold text-ink" : "font-medium text-ink")}>
                <item.icon aria-hidden className="size-5 text-ink-secondary" />
                {item.label}
              </NavLink>
            ))}
            <div className="mt-2 border-t border-divider px-1 pt-3">
              <ThemeSwitch />
              <button type="button" onClick={() => void logout()} className="mt-2 flex h-12 w-full items-center gap-3 rounded-md px-3 text-body-sm font-medium text-ink">
                <LogOut aria-hidden className="size-5 text-ink-secondary" />
                로그아웃
              </button>
            </div>
          </RD.Content>
        </RD.Portal>
      </RD.Root>
    </>
  );
}
