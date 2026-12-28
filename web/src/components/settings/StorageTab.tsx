import { useId, useRef, useState, type ChangeEvent } from "react";

import { api, getErrorMessage } from "../../api/client";
import type { CookieSite, OptionsResponse, UploadBackend } from "../../api/types";
import { CheckIcon, MinusIcon, TrashIcon, UploadIcon, WarningIcon } from "../icons";
import { SecretInput } from "../SecretInput";
import { Button } from "../ui/Button";
import { Card } from "../ui/Card";
import { Checkbox } from "../ui/Checkbox";
import { Chip } from "../ui/Chip";
import { Dialog } from "../ui/Dialog";
import { Select, type SelectOption } from "../ui/Select";
import { TextField } from "../ui/TextField";
import { useToast } from "../ui/Toast";
import { ProviderCard, ProviderFooter } from "./ProviderCard";
import type { ProviderKey, ProviderSettingsFormState } from "./useProviderSettingsForm";

const COOKIE_SITES: CookieSite[] = ["youtube", "bilibili"];

const COOKIE_SITE_LABELS: Record<CookieSite, string> = {
  youtube: "YouTube",
  bilibili: "哔哩哔哩",
};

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

/** Props for {@link StorageTab}. */
export interface StorageTabProps {
  /** `/api/v1/options` for upload backend labels. */
  options: OptionsResponse;
  /** Cookie configured flags owned by the settings container so tab switches keep them. */
  cookies: Record<CookieSite, boolean>;
  /** Update one cookie's configured flag after upload/delete. */
  onCookieChange: (site: CookieSite, configured: boolean) => void;
  /** Shared provider draft state. */
  form: ProviderSettingsFormState;
  /** Called after upload/cookie changes so the shell can refresh capabilities. */
  onProviderSaved?: (provider: ProviderKey) => void;
}

/**
 * 下载与上传 tab: default upload backend (local / S3 / WebDAV) plus YouTube and
 * Bilibili cookie management. Secrets remain masked; cookie uploads use
 * multipart form data and deletes require confirmation.
 */
export function StorageTab({ options, cookies, onCookieChange, form, onProviderSaved }: StorageTabProps): React.JSX.Element {
  const { drafts } = form;
  const uploadBackendOptions: SelectOption[] = options.upload_backends.map((backend) => ({
    value: backend.value,
    label: `${backend.label}${backend.configured ? "（已配置）" : "（未配置）"}`,
  }));

  return (
    <div className="flex flex-col gap-5">
      <ProviderCard
        id="settings-upload-heading"
        title="上传"
        description="成片与字幕默认上传到所选存储后端；任务选项可临时覆盖目标。"
        footer={<ProviderFooter providerKey="upload" form={form} />}
      >
        <Select
          label="默认上传后端"
          value={drafts.upload.backend}
          onChange={(next) => form.patchProvider("upload", { backend: next as UploadBackend })}
          options={uploadBackendOptions}
          helperText="任务选项选择「跟随设置」时使用此后端。"
        />
        {drafts.upload.backend === "local" ? (
          <TextField
            label="本地目录"
            value={drafts.upload.local.root}
            onChange={(next) => form.patchProvider("upload", { local: { ...drafts.upload.local, root: next } })}
            helperText="成片的本地输出目录；留空使用服务默认输出目录。"
          />
        ) : null}
        {drafts.upload.backend === "s3" ? (
          <>
            <div className="grid gap-4 md:grid-cols-2">
              <TextField
                label="Endpoint URL"
                value={drafts.upload.s3.endpoint_url}
                onChange={(next) =>
                  form.patchProvider("upload", { s3: { ...drafts.upload.s3, endpoint_url: next } })
                }
                helperText="S3 兼容服务的 Endpoint，例如自建 MinIO 地址。"
              />
              <TextField
                label="Region"
                value={drafts.upload.s3.region}
                onChange={(next) => form.patchProvider("upload", { s3: { ...drafts.upload.s3, region: next } })}
                helperText="存储桶所在区域。"
              />
              <SecretInput
                label="Access Key"
                value={drafts.upload.s3.access_key}
                onChange={(next) =>
                  form.patchProvider("upload", { s3: { ...drafts.upload.s3, access_key: next } })
                }
                configured={drafts.upload.s3.access_key !== ""}
              />
              <SecretInput
                label="Secret Key"
                value={drafts.upload.s3.secret_key}
                onChange={(next) =>
                  form.patchProvider("upload", { s3: { ...drafts.upload.s3, secret_key: next } })
                }
                configured={drafts.upload.s3.secret_key !== ""}
              />
              <TextField
                label="Bucket"
                value={drafts.upload.s3.bucket}
                onChange={(next) => form.patchProvider("upload", { s3: { ...drafts.upload.s3, bucket: next } })}
                helperText="目标存储桶名称。"
              />
              <TextField
                label="前缀"
                value={drafts.upload.s3.prefix}
                onChange={(next) => form.patchProvider("upload", { s3: { ...drafts.upload.s3, prefix: next } })}
                helperText="可选；对象键的固定前缀。"
              />
            </div>
            <Checkbox
              label="路径风格访问（path-style）"
              checked={drafts.upload.s3.path_style}
              onChange={(event) =>
                form.patchProvider("upload", {
                  s3: { ...drafts.upload.s3, path_style: event.target.checked },
                })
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
              onChange={(next) =>
                form.patchProvider("upload", { webdav: { ...drafts.upload.webdav, base_url: next } })
              }
              helperText="WebDAV 服务的访问地址。"
            />
            <TextField
              label="用户名"
              value={drafts.upload.webdav.username}
              onChange={(next) =>
                form.patchProvider("upload", { webdav: { ...drafts.upload.webdav, username: next } })
              }
            />
            <SecretInput
              label="密码"
              value={drafts.upload.webdav.password}
              onChange={(next) =>
                form.patchProvider("upload", { webdav: { ...drafts.upload.webdav, password: next } })
              }
              configured={drafts.upload.webdav.password !== ""}
            />
            <TextField
              label="根路径"
              value={drafts.upload.webdav.root_path}
              onChange={(next) =>
                form.patchProvider("upload", { webdav: { ...drafts.upload.webdav, root_path: next } })
              }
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
              onConfiguredChange={onCookieChange}
              onProviderSaved={onProviderSaved}
            />
          ))}
        </div>
      </Card>
    </div>
  );
}
