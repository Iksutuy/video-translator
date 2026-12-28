import { useState } from "react";

import { api, getErrorMessage } from "../../api/client";
import type { ProviderSettings, ProviderTestResult, SettingsResponse, TestProviderName } from "../../api/types";
import { formatVoiceCatalog, normalizeProviderSettings } from "../../lib/settings";
import { useToast } from "../ui/Toast";

/** Provider sections editable on the Settings page. */
export type ProviderKey = keyof ProviderSettings;

/** Human-readable labels for provider sections (toasts and helper copy). */
export const PROVIDER_LABELS: Record<ProviderKey, string> = {
  llm: "云翻译（LLM）",
  asr_cloud: "云 ASR",
  tts_cloud: "云 TTS",
  local_asr: "本地 ASR",
  upload: "上传",
};

/** Maps provider sections to the `/settings/test` provider literal. */
export const TEST_PROVIDER_KEYS: Record<ProviderKey, TestProviderName> = {
  llm: "llm",
  asr_cloud: "asr_cloud",
  tts_cloud: "tts_cloud",
  local_asr: "local_asr",
  upload: "upload",
};

/** Shared provider draft/save/test state consumed by the settings tabs. */
export interface ProviderSettingsFormState {
  /** Editable deep copy of `settings.providers` with preset defaults filled in. */
  drafts: ProviderSettings;
  /** Textarea text for the TTS voice catalog. */
  voiceCatalogText: string;
  /** Update the voice catalog textarea text. */
  setVoiceCatalogText: (value: string) => void;
  /** Provider currently being saved, if any. */
  saving: ProviderKey | null;
  /** Provider currently being tested, if any. */
  testing: ProviderKey | null;
  /** True while any save/test request is in flight. */
  anyBusy: boolean;
  /** Last connection-test result per provider. */
  testResults: Partial<Record<ProviderKey, ProviderTestResult>>;
  /** Last error message per provider. */
  errors: Partial<Record<ProviderKey, string>>;
  /** Patch one provider draft immutably. */
  patchProvider: <K extends ProviderKey>(key: K, patch: Partial<ProviderSettings[K]>) => void;
  /** Save a provider (mask kept for secrets) and optionally test it afterwards. */
  runProviderAction: (key: ProviderKey, mode: "save" | "test") => Promise<void>;
}

/**
 * Manage provider settings drafts for the Settings page. The hook lives at the
 * tab container level so switching tabs preserves unsaved edits; saving a
 * provider updates the draft from the server response and triggers
 * `onProviderSaved` for capability refresh.
 *
 * @param settings Masked settings loaded from `GET /api/v1/settings`.
 * @param onProviderSaved Called after a provider save / cookie change.
 * @returns Draft state plus save/test actions.
 */
export function useProviderSettingsForm(
  settings: SettingsResponse,
  onProviderSaved?: (provider: ProviderKey) => void,
): ProviderSettingsFormState {
  const { toast } = useToast();
  const [drafts, setDrafts] = useState<ProviderSettings>(() => normalizeProviderSettings(settings.providers));
  const [voiceCatalogText, setVoiceCatalogText] = useState(() =>
    formatVoiceCatalog(settings.providers.tts_cloud.voice_catalog),
  );
  const [saving, setSaving] = useState<ProviderKey | null>(null);
  const [testing, setTesting] = useState<ProviderKey | null>(null);
  const [testResults, setTestResults] = useState<Partial<Record<ProviderKey, ProviderTestResult>>>({});
  const [errors, setErrors] = useState<Partial<Record<ProviderKey, string>>>({});
  const anyBusy = saving !== null || testing !== null;

  /** Patch one provider draft immutably. */
  const patchProvider = <K extends ProviderKey>(key: K, patch: Partial<ProviderSettings[K]>) => {
    setDrafts((previous) => ({ ...previous, [key]: { ...previous[key], ...patch } }) as ProviderSettings);
  };

  /**
   * Build the `PUT /settings` payload for one provider. TTS keeps the legacy
   * `voice` field in sync with the default voice; secrets stay masked/blank so
   * the backend preserves stored values.
   */
  const buildPayload = (key: ProviderKey): ProviderSettings[ProviderKey] | Record<string, unknown> => {
    if (key === "tts_cloud") {
      return { ...drafts.tts_cloud, voice: drafts.tts_cloud.default_voice };
    }
    return drafts[key];
  };

  /**
   * Save a provider (and optionally test it afterwards). The test button saves
   * first because `/settings/test` validates the stored configuration.
   *
   * @param key Provider section to save/test.
   * @param mode `save` or `test` (save then call `/settings/test`).
   */
  const runProviderAction = async (key: ProviderKey, mode: "save" | "test") => {
    if (mode === "save") {
      setSaving(key);
    } else {
      setTesting(key);
    }
    setErrors((previous) => ({ ...previous, [key]: undefined }));
    try {
      const response = await api.updateSettings({ [key]: buildPayload(key) });
      const normalized = normalizeProviderSettings(response.providers);
      setDrafts((previous) => ({ ...previous, [key]: normalized[key] }) as ProviderSettings);
      if (key === "tts_cloud") {
        setVoiceCatalogText(formatVoiceCatalog(normalized.tts_cloud.voice_catalog));
      }
      if (mode === "test") {
        const result = await api.testProvider(TEST_PROVIDER_KEYS[key]);
        setTestResults((previous) => ({ ...previous, [key]: result }));
        toast(result.ok ? `${PROVIDER_LABELS[key]}连接成功` : `${PROVIDER_LABELS[key]}测试失败：${result.message}`, {
          tone: result.ok ? "success" : "error",
        });
      } else {
        setTestResults((previous) => {
          const next = { ...previous };
          delete next[key];
          return next;
        });
        toast(`${PROVIDER_LABELS[key]}已保存`, { tone: "success" });
      }
      onProviderSaved?.(key);
    } catch (actionError) {
      const message = getErrorMessage(actionError);
      setErrors((previous) => ({ ...previous, [key]: message }));
      toast(message, { tone: "error" });
    } finally {
      if (mode === "save") {
        setSaving(null);
      } else {
        setTesting(null);
      }
    }
  };

  return {
    drafts,
    voiceCatalogText,
    setVoiceCatalogText,
    saving,
    testing,
    anyBusy,
    testResults,
    errors,
    patchProvider,
    runProviderAction,
  };
}
