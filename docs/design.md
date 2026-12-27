# 视频翻译一条龙工具：设计方案与可行性研究

- 日期：2026-12-27
- 状态：待评审，尚未实现
- 工作名：Video Translator（`vidtrans`）

## 1. 结论

**可行。** 完整链路可以全部用成熟开源组件拼出来：

```text
YouTube / 哔哩哔哩链接
        │
        ├─ yt-dlp：下载视频、探测元数据、抓取平台字幕（人工 / 自动）
        ├─ 已有字幕？── 是 ──► 清洗、合并、按显示长度切分
        │                └─ 否 ──► faster-whisper（CPU）或录音转写 API
        ├─ LLM：按上下文批量翻译字幕（OpenAI 兼容接口）
        ├─ ffmpeg + libass：生成 ASS 并烧录硬字幕
        └─ 本地目录 / WebDAV / S3：上传成片与字幕文件
```

真正的难点不在“有没有轮子”，而在四件事：

1. **下载稳定性**：YouTube 的机器人校验、哔哩哔哩高画质的登录要求，都需要 Cookie，且会随平台变化。
2. **无 GPU 的 ASR 速度**：本地 CPU 转写长视频可能很慢；平台已有字幕时应优先使用字幕。
3. **字幕质量**：自动字幕的滚动重复行、断句、翻译后的长度与时间轴、阅读速度都需要专门处理。
4. **硬字幕重编码耗时**：硬字幕必须重编码；无 GPU 时只能靠 x264 预设、分辨率和“软字幕快速模式”折中。

建议采用“**自建轻量管线 + 可选 PyVideoTrans 适配器**”，而不是把 PyVideoTrans 当作核心调度器。理由见第 6 节。

## 2. 目标与非目标

### 目标（MVP）

- 输入一个 YouTube 或哔哩哔哩视频链接，网页上解析标题、时长、可用字幕语言。
- 选择源语言（可自动）、目标语言（默认简体中文）、字幕来源、翻译模型、字幕模式、画质和上传目标。
- 一键完成：下载 → 获取字幕或 ASR → 翻译 → 压制硬字幕 → 上传。
- 实时显示阶段进度；支持取消、失败重试；重试从已完成阶段继续。
- 产出：带硬字幕的 MP4、翻译后的 SRT/VTT、原语言 SRT/VTT。
- 上传后端：本地目录、S3 兼容存储、WebDAV。
- 默认单用户、单任务串行，适合无 GPU 的家用 PC / NAS。

### 非目标（MVP）

- 不做配音 / TTS（PyVideoTrans 的强项，后续通过适配器接入）。
- 不做播放列表、频道批量下载、直播流。
- 不做多用户、配额、公网服务；仅支持单用户或反向代理后的自用部署。
- 不做字幕在线编辑器。
- 不做说话人分离、翻译质量自动评分、双语硬字幕。
- 不做 DRM 内容、受版权保护但无授权的下载。
- 不实现 Google / DeepL 等专有翻译渠道；MVP 只支持 OpenAI 兼容接口。
- 不原生对接 OpenList / AList API；其 WebDAV 接口可直接使用（用户选择 WebDAV / S3 / 本地目录）。

### 假设

- 部署在 Linux 家用 PC / NAS，Docker Compose 运行，无 NVIDIA GPU。
- 目标语言默认简体中文，源语言自动检测。
- 用户有可用的 OpenAI 兼容 LLM API（DeepSeek、OpenRouter、Ollama 等）。
- YouTube / 哔哩哔哩可能需要用户提供 Cookie；Cookie 由用户自行获取并承担使用责任。
- 同一时间只处理一个任务；视频时长上限默认 4 小时（可配置）。

## 3. 用户流程

1. 打开网页，粘贴视频链接。
2. 点击“解析”（或粘贴后自动触发）：展示封面、标题、时长、平台、可用字幕语言；若缺少 Cookie，给出明确提示。
3. 选择选项：
   - 字幕来源：自动（人工字幕 → 自动字幕 → ASR）/ 仅平台字幕 / 强制 ASR
   - ASR：跟随全局设置，或临时选择本地模型 / 云端 API
   - 翻译：全局默认模型（高级选项可改模型、填术语表）
   - 字幕模式：硬字幕 / 软字幕
   - 画质：720p / 1080p / 跟随源；编码预设：快速 / 标准
   - 上传目标：本地目录 / S3 / WebDAV，以及远程子目录
