import { useEffect, useState } from "react";

import { api, getErrorMessage } from "../../api/client";
import type { EnvironmentModel, OptionsResponse } from "../../api/types";
import { formatBytes } from "../../lib/format";
import { withCurrent } from "../../lib/select";
import { InfoIcon, WarningIcon } from "../icons";
import { Button } from "../ui/Button";
import { Select, type SelectOption } from "../ui/Select";
import { ProviderCard, ProviderFooter } from "./ProviderCard";
import type { ProviderSettingsFormState } from "./useProviderSettingsForm";

const LOCAL_DEVICE_OPTIONS: SelectOption[] = [
  { value: "auto", label: "自动（优先 CUDA）" },
  { value: "cuda", label: "CUDA（NVIDIA GPU）" },
  { value: "cpu", label: "CPU" },
];

const COMPUTE_TYPE_OPTIONS: SelectOption[] = [
  { value: "auto", label: "自动（GPU float16 / CPU int8）" },
  { value: "float16", label: "float16" },
  { value: "int8_float16", label: "int8_float16" },
  { value: "int8", label: "int8" },
  { value: "float32", label: "float32" },
];

/** Props for {@link LocalAsrTab}. */
export interface LocalAsrTabProps {
  /** Shared provider draft state. */
  form: ProviderSettingsFormState;
  /** `/api/v1/options` for the local model list. */
  options: OptionsResponse;
  /** Switch the settings page to the environment tab. */
  onOpenEnvironment: () => void;
}

/**
 * 本地 ASR tab: device/model/compute-type form plus installed-state hints from
 * `GET /api/v1/environment`. Environment loading is non-fatal: when it fails
 * the picker falls back to the plain `/options` labels and shows the error.
 */
export function LocalAsrTab({ form, options, onOpenEnvironment }: LocalAsrTabProps): React.JSX.Element {
  const [environmentModels, setEnvironmentModels] = useState<EnvironmentModel[] | null>(null);
  const [environmentLoading, setEnvironmentLoading] = useState(true);
  const [environmentError, setEnvironmentError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setEnvironmentLoading(true);
    api
      .getEnvironment()
      .then((status) => {
        if (!cancelled) {
          setEnvironmentModels(status.models);
          setEnvironmentError(null);
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) {
          setEnvironmentError(getErrorMessage(error));
        }
      })
      .finally(() => {
        if (!cancelled) {
          setEnvironmentLoading(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const environmentByName = new Map((environmentModels ?? []).map((model) => [model.name, model]));
  const currentModelId = form.drafts.local_asr.model;
  const currentEnvironmentModel = environmentByName.get(currentModelId);
  const localModelOptions = withCurrent(
    options.local_asr_models.map((model) => {
      const environmentModel = environmentByName.get(model.id);
      const installedSuffix = environmentModel ? (environmentModel.installed ? "（已安装）" : "（未安装）") : "";
      return { value: model.id, label: `${model.label}${installedSuffix}` };
    }),
    currentModelId,
  );

  let modelStatusText: string;
  if (environmentModels === null && environmentLoading) {
    modelStatusText = "正在读取模型安装状态…";
  } else if (environmentError) {
    modelStatusText = `运行环境信息不可用：${environmentError}`;
  } else if (currentEnvironmentModel) {
    modelStatusText = currentEnvironmentModel.installed
      ? `默认模型 ${currentEnvironmentModel.label} 已安装（${formatBytes(currentEnvironmentModel.size_bytes)}）。`
      : `默认模型 ${currentEnvironmentModel.label} 未安装（需下载约 ${formatBytes(currentEnvironmentModel.download_bytes)}）。`;
  } else {
    modelStatusText = "当前默认模型未在运行环境目录中；首次使用会自动下载。";
  }

  return (
    <ProviderCard
      id="settings-local-asr-heading"
      title="本地 ASR"
      description="faster-whisper 本地识别；没有云 ASR 或选择本地方式时使用。"
      footer={<ProviderFooter providerKey="local_asr" form={form} />}
    >
      <Select
        label="设备"
        value={form.drafts.local_asr.device}
        onChange={(next) => form.patchProvider("local_asr", { device: next })}
        options={LOCAL_DEVICE_OPTIONS}
        helperText="「测试连接」会校验所选设备；实际任务按 ASR 方式（本地 GPU / CPU）决定设备。"
      />
      <Select
        label="默认模型"
        value={currentModelId}
        onChange={(next) => form.patchProvider("local_asr", { model: next })}
        options={localModelOptions}
        helperText="本地 ASR 使用的模型；首次使用会自动下载。"
      />
      <Select
        label="计算精度"
        value={form.drafts.local_asr.compute_type}
        onChange={(next) => form.patchProvider("local_asr", { compute_type: next })}
        options={COMPUTE_TYPE_OPTIONS}
        helperText="auto 会在 GPU 上使用 float16、CPU 上使用 int8。"
      />
      <div className="rounded-field border-2 border-pop-line bg-surface-container-lowest p-3">
        <p className="flex items-start gap-1.5 text-pop-label text-on-surface">
          {environmentError ? (
            <WarningIcon className="mt-0.5 size-4 shrink-0" />
          ) : (
            <InfoIcon className="mt-0.5 size-4 shrink-0" />
          )}
          <span>{modelStatusText}</span>
        </p>
        <div className="mt-2">
          <Button variant="outlined" onClick={onOpenEnvironment}>
            前往运行环境
          </Button>
        </div>
      </div>
    </ProviderCard>
  );
}
