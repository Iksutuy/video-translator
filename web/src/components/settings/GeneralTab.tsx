import { useState } from "react";

import { getErrorMessage } from "../../api/client";
import type { SettingsLimits } from "../../api/types";
import { useApp } from "../../app/AppContext";
import { useTheme } from "../../hooks/useTheme";
import { LogOutIcon } from "../icons";
import { ThemeToggle } from "../ThemeToggle";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";
import { useToast } from "../ui/Toast";

/** Props for {@link GeneralTab}. */
export interface GeneralTabProps {
  /** Service limits from `GET /api/v1/settings`. */
  limits: SettingsLimits;
}

/**
 * 外观与账户 tab: theme preference controls (persisted in the browser), the
 * logout action when auth is enabled, and a summary of service limits. Keeps
 * the existing appearance/logout behavior from the pre-tab settings page.
 */
export function GeneralTab({ limits }: GeneralTabProps): React.JSX.Element {
  const { options, logout } = useApp();
  const { resolved, preference, setPreference } = useTheme();
  const { toast } = useToast();
  const [loggingOut, setLoggingOut] = useState(false);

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
        服务限制：视频最长 {Math.round(limits.max_duration_s / 60)} 分钟 · 上传最大{" "}
        {Math.round(limits.max_upload_bytes / (1024 * 1024))} MB · TTS 最长{" "}
        {Math.round(limits.max_tts_duration_s / 60)} 分钟。
      </p>
    </Card>
  );
}
