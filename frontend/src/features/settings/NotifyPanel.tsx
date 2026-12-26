/** 설정 › 카카오톡 알림: 받을 사람을 연결하고 끊는다. 공개 데모 빌드에서는 NotifyPanel.demo.tsx가 대신 묶인다(vite.config.ts). */

import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { useAuth } from "@/app/AuthGate";
import { Button, ErrorState, Panel, SkeletonRows } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { notifyError, queryClient } from "@/lib/queries";
import { useElevated } from "@/lib/stepup";

interface NotifyView {
  configured: boolean;
  linked_at: string | null;
  sent_at: string | null;
  redirect_uri: string;
}

// 카카오 화면에서 돌아올 때 서버가 주소에 붙여 주는 결과(KakaoNotifier.finish)
const FAILED: Record<string, string> = {
  denied: "카카오 화면에서 취소해 연결하지 않았습니다",
  consent: "'카카오톡 메시지 전송'에 동의하지 않아 연결하지 않았습니다. 다시 연결하면서 동의하세요",
  failed: "연결하지 못했습니다. 카카오에 등록한 리다이렉트 URI와 서버의 키를 확인하고 다시 해 보세요",
};

const when = (iso: string) => iso.slice(0, 16).replace("T", " ");

export function NotifyPanel() {
  const { readOnly } = useAuth();
  const elevated = useElevated();
  const notify = useQuery({ queryKey: ["notify"], queryFn: () => api.get<NotifyView>("/api/notify") });
  const [params, setParams] = useSearchParams();
  const [busy, setBusy] = useState(false);
  const result = params.get("notify");

  useEffect(() => {
    if (!result) return;
    if (result === "linked") toast.success("연결했습니다. 카카오톡에 첫 메시지를 보냈습니다", { id: "notify" });
    else toast.error(FAILED[result] ?? FAILED.failed, { id: "notify", duration: 10_000 });
    setParams({}, { replace: true });
  }, [result, setParams]);

  const run = async (work: () => Promise<void>) => {
    setBusy(true);
    try {
      await work();
    } catch (e) {
      notifyError(e);
    } finally {
      setBusy(false);
    }
  };
  const connect = () =>
    run(async () => {
      const { url } = await elevated(() => api.post<{ url: string }>("/api/notify/link"));
      window.location.assign(url);
    });
  const disconnect = () =>
    run(async () => {
      await api.delete("/api/notify");
      toast.success("알림을 끊었습니다");
      await queryClient.invalidateQueries({ queryKey: ["notify"] });
    });

  return (
    <Panel title="카카오톡 알림">
      {notify.isPending ? (
        <SkeletonRows rows={2} label="알림 연결을 불러오는 중" />
      ) : notify.isError ? (
        <ErrorState message={errorMessage(notify.error)} onRetry={() => void notify.refetch()} />
      ) : (
        <div className="space-y-3">
          <p className="max-w-reading text-body-sm text-ink-secondary">체결, 승인 대기, 손실 차단, 오류가 생기면 연결한 사람의 카카오톡으로 알립니다. 종목 이름과 금액이 카카오를 거쳐 갑니다.</p>
          {notify.data.linked_at ? (
            <>
              <p className="num text-body-sm text-ink">
                <span className="whitespace-nowrap">연결한 때 {when(notify.data.linked_at)}</span>
                {notify.data.sent_at && (
                  <>
                    {" · "}
                    <span className="whitespace-nowrap">마지막으로 보낸 때 {when(notify.data.sent_at)}</span>
                  </>
                )}
              </p>
              {!readOnly && (
                <Button size="sm" busy={busy} onClick={() => void disconnect()}>
                  알림 끊기
                </Button>
              )}
            </>
          ) : (
            <>
              <p className="text-body-sm text-ink">
                {notify.data.configured ? "아직 연결하지 않았습니다. 연결하기 전에 아래 주소를 카카오 앱의 리다이렉트 URI에 등록하세요." : "서버에 카카오 앱 키가 없습니다. docs/kakao-setup.md 순서대로 앱을 만들어 키를 서버의 .env에 넣고, 아래 주소를 카카오 앱의 리다이렉트 URI에 등록하세요."}
              </p>
              <p className="num text-body-sm break-all text-ink select-all">{notify.data.redirect_uri}</p>
              {notify.data.configured && !readOnly && (
                <Button size="sm" variant="primary" busy={busy} onClick={() => void connect()}>
                  카카오톡 연결
                </Button>
              )}
            </>
          )}
          {readOnly && <p className="text-label text-ink-muted">연결은 관리자만 바꿀 수 있습니다.</p>}
        </div>
      )}
    </Panel>
  );
}
