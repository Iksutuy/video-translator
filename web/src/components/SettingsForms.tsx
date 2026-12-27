import { useId, useRef, useState, type ChangeEvent, type ReactNode } from "react";

import { api, getErrorMessage } from "../api/client";
import type {
  CookieSite,
  OptionsResponse,
  ProviderSettings,
  ProviderTestResult,
  SettingsResponse,
  TestProviderName,
  UploadBackend,
} from "../api/types";
import { cn } from "../lib/cn";
import { clampNumber } from "../lib/numbers";
import { withCurrent } from "../lib/select";
import { formatVoiceCatalog, parseVoiceCatalog } from "../lib/settings";
import { CheckIcon, InfoIcon, MinusIcon, TrashIcon, UploadIcon, WarningIcon } from "./icons";
import { SecretInput } from "./SecretInput";
import { Button } from "./ui/Button";
import { Card } from "./ui/Card";
import { Checkbox } from "./ui/Checkbox";
import { Chip } from "./ui/Chip";
import { Dialog } from "./ui/Dialog";
import { Select, type SelectOption } from "./ui/Select";
import { TextField } from "./ui/TextField";
import { useToast } from "./ui/Toast";

/** Provider sections editable on the Settings page. */
export type ProviderKey = keyof ProviderSettings;

/** Props for {@link SettingsForms}. */
export interface SettingsFormsProps {
  /** `/api/v1/options` used for local ASR models and upload backend labels. */
  options: OptionsResponse;
  /** Masked settings loaded from `GET /api/v1/settings`. */
  settings: SettingsResponse;
  /** Called after a provider save / cookie change so the shell can refresh capabilities. */
  onProviderSaved?: (provider: ProviderKey) => void;
}

const PROVIDER_LABELS: Record<ProviderKey, string> = {
  llm: "云翻译（LLM）",
  asr_cloud: "云 ASR",
  tts_cloud: "云 TTS",
  local_asr: "本地 ASR",
  upload: "上传",
};

/** Maps provider sections to the `/settings/test` provider literal. */
const TEST_PROVIDER_KEYS: Record<ProviderKey, TestProviderName> = {
  llm: "llm",
  asr_cloud: "asr_cloud",
  tts_cloud: "tts_cloud",
  local_asr: "local_asr",
  upload: "upload",
};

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

const COOKIE_SITES: CookieSite[] = ["youtube", "bilibili"];

const COOKIE_SITE_LABELS: Record<CookieSite, string> = {
  youtube: "YouTube",
  bilibili: "哔哩哔哩",
};

/** Deep-copy provider settings so drafts never mutate the loaded snapshot. */
function cloneProviderSettings(providers: ProviderSettings): ProviderSettings {
  return JSON.parse(JSON.stringify(providers)) as ProviderSettings;
}

interface ProviderCardProps {
  id: string;
  title: string;
  description: string;
  children: ReactNode;
  footer: ReactNode;
}

/** Section card shared by every provider form: title, help text, fields, sticky-looking footer. */
function ProviderCard({ id, title, description, children, footer }: ProviderCardProps): React.JSX.Element {
  return (
    <Card padding="md" role="region" aria-labelledby={id}>
      <h2 id={id} className="font-pop-display text-pop-title text-on-surface">
        {title}
      </h2>
      <p className="mt-1 text-pop-label text-on-surface-variant">{description}</p>
      <div className="mt-4 flex flex-col gap-4">{children}</div>
      <div className="mt-4 border-t-2 border-pop-line pt-4">{footer}</div>
    </Card>
  );
}

interface CookieRowProps {
  site: CookieSite;
  configured: boolean;
  onConfiguredChange: (site: CookieSite, configured: boolean) => void;
  onProviderSaved?: (provider: ProviderKey) => void;
}

/**
 * One cookie target row: status chip, native file picker, upload button and a
 * confirmed delete action (Dialog). The file is sent as multipart field `file`.
 */
