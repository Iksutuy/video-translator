import { useCallback, useEffect, useState } from "react";

import { api, getErrorMessage } from "../api/client";
import type { SettingsResponse } from "../api/types";
import { useApp } from "../app/AppContext";
import { ErrorNotice, LoadingState } from "../components/Feedback";
import { RefreshIcon } from "../components/icons";
import { SettingsTabs } from "../components/settings/SettingsTabs";
import { Button } from "../components/ui/Button";

/**
 * Settings page: loads masked settings, then renders the tabbed settings
 * workspace (模型服务 / 本地 ASR / 运行环境 / 下载与上传 / 外观与账户 /
 * 日志与诊断). The active tab is mirrored in `?tab=`; loading / error / retry
 * states are explicit and provider changes refresh shell capabilities.
 */
export function Settings(): React.JSX.Element {
  const { options, refreshOptions, refreshPreflight } = useApp();
  const [settings, setSettings] = useState<SettingsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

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

  const handleEnvironmentChanged = useCallback(() => {
    void refreshOptions().catch(() => undefined);
    void refreshPreflight?.().catch(() => undefined);
  }, [refreshOptions, refreshPreflight]);

  return (
    <div className="flex flex-col gap-5">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="font-pop-display text-pop-headline leading-pop-tight text-on-surface">设置</h1>
          <p className="mt-1 max-w-2xl text-pop-body leading-pop-normal text-on-surface-variant">
            配置云翻译、云 ASR、云 TTS、本地 ASR、运行环境、上传与日志。密钥只显示掩码；保存时留空或保持掩码不会覆盖已存储的密钥。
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
          <SettingsTabs
            key={reloadToken}
            options={options}
            settings={settings}
            onProviderSaved={handleProviderSaved}
            onEnvironmentChanged={handleEnvironmentChanged}
          />
        </>
      ) : null}
    </div>
  );
}
