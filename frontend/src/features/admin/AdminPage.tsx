/**
 * 회원 관리(관리자만): 테스트 인원을 초대하고 권한·사용 여부를 바꾼다.
 * 초대받은 사람은 로그인 화면의 '초대 코드를 받았나요? 처음 등록하기'에서 비밀번호와 인증 앱을 직접 정한다(관리자는 남의 비밀번호를 모른다).
 * 막는 일은 서버가 한다(api/factory.py require_session). 이 화면은 그 상태를 보여 주고 바꾸는 창구다.
 * 공개 데모 빌드에서는 AdminPage.demo.tsx가 대신 묶인다(vite.config.ts).
 */

import * as Menu from "@radix-ui/react-dropdown-menu";
import { Check, Ellipsis, Minus, UserPlus } from "lucide-react";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";
import { useAuth } from "@/app/AuthGate";
import { Badge, Button, cx, Empty, ErrorState, Field, Modal, Notice, PageHeader, Panel, RadioRow, SkeletonRows, TD, TextInput, TH, type Tone } from "@/components/ui";
import { AUDIT } from "@/features/settings/SecurityPanel";
import { api, errorMessage } from "@/lib/api";
import { notifyError, queryClient, useAdminUsers } from "@/lib/queries";
import { useElevated } from "@/lib/stepup";
import type { AdminUser, InviteResult, Role } from "@/lib/types";

/** 백엔드 USERNAME_RE와 같은 규칙. */
const USERNAME_RE = /^[a-z0-9][a-z0-9._-]{2,31}$/;
const ROLE: Record<Role, string> = { admin: "관리자", viewer: "보기 전용" };
const STATE: Record<AdminUser["state"], { label: string; tone: Tone }> = {
  active: { label: "사용 중", tone: "success" },
  invited: { label: "초대 대기", tone: "accent" },
  expired: { label: "초대 만료", tone: "warning" },
  disabled: { label: "정지", tone: "outline" },
};
// 서버가 보기 전용에게 허용하는 범위(api/factory.py VIEWER_WRITE_PATHS)와 같다.
const CAN: { what: string; viewer: boolean }[] = [
  { what: "관제·종목·위원회·보유·백테스트 결과 보기", viewer: true },
  { what: "내 비밀번호·인증 앱·복구 코드 바꾸기", viewer: true },
  { what: "주문 계획 승인·거절", viewer: false },
  { what: "엔진 켜기·멈추기·전량 매도", viewer: false },
  { what: "설정·리스크 한도·거래 환경 바꾸기", viewer: false },
  { what: "증권사 키 넣기·지우기", viewer: false },
  { what: "백테스트·바구니 심의 실행", viewer: false },
  { what: "회원 관리", viewer: false },
];

const when = (ts: string | null | undefined) => (ts ? ts.slice(5, 16).replace("T", " ") : "—");
const refresh = () => void queryClient.invalidateQueries({ queryKey: ["admin-users"] });

interface Confirm {
  title: string;
  body: string;
  label: string;
  danger?: boolean;
  run: () => Promise<unknown>;
  done?: string;
}

