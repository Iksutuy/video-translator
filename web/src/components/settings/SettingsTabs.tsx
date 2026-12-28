import { useState } from "react";
import { useSearchParams } from "react-router-dom";

import type { CookieSite, OptionsResponse, SettingsResponse } from "../../api/types";
import { Tabs, tabId, type TabItem } from "../ui/Tabs";
import { EnvironmentTab } from "./EnvironmentTab";
import { GeneralTab } from "./GeneralTab";
import { LocalAsrTab } from "./LocalAsrTab";
import { LogsTab } from "./LogsTab";
import { ModelsTab } from "./ModelsTab";
import { StorageTab } from "./StorageTab";
import { useProviderSettingsForm, type ProviderKey } from "./useProviderSettingsForm";

/** Valid `?tab=` values for the Settings page. */
export type SettingsTabId = "models" | "local" | "environment" | "storage" | "general" | "logs";

const SETTINGS_TABS: TabItem[] = [
  { id: "models", label: "模型服务" },
  { id: "local", label: "本地 ASR" },
  { id: "environment", label: "运行环境" },
  { id: "storage", label: "下载与上传" },
  { id: "general", label: "外观与账户" },
  { id: "logs", label: "日志与诊断" },
];

const SETTINGS_TAB_IDS = new Set<string>(SETTINGS_TABS.map((tab) => tab.id));

/** Resolve a `?tab=` query value, falling back to `models` for unknown values. */
function resolveSettingsTab(value: string | null): SettingsTabId {
  if (value && SETTINGS_TAB_IDS.has(value)) {
    return value as SettingsTabId;
  }
  return "models";
}

/** Props for {@link SettingsTabs}. */
export interface SettingsTabsProps {
  /** `/api/v1/options` for local ASR models and upload backend labels. */
  options: OptionsResponse;
  /** Masked settings loaded from `GET /api/v1/settings`. */
  settings: SettingsResponse;
  /** Called after a provider save / cookie change so the shell refreshes capabilities. */
  onProviderSaved: (provider: ProviderKey) => void;
  /** Called after environment mutations so the shell can refresh capabilities. */
  onEnvironmentChanged?: () => void;
}

/**
 * Settings tab container: mirrors the active tab into the URL (`?tab=`) so a
 * refresh keeps the same section, keeps provider drafts alive while switching
 * tabs (the form hook lives here), and renders the focused tab content.
 */
export function SettingsTabs({
  options,
  settings,
  onProviderSaved,
  onEnvironmentChanged,
}: SettingsTabsProps): React.JSX.Element {
  const [searchParams, setSearchParams] = useSearchParams();
  const form = useProviderSettingsForm(settings, onProviderSaved);
  // Cookie flags live above the tab panels so uploading/deleting a cookie and
  // switching tabs cannot resurrect stale configured/delete-button state.
  const [cookies, setCookies] = useState<Record<CookieSite, boolean>>(() => ({
    youtube: settings.cookies.youtube.configured,
    bilibili: settings.cookies.bilibili.configured,
  }));
  const activeTab = resolveSettingsTab(searchParams.get("tab"));

  const handleTabChange = (nextTab: string) => {
    const next = new URLSearchParams(searchParams);
    next.set("tab", nextTab);
    setSearchParams(next);
  };

  const idBase = "settings-tabs";
  const panelId = "settings-panel";
  return (
    <div className="flex flex-col gap-4">
      <Tabs
        items={SETTINGS_TABS}
        value={activeTab}
        onChange={handleTabChange}
        ariaLabel="设置分类"
        idBase={idBase}
        panelId={panelId}
      />
      <div
        role="tabpanel"
        id={panelId}
        aria-labelledby={tabId(idBase, activeTab)}
        className="flex flex-col gap-5"
      >
        {activeTab === "models" ? <ModelsTab form={form} /> : null}
        {activeTab === "local" ? (
          <LocalAsrTab
            form={form}
            options={options}
            onOpenEnvironment={() => handleTabChange("environment")}
          />
        ) : null}
        {activeTab === "environment" ? <EnvironmentTab onChanged={onEnvironmentChanged} /> : null}
        {activeTab === "storage" ? (
          <StorageTab
            options={options}
            cookies={cookies}
            onCookieChange={(site, configured) =>
              setCookies((previous) => ({ ...previous, [site]: configured }))
            }
            form={form}
            onProviderSaved={onProviderSaved}
          />
        ) : null}
        {activeTab === "general" ? <GeneralTab limits={settings.limits} /> : null}
        {activeTab === "logs" ? <LogsTab /> : null}
      </div>
    </div>
  );
}
