import { useCallback, useEffect, useState } from "react";

import { api, getErrorMessage } from "../api/client";
import type { SettingsResponse } from "../api/types";
import { useApp } from "../app/AppContext";
import { ErrorNotice, LoadingState } from "../components/Feedback";
import { LogOutIcon, RefreshIcon } from "../components/icons";
import { SettingsForms } from "../components/SettingsForms";
import { ThemeToggle } from "../components/ThemeToggle";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { useToast } from "../components/ui/Toast";
import { useTheme } from "../hooks/useTheme";

/**
 * Settings page: loads masked settings, renders provider forms + cookie
 * management (via {@link SettingsForms}), an appearance card with the theme
 * toggle and a logout action when auth is enabled, and a summary of service
 * limits. Loading / error / retry states are explicit.
 */
export function Settings(): React.JSX.Element {
  const { options, refreshOptions, logout } = useApp();
  const { resolved, preference, setPreference } = useTheme();
  const { toast } = useToast();
  const [settings, setSettings] = useState<SettingsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const [loggingOut, setLoggingOut] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .getSettings()
      .then((response) => {
        if (!cancelled) {
          setSettings(response);
        }
      })
      .catch((loadError: unknown) => {
        if (!cancelled) {
          setError(getErrorMessage(loadError));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [reloadToken]);

  const handleProviderSaved = useCallback(() => {
    void refreshOptions().catch(() => undefined);
  }, [refreshOptions]);

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await logout();
    } catch (logoutError) {
      toast(getErrorMessage(logoutError), { tone: "error" });
      setLoggingOut(false);
    }
  };

  const themeLabel =
    preference === "system"
      ? `跟随系统（当前${resolved === "dark" ? "深色" : "浅色"}）`
      : resolved === "dark"
        ? "深色"
        : "浅色";

  return (
    <div className="flex flex-col gap-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-pop-display text-pop-headline leading-pop-tight text-on-surface">设置</h1>
          <p className="mt-1 max-w-2xl text-pop-body leading-pop-normal text-on-surface-variant">
            配置云翻译、云 ASR、云 TTS、本地 ASR 与上传目标。密钥只显示掩码；保存时留空或保持掩码不会覆盖已存储的密钥。
          </p>
        </div>
        <Button variant="outlined" loading={loading} onClick={() => setReloadToken((value) => value + 1)}>
          <RefreshIcon className="size-4" />
          重新加载
        </Button>
      </header>

      {loading && !settings ? <LoadingState label="正在加载设置…" /> : null}

      {error && !settings ? (
        <ErrorNotice
          title="无法加载设置"
          message={error}
          hint="请确认后端正在运行，然后重试。"
          action={
            <Button variant="outlined" onClick={() => setReloadToken((value) => value + 1)}>
              <RefreshIcon className="size-4" />
              重试
            </Button>
          }
        />
      ) : null}

      {settings ? (
        <>
          {error ? (
            <ErrorNotice title="设置刷新失败" message={error} hint="当前显示的是上一次成功加载的配置。" />
          ) : null}
          <SettingsForms
            key={reloadToken}
            options={options}
            settings={settings}
            onProviderSaved={handleProviderSaved}
          />
          <Card padding="md" aria-labelledby="settings-appearance-heading">
            <h2 id="settings-appearance-heading" className="font-pop-display text-pop-title text-on-surface">
              外观与账户
            </h2>
            <p className="mt-1 text-pop-label text-on-surface-variant">
              主题选择保存在浏览器本地；未手动选择时跟随系统。手动切换后，显式的浅色 / 深色会覆盖系统设置。
            </p>
            <div className="mt-4 flex flex-wrap items-center gap-3">
              <ThemeToggle />
              <span className="text-pop-label font-semibold text-on-surface">当前主题：{themeLabel}</span>
              <Button variant="text" onClick={() => setPreference("system")} disabled={preference === "system"}>
                跟随系统
              </Button>
              {options.capabilities.auth_enabled ? (
                <Button variant="outlined" loading={loggingOut} onClick={() => void handleLogout()}>
                  <LogOutIcon className="size-4" />
                  退出登录
                </Button>
              ) : null}
            </div>
            <p className="mt-4 border-t-2 border-pop-line pt-3 text-pop-label text-on-surface-variant">
              服务限制：视频最长 {Math.round(settings.limits.max_duration_s / 60)} 分钟 · 上传最大{" "}
              {Math.round(settings.limits.max_upload_bytes / (1024 * 1024))} MB · TTS 最长{" "}
              {Math.round(settings.limits.max_tts_duration_s / 60)} 分钟。
            </p>
          </Card>
        </>
      ) : null}
    </div>
  );
}