export default function AdminPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const q = useAdminUsers(isAdmin);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [issued, setIssued] = useState<InviteResult | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [noteFor, setNoteFor] = useState<AdminUser | null>(null);

  if (!isAdmin) return <Empty title="관리자만 볼 수 있는 화면입니다">회원 관리는 관리자 계정으로 로그인해야 열립니다.</Empty>;

  const users = q.data?.users ?? [];
  const count = (pred: (u: AdminUser) => boolean) => users.filter(pred).length;
  const invite = (
    <Button variant="primary" icon={<UserPlus aria-hidden className="size-4" />} onClick={() => setInviteOpen(true)}>
      인원 초대
    </Button>
  );

  return (
    <>
      <PageHeader title="회원 관리" lead="테스트 인원을 초대하고 권한을 정합니다. 초대받은 사람은 초대 코드로 비밀번호와 인증 앱을 직접 정합니다." actions={invite} />

      <Panel
        title="인원"
        actions={
          q.data && (
            <p className="num text-label text-ink-secondary">
              전체 {users.length}명 · 관리자 {count((u) => u.role === "admin")} · 보기 전용 {count((u) => u.role === "viewer")} · 초대 대기 {count((u) => u.state === "invited")}
            </p>
          )
        }
        bodyClassName="relative overflow-x-auto"
      >
        {q.isPending ? (
          <SkeletonRows rows={3} />
        ) : q.isError ? (
          <div className="p-4">
            <ErrorState message={errorMessage(q.error)} onRetry={() => void q.refetch()} />
          </div>
        ) : (
          <>
            <table className="w-full">
              <caption className="sr-only">인원 목록과 권한, 상태, 마지막 접속</caption>
              <thead>
                <tr>
                  <th scope="col" className={TH}>
                    아이디
                  </th>
                  <th scope="col" className={TH}>
                    권한
                  </th>
                  <th scope="col" className={TH}>
                    상태
                  </th>
                  <th scope="col" className={cx(TH, "hidden md:table-cell")}>
                    마지막 접속
                  </th>
                  <th scope="col" className={cx(TH, "hidden sm:table-cell")}>
                    접속 기기
                  </th>
                  <th scope="col" className={cx(TH, "w-12")}>
                    <span className="sr-only">관리</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => (
                  <tr key={u.id}>
                    <td className={TD}>
                      <span className="font-semibold whitespace-nowrap text-ink">{u.username}</span>
                      {u.username === user.username && (
                        <Badge tone="outline" className="ml-2">
                          나
                        </Badge>
                      )}
                      {u.note && <span className="block text-caption text-ink-muted">{u.note}</span>}
                    </td>
                    <td className={TD}>
                      <Badge tone={u.role === "admin" ? "neutral" : "outline"}>{ROLE[u.role]}</Badge>
                    </td>
                    <td className={TD}>
                      <Badge tone={STATE[u.state].tone}>{STATE[u.state].label}</Badge>
                      {u.state === "invited" && <span className="num block text-caption text-ink-muted">{when(u.invite_expires)}까지</span>}
                    </td>
                    <td className={cx(TD, "num hidden whitespace-nowrap md:table-cell")}>{when(u.last_seen ?? u.last_login_at)}</td>
                    <td className={cx(TD, "num hidden sm:table-cell")}>{u.sessions}대</td>
                    <td className={cx(TD, "text-right")}>
                      {u.username !== user.username && <RowMenu u={u} onConfirm={setConfirm} onNote={setNoteFor} onIssued={setIssued} />}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {users.length <= 1 && (
              <Empty title="아직 초대한 사람이 없습니다" action={invite}>
                인원을 초대하면 초대 코드가 한 번 나옵니다. 그 코드와 이 서버 주소를 테스트할 사람에게 따로 전해 주세요.
              </Empty>
            )}
          </>
        )}
      </Panel>

      <div className="mt-6 grid gap-6 xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <Panel title="권한별로 할 수 있는 일" bodyClassName="relative overflow-x-auto">
          <table className="w-full">
            <caption className="sr-only">관리자와 보기 전용이 할 수 있는 일</caption>
            <thead>
              <tr>
                <th scope="col" className={TH}>
                  할 일
                </th>
                <th scope="col" className={cx(TH, "text-center")}>
                  관리자
                </th>
                <th scope="col" className={cx(TH, "text-center")}>
                  보기 전용
                </th>
              </tr>
            </thead>
            <tbody>
              {CAN.map((c) => (
                <tr key={c.what}>
                  <td className={TD}>{c.what}</td>
                  <td className={cx(TD, "text-center")}>
                    <Mark yes />
                  </td>
                  <td className={cx(TD, "text-center")}>
                    <Mark yes={c.viewer} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>

        <Panel title="최근 관리 기록" bodyClassName="relative max-h-96 overflow-auto">
          {q.data && q.data.audit.length > 0 ? (
            <table className="w-full">
              <caption className="sr-only">누가 언제 무엇을 했는지</caption>
              <thead className="sticky top-0 bg-surface">
                <tr>
                  <th scope="col" className={TH}>
                    시각
                  </th>
                  <th scope="col" className={TH}>
                    누가
                  </th>
                  <th scope="col" className={TH}>
                    한 일
                  </th>
                  <th scope="col" className={cx(TH, "hidden sm:table-cell")}>
                    접속 주소
                  </th>
                </tr>
              </thead>
              <tbody>
                {q.data.audit.map((a, i) => (
                  <tr key={`${a.ts}-${i}`}>
                    <td className={cx(TD, "num whitespace-nowrap")}>{when(a.ts)}</td>
                    <td className={TD}>{a.actor}</td>
                    <td className={cx(TD, a.action.endsWith("failed") && "font-semibold text-danger")}>
                      {AUDIT[a.action] ?? a.action}
                      {typeof a.detail.user === "string" && <span className="text-ink-muted"> · {a.detail.user}</span>}
                    </td>
                    <td className={cx(TD, "num hidden sm:table-cell")}>{a.ip}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty title={q.isPending ? "불러오는 중" : "기록이 없습니다"} />
          )}
        </Panel>
      </div>

      <InviteModal open={inviteOpen} onOpenChange={setInviteOpen} onIssued={(r) => setIssued(r)} />
      <IssuedModal issued={issued} onClose={() => setIssued(null)} />
      <ConfirmModal confirm={confirm} onClose={() => setConfirm(null)} />
      <NoteModal target={noteFor} onClose={() => setNoteFor(null)} />
    </>
  );
}

function Mark({ yes }: { yes: boolean }) {
  return yes ? (
    <>
      <Check aria-hidden className="inline size-4 text-ink" />
      <span className="sr-only">가능</span>
    </>
  ) : (
    <>
      <Minus aria-hidden className="inline size-4 text-ink-muted" />
      <span className="sr-only">불가</span>
    </>
  );
}

// 키보드로 옮겨 간 항목은 채움만으로는 안 보여서 포커스 링을 함께 그린다(Shell의 엔진 메뉴와 같은 모양).
const ITEM =
  "flex min-h-11 cursor-pointer items-center rounded-md px-3 text-body-sm outline-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus focus-visible:outline-solid data-[highlighted]:bg-secondary";

function RowMenu({ u, onConfirm, onNote, onIssued }: { u: AdminUser; onConfirm: (c: Confirm) => void; onNote: (u: AdminUser) => void; onIssued: (r: InviteResult) => void }) {
  const path = `/api/admin/users/${u.id}`;
  const revoke = async () => {
    try {
      const { closed } = await api.post<{ closed: number }>(`${path}/logout`);
      toast.success(`${u.username}의 접속 ${closed}건을 끊었습니다`);
      refresh();
    } catch (e) {
      notifyError(e);
    }
  };
  return (
    <Menu.Root>
      <Menu.Trigger asChild>
        <Button variant="ghost" size="icon" aria-label={`${u.username} 관리`}>
          <Ellipsis aria-hidden className="size-5" />
        </Button>
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content align="end" sideOffset={4} className="z-(--z-dropdown) min-w-52 rounded-lg bg-surface-raised p-1 shadow-2 data-[state=open]:enter-fade">
          <Menu.Item
            className={cx(ITEM, "text-ink")}
            onSelect={() =>
              onConfirm(
                u.role === "viewer"
                  ? { title: `${u.username} 계정을 관리자로 바꿀까요?`, body: "관리자는 주문 승인, 엔진, 설정, 증권사 키, 회원 관리까지 모두 할 수 있습니다.", label: "관리자로 바꾸기", run: () => api.put(path, { role: "admin" }), done: "관리자로 바꿨습니다" }
                  : { title: `${u.username} 계정을 보기 전용으로 바꿀까요?`, body: "화면은 그대로 볼 수 있지만 주문·엔진·설정은 바꿀 수 없게 됩니다.", label: "보기 전용으로 바꾸기", run: () => api.put(path, { role: "viewer" }), done: "보기 전용으로 바꿨습니다" },
              )
            }
          >
            {u.role === "viewer" ? "관리자로 바꾸기" : "보기 전용으로 바꾸기"}
          </Menu.Item>
          <Menu.Item className={cx(ITEM, "text-ink")} onSelect={() => onNote(u)}>
            메모 고치기
          </Menu.Item>
          {u.sessions > 0 && (
            <Menu.Item className={cx(ITEM, "text-ink")} onSelect={() => void revoke()}>
              접속 끊기
            </Menu.Item>
          )}
          <Menu.Item
            className={cx(ITEM, "text-ink")}
            onSelect={() =>
              onConfirm({
                title: `${u.username} 계정에 새 초대 코드를 만들까요?`,
                body: "지금 비밀번호·인증 앱·복구 코드를 지우고 접속을 끊습니다. 새 코드로 다시 등록해야 들어올 수 있습니다. 비밀번호나 인증 앱을 잃어버린 사람에게 씁니다.",
                label: "새 초대 코드 만들기",
                run: async () => onIssued(await api.post<InviteResult>(`${path}/invite`)),
              })
            }
          >
            새 초대 코드
          </Menu.Item>
          <Menu.Separator className="my-1 h-px bg-divider" />
          {u.active ? (
            <Menu.Item
              className={cx(ITEM, "text-ink")}
              onSelect={() =>
                onConfirm({ title: `${u.username} 계정을 정지할까요?`, body: "접속이 바로 끊기고 로그인할 수 없습니다. 언제든 다시 사용으로 돌릴 수 있습니다.", label: "정지", run: () => api.put(path, { active: false }), done: "정지했습니다" })
              }
            >
              정지
            </Menu.Item>
          ) : (
            <Menu.Item className={cx(ITEM, "text-ink")} onSelect={() => onConfirm({ title: `${u.username} 계정을 다시 사용할까요?`, body: "정지 전과 같은 권한으로 다시 로그인할 수 있습니다.", label: "다시 사용", run: () => api.put(path, { active: true }), done: "다시 사용합니다" })}>
              다시 사용
            </Menu.Item>
          )}
          <Menu.Item
            className={cx(ITEM, "text-danger")}
            onSelect={() =>
              onConfirm({ title: `${u.username} 계정을 지울까요?`, body: "계정이 사라지고 되돌릴 수 없습니다. 관리 기록은 남습니다. 잠깐 막으려면 정지를 쓰세요.", label: "지우기", danger: true, run: () => api.delete(path), done: "지웠습니다" })
            }
          >
            지우기
          </Menu.Item>
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  );
}

function ConfirmModal({ confirm, onClose }: { confirm: Confirm | null; onClose: () => void }) {
  const elevated = useElevated();
  const [busy, setBusy] = useState(false);
  const go = async () => {
    if (!confirm) return;
    setBusy(true);
    try {
      await elevated(confirm.run);
      if (confirm.done) toast.success(confirm.done);
      refresh();
      onClose();
    } catch (e) {
      notifyError(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal open={confirm !== null} onOpenChange={(open) => !open && !busy && onClose()} title={confirm?.title ?? ""} description={confirm?.body}>
      <div className="flex justify-end gap-2">
        <Button onClick={onClose} disabled={busy}>
          취소
        </Button>
        <Button variant={confirm?.danger ? "danger" : "primary"} busy={busy} onClick={() => void go()} data-autofocus>
          {confirm?.label}
        </Button>
      </div>
    </Modal>
  );
}

function InviteModal({ open, onOpenChange, onIssued }: { open: boolean; onOpenChange: (open: boolean) => void; onIssued: (r: InviteResult) => void }) {
  const elevated = useElevated();
  const [username, setUsername] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const id = username.trim().toLowerCase();
  const badId = id.length > 0 && !USERNAME_RE.test(id);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await elevated(() => api.post<InviteResult>("/api/admin/users", { username: id, role, note: note.trim() }));
      refresh();
      setUsername("");
      setRole("viewer");
      setNote("");
      onOpenChange(false);
      onIssued(result);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal open={open} onOpenChange={(next) => !busy && onOpenChange(next)} title="인원 초대" description="아이디와 권한을 정하면 초대 코드가 나옵니다. 비밀번호와 인증 앱은 초대받은 사람이 직접 정합니다.">
      <form onSubmit={submit} className="space-y-4">
        <Field label="아이디" hint="영문 소문자·숫자로 시작하는 3~32자. 소문자, 숫자, 점(.), 밑줄(_), 하이픈(-)" error={badId ? "쓸 수 없는 아이디입니다" : null}>
          {(p) => <TextInput {...p} value={username} onChange={(e) => setUsername(e.target.value)} autoComplete="off" autoCapitalize="none" spellCheck={false} data-autofocus required />}
        </Field>
        <div>
          <p className="mb-1 text-label font-medium text-ink">권한</p>
          <RadioRow
            legend="권한"
            name="invite-role"
            value={role}
            onChange={setRole}
            options={[
              { value: "viewer", label: "보기 전용 — 화면만 봅니다" },
              { value: "admin", label: "관리자 — 주문·설정까지" },
            ]}
          />
        </div>
        <Field label="메모(선택)" hint="누구인지 알아볼 말. 예: 1차 테스트 인원">
          {(p) => <TextInput {...p} value={note} maxLength={60} onChange={(e) => setNote(e.target.value)} autoComplete="off" />}
        </Field>
        {role === "admin" && <Notice tone="warning">관리자는 실제 주문을 승인하고 증권사 키를 바꿀 수 있습니다. 믿을 수 있는 사람에게만 주세요.</Notice>}
        {error && <ErrorState message={error} />}
        <div className="flex justify-end gap-2">
          <Button onClick={() => onOpenChange(false)} disabled={busy}>
            취소
          </Button>
          <Button type="submit" variant="primary" busy={busy} disabled={!id || badId}>
            초대 코드 만들기
          </Button>
        </div>
      </form>
    </Modal>
  );
}

function IssuedModal({ issued, onClose }: { issued: InviteResult | null; onClose: () => void }) {
  const copy = async () => {
    if (!issued) return;
    const text = [
      "AlphaPilot 초대",
      `주소: ${window.location.origin}`,
      `아이디: ${issued.username}`,
      `초대 코드: ${issued.invite_code}`,
      `로그인 화면 아래 '초대 코드를 받았나요? 처음 등록하기'를 누르고 위 코드를 넣으세요. ${when(issued.invite_expires)}까지 한 번만 쓸 수 있습니다.`,
    ].join("\n");
    try {
      await navigator.clipboard.writeText(text);
      toast.success("안내문을 복사했습니다");
    } catch {
      toast.error("복사하지 못했습니다. 코드를 직접 옮겨 적으세요");
    }
  };
  return (
    <Modal open={issued !== null} onOpenChange={(open) => !open && onClose()} title="초대 코드" description={issued ? `${issued.username}에게 이 코드와 서버 주소를 전해 주세요.` : undefined}>
      {issued && (
        <div className="space-y-4">
          <div className="rounded-lg bg-surface-sunken p-4 text-center">
            <p className="num font-mono text-h4 font-semibold tracking-widest text-ink select-all">{issued.invite_code}</p>
            <p className="num mt-1 text-label text-ink-muted">{when(issued.invite_expires)}까지 · 한 번만 쓸 수 있습니다</p>
          </div>
          <Notice>이 코드는 지금만 보입니다. 잃어버리면 목록의 관리 메뉴에서 &lsquo;새 초대 코드&rsquo;를 만드세요.</Notice>
          <div className="flex justify-end gap-2">
            <Button onClick={onClose}>닫기</Button>
            <Button variant="primary" onClick={() => void copy()} data-autofocus>
              안내문 복사
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
}

function NoteModal({ target, onClose }: { target: AdminUser | null; onClose: () => void }) {
  const elevated = useElevated();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [shown, setShown] = useState<number | null>(null);
  const close = () => {
    setShown(null);
    onClose();
  };
  if (target && shown !== target.id) {
    // 다른 사람의 메모 창을 열면 그 사람의 메모로 칸을 채운다
    setShown(target.id);
    setNote(target.note);
  }
  const save = async (event: FormEvent) => {
    event.preventDefault();
    if (!target) return;
    setBusy(true);
    try {
      await elevated(() => api.put(`/api/admin/users/${target.id}`, { note: note.trim() }));
      toast.success("메모를 고쳤습니다");
      refresh();
      close();
    } catch (e) {
      notifyError(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal
      open={target !== null}
      onOpenChange={(open) => !open && !busy && close()}
      title={target ? `${target.username} 메모` : "메모"}
    >
      <form onSubmit={save} className="space-y-4">
        <Field label="메모" hint="60자까지. 비워 두면 지웁니다">
          {(p) => <TextInput {...p} value={note} maxLength={60} onChange={(e) => setNote(e.target.value)} autoComplete="off" data-autofocus />}
        </Field>
        <div className="flex justify-end gap-2">
          <Button onClick={close} disabled={busy}>
            취소
          </Button>
          <Button type="submit" variant="primary" busy={busy}>
            저장
          </Button>
        </div>
      </form>
    </Modal>
  );
}
