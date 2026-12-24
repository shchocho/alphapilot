/** 서버 상태 조회(React Query)와 실시간 알림(SSE). */

import { notifyManager, QueryClient, useQuery, type Query } from "@tanstack/react-query";
import { useEffect, useState, useSyncExternalStore } from "react";
import { toast } from "sonner";
import { useElevated } from "@/lib/stepup";
import { api, ApiError, DEMO, errorMessage } from "./api";
import type {
  EngineSettings,
  Account,
  BrokerKeySources,
  AdminUsersView, AuthState, BacktestResult, DepositsView, BacktestRun, Committee, Dashboard, DecisionDetail, IntentCard, Portfolio, Screener, SettingsView,
  Status, StockDetail,
} from "./types";

const RETRY_MS = 20_000;

/** 새로 받기에 실패해서 전에 받은 값을 보여 주는 중인지. */
export const showsOldData = (query: Pick<Query, "state">): boolean => query.state.status === "error" && query.state.data !== undefined;

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      // 옛 값을 보여 주는 동안에는 새 값을 받을 때까지 다시 묻는다. 그러지 않으면 창을 다시 누를 때까지 옛 값이 남는다.
      refetchInterval: (query) => (showsOldData(query) ? RETRY_MS : false),
      // 4xx는 다시 시도해도 같은 답이므로 재시도하지 않는다.
      retry: (count, error) => (error instanceof ApiError && error.status >= 400 && error.status < 500 ? false : count < 2),
    },
  },
});

export const useAuthState = () => useQuery({ queryKey: ["auth"], queryFn: () => api.get<AuthState>("/api/auth/state"), staleTime: 0 });

const staleQuery = (query: Query): boolean => query.isActive() && showsOldData(query);
const watchCache = (onChange: () => void) => queryClient.getQueryCache().subscribe(notifyManager.batchCalls(onChange));

/** 지금 화면이 쓰는 값 가운데 새로 받지 못한 것이 있는지. 화면은 옛 값을 그대로 두므로 앱 틀이 따로 알린다. */
export const useStaleData = () => useSyncExternalStore(watchCache, () => queryClient.getQueryCache().getAll().some(staleQuery));
export const retryStale = () => void queryClient.refetchQueries({ predicate: staleQuery });

// networkMode: 기기가 인터넷에서 끊겨도 묻기를 멈추지 않는다. 멈추면 실패로 치지 않아 '연결 끊김'이 뜨지 않는다.
export const useStatus = (enabled = true) =>
  useQuery({ queryKey: ["status"], queryFn: () => api.get<Status>("/api/status"), refetchInterval: RETRY_MS, networkMode: "always", refetchOnReconnect: true, enabled });

export const useDashboard = () => useQuery({ queryKey: ["dashboard"], queryFn: () => api.get<Dashboard>("/api/dashboard") });

export const useScreener = (technique: string | null) =>
  useQuery({
    queryKey: ["screener", technique],
    queryFn: () => api.get<Screener>(`/api/screener${technique ? `?technique=${encodeURIComponent(technique)}` : ""}`),
    placeholderData: (prev) => prev,
  });

export const useStock = (code: string) =>
  useQuery({ queryKey: ["stock", code], queryFn: () => api.get<StockDetail>(`/api/stocks/${code}`), enabled: /^\d{6}$/.test(code) });

export const useStockSearch = (q: string) =>
  useQuery({
    queryKey: ["stock-search", q],
    queryFn: () => api.get<{ results: { code: string; name: string; market: string; sector: string }[] }>(`/api/stocks/search?q=${encodeURIComponent(q)}`),
    enabled: q.trim().length > 0,
    staleTime: 60_000,
  });

export const useCommittee = (day: string | null) =>
  useQuery({
    queryKey: ["committee", day],
    queryFn: () => api.get<Committee>(`/api/committee${day ? `?day=${day}` : ""}`),
    placeholderData: (prev) => prev,
  });

export const useDecision = (id: string | undefined) =>
  useQuery({ queryKey: ["decision", id], queryFn: () => api.get<DecisionDetail>(`/api/committee/${id}`), enabled: Boolean(id) });

export const usePending = () =>
  useQuery({ queryKey: ["pending"], queryFn: () => api.get<{ cards: IntentCard[] }>("/api/intents/pending") });

export const usePortfolio = () => useQuery({ queryKey: ["portfolio"], queryFn: () => api.get<Portfolio>("/api/portfolio") });

