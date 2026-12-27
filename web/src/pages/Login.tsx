import { useState, type FormEvent } from "react";

import { api, getErrorMessage } from "../api/client";
import { LockIcon } from "../components/icons";
import { Halftone, Starburst } from "../components/PopDecor";
import { Button } from "../components/ui/Button";
import { TextField } from "../components/ui/TextField";

/**
 * Single-user login screen shown when `/auth/status` reports that auth is
 * enabled and the session is missing/expired (or after any API call returns
 * HTTP 401). On success the app re-bootstraps `/options`.
 */
export function Login({ onSuccess }: { onSuccess: () => void }): React.JSX.Element {
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!password) {
      setError("请输入访问密码");
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await api.login(password);
      setPassword("");
      onSuccess();
    } catch (loginError) {
      setError(getErrorMessage(loginError));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <main className="flex min-h-dvh items-center justify-center bg-surface px-4 py-10">
      <div className="relative w-full max-w-md overflow-hidden rounded-card border-2 border-pop-line bg-pop-paper text-on-pop-paper shadow-pop-card">
        <Halftone className="pointer-events-none absolute inset-0 opacity-50" />
        <div className="relative flex flex-col gap-4 p-6">
          <div className="flex items-center gap-3">
            <Starburst className="size-12 text-pop-pink" />
            <div>
              <p className="font-pop-display text-pop-title text-on-pop-paper">译制台</p>
              <p className="text-pop-label text-on-pop-paper">需要登录后继续</p>
            </div>
          </div>
          <form onSubmit={handleSubmit} aria-label="登录" className="flex flex-col gap-4" noValidate>
            <TextField
              label="访问密码"
              type="password"
              name="password"
              value={password}
              onChange={setPassword}
              autoComplete="current-password"
              error={error}
              helperText="输入服务配置的访问密码（VIDTRANS_AUTH_PASSWORD_HASH 对应的密码）。"
              disabled={submitting}
            />
            <Button type="submit" size="lg" loading={submitting} block>
              <LockIcon className="size-5" />
              登录
            </Button>
          </form>
          <p className="text-pop-label leading-pop-normal text-on-pop-paper">
            密码仅用于建立本机会话 Cookie（vidtrans_session），不会保存在浏览器存储中。
          </p>
        </div>
      </div>
    </main>
  );
}