function CookieRow({ site, configured, onConfiguredChange, onProviderSaved }: CookieRowProps): React.JSX.Element {
  const { toast } = useToast();
  const inputId = useId();
  const headingId = `${inputId}-heading`;
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const label = COOKIE_SITE_LABELS[site];

  const handleFileChange = (event: ChangeEvent<HTMLInputElement>) => {
    setFile(event.target.files?.[0] ?? null);
    setError(null);
  };

  const handleUpload = async () => {
    if (!file) {
      return;
    }
    setUploading(true);
    setError(null);
    try {
      const result = await api.uploadCookie(site, file);
      onConfiguredChange(site, result.configured);
      setFile(null);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
      toast(`${label} Cookie 已更新`, { tone: "success" });
      onProviderSaved?.("upload");
    } catch (uploadError) {
      const message = getErrorMessage(uploadError);
      setError(message);
      toast(message, { tone: "error" });
    } finally {
      setUploading(false);
    }
  };

  const handleDelete = async () => {
    setDeleting(true);
    setError(null);
    try {
      const result = await api.deleteCookie(site);
      onConfiguredChange(site, result.configured);
      setConfirmOpen(false);
      toast(`${label} Cookie 已删除`, { tone: "success" });
      onProviderSaved?.("upload");
    } catch (deleteError) {
      const message = getErrorMessage(deleteError);
      setError(message);
      toast(message, { tone: "error" });
    } finally {
      setDeleting(false);
    }
  };

  return (
    <section aria-labelledby={headingId} className="rounded-card border-2 border-outline bg-surface-container-lowest p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id={headingId} className="font-pop-display text-pop-title text-on-surface">
          {label}
        </h3>
        {configured ? (
          <Chip tone="success" icon={<CheckIcon className="size-3.5" />}>
            已配置
          </Chip>
        ) : (
          <Chip tone="neutral" icon={<MinusIcon className="size-3.5" />}>
            未配置
          </Chip>
        )}
      </div>
      <p className="mt-1 text-pop-label text-on-surface-variant">
        上传浏览器导出的 Netscape 格式 cookies.txt（UTF-8，≤ 1MB）；Cookie 加密保存，仅用于下载需要登录的视频。
      </p>
      <div className="mt-3 flex flex-col gap-2">
        <label htmlFor={inputId} className="text-pop-label font-semibold text-on-surface">
          选择 Cookie 文件
        </label>
        <input
          ref={fileInputRef}
          id={inputId}
          type="file"
          accept=".txt,text/plain"
          onChange={handleFileChange}
          aria-label={`选择 ${label} Cookie 文件`}
          className="block w-full cursor-pointer rounded-field border-2 border-outline bg-surface-container-lowest text-pop-label text-on-surface-variant file:mr-3 file:min-h-11 file:cursor-pointer file:border-0 file:border-r-2 file:border-pop-line file:bg-surface-container-high file:px-4 file:font-semibold file:text-on-surface"
        />
      </div>
      {error ? (
        <p role="alert" className="mt-2 flex items-start gap-1.5 text-pop-label font-semibold text-error">
          <WarningIcon className="mt-0.5 size-4" />
          <span>{error}</span>
        </p>
      ) : null}
      <div className="mt-3 flex flex-wrap gap-2">
        <Button
          variant="tonal"
          loading={uploading}
          disabled={!file || deleting}
          onClick={() => void handleUpload()}
        >
          <UploadIcon className="size-4" />
          上传 Cookie
        </Button>
        <Button
          variant="outlined"
          loading={deleting}
          disabled={!configured || uploading}
          onClick={() => setConfirmOpen(true)}
        >
          <TrashIcon className="size-4" />
          删除 Cookie
        </Button>
      </div>
      <Dialog
        open={confirmOpen}
        onClose={() => setConfirmOpen(false)}
        title={`删除 ${label} Cookie？`}
        description="删除后，需要登录的视频将无法下载；可随时重新上传 cookies.txt 恢复。"
        footer={
          <>
            <Button variant="outlined" onClick={() => setConfirmOpen(false)} disabled={deleting}>
              取消
            </Button>
            <Button variant="danger" loading={deleting} onClick={() => void handleDelete()}>
              删除 Cookie
            </Button>
          </>
        }
      />
    </section>
  );
}