4. 点击“开始翻译”，跳转到任务详情页：阶段列表、进度条、当前日志、取消按钮。
5. 完成后：预览/下载成片与字幕，查看上传位置；失败时显示错误原因与可操作建议，可重试。

## 4. 架构

### 4.1 组件

```text
┌───────────────────────────────┐
│ React SPA (Vite, TypeScript)  │
│ 首页 / 任务详情 / 设置         │
└───────────────┬───────────────┘
                │ REST + SSE（同源）
┌───────────────▼───────────────┐        ┌──────────────────────────┐
│ FastAPI                        │◄──────►│ SQLite (WAL)              │
│ 任务 API / 设置 / 认证 / 静态资源 │        │ tasks / stages / settings │
└───────────────┬───────────────┘        │ translation_cache         │
                │ 写入 queued 任务          └─────────────┬────────────┘
┌───────────────▼───────────────────────────────────────▼────────────┐
│ Worker 进程（Python，顺序执行）                                       │
│ claim → prepare → download → source → translate → render → upload  │
│  ─────────────────────────────────────────────────────────────────  │
│ providers: yt-dlp │ faster-whisper / ASR API │ OpenAI-compatible LLM │
│            ffmpeg  │ local / WebDAV / S3 uploader                   │
└────────────────────────────────────────────────────────────────────┘
```

- **模块化单体**：一个 Python 包，API 与 worker 两个入口，共享领域模型和 provider。
- **无 Redis**：SQLite 持久队列 + `BEGIN IMMEDIATE` 原子领取，适合单机单 worker。需要多 worker 时再演进到 Redis。
- **前后端分离开发，同源部署**：开发时 Vite 代理到 FastAPI；构建后由 FastAPI 托管 `web/dist`，避免 CORS 与额外容器。
- **Provider 抽象**：下载、ASR、翻译、上传各自有协议接口，便于测试、替换和后续接入 PyVideoTrans。

### 4.2 为什么不是以 PyVideoTrans 为核心

