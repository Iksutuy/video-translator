import { useState } from "react";

import { api, getErrorMessage } from "../../api/client";
import type {
  AsrCloudSettings,
  LlmSettings,
  ModelCapability,
  ModelFetchRequest,
  PresetModelEntry,
  ProviderPreset,
  TtsCloudSettings,
} from "../../api/types";
import { clampNumber } from "../../lib/numbers";
import { withCurrent } from "../../lib/select";
import {
  CUSTOM_PROVIDER_LABEL,
  DEFAULT_PROVIDER_ID,
  formatVoiceCatalog,
  isMaskedSecret,
  parseVoiceCatalog,
} from "../../lib/settings";
import { CheckIcon, ExternalLinkIcon, InfoIcon, RefreshIcon, WarningIcon } from "../icons";
import { SecretInput } from "../SecretInput";
import { Button } from "../ui/Button";
import { Checkbox } from "../ui/Checkbox";
import { Select } from "../ui/Select";
import { TextField } from "../ui/TextField";
import { ProviderCard, ProviderFooter } from "./ProviderCard";
import type { ProviderSettingsFormState } from "./useProviderSettingsForm";

type CloudPatch = Partial<LlmSettings> | Partial<AsrCloudSettings> | Partial<TtsCloudSettings>;

interface CapabilityCardMeta {
  id: string;
  title: string;
  description: string;
}

const CARD_META: Record<ModelCapability, CapabilityCardMeta> = {
  llm: {
    id: "settings-llm-heading",
    title: "云翻译（LLM）",
    description: "OpenAI 兼容接口，用于字幕翻译。未配置时无法完成翻译阶段。",
  },
  asr_cloud: {
    id: "settings-asr-heading",
    title: "云 ASR",
    description: "没有平台字幕或强制 ASR 时使用；未配置时回退到本地 ASR（GPU 优先，其次 CPU）。",
  },
  tts_cloud: {
    id: "settings-tts-heading",
    title: "云 TTS",
    description: "可选配音轨。未配置时任务选项中配音被禁用，字幕、翻译与压制不受影响。",
  },
};

/** Result of the last 「自动获取模型」 call for one capability. */
interface FetchedCatalog {
  models: PresetModelEntry[];
  voices: PresetModelEntry[];
  source: "remote" | "preset";
  warning: string | null;
}

/** Props for {@link ModelProviderForm}. */
export interface ModelProviderFormProps {
  /** Capability rendered by this form. */
  providerKey: ModelCapability;
  /** Shared provider draft state. */
  form: ProviderSettingsFormState;
  /** Presets for this capability from `GET /api/v1/settings/presets`. */
  presets: ProviderPreset[];
}

/** Convert preset or fetched entries to `Select` options. */
function toModelOptions(entries: PresetModelEntry[]): Array<{ value: string; label: string }> {
  return entries.map((entry) => ({ value: entry.id, label: entry.label ?? entry.id }));
}

/**
 * Build the aria-live summary label for a model-discovery response.
 * Remote TTS catalogs carry voices from the backend preset, so the label says
 * so instead of implying the voices were fetched from the server.
 *
 * @param providerKey Capability that was queried.
 * @param fetched Last discovery result.
 * @returns Chinese summary text for the result panel.
 */
function fetchedSummary(providerKey: ModelCapability, fetched: FetchedCatalog): string {
  const voiceCount = fetched.voices.length;
  if (fetched.source === "preset") {
    return `已使用预设列表（${fetched.models.length} 个模型${voiceCount ? `、${voiceCount} 个音色` : ""}）`;
  }
  if (providerKey === "tts_cloud" && voiceCount > 0) {
    return `已从服务端获取 ${fetched.models.length} 个模型，音色来自预设（${voiceCount} 个）`;
  }
  return `已从服务端获取 ${fetched.models.length} 个模型${voiceCount ? `、${voiceCount} 个音色` : ""}`;
}

/**
 * One cloud provider form (LLM / ASR / TTS) with preset selection, workspace
 * field, remote model discovery and manual overrides. Selecting a preset
 * prefills base URL, provider id, model and (for TTS) voices; secrets stay
 * masked through {@link SecretInput}. 「保存」 / 「测试连接」 share the provider
 * footer used by every settings tab.
 */
