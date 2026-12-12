/**
 * 로그인·처음 등록 양식과 그 부품(인증 앱 QR, 복구 코드 목록).
 * 공개 데모 빌드에서는 이 파일 대신 authForms.demo.tsx가 묶인다(vite.config.ts). 비밀번호·인증 코드 입력칸과
 * 그 문구가 공개 사이트의 코드 묶음에 아예 들어가지 않게 하기 위해서다(CLAUDE.md 배포 안전 기준).
 */

import { useContext, useEffect, useState, type FormEvent } from "react";
import { toast } from "sonner";
import { AuthFrame, EmbeddedContext } from "@/app/AuthFrame";
import { Button, ErrorState, Field, Notice, TextInput } from "@/components/ui";
import { api, errorMessage, setCsrf } from "@/lib/api";

function CodeInput(props: React.InputHTMLAttributes<HTMLInputElement> & { onCode: (code: string) => void }) {
  const { onCode, ...rest } = props;
  return (
    <TextInput
      {...rest}
      onChange={(e) => onCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
      inputMode="numeric"
      autoComplete="one-time-code"
      className="num tracking-widest"
    />
  );
}

export function LoginForm({ onDone }: { onDone: () => void }) {
  const embedded = useContext(EmbeddedContext);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [invite, setInvite] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await api.post<{ csrf: string; recovery?: boolean }>("/api/auth/login", { username, password, code: code.trim() });
      setCsrf(result.csrf);
      if (result.recovery) {
        toast.warning("복구 코드로 들어왔습니다. 5분 안에 설정 → 계정에서 인증 앱을 다시 연결하세요", { duration: 60_000 });
      }
      onDone();
    } catch (e) {
      setError(errorMessage(e));
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  if (invite) {
    return (
      <InviteFlow
        onCancel={() => setInvite(false)}
        onDone={(name) => {
          setInvite(false);
          setUsername(name);
          setPassword("");
          setCode("");
        }}
      />
    );
  }

  return (
    <AuthFrame title="로그인" lead="아이디, 비밀번호, 인증 앱의 6자리 코드를 함께 입력합니다.">
      <form onSubmit={submit} className="space-y-4">
        <Field label="아이디">
          {(p) => <TextInput {...p} autoComplete="username" autoCapitalize="none" spellCheck={false} value={username} onChange={(e) => setUsername(e.target.value)} autoFocus={!embedded} required />}
        </Field>
        <Field label="비밀번호">{(p) => <TextInput {...p} type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} required />}</Field>
        {recovery ? (
          <Field label="복구 코드" hint="등록할 때 받은 10개 중 아직 안 쓴 것 하나(예: 3f9a1-c07be). 한 번 쓰면 다시 못 씁니다">
            {(p) => <TextInput {...p} autoComplete="off" autoCapitalize="none" spellCheck={false} value={code} onChange={(e) => setCode(e.target.value.slice(0, 16))} className="num tracking-wider" required />}
          </Field>
        ) : (
          <Field label="인증 코드" hint="인증 앱에 보이는 6자리 숫자">
            {(p) => <CodeInput {...p} value={code} onCode={setCode} required />}
          </Field>
        )}
        {error && <ErrorState message={error} />}
        <Button type="submit" variant="primary" busy={busy} disabled={!username || !password || (recovery ? code.trim().length < 10 : code.length !== 6)} className="w-full">
          로그인
        </Button>
        <Button
          variant="ghost"
          size="sm"
          className="w-full"
          onClick={() => {
            setRecovery(!recovery);
            setCode("");
            setError(null);
          }}
        >
          {recovery ? "인증 앱 코드로 로그인" : "인증 앱을 잃어버렸나요? 복구 코드로 로그인"}
        </Button>
        <Button variant="ghost" size="sm" className="w-full" onClick={() => setInvite(true)}>
          초대 코드를 받았나요? 처음 등록하기
        </Button>
      </form>
    </AuthFrame>
  );
}

