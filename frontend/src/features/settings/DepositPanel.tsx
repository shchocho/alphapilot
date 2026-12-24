/** 설정 › 입출금 기록: 계좌에 더 넣거나 뺀 돈을 장부에 적는다. 공개 데모 빌드에서는 DepositPanel.demo.tsx가 대신 묶인다(vite.config.ts). */

import { useState, type FormEvent } from "react";
import { toast } from "sonner";
import { useAuth } from "@/app/AuthGate";
import { Button, ErrorState, Field, Panel, Select, SkeletonRows, TD, TDR, TextInput, TH, THR } from "@/components/ui";
import { api, errorMessage } from "@/lib/api";
import { won } from "@/lib/format";
import { notifyError, refreshAll, useDeposits } from "@/lib/queries";
import { useElevated } from "@/lib/stepup";
import type { EngineSettings } from "@/lib/types";

const MIN_AMOUNT = 10_000; // 서버 DepositBody와 같다

export function DepositPanel({ env }: { env: EngineSettings["env"] }) {
  const deposits = useDeposits();
  const { readOnly } = useAuth();
  return (
    <Panel title="입출금 기록">
      {deposits.isPending ? (
        <SkeletonRows rows={3} label="입출금 기록을 불러오는 중" />
      ) : deposits.isError ? (
        <ErrorState message={errorMessage(deposits.error)} onRetry={() => void deposits.refetch()} />
      ) : (
        <div className="grid gap-6 xl:grid-cols-[minmax(0,20rem)_minmax(0,1fr)]">
          {readOnly ? (
            <p className="text-body-sm text-ink-secondary">입출금은 관리자만 적을 수 있습니다.</p>
          ) : (
            <DepositForm env={env} />
          )}
          <div className="min-w-0">
            <p className="num text-body-sm text-ink-secondary">
              <span className="whitespace-nowrap">
                넣은 돈 <span className="font-semibold text-ink">{won(deposits.data.invested)}</span>
              </span>{" "}
              <span className="whitespace-nowrap">(시작 자금 {won(deposits.data.initial_cash)} 포함)</span> ·{" "}
              <span className="whitespace-nowrap">
                뺀 돈 <span className="font-semibold text-ink">{won(deposits.data.withdrawn)}</span>
              </span>
            </p>
            <p className="mt-1 max-w-reading text-body-sm text-ink-muted">
              누적 수익률은 지금 자산에 뺀 돈을 더해 넣은 돈과 견줍니다. 넣고 뺀 돈은 손익이 아니므로 손실 한도와 낙폭 계산에서 뺍니다. 같은 날 넣고 뺀 돈은 서로 지웁니다.
            </p>
            {deposits.data.items.length === 0 ? (
              <p className="mt-4 text-body-sm text-ink-muted">아직 적은 입출금이 없습니다.</p>
            ) : (
              <div className="relative mt-3 max-h-72 overflow-auto">
                <table className="w-full">
                  <caption className="sr-only">입출금 기록</caption>
                  <thead>
                    <tr>
                      <th scope="col" className={TH}>기록한 때</th>
                      <th scope="col" className={THR}>금액</th>
                      <th scope="col" className={TH}>메모</th>
                      <th scope="col" className={TH}>기록한 사람</th>
                    </tr>
                  </thead>
                  <tbody>
                    {deposits.data.items.map((row) => (
                      <tr key={row.id}>
                        <td className={`${TD} num whitespace-nowrap`}>{row.created_at.slice(0, 16).replace("T", " ")}</td>
                        <td className={TDR}>{won(row.amount)}</td>
                        <td className={`${TD} min-w-32 break-keep`}>{row.note || "—"}</td>
                        <td className={`${TD} whitespace-nowrap`}>{row.actor || "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </Panel>
  );
}

function DepositForm({ env }: { env: EngineSettings["env"] }) {
  const elevated = useElevated();
  const [out, setOut] = useState(false); // 계좌에서 뺀 돈이면 음수로 보낸다
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const value = Number(amount.replace(/\D/g, "")) || 0;
  const tooSmall = amount !== "" && value < MIN_AMOUNT;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (value < MIN_AMOUNT) return;
    setBusy(true);
    try {
      await elevated(() => api.post("/api/account/deposits", { amount: out ? -value : value, note: note.trim() }));
      toast.success(out ? `뺀 돈 ${won(value)}을 장부에서 뺐습니다` : `넣은 돈 ${won(value)}을 장부에 더했습니다`);
      setAmount("");
      setNote("");
      refreshAll();
    } catch (e) {
      notifyError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="space-y-3" onSubmit={submit}>
      <Field label="종류">
        {(p) => (
          <Select {...p} value={out ? "out" : "in"} onChange={(e) => setOut(e.target.value === "out")}>
            <option value="in">계좌에 넣은 돈</option>
            <option value="out">계좌에서 뺀 돈</option>
          </Select>
        )}
      </Field>
      <Field
        label="금액(원)"
        hint={value >= MIN_AMOUNT ? won(value) : "1만 원 이상"}
        error={tooSmall ? "1만 원 이상이어야 합니다" : null}
      >
        {(p) => <TextInput {...p} value={amount} onChange={(e) => setAmount(e.target.value)} inputMode="numeric" autoComplete="off" placeholder="150000" />}
      </Field>
      <Field label="메모(선택)">{(p) => <TextInput {...p} value={note} onChange={(e) => setNote(e.target.value)} maxLength={100} autoComplete="off" placeholder="12월 적립" />}</Field>
      <p className="text-label text-ink-muted">
        {env === "sim"
          ? "시뮬레이션 계좌의 현금만 바뀝니다. 증권사와는 상관없습니다."
          : out
            ? "키움 계좌에서 돈을 뺀 만큼 적으세요. 장부 현금보다 많이 뺄 수는 없습니다."
            : "키움 계좌에 돈이 들어온 뒤 같은 금액을 적으세요. 장부 현금이 키움 주문가능금액보다 많아지면 받지 않습니다."}
      </p>
      <Button type="submit" variant="primary" busy={busy} disabled={value < MIN_AMOUNT}>
        장부에 적기
      </Button>
    </form>
  );
}