export function ModelProviderForm({ providerKey, form, presets }: ModelProviderFormProps): React.JSX.Element {
  const [fetching, setFetching] = useState(false);
  const [fetched, setFetched] = useState<FetchedCatalog | null>(null);
  const [fetchError, setFetchError] = useState<string | null>(null);
  const draft = form.drafts[providerKey];
  const meta = CARD_META[providerKey];

  /** Patch fields shared by the cloud capability drafts. */
  const patch = (changes: CloudPatch) => {
    form.patchProvider(providerKey, changes);
  };

  const activePreset = presets.find((preset) => preset.id === draft.provider_id) ?? null;
  // Native Bailian requires a workspace even if the preset list itself failed
  // to load; otherwise the required field would be hidden and uneditable.
  const requiresWorkspace =
    activePreset?.fields.includes("workspace_id") ??
    (providerKey !== "llm" && draft.provider_id === "bailian");
  const showWorkspace = requiresWorkspace || (!activePreset && draft.workspace_id !== "");

  const presetOptions = (() => {
    const options = presets.map((preset) => ({ value: preset.id, label: preset.label }));
    if (!options.some((option) => option.value === DEFAULT_PROVIDER_ID)) {
      options.push({ value: DEFAULT_PROVIDER_ID, label: CUSTOM_PROVIDER_LABEL });
    }
    return withCurrent(options, draft.provider_id);
  })();

  /**
   * Apply a preset to the draft. Unknown ids (not in the fetched preset list)
   * only change `provider_id`, preserving the saved base URL and model.
   */
  const handlePresetChange = (nextId: string) => {
    setFetched(null);
    setFetchError(null);
    const preset = presets.find((entry) => entry.id === nextId);
    if (!preset) {
      patch({ provider_id: nextId });
      return;
    }
    const defaultModel = preset.default_model || preset.models[0]?.id || draft.model;
    // Switching from a preset back to the free-form OpenAI-compatible entry
    // must not discard the user's custom base URL/model/voices.
    const switchingToCustom =
      preset.id === DEFAULT_PROVIDER_ID && draft.provider_id !== DEFAULT_PROVIDER_ID;
    const changes: CloudPatch = {
      provider_id: preset.id,
      base_url: switchingToCustom ? draft.base_url : preset.base_url,
      model: switchingToCustom ? draft.model : defaultModel,
    };
    if (providerKey === "tts_cloud" && preset.voices.length > 0) {
      const catalog = preset.voices.map((voice) => ({ id: voice.id, label: voice.label ?? voice.id }));
      const ttsChanges: Partial<TtsCloudSettings> = {
        voice_catalog: catalog,
        default_voice:
          preset.default_voice || preset.voices[0]?.id || form.drafts.tts_cloud.default_voice,
      };
      form.setVoiceCatalogText(formatVoiceCatalog(catalog));
      patch({ ...changes, ...ttsChanges });
      return;
    }
    if (
      providerKey === "tts_cloud" &&
      preset.voices.length === 0 &&
      !switchingToCustom &&
      draft.provider_id !== preset.id
    ) {
      (changes as Partial<TtsCloudSettings>).voice_catalog = [];
      (changes as Partial<TtsCloudSettings>).default_voice = "";
    }
    patch(changes);
  };

  /**
   * Call `POST /settings/models` with the current draft. The API key is sent
   * only when the user typed a new value; masked/blank values are omitted so
   * the backend reuses the stored secret.
   */
  const handleFetchModels = async () => {
    setFetching(true);
    setFetchError(null);
    setFetched(null);
    try {
      const payload: ModelFetchRequest = {
        capability: providerKey,
        provider_id: draft.provider_id || DEFAULT_PROVIDER_ID,
        base_url: draft.base_url,
      };
      if (draft.workspace_id) {
        payload.workspace_id = draft.workspace_id;
      }
      if (draft.api_key && !isMaskedSecret(draft.api_key)) {
        payload.api_key = draft.api_key;
      }
      const response = await api.fetchModels(payload);
      setFetched({
        models: response.models ?? [],
        voices: response.voices ?? [],
        source: response.source,
        warning: response.warning ?? null,
      });
    } catch (error) {
      setFetchError(getErrorMessage(error));
    } finally {
      setFetching(false);
    }
  };

  const fetchedModels = fetched?.models ?? [];
  const fetchedVoices = fetched?.voices ?? [];
  const modelSelectOptions = withCurrent(toModelOptions(fetchedModels), draft.model);
  const voiceSelectOptions = withCurrent(toModelOptions(fetchedVoices), form.drafts.tts_cloud.default_voice);
  const sourceLabel = fetched ? fetchedSummary(providerKey, fetched) : "";
  const fetchHint =
    providerKey === "tts_cloud"
      ? "按当前服务商、地址与密钥获取模型列表；音色沿用预设，失败时回退预设列表。"
      : "按当前服务商、地址与密钥拉取模型列表；失败时回退预设列表。";

  return (
    <ProviderCard
      id={meta.id}
      title={meta.title}
      description={meta.description}
      footer={<ProviderFooter providerKey={providerKey} form={form} />}
    >
      <Select
        label="服务商预设"
        value={draft.provider_id}
        onChange={handlePresetChange}
        options={presetOptions}
        helperText={
          activePreset
            ? activePreset.notes || "选择预设会自动填入 Base URL 与默认模型，仍可手动修改。"
            : "未找到对应预设，保留当前配置；可继续手动填写。"
        }
      />
      {activePreset?.docs_url ? (
        <a
          href={activePreset.docs_url}
          target="_blank"
          rel="noreferrer noopener"
          className="inline-flex min-h-11 items-center gap-1 self-start text-pop-label font-semibold text-secondary underline"
        >
          <ExternalLinkIcon className="size-4" />
          服务商文档
        </a>
      ) : null}
      <TextField
        label="Base URL"
        value={draft.base_url}
        onChange={(next) => patch({ base_url: next })}
        helperText="OpenAI 兼容 API 的基础地址；可手动填写自定义服务地址。"
      />
      <SecretInput
        label="API Key"
        value={draft.api_key}
        onChange={(next) => patch({ api_key: next })}
        configured={draft.api_key !== ""}
      />
      {showWorkspace ? (
        <TextField
          label="Workspace ID"
          value={draft.workspace_id}
          onChange={(next) => patch({ workspace_id: next })}
          helperText="百炼原生接口需要业务空间 ID；Base URL 中的 {WorkspaceId} 由后端替换。"
        />
      ) : null}
      <TextField
        label="模型"
        value={draft.model}
        onChange={(next) => patch({ model: next })}
        helperText="填写服务商提供的模型 ID；任务选项可临时覆盖。"
      />
      {fetchedModels.length > 0 ? (
        <Select
          label="可选模型"
          value={draft.model}
          onChange={(next) => patch({ model: next })}
          options={modelSelectOptions}
          placeholder={draft.model ? undefined : "请选择模型"}
          helperText="从自动获取的结果中选择，或在上方手动填写模型 ID。"
        />
      ) : null}
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="outlined" loading={fetching} disabled={form.anyBusy} onClick={() => void handleFetchModels()}>
          <RefreshIcon className="size-4" />
          自动获取模型
        </Button>
        <span className="text-pop-label text-on-surface-variant">
          {fetchHint}
        </span>
      </div>
      {fetched ? (
        <div
          aria-live="polite"
          className="rounded-field border-2 border-pop-line bg-surface-container-lowest p-3 text-pop-label"
        >
          <p className="flex items-start gap-1.5 font-semibold text-on-surface">
            {fetched.source === "remote" ? (
              <CheckIcon className="mt-0.5 size-4 shrink-0" />
            ) : (
              <InfoIcon className="mt-0.5 size-4 shrink-0" />
            )}
            <span>{sourceLabel}</span>
          </p>
          {fetched.warning ? (
            <p className="mt-1 flex items-start gap-1.5 text-on-surface-variant">
              <WarningIcon className="mt-0.5 size-4 shrink-0" />
              <span>{fetched.warning}</span>
            </p>
          ) : null}
        </div>
      ) : null}
      {fetchError ? (
        <p role="alert" className="flex items-start gap-1.5 text-pop-label font-semibold text-error">
          <WarningIcon className="mt-0.5 size-4 shrink-0" />
          <span>自动获取模型失败：{fetchError}</span>
        </p>
      ) : null}
      {providerKey === "llm" ? (
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField
            label="请求超时（秒）"
            type="number"
            min={5}
            max={600}
            step={5}
            value={String(form.drafts.llm.timeout_s)}
            onChange={(next) =>
              form.patchProvider("llm", { timeout_s: clampNumber(next, 5, 600, 120) })
            }
            helperText="5 – 600 秒。"
          />
          <Checkbox
            label="JSON 模式"
            checked={form.drafts.llm.json_mode}
            onChange={(event) => form.patchProvider("llm", { json_mode: event.target.checked })}
            helperText="要求模型返回严格 JSON；服务不支持时请关闭。"
          />
        </div>
      ) : null}
      {providerKey === "tts_cloud" ? (
        <>
          <div className="grid gap-4 sm:grid-cols-2">
            <TextField
              label="默认音色"
              value={form.drafts.tts_cloud.default_voice}
              onChange={(next) => form.patchProvider("tts_cloud", { default_voice: next })}
              helperText="任务未指定音色时使用；会同步写入旧版 voice 字段。"
            />
            <TextField
              label="音频格式"
              value={form.drafts.tts_cloud.response_format}
              onChange={(next) => form.patchProvider("tts_cloud", { response_format: next })}
              helperText="以服务商支持为准，例如 mp3 / wav。"
            />
          </div>
          {fetchedVoices.length > 0 ? (
            <Select
              label="可选音色"
              value={form.drafts.tts_cloud.default_voice}
              onChange={(next) => form.patchProvider("tts_cloud", { default_voice: next })}
              options={voiceSelectOptions}
              placeholder={
                form.drafts.tts_cloud.default_voice &&
                voiceSelectOptions.some((option) => option.value === form.drafts.tts_cloud.default_voice)
                  ? undefined
                  : "请选择音色"
              }
              helperText="从预设音色列表中选择，或在上方手动填写音色 ID。"
            />
          ) : null}
          <TextField
            label="音色目录"
            multiline
            rows={4}
            value={form.voiceCatalogText}
            onChange={(next) => {
              form.setVoiceCatalogText(next);
              form.patchProvider("tts_cloud", { voice_catalog: parseVoiceCatalog(next) });
            }}
            placeholder="例如：voice-1 | 温柔女声"
            helperText="每行一个音色：`id` 或 `id | 显示名`；保存后出现在任务选项的音色列表。"
          />
        </>
      ) : null}
    </ProviderCard>
  );
}