export const useSettings = () => useQuery({ queryKey: ["settings"], queryFn: () => api.get<SettingsView>("/api/settings") });

export const useBacktests = () =>
  useQuery({ queryKey: ["backtests"], queryFn: () => api.get<{ runs: BacktestRun[] }>("/api/backtests") });

export const useBacktest = (id: string | null) =>
  useQuery({ queryKey: ["backtest", id], queryFn: () => api.get<BacktestResult>(`/api/backtests/${id}`), enabled: Boolean(id), staleTime: Infinity });

export interface SessionsView {
  sessions: { created_at: string; last_seen: string; ip: string; user_agent: string }[];
  audit: { ts: string; actor: string; action: string; detail: Record<string, unknown>; ip: string }[];
}
export const useAccount = () => useQuery({ queryKey: ["account"], queryFn: () => api.get<Account>("/api/auth/account") });

export const useDeposits = () => useQuery({ queryKey: ["deposits"], queryFn: () => api.get<DepositsView>("/api/account/deposits") });
export const useBrokerKeys = () => useQuery({ queryKey: ["broker-keys"], queryFn: () => api.get<BrokerKeySources>("/api/settings/broker/keys") });

export const useAdminUsers = (enabled: boolean) =>
  useQuery({ queryKey: ["admin-users"], queryFn: () => api.get<AdminUsersView>("/api/admin/users"), enabled });
export const useSessions = () => useQuery({ queryKey: ["sessions"], queryFn: () => api.get<SessionsView>("/api/auth/sessions") });

/** 계좌·장부에 영향을 주는 동작 뒤에 관련 화면을 모두 새로 읽는다. */
export function refreshAll(): void {
  for (const key of ["status", "dashboard", "pending", "portfolio", "committee", "decision", "stock", "settings", "screener", "deposits"]) {
    void queryClient.invalidateQueries({ queryKey: [key] });
  }
}

/** 오류를 알림으로 보여준다. 사용자가 직접 취소한 경우는 조용히 넘어간다. */
export function notifyError(error: unknown): void {
  if (error instanceof ApiError && error.code === "cancelled") return;
  toast.error(errorMessage(error), { duration: Infinity, closeButton: true }); // 읽기 전에 사라지지 않게 직접 닫는다
}

/** 서버가 보내는 실시간 알림. 상태는 바로, 장부 변화는 잠깐 모아서 다시 읽는다. */
export function useLiveEvents(enabled: boolean): void {
  useEffect(() => {
    if (!enabled || DEMO || typeof EventSource === "undefined") return;
    let source: EventSource;
    let timer: number | undefined;
    let retry: number | undefined;
    let opened = false;
    const onMessage = (event: MessageEvent<string>) => {
      let kind = "";
      try {
        kind = (JSON.parse(event.data) as { kind?: string }).kind ?? "";
      } catch {
        return;
      }
      void queryClient.invalidateQueries({ queryKey: ["status"] });
      if (kind === "sleeves") void queryClient.invalidateQueries({ queryKey: ["sleeves"] });
      if (kind === "ledger" && timer === undefined) {
        timer = window.setTimeout(() => {
          timer = undefined;
          for (const key of ["dashboard", "pending", "portfolio", "committee"]) void queryClient.invalidateQueries({ queryKey: [key] });
        }, 1200);
      }
    };
    const connect = () => {
      source = new EventSource("/api/events");
      source.onmessage = onMessage;
      source.onopen = () => {
        if (opened) refreshAll(); // 끊긴 사이의 알림은 다시 오지 않는다
        opened = true;
      };
      source.onerror = () => {
        // 서버가 다시 시작하는 동안 오류 응답을 받으면 브라우저가 재연결을 그만둔다
        if (source.readyState === EventSource.CLOSED) retry = window.setTimeout(connect, RETRY_MS);
      };
    };
    connect();
    return () => {
      source.close();
      window.clearTimeout(retry);
      window.clearTimeout(timer);
    };
  }, [enabled]);
}

/** 엔진 설정 한 묶음을 저장한다. 위험해지는 변경이면 서버가 재인증을 요구하고, 그때 코드 입력 창이 뜬다. 성공하면 true. */
export function useSaveEngine() {
  const elevated = useElevated();
  const [busy, setBusy] = useState(false);
  const save = async (patch: Partial<EngineSettings>, done: string) => {
    setBusy(true);
    try {
      await elevated(() => api.put("/api/settings/engine", patch));
      toast.success(done);
      refreshAll();
      return true;
    } catch (e) {
      notifyError(e);
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { save, busy };
}