/**
 * Settings provider forms: LLM, cloud ASR, cloud TTS, local ASR, upload
 * (local / S3 / WebDAV) and cookies. Secrets are always rendered through
 * {@link SecretInput} and the server mask (`••••`) is sent back unchanged so the
 * backend preserves stored secrets. Each provider has 「测试连接」(save + test)
 * and 「保存」 at the bottom of its section.
 */
export function SettingsForms({ options, settings, onProviderSaved }: SettingsFormsProps): React.JSX.Element {
  const { toast } = useToast();
  const [drafts, setDrafts] = useState<ProviderSettings>(() => cloneProviderSettings(settings.providers));
  const [cookies, setCookies] = useState<Record<CookieSite, boolean>>(() => ({
    youtube: settings.cookies.youtube.configured,
    bilibili: settings.cookies.bilibili.configured,
  }));
  const [voiceCatalogText, setVoiceCatalogText] = useState(() =>
    formatVoiceCatalog(settings.providers.tts_cloud.voice_catalog),
  );
  const [saving, setSaving] = useState<ProviderKey | null>(null);
  const [testing, setTesting] = useState<ProviderKey | null>(null);
  const [testResults, setTestResults] = useState<Partial<Record<ProviderKey, ProviderTestResult>>>({});
  const [errors, setErrors] = useState<Partial<Record<ProviderKey, string>>>({});
  const anyBusy = saving !== null || testing !== null;

  const patchProvider = <K extends ProviderKey>(key: K, patch: Partial<ProviderSettings[K]>) => {
    setDrafts((previous) => ({ ...previous, [key]: { ...previous[key], ...patch } }) as ProviderSettings);
  };

  /** Payload sent to PUT /settings for one provider. TTS keeps legacy `voice` in sync with the default voice. */
  const buildPayload = (key: ProviderKey): ProviderSettings[ProviderKey] | Record<string, unknown> => {
    if (key === "tts_cloud") {
      return { ...drafts.tts_cloud, voice: drafts.tts_cloud.default_voice };
    }
    return drafts[key];
  };

  /**
   * Save a provider (and optionally test it afterwards). The test button saves
   * first because `/settings/test` validates the stored configuration.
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
      setDrafts((previous) => ({ ...previous, [key]: response.providers[key] }) as ProviderSettings);
      if (key === "tts_cloud") {
        setVoiceCatalogText(formatVoiceCatalog(response.providers.tts_cloud.voice_catalog));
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

  const renderFooter = (key: ProviderKey): ReactNode => {
    const result = testResults[key];
    const error = errors[key];
    return (
      <div className="flex flex-col gap-3">
        <div aria-live="polite" className="min-h-6">
          {error ? (
            <p role="alert" className="flex items-start gap-1.5 text-pop-label font-semibold text-error">
              <WarningIcon className="mt-0.5 size-4 shrink-0" />
              <span>{error}</span>
            </p>
          ) : result ? (
            <p
              className={cn(
                "flex items-start gap-1.5 text-pop-label font-semibold",
                result.ok ? "text-success" : "text-error",
              )}
            >
              {result.ok ? (
                <CheckIcon className="mt-0.5 size-4 shrink-0" />
              ) : (
                <WarningIcon className="mt-0.5 size-4 shrink-0" />
              )}
              <span>{result.message}</span>
            </p>
          ) : (
            <p className="flex items-start gap-1.5 text-pop-label text-on-surface-variant">
              <InfoIcon className="mt-0.5 size-4 shrink-0" />
              <span>「测试连接」会先保存当前配置，再校验服务是否可用。</span>
            </p>
          )}
        </div>
        <div className="flex flex-wrap justify-end gap-2">
          <Button
            variant="outlined"
            loading={testing === key}
            disabled={anyBusy}
            onClick={() => void runProviderAction(key, "test")}
          >
            测试连接
          </Button>
          <Button loading={saving === key} disabled={anyBusy} onClick={() => void runProviderAction(key, "save")}>
            保存
          </Button>
        </div>
      </div>
    );
  };

  const localModelOptions = withCurrent(
    options.local_asr_models.map((model) => ({ value: model.id, label: model.label })),
    drafts.local_asr.model,
  );
  const uploadBackendOptions: SelectOption[] = options.upload_backends.map((backend) => ({
    value: backend.value,
    label: `${backend.label}${backend.configured ? "（已配置）" : "（未配置）"}`,
  }));

  return (
    <div className="flex flex-col gap-5">
      <div className="grid gap-4 lg:grid-cols-2">
        <ProviderCard
          id="settings-llm-heading"
          title="云翻译（LLM）"
          description="OpenAI 兼容接口，用于字幕翻译。未配置时无法完成翻译阶段。"
          footer={renderFooter("llm")}
        >
          <TextField
            label="Base URL"
            value={drafts.llm.base_url}
            onChange={(next) => patchProvider("llm", { base_url: next })}
            helperText="OpenAI 兼容 API 的基础地址。"
          />
          <SecretInput
            label="API Key"
            value={drafts.llm.api_key}
            onChange={(next) => patchProvider("llm", { api_key: next })}
            configured={drafts.llm.api_key !== ""}
          />
          <TextField
            label="模型"
            value={drafts.llm.model}
            onChange={(next) => patchProvider("llm", { model: next })}
            helperText="填写服务商提供的模型 ID；任务选项可临时覆盖。"
          />
          <div className="grid gap-4 sm:grid-cols-2">
            <TextField
              label="请求超时（秒）"
              type="number"
              min={5}
              max={600}
              step={5}
              value={String(drafts.llm.timeout_s)}
              onChange={(next) => patchProvider("llm", { timeout_s: clampNumber(next, 5, 600, 120) })}
              helperText="5 – 600 秒。"
            />
            <Checkbox
              label="JSON 模式"
              checked={drafts.llm.json_mode}
              onChange={(event) => patchProvider("llm", { json_mode: event.target.checked })}
              helperText="要求模型返回严格 JSON；服务不支持时请关闭。"
            />
          </div>
        </ProviderCard>

        <ProviderCard
          id="settings-asr-heading"
          title="云 ASR"
          description="没有平台字幕或强制 ASR 时使用；未配置时回退到本地 ASR（GPU 优先，其次 CPU）。"
          footer={renderFooter("asr_cloud")}
        >
          <TextField
            label="Base URL"
            value={drafts.asr_cloud.base_url}
            onChange={(next) => patchProvider("asr_cloud", { base_url: next })}
            helperText="OpenAI 兼容的音频转写接口地址。"
          />
          <SecretInput
            label="API Key"
            value={drafts.asr_cloud.api_key}
            onChange={(next) => patchProvider("asr_cloud", { api_key: next })}
            configured={drafts.asr_cloud.api_key !== ""}
          />
          <TextField
            label="模型"
            value={drafts.asr_cloud.model}
            onChange={(next) => patchProvider("asr_cloud", { model: next })}
            helperText="服务商提供的转写模型 ID。"
          />
        </ProviderCard>

        <ProviderCard
          id="settings-tts-heading"
          title="云 TTS"
          description="可选配音轨。未配置时任务选项中配音被禁用，字幕、翻译与压制不受影响。"
          footer={renderFooter("tts_cloud")}
        >
          <TextField
            label="Base URL"
            value={drafts.tts_cloud.base_url}
            onChange={(next) => patchProvider("tts_cloud", { base_url: next })}
            helperText="OpenAI 兼容的语音合成接口地址。"
          />
          <SecretInput
            label="API Key"
            value={drafts.tts_cloud.api_key}
            onChange={(next) => patchProvider("tts_cloud", { api_key: next })}
            configured={drafts.tts_cloud.api_key !== ""}
          />
          <div className="grid gap-4 sm:grid-cols-2">
            <TextField
              label="模型"
              value={drafts.tts_cloud.model}
              onChange={(next) => patchProvider("tts_cloud", { model: next })}
              helperText="服务商提供的 TTS 模型 ID。"
            />
            <TextField
              label="默认音色"
              value={drafts.tts_cloud.default_voice}
              onChange={(next) => patchProvider("tts_cloud", { default_voice: next })}
              helperText="任务未指定音色时使用；会同步写入旧版 voice 字段。"
            />
            <TextField
              label="音频格式"
              value={drafts.tts_cloud.response_format}
              onChange={(next) => patchProvider("tts_cloud", { response_format: next })}
              helperText="以服务商支持为准，例如 mp3 / wav。"
            />
          </div>
          <TextField
            label="音色目录"
            multiline
            rows={4}
            value={voiceCatalogText}
            onChange={(next) => {
              setVoiceCatalogText(next);
              patchProvider("tts_cloud", { voice_catalog: parseVoiceCatalog(next) });
            }}
            placeholder={"例如：voice-1 | 温柔女声"}
            helperText="每行一个音色：`id` 或 `id | 显示名`；保存后出现在任务选项的音色列表。"
          />
        </ProviderCard>

        <ProviderCard
          id="settings-local-asr-heading"
          title="本地 ASR"
          description="faster-whisper 本地识别；没有云 ASR 或选择本地方式时使用。"
          footer={renderFooter("local_asr")}
        >
          <Select
            label="设备"
            value={drafts.local_asr.device}
            onChange={(next) => patchProvider("local_asr", { device: next })}
            options={LOCAL_DEVICE_OPTIONS}
            helperText="「测试连接」会校验所选设备；实际任务按 ASR 方式（本地 GPU / CPU）决定设备。"
          />
          <Select
            label="默认模型"
            value={drafts.local_asr.model}
            onChange={(next) => patchProvider("local_asr", { model: next })}
            options={localModelOptions}
            helperText="本地 ASR 使用的模型；首次使用会自动下载。"
          />
          <Select
            label="计算精度"
            value={drafts.local_asr.compute_type}
            onChange={(next) => patchProvider("local_asr", { compute_type: next })}
            options={COMPUTE_TYPE_OPTIONS}
            helperText="auto 会在 GPU 上使用 float16、CPU 上使用 int8。"
          />
        </ProviderCard>
      </div>

      <ProviderCard
        id="settings-upload-heading"
        title="上传"
        description="成片与字幕默认上传到所选存储后端；任务选项可临时覆盖目标。"
        footer={renderFooter("upload")}
      >
        <Select
          label="默认上传后端"
          value={drafts.upload.backend}
          onChange={(next) => patchProvider("upload", { backend: next as UploadBackend })}
          options={uploadBackendOptions}
          helperText="任务选项选择「跟随设置」时使用此后端。"
        />
        {drafts.upload.backend === "local" ? (
          <TextField
            label="本地目录"
            value={drafts.upload.local.root}
            onChange={(next) => patchProvider("upload", { local: { ...drafts.upload.local, root: next } })}
            helperText="成片的本地输出目录；留空使用服务默认输出目录。"
          />
        ) : null}
        {drafts.upload.backend === "s3" ? (
          <>
            <div className="grid gap-4 md:grid-cols-2">
              <TextField
                label="Endpoint URL"
                value={drafts.upload.s3.endpoint_url}
                onChange={(next) => patchProvider("upload", { s3: { ...drafts.upload.s3, endpoint_url: next } })}
                helperText="S3 兼容服务的 Endpoint，例如自建 MinIO 地址。"
              />
              <TextField
                label="Region"
                value={drafts.upload.s3.region}
                onChange={(next) => patchProvider("upload", { s3: { ...drafts.upload.s3, region: next } })}
                helperText="存储桶所在区域。"
              />
              <SecretInput
                label="Access Key"
                value={drafts.upload.s3.access_key}
                onChange={(next) => patchProvider("upload", { s3: { ...drafts.upload.s3, access_key: next } })}
                configured={drafts.upload.s3.access_key !== ""}
              />
              <SecretInput
                label="Secret Key"
                value={drafts.upload.s3.secret_key}
                onChange={(next) => patchProvider("upload", { s3: { ...drafts.upload.s3, secret_key: next } })}
                configured={drafts.upload.s3.secret_key !== ""}
              />
              <TextField
                label="Bucket"
                value={drafts.upload.s3.bucket}
                onChange={(next) => patchProvider("upload", { s3: { ...drafts.upload.s3, bucket: next } })}
                helperText="目标存储桶名称。"
              />
              <TextField
                label="前缀"
                value={drafts.upload.s3.prefix}
                onChange={(next) => patchProvider("upload", { s3: { ...drafts.upload.s3, prefix: next } })}
                helperText="可选；对象键的固定前缀。"
              />
            </div>
            <Checkbox
              label="路径风格访问（path-style）"
              checked={drafts.upload.s3.path_style}
              onChange={(event) =>
                patchProvider("upload", { s3: { ...drafts.upload.s3, path_style: event.target.checked } })
              }
              helperText="部分自建 S3 兼容服务（如 MinIO）需要开启。"
            />
          </>
        ) : null}
        {drafts.upload.backend === "webdav" ? (
          <div className="grid gap-4 md:grid-cols-2">
            <TextField
              label="Base URL"
              value={drafts.upload.webdav.base_url}
              onChange={(next) => patchProvider("upload", { webdav: { ...drafts.upload.webdav, base_url: next } })}
              helperText="WebDAV 服务的访问地址。"
            />
            <TextField
              label="用户名"
              value={drafts.upload.webdav.username}
              onChange={(next) => patchProvider("upload", { webdav: { ...drafts.upload.webdav, username: next } })}
            />
            <SecretInput
              label="密码"
              value={drafts.upload.webdav.password}
              onChange={(next) => patchProvider("upload", { webdav: { ...drafts.upload.webdav, password: next } })}
              configured={drafts.upload.webdav.password !== ""}
            />
            <TextField
              label="根路径"
              value={drafts.upload.webdav.root_path}
              onChange={(next) => patchProvider("upload", { webdav: { ...drafts.upload.webdav, root_path: next } })}
              helperText="可选；上传文件的远程根目录。"
            />
          </div>
        ) : null}
      </ProviderCard>

      <Card padding="md" role="region" aria-labelledby="settings-cookies-heading">
        <h2 id="settings-cookies-heading" className="font-pop-display text-pop-title text-on-surface">
          Cookie
        </h2>
        <p className="mt-1 text-pop-label text-on-surface-variant">
          YouTube / 哔哩哔哩要求登录或风控校验时可上传 cookies.txt。Cookie 使用加密存储，只在下载阶段生成临时文件并自动删除。
        </p>
        <div className="mt-4 grid gap-4 lg:grid-cols-2">
          {COOKIE_SITES.map((site) => (
            <CookieRow
              key={site}
              site={site}
              configured={cookies[site]}
              onConfiguredChange={(changedSite, configured) =>
                setCookies((previous) => ({ ...previous, [changedSite]: configured }))
              }
              onProviderSaved={onProviderSaved}
            />
          ))}
        </div>
      </Card>
    </div>
  );
}