/** 관리자에게 받은 초대 코드로 처음 등록: 비밀번호 → 인증 앱 → 복구 코드. 아이디는 관리자가 정해 둔 것을 쓴다. */
function InviteFlow({ onDone, onCancel }: { onDone: (username: string) => void; onCancel: () => void }) {
  const [invite, setInvite] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [started, setStarted] = useState<{ username: string; secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mismatch = again.length > 0 && password !== again;
  const cleanInvite = invite.toUpperCase().replace(/[^A-Z0-9]/g, "");

  const begin = async (event: FormEvent) => {
    event.preventDefault();
    if (mismatch) return;
    setBusy(true);
    setError(null);
    try {
      setStarted(await api.post<{ username: string; secret: string; otpauth_uri: string }>("/api/auth/invite", { code: cleanInvite, password }));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const confirm = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setCodes((await api.post<{ recovery_codes: string[] }>("/api/auth/invite/confirm", { code: cleanInvite, totp: code })).recovery_codes);
    } catch (e) {
      setError(errorMessage(e));
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  if (codes && started) {
    return (
      <AuthFrame title="복구 코드 저장" lead={`${started.username} 등록을 마쳤습니다. 인증 앱을 잃어버렸을 때 이 코드로 로그인합니다. 지금 한 번만 보여 줍니다.`}>
        <RecoveryCodes codes={codes} />
        <Button variant="primary" className="mt-4 w-full" onClick={() => onDone(started.username)}>
          저장했습니다. 로그인하러 가기
        </Button>
      </AuthFrame>
    );
  }

  if (started) {
    return (
      <AuthFrame title="인증 앱 연결" lead={`아이디는 ${started.username}입니다. Google Authenticator 같은 인증 앱으로 QR을 찍고, 앱에 뜬 6자리 코드를 입력하세요.`}>
        <form onSubmit={confirm} className="space-y-4">
          <TotpQr secret={started.secret} uri={started.otpauth_uri} />
          <Field label="인증 코드">{(p) => <CodeInput {...p} value={code} onCode={setCode} autoFocus required />}</Field>
          {error && <ErrorState message={error} />}
          <Button type="submit" variant="primary" busy={busy} disabled={code.length !== 6} className="w-full">
            등록 마치기
          </Button>
        </form>
      </AuthFrame>
    );
  }

  return (
    <AuthFrame title="초대 코드로 처음 등록" lead="관리자에게 받은 초대 코드를 넣고 비밀번호를 정합니다. 다음 단계에서 인증 앱을 연결합니다.">
      <form onSubmit={begin} className="space-y-4">
        <Field label="초대 코드" hint="12자리(예: ABCD-EFGH-JKLM). 72시간 안에 한 번만 쓸 수 있습니다">
          {(p) => (
            <TextInput {...p} value={invite} onChange={(e) => setInvite(e.target.value.slice(0, 20))} autoComplete="off" autoCapitalize="characters" spellCheck={false} className="num tracking-wider uppercase" autoFocus required />
          )}
        </Field>
        <Field label="비밀번호" hint="12자 이상">
          {(p) => <TextInput {...p} type="password" autoComplete="new-password" minLength={12} value={password} onChange={(e) => setPassword(e.target.value)} required />}
        </Field>
        <Field label="비밀번호 확인" error={mismatch ? "두 비밀번호가 다릅니다" : null}>
          {(p) => <TextInput {...p} type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} required />}
        </Field>
        {error && <ErrorState message={error} />}
        <Button type="submit" variant="primary" busy={busy} disabled={cleanInvite.length !== 12 || password.length < 12 || password !== again} className="w-full">
          다음: 인증 앱 연결
        </Button>
        <Button variant="ghost" size="sm" className="w-full" onClick={onCancel}>
          로그인으로 돌아가기
        </Button>
      </form>
    </AuthFrame>
  );
}

export function SetupFlow({ tokenRequired, resumed, onDone }: { tokenRequired: boolean; resumed: boolean; onDone: () => void }) {
  const embedded = useContext(EmbeddedContext);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [codes, setCodes] = useState<string[] | null>(null);
  const [token, setToken] = useState("");
  const [secret, setSecret] = useState<{ secret: string; otpauth_uri: string } | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const mismatch = again.length > 0 && password !== again;
  const badId = username.length > 0 && !USERNAME_RE.test(username.trim().toLowerCase());

  const begin = async (event: FormEvent) => {
    event.preventDefault();
    if (mismatch) return;
    setBusy(true);
    setError(null);
    try {
      setSecret(await api.post<{ secret: string; otpauth_uri: string }>("/api/auth/setup", { username, password, setup_token: token }));
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  };

  const confirm = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setCodes((await api.post<{ recovery_codes: string[] }>("/api/auth/setup/confirm", { code })).recovery_codes);
    } catch (e) {
      setError(errorMessage(e));
      setCode("");
    } finally {
      setBusy(false);
    }
  };

  if (codes) {
    return (
      <AuthFrame title="복구 코드 저장" lead="인증 앱을 잃어버렸을 때 이 코드로 로그인합니다. 지금 한 번만 보여 줍니다.">
        <RecoveryCodes codes={codes} />
        <Button variant="primary" className="mt-4 w-full" onClick={onDone}>
          저장했습니다. 로그인하러 가기
        </Button>
      </AuthFrame>
    );
  }

  if (secret) {
    return (
      <AuthFrame title="인증 앱 연결" lead="Google Authenticator 같은 인증 앱으로 아래 QR을 찍고, 앱에 뜬 6자리 코드를 입력하세요.">
        <form onSubmit={confirm} className="space-y-4">
          <TotpQr secret={secret.secret} uri={secret.otpauth_uri} />
          <Field label="인증 코드">{(p) => <CodeInput {...p} value={code} onCode={setCode} autoFocus required />}</Field>
          {error && <ErrorState message={error} />}
          <Button type="submit" variant="primary" busy={busy} disabled={code.length !== 6} className="w-full">
            등록 마치기
          </Button>
        </form>
      </AuthFrame>
    );
  }

  return (
    <AuthFrame title="처음 등록" lead="이 서버를 쓸 한 사람의 아이디와 비밀번호를 정합니다. 다음 단계에서 인증 앱을 연결합니다.">
      <form onSubmit={begin} className="space-y-4">
        {resumed && <Notice tone="warning">이전 등록이 끝나지 않았습니다. 아이디와 비밀번호를 다시 정하면 새 QR이 나옵니다.</Notice>}
        <Field label="아이디" hint="영문 소문자·숫자로 시작하는 3~32자. 소문자, 숫자, 점(.), 밑줄(_), 하이픈(-)" error={badId ? "쓸 수 없는 아이디입니다" : null}>
          {(p) => <TextInput {...p} autoComplete="username" autoCapitalize="none" spellCheck={false} value={username} onChange={(e) => setUsername(e.target.value)} autoFocus={!embedded} required />}
        </Field>
        <Field label="비밀번호" hint="12자 이상">
          {(p) => <TextInput {...p} type="password" autoComplete="new-password" minLength={12} value={password} onChange={(e) => setPassword(e.target.value)} required />}
        </Field>
        <Field label="비밀번호 확인" error={mismatch ? "두 비밀번호가 다릅니다" : null}>
          {(p) => <TextInput {...p} type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} required />}
        </Field>
        {tokenRequired && (
          <Field label="설치 토큰" hint="서버 환경변수 AP_SETUP_TOKEN에 넣은 값">
            {(p) => <TextInput {...p} type="password" autoComplete="off" value={token} onChange={(e) => setToken(e.target.value)} required />}
          </Field>
        )}
        {error && <ErrorState message={error} />}
        <Button type="submit" variant="primary" busy={busy} disabled={!username || badId || password.length < 12 || password !== again} className="w-full">
          다음: 인증 앱 연결
        </Button>
      </form>
    </AuthFrame>
  );
}

