import { useEffect, useState } from "react";

import { api, getErrorMessage } from "../../api/client";
import type { ModelCapability, ProviderPresetsResponse } from "../../api/types";
import { WarningIcon } from "../icons";
import { Tabs, tabId, type TabItem } from "../ui/Tabs";
import { ModelProviderForm } from "./ModelProviderForm";
import type { ProviderSettingsFormState } from "./useProviderSettingsForm";

const MODEL_SUB_TABS: TabItem[] = [
  { id: "llm", label: "LLM" },
  { id: "asr_cloud", label: "云 ASR" },
  { id: "tts_cloud", label: "云 TTS" },
];

const EMPTY_PRESETS: ProviderPresetsResponse = { llm: [], asr_cloud: [], tts_cloud: [] };

/** Props for {@link ModelsTab}. */
export interface ModelsTabProps {
  /** Shared provider draft state. */
  form: ProviderSettingsFormState;
}

/**
 * 模型服务 tab: sub-tabs for LLM / 云 ASR / 云 TTS. Loads provider presets from
 * `GET /api/v1/settings/presets` once (non-fatal: manual editing still works
 * when the request fails) and renders the focused provider form for the active
 * capability.
 */
export function ModelsTab({ form }: ModelsTabProps): React.JSX.Element {
  const [subTab, setSubTab] = useState<ModelCapability>("llm");
  const [presets, setPresets] = useState<ProviderPresetsResponse>(EMPTY_PRESETS);
  const [presetsError, setPresetsError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .getPresets()
      .then((response) => {
        if (!cancelled) {
          setPresets({
            llm: response.llm ?? [],
            asr_cloud: response.asr_cloud ?? [],
            tts_cloud: response.tts_cloud ?? [],
          });
          setPresetsError(null);
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setPresetsError(getErrorMessage(error));
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const panelId = "settings-models-panel";
  const idBase = "settings-models-tabs";
  return (
    <div className="flex flex-col gap-4">
      <Tabs
        items={MODEL_SUB_TABS}
        value={subTab}
        onChange={(id) => setSubTab(id as ModelCapability)}
        ariaLabel="模型服务分类"
        idBase={idBase}
        panelId={panelId}
      />
      <div
        role="tabpanel"
        id={panelId}
        aria-labelledby={tabId(idBase, subTab)}
        className="flex flex-col gap-4"
      >
        {presetsError ? (
          <p
            role="status"
            className="flex items-start gap-1.5 rounded-field border-2 border-pop-line bg-surface-container-lowest p-3 text-pop-label text-on-surface-variant"
          >
            <WarningIcon className="mt-0.5 size-4 shrink-0" />
            <span>预设列表加载失败：{presetsError}。仍可手动填写服务商配置。</span>
          </p>
        ) : null}
        <ModelProviderForm key={subTab} providerKey={subTab} form={form} presets={presets[subTab]} />
      </div>
    </div>
  );
}
