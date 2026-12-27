import { artifactUrl, thumbnailUrl } from "../api/client";
import type { TaskArtifact, UploadRecord } from "../api/types";
import { formatBytes } from "../lib/format";
import { DownloadIcon, VideoIcon } from "./icons";
import { Card } from "./ui/Card";

const KNOWN_ARTIFACTS: Record<string, string> = {
  "output.mp4": "成片（含字幕）",
  "translated.srt": "译文 SRT",
  "translated.vtt": "译文 VTT",
  "source.srt": "原文 SRT",
  "source.vtt": "原文 VTT",
  "subs.ass": "硬字幕 ASS",
  "subs.srt": "软字幕 SRT",
  "upload.json": "上传记录 JSON",
  "prepare.json": "准备阶段记录 JSON",
};

/**
 * Human-readable label for a manifest artifact name.
 *
 * @param name Artifact file name from the task manifest.
 * @returns Chinese label, or the raw name for unknown files.
 */
export function artifactLabel(name: string): string {
  if (KNOWN_ARTIFACTS[name]) {
    return KNOWN_ARTIFACTS[name];
  }
  if (name.startsWith("thumbnail")) {
    return "缩略图";
  }
  if (name.startsWith("video.")) {
    return "下载的原始视频";
  }
  if (name.endsWith(".mp4")) {
    return "视频文件";
  }
  if (name.endsWith(".srt")) {
    return "字幕 SRT";
  }
  if (name.endsWith(".vtt")) {
    return "字幕 VTT";
  }
  if (name.endsWith(".ass")) {
    return "字幕 ASS";
  }
  if (name.endsWith(".m4a") || name.endsWith(".mp3") || name.endsWith(".wav")) {
    return "配音音轨";
  }
  return name;
}

/**
 * Artifacts panel for a task: inline `<video>` preview for `output.mp4` (when
 * present) followed by a download list for every manifest file. Links are
 * same-origin artifact URLs with `download` attributes.
 */
export function ArtifactList({ taskId, artifacts }: { taskId: string; artifacts: TaskArtifact[] }): React.JSX.Element {
  const hasOutput = artifacts.some((artifact) => artifact.name === "output.mp4");
  return (
    <Card padding="md" aria-labelledby="artifact-panel-heading">
      <div className="flex items-center gap-2">
        <VideoIcon className="size-5 text-on-surface" />
        <h2 id="artifact-panel-heading" className="font-pop-display text-pop-title text-on-surface">
          成片与产物
        </h2>
      </div>
      {hasOutput ? (
        <video
          controls
          preload="metadata"
          poster={thumbnailUrl(taskId)}
          src={artifactUrl(taskId, "output.mp4")}
          className="mt-4 w-full rounded-field border-2 border-pop-line bg-surface-container-highest shadow-pop"
          aria-label="成片视频预览"
        >
          你的浏览器不支持内联视频播放，请使用下方链接下载成片。
        </video>
      ) : (
        <p className="mt-3 text-pop-label text-on-surface-variant">
          成片生成后会在这里提供预览与下载。
        </p>
      )}
      {artifacts.length > 0 ? (
        <ul className="mt-4 flex flex-col gap-2">
          {artifacts.map((artifact) => (
            <li key={artifact.name}>
              <a
                href={artifactUrl(taskId, artifact.name)}
                download={artifact.name}
                className="flex min-h-11 items-center gap-3 rounded-field border-2 border-outline bg-surface-container-lowest px-4 py-2 text-on-surface transition hover:bg-primary-container hover:text-on-primary-container"
              >
                <DownloadIcon className="size-5 shrink-0" />
                <span className="min-w-0 flex-1">
                  <span className="block text-pop-label font-semibold">{artifactLabel(artifact.name)}</span>
                  <span className="block break-all font-pop-mono text-pop-label text-on-surface-variant">
                    {artifact.name}
                  </span>
                </span>
                <span className="shrink-0 text-pop-label text-on-surface-variant">{formatBytes(artifact.size)}</span>
              </a>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-3 text-pop-label text-on-surface-variant">任务完成后会在这里出现可下载的产物。</p>
      )}
    </Card>
  );
}

const BACKEND_LABELS: Record<string, string> = {
  local: "本地目录",
  s3: "S3 兼容存储",
  webdav: "WebDAV",
};

/**
 * Upload results panel: lists every upload performed in the upload stage with
 * backend, destination location, size and elapsed time.
 */
export function UploadResults({ uploads }: { uploads: UploadRecord[] }): React.JSX.Element {
  return (
    <Card padding="md" aria-labelledby="upload-panel-heading">
      <h2 id="upload-panel-heading" className="font-pop-display text-pop-title text-on-surface">
        上传结果
      </h2>
      {uploads.length > 0 ? (
        <ul className="mt-3 flex flex-col gap-2">
          {uploads.map((upload, index) => (
            <li
              key={`${upload.location}-${index}`}
              className="rounded-field border-2 border-outline bg-surface-container-lowest p-3"
            >
              <p className="text-pop-label font-semibold text-on-surface">
                {BACKEND_LABELS[upload.backend] ?? upload.backend}
              </p>
              <p className="mt-1 break-all font-pop-mono text-pop-label text-on-surface-variant">{upload.location}</p>
              <p className="mt-1 text-pop-label text-on-surface-variant">
                {formatBytes(upload.size_bytes)} · 用时 {upload.elapsed_s.toFixed(1)} 秒
              </p>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-3 text-pop-label text-on-surface-variant">
          上传阶段完成后会在这里显示上传目标与位置。
        </p>
      )}
    </Card>
  );
}