/** 백엔드 USERNAME_RE와 같은 규칙. */
const USERNAME_RE = /^[a-z0-9][a-z0-9._-]{2,31}$/;

/** 인증 앱 등록용 QR과 직접 입력용 키. */
export function TotpQr({ secret, uri }: { secret: string; uri: string }) {
  const [qr, setQr] = useState("");

  useEffect(() => {
    let alive = true;
    import("qrcode")
      .then((QRCode) => QRCode.toDataURL(uri, { margin: 1, width: 220, errorCorrectionLevel: "M" }))
      .then((url) => alive && setQr(url))
      .catch(() => alive && setQr(""));
    return () => {
      alive = false;
    };
  }, [uri]);

  return (
    <div className="flex flex-col items-center gap-3 rounded-lg bg-surface-sunken p-4">
      {qr ? <img src={qr} alt="인증 앱 등록용 QR 코드" width={220} height={220} className="rounded-xs" /> : <div className="skeleton size-55" />}
      <p className="text-center text-label text-ink-muted">
        QR을 찍을 수 없으면 이 키를 앱에 직접 입력하세요
        <br />
        <code className="num mt-1 inline-block text-body-sm break-all text-ink select-all">{secret}</code>
      </p>
    </div>
  );
}

/** 한 번만 보여 주는 복구 코드 목록. */
export function RecoveryCodes({ codes }: { codes: string[] }) {
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(codes.join("\n"));
      toast.success("복구 코드를 복사했습니다");
    } catch {
      toast.error("복사하지 못했습니다. 직접 선택해서 옮겨 적으세요");
    }
  };
  return (
    <div className="space-y-3">
      <ol className="num grid grid-cols-2 gap-x-4 gap-y-1 rounded-lg bg-surface-sunken p-4 text-body-sm text-ink select-all">
        {codes.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ol>
      <p className="text-label text-ink-muted">코드마다 한 번만 쓸 수 있습니다. 비밀번호 관리자나 종이에 옮겨 두고, 이 서버와 같은 곳에 두지 마세요.</p>
      <Button size="sm" onClick={() => void copy()}>
        복사
      </Button>
    </div>
  );
}