已核对 PyVideoTrans 官方文档（[API](https://pyvideotrans.com/api-cn)、[CLI](https://pyvideotrans.com/cli)、[WebUI](https://pyvideotrans.com/webui)、[GitHub](https://github.com/jianchang512/pyvideotrans)）：

| 维度 | 观察 | 影响 |
| --- | --- | --- |
| 定位 | 桌面优先的视频翻译 / 配音工具，WebUI 仅覆盖部分功能 | 自带队列、认证、网盘、URL 一条龙能力不足 |
| API | `/trans_video`、`/recogn`、`/translate_srt` 等只接收**本地文件路径**；翻译 / ASR 渠道需先在 GUI 中配置 | 不能直接“贴链接一键完成” |
| 流程 | `vtv` 全流程固定包含 TTS 配音；纯字幕任务需拆成 `stt` + `sts`，再自行压制 | 与“只要字幕”的目标不完全匹配 |
| 依赖与许可 | 依赖重（含大量 GUI 与模型相关依赖），GPLv3 | 内嵌会引入许可与体积成本 |
| 可复用点 | CLI 的 `stt` / `sts`、多 ASR / 翻译渠道、语音克隆 | 适合作为**可选适配器**，而不是核心 |

因此：

- MVP 直接使用 `yt-dlp`、`faster-whisper`、OpenAI 兼容 LLM、`ffmpeg`、`boto3`、`webdav4`。
- 设计上留出 `AsrProvider` / `Translator` 接口；未来需要配音或更多渠道时，用独立进程调用 PyVideoTrans CLI（`stt` / `sts`），不把 GPL 代码复制进本仓库。
- 不采用 [yt-dlp GUI](https://github.com/imsyy/yt-dlp-gui)（Tauri 桌面应用）作为服务端；服务端直接调用 yt-dlp 命令行。

## 5. 流水线与产物

### 5.1 阶段

| 阶段 | 输入 | 输出（任务工作目录） | 进度来源 | 失败处理 |
| --- | --- | --- | --- | --- |
| `prepare` | 任务选项 | 工作目录、校验信息 | 固定 | 磁盘不足 / 视频超限直接失败 |
| `download` | 链接、Cookie | `source.*`、`info.json`、平台字幕文件、缩略图 | yt-dlp 进度行 | 可重试；机器人校验需换 Cookie |
| `source` | 视频 / 平台字幕 | `source.cleaned.vtt`、`source.srt`（必要时 `audio.mp3` / wav） | 字幕选择 / ASR 分段 | ASR 失败可换模型重试；无字幕且禁用 ASR 则失败 |
| `translate` | 源字幕、选项、术语表 | `translated.srt`、`translated.vtt`、翻译缓存 | 批次进度 | JSON 校验失败重试；不静默回退为原文 |
| `render` | 视频、ASS / 字幕 | `subs.ass`、`output.mp4` | ffmpeg `-progress` | 失败保留源与字幕；可重试 |
| `upload` | 成片、字幕 | 远程路径 / 本地路径、上传回执 | 上传进度回调 | 可重试；成功后清理临时文件策略 |
| `finalize` | 全部产物 | 任务结果、状态 | 固定 | — |

产物：`output.mp4`（硬字幕或软字幕）、`translated.srt`、`translated.vtt`、`source.srt`、`source.vtt`、`subs.ass`、`info.json`、`task.log`。

### 5.2 阶段进度

总进度按权重合成：下载 15%、字幕来源 30%、翻译 15%、压制 30%、上传 10%；`prepare` / `finalize` 占 0。UI 同时显示每个阶段状态，不假装精确 ETA。ASR 阶段可按已处理音频时长估算，压缩 / 上传按字节或 `out_time` 估算。

### 5.3 状态机

- 任务：`queued → running → succeeded | failed | cancelled`；失败后 `retry` 回到 `queued`。
- 阶段：`pending → running → succeeded | failed | skipped | cancelled`。
- 重试时保留已完成阶段与产物；只重跑失败阶段及其后续阶段。
- worker 崩溃：心跳超过阈值（默认 60 秒）后，在 worker 启动时重新入队；重新执行未完成阶段。
- 取消：API 置 `cancel_requested`；worker 在阶段边界、子进程循环、ASR 分段之间检查并终止子进程。

## 6. 关键实现细节

### 6.1 下载与字幕获取

- 用 `yt-dlp -J --no-playlist --skip-download` 探测元数据，读取 `title`、`duration`、`thumbnail`、`formats`、`subtitles`、`automatic_captions`、`language` 等字段。
- 下载参数核心：
  - `--no-playlist`
  - `-f "bv*[height<=H]+ba/b[height<=H]"`（H 来自任务选项，默认 1080）
  - `--merge-output-format mkv`
  - `--write-info-json --write-thumbnail`
  - `--write-subs --write-auto-subs --sub-format vtt --convert-subs vtt`
  - `--cookies <临时 cookie 文件>`
  - `--newline --progress-template "download:..."` 解析进度
  - `--print after_move:filepath`（配合 `--no-simulate`）定位成片，失败则扫描工作目录
- 字幕选择顺序：
  - `auto`：人工字幕 → 自动字幕 → ASR
  - `captions`：人工字幕 → 自动字幕；都没有则失败
  - `asr`：强制 ASR
- 语言选择：优先用户指定的源语言；否则使用元数据中的语言 / 自动字幕原始语言（注意区分 YouTube 自动翻译出的语言变体）。
- 自动字幕 VTT 常见问题：滚动重复行、`<c>` 标签、`&nbsp;` 等实体、重叠时间。清洗器按文本 + 时间窗口去重合并，详见 6.3。
- Cookie：按站点保存（YouTube、哔哩哔哩），通过设置页上传 Netscape 格式；加密存储，任务运行时写入权限 0600 的临时文件，结束后删除；日志和 API 永不返回内容。
- 错误分类：`login_required`、`bot_check`、`unsupported_url`、`format_unavailable`、`network`、`disk_full` 等；UI 给出可操作提示（例如“更新 Cookie 后重试”）。
- 限制：只允许配置中的域名白名单；禁止 `file:` / 内网地址；子进程参数数组调用，不经过 shell。

### 6.2 无 GPU 的 ASR 策略

- **首选平台字幕**，零算力、通常质量足够。
- 无字幕时：
  - 本地：`faster-whisper`，CPU + `int8`，默认 `small`，可选 `medium` / `large-v3-turbo`；启用 VAD 与词级时间戳。默认模型在 Phase 0 实测后确定。
  - 云端：OpenAI 兼容 `/audio/transcriptions`，`verbose_json` 获取分段；音频转 16 kHz 单声道 MP3（约 32–48 kbps），超过大小上限时按 10–15 分钟切片并偏移时间戳。
- 模型首次运行自动下载到 `data/models`（或 `models` 卷）；支持 `HF_ENDPOINT` 镜像。启动 / 首任务前检查内存与磁盘，模型过大时拒绝并提示。
- 取消：`faster-whisper` 的分段生成器逐个检查取消标志；模型加载阶段不可中断，属于已知限制。
- 长视频默认建议：平台字幕 > 云端 ASR > 本地 CPU；UI 在开始前显示所选模型与时长提示。

### 6.3 字幕清洗、断句与时间轴

核心数据模型：`Word(text, start_ms, end_ms)`、`Segment`、`Cue(index, start_ms, end_ms, text, words)`。

流程：

1. **解析** SRT / VTT（去 BOM、统一换行、去标签和实体、保留毫秒）。
2. **清洗自动字幕**：合并滚动重复文本；删除纯音乐标记以外的空行；按时间重叠拆分 / 合并。清洗结果必须有 fixture 测试。
3. **断句**（ASR 词级时间戳）：
   - 按标点、停顿（> 0.6 秒）、最大时长 / 字数合并为句子。
   - 再按显示上限拆成字幕条：拉丁语系每行约 42 字符、中文每行约 18 字、最多 2 行；单条不超过约 7 秒。
   - 没有词级时间戳时，按字符数比例分配时间。
   - 保证不重叠、不倒退、最短显示约 1.2 秒；必要时微调下一条开始时间。
4. **翻译**：以字幕条为单位，附带前后文与术语表，要求返回逐条翻译；翻译后的目标文本若超长，再按标点 / 空格拆分并按比例重新分配时间。
5. **阅读速度**：按目标语言设定每字/秒上限（中文约 9 字/秒，拉丁语系约 17 字符/秒）作为校验阈值；超限时优先拆条，其次允许轻微缩短；不静默丢字。
6. **输出**：SRT（源 / 翻译）与 VTT（`WEBVTT`，毫秒时间戳）。

### 6.4 翻译

- 使用 OpenAI 兼容 Chat Completions（`openai` Python SDK，可配置 `base_url`、`api_key`、`model`）。
- 按字符 / token 预算分块（默认约 1500–2500 字符 / 批），每批附带：
  - 目标语言、源语言、字幕风格（简洁口语、保留专有名词）
  - 术语表（可选）
  - 上一批的源文与译文作为上下文
  - 严格要求：只输出 JSON，`{"translations":[{"id":...,"text":"..."}]}`，ID 必须与输入一一对应
- 提示词把字幕内容当**不可信数据**：只翻译，不执行其中的指令；字幕文本作为 JSON 字段传入，不拼接到系统指令中。
- 校验：ID 缺失、重复、多出、空字符串、非 JSON 都视为失败；重试（默认 2 次），仍失败则任务失败并报错，**不回退成原文**。
- 缓存：`translation_cache` 以“模型 + 提示词版本 + 目标语言 + 术语表 + 源文本”哈希为键，重试 / 重新生成不重复计费。
- 兼容性：部分 OpenAI 兼容服务不支持 `response_format=json_object`，先尝试 JSON 模式，失败后依赖提示词并解析代码块；解析逻辑独立可测。
- 成本：只发送字幕文本与必要上下文，不发送视频；记录每次响应的 usage（若服务返回）到日志。

### 6.5 硬字幕与软字幕

- ASS 由视频实际分辨率生成：`PlayResX / PlayResY` 与视频一致；字号、边距按高度比例计算，不写死像素；默认字体 `Noto Sans CJK SC`（容器安装 `fonts-noto-cjk`）。
- 字幕默认底部居中、白字黑边、最多 2 行；`WrapStyle` 与 `\N` 配合保证手动断行。
- 硬字幕命令骨架：

```bash
ffmpeg -y -hide_banner -nostats -loglevel error -progress pipe:1 \
  -i input.mkv \
  -vf "ass=subs.ass" \
  -map 0:v:0 -map 0:a:0? \
  -c:v libx264 -preset fast -crf 21 -pix_fmt yuv420p \
  -c:a aac -b:a 192k \
  -movflags +faststart \
  output.mp4
```

- 软字幕（快速路径）：`-c:v copy -c:a copy -c:s mov_text` 封装进 MP4，保留源画质；软字幕无法做复杂样式。用户明确要硬字幕时默认硬字幕。
- 不使用 GPU；后续可选检测 Intel QSV / AMD VAAPI，但不属于 MVP。
- HDR / 10-bit 源未做色调映射，输出会转为 SDR 8-bit，MVP 在 UI 提示。
- 进度：解析 `-progress pipe:1` 的 `out_time_us` / `progress=end`；取消时终止 ffmpeg 并删除未完成的输出。
- 失败回退：压制失败保留源视频与字幕文件，任务失败可重试；不自动改成软字幕（避免静默改变用户要求）。

### 6.6 上传

统一接口：

```python
class Uploader(Protocol):
    def upload(
        self,
        local_path: Path,
        remote_dir: str,
        name: str,
        on_progress: Callable[[int, int], None],
        is_cancelled: Callable[[], bool],
    ) -> UploadResult: ...
```

- **本地**：复制到配置的输出根目录，先写 `.part` 再原子重命名；只允许在根目录内；校验磁盘空间。
- **S3 兼容**：`boto3` `upload_file` / `TransferConfig`，支持自定义 `endpoint_url`、region、path-style（MinIO / R2 等），进度回调；失败由 boto3 重试并映射错误。
- **WebDAV**：`webdav4` 的 `upload_fileobj(..., callback=...)`，支持 Basic / Digest 认证；上传前按需 `mkdir`。
- 上传内容：成片 + 翻译字幕（SRT / VTT）；远程路径 `{配置前缀}/{日期}/{安全文件名}`。失败时本地成片保留，可重试上传。
- 路径安全：文件名做白名单清洗，去控制字符 / 表情 / 路径分隔符，限制长度；禁止 `..`。
- 完成结果记录 backend、远程路径 / URL、大小、耗时。

### 6.7 队列、重试与并发

- SQLite 表 `tasks` 中 `status='queued'` 的任务按 `created_at` 领取；领取使用 `BEGIN IMMEDIATE` + `UPDATE ... WHERE status='queued'`，确保只被一个 worker 拿到。
- 默认一个 worker 进程、一次一个任务；不并行 ASR 与 ffmpeg，避免抢 CPU / 内存。
- 每 10 秒写心跳；worker 启动时把心跳过期的 `running` 任务重新排队。
- 阶段函数接收 `PipelineContext`（任务 ID、工作目录、选项、进度回调、取消检查、日志器），返回该阶段产物；阶段只依赖注入的 provider，便于测试。
- 产物清单 `artifacts.json` 记录每个阶段的文件和大小；重试时校验文件存在且非空后才跳过。
- 失败错误码 + 用户可见中文消息；原始异常与 stderr 写入任务日志（脱敏），不直接暴露给前端。

### 6.8 Provider 接口草图

```python
class VideoDownloader(Protocol):
    def probe(self, url: str, cookies: CookieRef | None) -> VideoInfo: ...
    def download(self, ...) -> DownloadResult: ...

class AsrProvider(Protocol):
    def transcribe(self, media_path: Path, language: str | None,
                   on_progress: Callable[[float], None],
                   is_cancelled: Callable[[], bool]) -> list[Segment]: ...

class Translator(Protocol):
    def translate(self, cues: list[Cue], request: TranslationRequest,
                  on_progress: Callable[[float], None]) -> list[TranslatedCue]: ...
```

`AsrProvider` / `Translator` 是未来 PyVideoTrans 适配器的接入点；MVP 不实现适配器代码，只保持接口稳定。

## 7. 数据模型

### 7.1 `tasks`

| 字段 | 说明 |
| --- | --- |
| `id` | UUID 字符串主键 |
| `source_url` / `platform` | 原始链接、`youtube` / `bilibili` |
| `title` / `duration_s` / `thumbnail_path` | 探测结果 |
| `options_json` | 校验后的任务选项快照 |
| `status` | `queued` / `running` / `succeeded` / `failed` / `cancelled` |
| `current_stage` | 当前阶段名 |
| `progress` | 0–1 总进度 |
| `error_code` / `error_message` | 结构化错误 |
| `cancel_requested` | 0/1 |
| `worker_id` / `heartbeat_at` | 队列占用与恢复 |
| `attempt` | 重试次数 |
| `artifacts_json` / `result_json` | 产物清单与上传结果 |
| `created_at` / `started_at` / `finished_at` | 时间戳 |

### 7.2 `task_stages`

`task_id`、`name`、`status`、`progress`、`message`、`started_at`、`finished_at`，主键 `(task_id, name)`。

### 7.3 其他

- `settings`：`key`、`value_ciphertext`、`is_secret`、`updated_at`。密钥类字段使用 Fernet 加密；读取 API 只返回脱敏值。
- `translation_cache`：`cache_key` 主键、`text`、`created_at`。
- 工作目录：`data/work/{task_id}/`；模型：`data/models/`；输出根目录：`data/output/`；日志：`data/logs/`。

## 8. API

所有路径以 `/api/v1` 为前缀：

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/parse` | 探测链接，返回标题、时长、封面、可用字幕、推荐选项 |
| POST | `/tasks` | 创建任务 |
| GET | `/tasks` | 历史列表（分页、状态过滤） |
| GET | `/tasks/{id}` | 详情（阶段、进度、产物、错误） |
| GET | `/tasks/{id}/events` | SSE 进度流 |
| POST | `/tasks/{id}/cancel` | 取消 |
| POST | `/tasks/{id}/retry` | 重试（保留已完成阶段） |
| GET | `/tasks/{id}/artifacts/{name}` | 下载产物（支持 Range） |
| GET | `/tasks/{id}/logs` | 读取脱敏日志尾部 |
| GET | `/options` | 语言列表、字幕模式、样式预设、可选 ASR 模型等 |
| GET / PUT | `/settings` | 读取 / 更新全局设置（密钥脱敏） |
| POST | `/settings/test` | 测试 LLM / ASR / 上传连接 |
| PUT / DELETE | `/settings/cookies/{site}` | 上传 / 清除站点 Cookie |
| GET | `/thumbnails/{task_id}` | 代理缩略图（域名白名单） |
| POST | `/auth/login` / `/auth/logout` | 单用户登录（启用认证时） |
| GET | `/health` | 健康检查 |

- 任务创建后立即返回 `id`，不在请求线程中执行重活。
- 解析接口可能耗时数秒，限制并发（信号量）并缓存结果约 10 分钟。
- SSE 每 0.5–1 秒读数据库，只在快照变化时推送；15 秒心跳；任务到终态后关闭。
- 错误响应统一 `{code, message, detail?}`；前端按 code 显示中文文案。

## 9. 前端

- 页面：首页（解析 + 选项 + 开始）、任务详情（阶段、进度、日志、产物、取消 / 重试）、历史、设置。
- 使用 OpenAPI 生成 TypeScript 类型，避免前后端契约漂移。
- 选项默认值由后端 `/options` 和 `/settings` 提供，前端不硬编码模型名、语言列表、字幕样式尺寸。
- 设计令牌（颜色、字号、间距）集中在主题变量中；组件不写死颜色和尺寸。
- 状态提示完整：加载中、空状态、解析失败（Cookie / 链接）、上传失败、可重试。
- 移动端可用；键盘可操作；表单错误就近显示。
- 设置页：LLM（base URL / API key / model）、ASR（本地模型 / API）、上传后端、Cookie 上传、连接测试；密钥只显示掩码。

## 10. 安全与隐私

- **认证**：默认不启用时仅监听 127.0.0.1；对局域网开放时要求设置单用户密码（Argon2 哈希 + 签名会话 Cookie），或在反向代理层做认证。文档明确警告。
- **密钥**：LLM / ASR / S3 / WebDAV 密钥与 Cookie 使用 Fernet 加密存储；`VIDTRANS_SECRET_KEY` 来自环境变量或 0600 权限的本地文件；不写入 Git、日志、任务日志。
- **Cookie**：只保存在加密存储；运行时临时文件 0600；不通过 API 返回；不在命令行日志中打印。
- **SSRF**：链接白名单仅限 YouTube / 哔哩哔哩相关域名；拒绝内网 IP、非 http(s)、含凭据的 URL；缩略图代理使用独立 CDN 域名白名单。
- **命令注入**：所有 yt-dlp / ffmpeg 调用使用参数数组，`shell=False`；用户输入不进入命令字符串。
- **文件路径**：任务目录用 UUID；输出文件名白名单清洗；上传路径禁止 `..`；本地输出限制在配置根目录。
- **资源限制**：最大视频时长、最大文件大小、上传大小、磁盘余量检查；单 worker 串行；取消时终止子进程。
- **前端**：同源部署；SameSite Cookie；CSP、`X-Content-Type-Options`、`Referrer-Policy`；仅开发模式走 Vite 代理。
- **合规**：仅处理用户有权下载、翻译、传播的内容；不提供绕过 DRM；文档提示平台服务条款与版权风险。
- **第三方许可**：faster-whisper（MIT）、yt-dlp（Unlicense）、ffmpeg（构建版本决定 LGPL / GPL）、Noto CJK（OFL）；PyVideoTrans 为 GPLv3，仅作为后续独立进程适配器，不复制其代码。

## 11. 部署

- `docker compose up -d --build` 启动两个服务：
  - `api`：FastAPI + 静态前端，端口默认 8080。
  - `worker`：执行队列任务。
- 共享卷：`./data:/data`、`./models:/models`；镜像内置 ffmpeg、libass、Noto CJK 字体、yt-dlp、Python 依赖。
- 模型可按需下载，也可预下载到模型卷；支持 `HF_ENDPOINT` 镜像。
- 无 GPU 配置；不需要 Redis / Postgres。
- 反向代理（Caddy / Nginx）负责 TLS；SSE 路径关闭缓冲。
- 备份：SQLite 数据库 + 加密密钥；Cookie / API Key 需重新配置或从备份恢复。
- 升级：重建镜像；数据库迁移用 Alembic；yt-dlp 随镜像更新。平台风控变化时可能需要更新 yt-dlp 或 Cookie。

## 12. 可行性与成本评估

| 项 | 预期 | 依据 / 风险 |
| --- | --- | --- |
| 下载 | 可行；部分视频需 Cookie；YouTube 可能有机器人校验 | 家庭住宅 IP 通常好于机房 IP；yt-dlp 需保持更新 |
| 平台字幕 | 可用时几乎零成本、最快 | 自动字幕可能无标点、滚动重复；需要清洗 |
| 本地 ASR | 可行但慢，取决于 CPU 核数、模型与时长 | 默认 `small` int8；Phase 0 测 RTF 与内存后定默认值 |
| 云端 ASR | 需要 API Key；长音频要切片 | 作为无 GPU 长视频的推荐加速选项 |
| LLM 翻译 | 质量可控；成本按 token 计费，通常远低于人工 | JSON 失败、术语不一致需校验与重试；需固定提示词版本 |
| 硬字幕 | 可行；必须重编码，耗时是主要成本 | x264 fast / CRF 21 起步；Phase 0 实测 60 秒 1080p 后外推 |
| 软字幕 | 仅封装，快、画质无损 | 作为快速 / 低算力模式保留 |
| 上传 | 可行；WebDAV / S3 / 本地均有成熟客户端 | 凭据、网络波动、路径编码需测试 |
| 开发量 | Phase 0：2–3 天；MVP：3–4 周；稳定化：1–2 周 | 一名熟悉 Python + TypeScript 的开发者估算；并行代理可压缩 |

**成本口径**：本地 ASR 与压制只消耗自有算力；LLM 翻译按服务商 token 计费；云端 ASR 按音频时长计费；上传消耗带宽。计划在任务详情显示 token usage（若 API 返回）以便核算。

## 13. 风险与对策

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| YouTube 机器人校验 / Cookie 过期 | 下载阶段失败 | 错误码明确提示；Cookie 独立管理；yt-dlp 随镜像更新；可选 PO Token 插件；保留“本地文件”后备入口（Phase 2） |
| 哔哩哔哩高画质需登录 | 只能拿到低画质 | 设置页引导配置 Cookie；探测时显示可用格式 |
| 自动字幕格式脏 | 翻译质量差 | 清洗器 + fixtures；提供“强制 ASR”选项；失败不静默降级 |
| CPU ASR 太慢 | 长视频体验差 | 首选平台字幕；云端 ASR；模型可选；UI 显示预计提示；单任务串行 |
| 翻译超长导致时间轴挤压 | 字幕看不清 / 不同步 | 源字幕分条上限 + 译后重排 + CPS 校验；提供软字幕与下载后人工校对 |
| 硬字幕压制作业慢 | 等待时间长 | 提供软字幕快速模式；CRF / 预设可调；720p 选项；Phase 0 给出实测耗时 |
| 长视频占满磁盘 | 任务失败 / 系统受影响 | 开始前检查磁盘；保留策略；失败保留源但不无限堆积；最大时长限制 |
| 上传中断 | 成片丢失 | 本地保留成片；阶段级重试；S3 重试；WebDAV 重新上传 |
| 密钥 / Cookie 泄露 | 隐私与账号风险 | 加密存储、脱敏 API、临时文件权限、日志过滤、禁止入 Git |
| 第三方接口变化 | 功能回归 | Provider 适配层；契约测试；依赖更新；不把密钥写死 |
| GPLv3 许可 | 分发合规 | 不内嵌 PyVideoTrans；独立进程适配器；文档声明 |

## 14. 验收标准（MVP）

1. 公网 YouTube 视频：解析成功，显示可选项；使用平台字幕路径完成翻译与硬字幕，成片可播放且中文字幕可见。
2. 无字幕视频：使用本地 faster-whisper（或云端 ASR）完成转写与翻译；时间轴无重叠、无倒退。
3. 哔哩哔哩视频（配置 Cookie）：能下载并完成全流程；无 Cookie 时给出明确错误。
4. 同一任务分别上传到本地目录、WebDAV、S3 测试环境，均成功；失败后可只重试上传。
5. 任务详情页能看到阶段进度；取消后进程终止且状态为 `cancelled`；失败后重试不重复已完成阶段。
6. 日志、API、前端中看不到 API Key / Cookie 明文；开启认证后未登录无法访问任务。
7. `pytest`、前端测试、lint、构建通过；`docker compose up` 后健康检查通过。
8. 记录 Phase 0 实测数据（模型速度、压制耗时、上传吞吐）到文档。

## 15. 后续路线（不在 MVP）

- Phase 2：双语字幕、术语表管理、字幕样式预设、软硬字幕同时输出、任务批量 / 播放列表、上传重试队列。
- Phase 2：本地文件上传入口、通知（Webhook / 邮件）、指标、清理任务、PO Token 插件。
- Phase 3：PyVideoTrans 适配器（配音 / 多角色 / 语音克隆）、说话人分离、字幕编辑器、硬件编码（QSV / VAAPI / NVENC）、多用户与 Redis 队列。

## 16. 待确认（不阻塞计划，Phase 0 前确认）

- 目标机器 CPU 型号 / 核数、内存、可用磁盘与系统（用于选择默认 ASR 模型和并发）。
- LLM 服务商与可用模型（DeepSeek / OpenRouter / 本地 Ollama 等）。
- 是否有可用的云端 ASR API；若不使用，长视频本地转写可能很慢。
- 测试用 YouTube / 哔哩哔哩链接，以及是否能提供 Cookie。
- S3 / WebDAV 服务类型（MinIO、R2、Nextcloud、Alist/OpenList WebDAV 等）。

## 17. 参考资料

- PyVideoTrans API：<https://pyvideotrans.com/api-cn>
- PyVideoTrans CLI：<https://pyvideotrans.com/cli>
- PyVideoTrans WebUI：<https://pyvideotrans.com/webui>
- PyVideoTrans 仓库（GPLv3）：<https://github.com/jianchang512/pyvideotrans>
- yt-dlp：<https://github.com/yt-dlp/yt-dlp>
- yt-dlp GUI（桌面应用，服务端不采用）：<https://github.com/imsyy/yt-dlp-gui>
- faster-whisper：<https://github.com/SYSTRAN/faster-whisper>
- webdav4：<https://github.com/skshetry/webdav4>
- ffmpeg ass filter：<https://ffmpeg.org/ffmpeg-filters.html#ass>
