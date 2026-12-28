# 视频翻译一条龙工具：设计方案与可行性研究（v2）

- 日期：2026-12-27
- 状态：v2.1（2026-12-27 评审通过，已批准执行）
- 工作名：Video Translator（`vidtrans`）

## 1. 结论

**可行，而且比上一版更贴近现实使用场景。** 完整链路：

```text
YouTube / 哔哩哔哩链接
        │
        ├─ yt-dlp：下载、探测元数据、抓取平台字幕（人工 / 自动）
        ├─ 字幕来源：平台字幕 → 云 ASR（VTT/SRT 分段）→ 本地 GPU/CPU ASR
        ├─ 翻译：云 LLM（OpenAI 兼容；本地 OpenAI 兼容服务可选）
        ├─ 配音（可选）：云 TTS → 对齐/混音轨道
        ├─ 压制：ffmpeg + libass 硬字幕；软字幕快速路径；GPU 硬件编码可选
        └─ 上传：本地目录 / WebDAV / S3
```

- **跨平台**：Windows / macOS / Linux 原生运行（Python + 浏览器），Docker Compose 作为可选的服务器 / NAS 部署方式。
- **云优先**：ASR/VTT 生成、字幕翻译、TTS 默认调用云平台；本地模型是可选加速 / 离线方案。百炼云 ASR/TTS 的模型目录通过原生 `/api/v1/models` 按模态发现；平台白名单网络请求对 IPv4/IPv6 代理 fake-IP（`198.18.0.0/15`、`fc00::/18`）做窄范围兼容，其他内网/ULA 需匹配协议的代理环境变量，危险地址仍拒绝。
- **本地 GPU 可选**：有 NVIDIA CUDA 时可加速 faster-whisper；ffmpeg 在 MVP 中自动选择 NVENC（`h264_nvenc`）或 VideoToolbox（`h264_videotoolbox`），失败则显式回退 `libx264`；QSV / AMF / VAAPI 放入后续路线。没有 GPU 时自动使用云 ASR + CPU 编码。
- **环境修复与预检缓存**：环境状态由 `runtime.status` 以 30 秒有界缓存 + single-flight 提供，`?refresh=1`/`?force=1` 强制刷新；检查携带 `applicable` 与受控 `repair` 元数据，`POST /environment/repair` 仅安装/启用目录中的固定工具、受管字体或创建数据目录，硬件项返回手动说明。硬字幕使用受管字体目录 `fontsdir`。
- **本地 ASR 多家族**：faster-whisper（Whisper 固定快照，可用 CUDA）与 sherpa-onnx（X-ASR、SenseVoice、Qwen3-ASR，CPU）共用 `vidtrans.runtime.catalog` 目录；`AsrService` 按模型类型选择 provider，任务可在本地模式下用 `asr_model` 覆盖设置默认；`local_asr.cpu_threads` 统一控制推理线程。模型下载/删除/推理通过 `<data>/models/.locks/` 跨进程锁与模型租约协调，推理期间禁止删除/更新；运行环境状态操作使用独立跨进程锁。
- **TTS 可选**：默认关闭；开启后可生成替换原声或混合原声的配音轨。MVP 不做多角色 / 语音克隆。
- **前端**：波普风格 + Material 3 配色（完整规范见 [ui-design.md](ui-design.md)）。

主要难点：

1. 平台下载风控（YouTube 机器人校验、哔哩哔哩高画质登录）。
2. 字幕质量：平台自动字幕的滚动重复行、断句、翻译超长与时间轴。
3. 云服务配置差异：ASR / LLM / TTS 的 OpenAI 兼容程度、限流、费用与隐私。
4. 跨平台差异：ffmpeg / 字体 / 进程终止 / 文件系统 / GPU 驱动。
5. 硬字幕重编码耗时；有 GPU 时可换硬件编码，但画质与兼容性需实测。

## 2. 目标与非目标

### 目标（MVP）

- 输入一个 YouTube 或哔哩哔哩视频链接，网页上解析标题、时长、可用的字幕语言。
- 选择源/目标语言、字幕来源、ASR 方式（云 / 本地 GPU / 本地 CPU）、翻译模型、是否配音、字幕模式、画质、上传目标。
- 一键完成：下载 → 字幕或 ASR → 翻译 →（可选）TTS 配音轨 → 压制 → 上传。
- 实时阶段进度；支持取消、失败重试；重试从已完成阶段继续。
- 产出：带硬字幕或软字幕的 MP4、翻译后的 SRT/VTT、原语言 SRT/VTT；开启配音时额外生成配音轨与元数据。
- 上传后端：本地目录、S3 兼容存储、WebDAV。
- **跨平台**：Windows 10/11、macOS 13+、Linux x86_64 原生运行；Docker Compose 可选。
- **云优先**：云端 ASR、翻译、TTS 均通过可配置 provider 调用；本地 GPU/CPU 作为后备或可选。
- **视觉**：Pop Material 设计系统，light / dark 主题，WCAG AA 对比度。
- 默认单用户、单任务串行；适合个人电脑、家用 PC / NAS。

### 非目标（MVP）

- 不做播放列表、频道批量、直播流。
- 不做多用户 / 配额 / 公网 SaaS；仅单用户或反向代理后的自用部署。
- 不做字幕在线编辑器。
- 不做说话人分离、语音克隆、多角色配音、口型同步。
- 不做 DRM 内容、无授权内容下载。
- 不实现 Google / DeepL / Azure 等专有翻译协议的适配器；MVP 统一走 OpenAI 兼容接口。
- 不原生对接 OpenList / AList API；其 WebDAV 可直接作为上传后端。
- 不做 HDR → SDR 色调映射；不做移动端原生 App。
- 不保证每个云 TTS 音色的情感 / 多语言效果；配音以可听、时间大致对齐为准。
- 不做桌面安装包（MVP 以源码 + `uv` 启动；安装包属于后续）。

### 假设

- 用户有可用的云 API（至少 LLM；ASR / TTS 可选），愿意把字幕、翻译、TTS 请求发送到对应服务。
- 本地 GPU 为可选项：NVIDIA CUDA 最常见；macOS 无 CUDA，走 CPU ASR + VideoToolbox 编码（若 ffmpeg 支持）；Intel / AMD 硬件编码（QSV / AMF / VAAPI）进入后续路线。
- 目标语言默认简体中文，源语言自动检测。
- 用户能自行获取 YouTube / 哔哩哔哩 Cookie（如平台要求），并自行承担合规责任。
- 同一时间只处理一个任务；默认视频时长上限 4 小时（可配置）。

## 3. 用户流程

1. 打开网页（本机或局域网），粘贴链接。
2. 解析：展示封面、标题、时长、平台、可用字幕语言；显示能力徽章（云 ASR 已配置 / 本地 GPU 可用 / 硬件编码器）。
3. 选择：
   - 字幕来源：自动（人工 → 自动 → ASR）/ 仅平台字幕 / 强制 ASR
   - ASR：自动（云优先，其次本地 GPU / CPU）/ 云 API / 本地 GPU / 本地 CPU
   - 翻译：全局默认云 LLM，可填术语表；模型与提示词版本随请求记录
   - 配音：关闭 / 替换原声 / 混合原声（云 TTS；可选音色与语速）
   - 字幕：硬字幕 / 软字幕；样式预设
   - 画质：720p / 1080p / 跟随源；编码：自动（GPU 优先）/ CPU；预设
   - 上传：本地 / WebDAV / S3 + 远程子目录
4. 点击“开始翻译”，任务详情页展示阶段、进度、日志、取消按钮。
5. 完成后下载成片与字幕，查看上传位置；失败时显示原因与可操作建议，可重试。

## 4. 架构

### 4.1 组件

```text
┌─────────────────────────────────────┐
│ React SPA（Vite + TS，Pop Material） │
└──────────────────┬──────────────────┘
                   │ REST + SSE（同源）
┌──────────────────▼──────────────────┐        ┌────────────────────────────┐
│ FastAPI                              │◄──────►│ SQLite（WAL）               │
│ 任务 / 设置 / 认证 / 能力 / 静态资源   │        │ tasks / stages / settings   │
└──────────────────┬──────────────────┘        │ translation_cache / tts_cache│
                   │ queued                      └──────────────┬─────────────┘
┌──────────────────▼─────────────────────────────────────────────▼────────────┐
│ Worker（`vidtrans serve` 内线程，或独立 `vidtrans worker` 进程）               │
│ prepare → download → source → translate → [tts] → render → upload → finalize │
│                                                                             │
│ 云 provider：OpenAI 兼容 ASR / LLM / TTS                                     │
│ 本地可选：faster-whisper（CPU/CUDA）、本地 OpenAI 兼容 LLM、ffmpeg 硬件编码     │
│ 媒体：yt-dlp、ffmpeg、ffprobe；上传：本地 / boto3 / webdav4                   │
└─────────────────────────────────────────────────────────────────────────────┘
```

- **模块化单体**：API 与 worker 共享领域模型和 provider；SQLite 持久队列，无 Redis。
- **跨平台运行时**：Python 3.12+；`pathlib`、`sys.executable`、`psutil` 进程树终止；不依赖 POSIX-only API。
- **原生运行 + 容器双模式**：`uv run vidtrans serve`（API + 内嵌 worker 线程）为一键启动；`vidtrans serve --no-worker` 只启 API（Docker Compose 的 `api` 服务使用它）；`vidtrans worker` 为独立 worker（Compose 的 `worker` 服务使用它）；`docker compose` 为可选。
- **云优先 + 本地可选**：provider 接口统一；设置页配置云凭据；`/api/v1/options` 暴露当前可用能力。
- **PyVideoTrans 作为未来适配器**：通过 `AsrProvider` / `Translator` / `TtsProvider` 接口，以独立进程调用，不内嵌 GPLv3 代码。

### 4.2 为什么不是以 PyVideoTrans 为核心

已核对 PyVideoTrans 官方文档（[API](https://pyvideotrans.com/api-cn)、[CLI](https://pyvideotrans.com/cli)、[WebUI](https://pyvideotrans.com/webui)、[GitHub](https://github.com/jianchang512/pyvideotrans)）：

| 维度 | 观察 | 影响 |
| --- | --- | --- |
| 定位 | 桌面优先的视频翻译 / 配音工具，WebUI 仅覆盖部分功能 | 队列、认证、网盘、URL 一条龙能力不足 |
| API | `/trans_video`、`/recogn`、`/translate_srt` 等只接收本地文件路径；渠道需先在 GUI 配置 | 不能直接“贴链接一键完成” |
| 流程 | `vtv` 固定包含 TTS 配音；纯字幕任务需拆成 `stt` + `sts` | 与可选的字幕 / 配音模式不完全匹配 |
| 依赖与许可 | 依赖重、GPLv3 | 内嵌有许可与体积成本 |
| 可复用点 | CLI 的 `stt` / `sts` / TTS、多 ASR / 翻译渠道、语音克隆 | 后续作为可选适配器 |

因此 MVP 自建轻量管线；用户已选择“自建 + 预留 PyVideoTrans 适配器”。`yt-dlp GUI`（[Tauri 桌面应用](https://github.com/imsyy/yt-dlp-gui)）同样不用于服务端。

## 5. 流水线与产物

### 5.1 阶段

| 阶段 | 输入 | 输出（任务工作目录） | 进度来源 | 失败处理 |
| --- | --- | --- | --- | --- |
| `prepare` | 任务选项 | 工作目录、能力/资源校验 | 固定 | 磁盘不足 / 超限 / 缺 ffmpeg 失败 |
| `download` | 链接、Cookie | `source.*`、`info.json`、平台字幕、缩略图 | yt-dlp 进度行 | 可重试；机器人校验提示换 Cookie |
| `source` | 视频 / 平台字幕 | `source.srt`、`source.vtt`（必要时音频） | 字幕选择 / ASR 分段 | 无字幕且 ASR 禁用/失败则失败 |
| `translate` | 源字幕、术语表 | `translated.srt`、`translated.vtt` | 批次进度 | JSON 校验失败重试；不回退原文 |
| `tts`（可选） | 翻译字幕、TTS 设置 | `dub.wav`、`dub_meta.json` | 每条合成进度 | TTS 失败任务失败；不静默跳过 |
| `render` | 视频、ASS、可选配音轨 | `subs.ass`、`output.mp4` | ffmpeg `-progress` | 可重试；GPU 编码失败可显式回退 CPU |
| `upload` | 成片、字幕、可选配音轨 | 远程路径 / 本地路径 | 上传回调 | 可重试；本地成片保留 |
| `finalize` | 全部产物 | 任务结果、状态 | 固定 | — |

产物：`output.mp4`、`translated.srt`、`translated.vtt`、`source.srt`、`source.vtt`、`subs.ass`、`info.json`、`task.log`；可选 `dub.wav` / `dub_meta.json`。

### 5.2 进度权重

基础权重：下载 15%、字幕来源 25%、翻译 15%、TTS 10%（仅启用时计入）、压制 25%、上传 10%；按启用的阶段归一化。UI 同时显示阶段列表，不假装精确 ETA。

### 5.3 状态机

- 任务：`queued → running → succeeded | failed | cancelled`；失败后 `retry` 回到 `queued`。
- 阶段：`pending → running → succeeded | failed | skipped | cancelled`。
- 重试保留已完成阶段与产物；只重跑失败阶段及后续阶段。
- worker 在任务开始前启动**独立心跳线程**，整个任务生命周期每 5 秒续租 `heartbeat_at`（不依赖阻塞阶段）；默认失联阈值 180 秒（3 倍心跳间隔），仅在 worker 启动时及定时巡检时重新入队。默认只运行一个 worker（`serve` 线程或独立 worker 二选一）；多 worker 时依靠 SQLite 原子领取，但 MVP 不做并行调度承诺。模型与运行环境状态写入另有跨进程文件锁，避免多进程同时下载/删除/切换工具版本。
- 取消：API 置 `cancel_requested`；worker 在阶段边界、子进程循环、ASR 分段、TTS 请求之间检查；跨平台用 `psutil` 终止进程树。

## 6. 关键实现细节

### 6.1 跨平台运行

- 目标系统：Windows 10/11 x64、macOS 13+（arm64 / x64）、Linux x86_64；Python 3.12+；Node 22+ 仅构建前端时需要。
- 外部工具：
  - `yt-dlp`：以 `sys.executable -m yt_dlp` 调用，避免 PATH 与可执行文件差异。
  - `ffmpeg` / `ffprobe`：配置 `VIDTRANS_FFMPEG` / `VIDTRANS_FFPROBE`，未配置时用 `shutil.which` 查找；`vidtrans check` 验证 libass、字体与编码器。
  - 字体：平台探测优先 `Noto Sans CJK SC`（Linux）/ `Microsoft YaHei`（Windows）/ `PingFang SC`（macOS），允许 `VIDTRANS_ASS_FONT` 覆盖；禁止依赖 `fc-list` 作为唯一探测（Windows 无此工具）；缺失时 `vidtrans check` 提示并回退到已探测字体。Docker 安装 `fonts-noto-cjk`。
- 进程管理：`subprocess` 参数数组 + `shell=False`；`psutil.Process(pid).children(recursive=True)` 终止进程树；不依赖 `SIGTERM` 作为唯一取消方式。
- 文件系统：
  - 任务目录 UUID；文件名统一清洗：控制字符、路径分隔符、Windows 保留名（`CON`、`NUL` 等）、结尾空格 / 点、超长名、Unicode 归一化；大小写不敏感文件系统也要避免碰撞。
  - 临时 Cookie 文件权限尽量 0600（Windows 上为最佳努力）；运行结束删除。
  - 路径统一 `pathlib.Path`，写入文本显式 UTF-8、`newline="\n"`。
- 原生启动：`vidtrans serve` 启动 FastAPI 与内嵌 worker 线程；`vidtrans serve --no-worker` 只启动 API；`vidtrans worker` 单独消费队列；`vidtrans check` 检查环境。Docker Compose 的 `api` 服务必须使用 `vidtrans serve --no-worker`，`worker` 服务使用 `vidtrans worker`，保证只有一个 worker。
- CI：后端单元测试在 Linux / Windows / macOS 矩阵运行；三平台各有一个 fake-provider 冒烟（启动 `serve`、health、创建 / 取消任务、下载产物）；ffmpeg 集成测试在 Linux 运行；前端在 Linux 构建与测试；Docker 构建在 Linux。

### 6.2 下载与字幕获取

- `yt-dlp -J --no-playlist --skip-download` 探测；读取 `title`、`duration`、`thumbnail`、`formats`、`subtitles`、`automatic_captions`、`language`。
- 下载参数：`--no-playlist`、格式上限、`--merge-output-format mkv`、`--write-info-json --write-thumbnail`、字幕标志、`--cookies`、进度模板、`--print after_move:filepath`。
- 字幕选择：
  - `auto`：人工字幕 → 自动字幕 → ASR（按 `asr_provider` 解析）。
  - `captions`：人工 → 自动；都没有则失败。
  - `asr`：强制 ASR。
- 语言：优先用户指定源语言；否则元数据语言 / 自动字幕原始语言（区分 YouTube 自动翻译变体）。
- 自动字幕清洗：滚动重复行、`<c>` 标签、实体、重叠时间；详见 6.4。
- Cookie：按站点加密存储；运行时写入 0600 临时文件；API / 日志不返回。
- 错误分类：`login_required`、`bot_check`、`unsupported_url`、`format_unavailable`、`network`、`disk_full` 等；错误信息给下一步。
- 白名单：只允许 YouTube / 哔哩哔哩相关域名；拒绝内网 IP、`file:`、含凭据 URL；不使用 shell。`b23.tv` 等短链在交给 yt-dlp 前用带校验的 HTTP 客户端逐跳解析重定向（最多 5 跳），每一跳的 host 必须在白名单内，且对 host 解析出的 IP 拒绝 loopback / private / link-local / multicast / unspecified / IPv6-mapped 地址；缩略图代理复用同一校验函数。详见 10 节。

### 6.3 ASR / VTT（云优先，本地 GPU 可选）

- **顺序**：平台字幕（人工优先）→ 云 ASR（若配置）→ 本地 GPU ASR（若可用且选择）→ 本地 CPU ASR。
- `asr_provider`：
  - `auto`：云 ASR 已配置则用云；否则检测到 CUDA 用 `local_gpu`；否则 `local_cpu`。
  - `cloud`：OpenAI 兼容 `/audio/transcriptions`；未配置则失败。
  - `local_gpu`：faster-whisper + CUDA；不可用则失败并提示切云或 CPU。
  - `local_cpu`：faster-whisper CPU int8。
- 云 ASR：
  - 音频转 16 kHz 单声道 MP3（32–48 kbps）；超过大小 / 时长限制自动切片（默认 10–15 分钟），时间戳加偏移。
  - `verbose_json` 分段；若服务只返回文本而没有时间戳则明确失败。
  - 429 / 5xx 退避重试；记录 usage（若返回）。
- 本地 ASR：
  - `faster-whisper`，VAD、词级时间戳；CPU `int8`，CUDA `float16/int8_float16`（取决于 CTranslate2 支持）；默认模型由 Phase 0 决定（CPU 默认 `small`，GPU 可用更大模型）。
  - 模型缓存到 `data/models/whisper/`（或 `VIDTRANS_MODEL_DIR`）；首次下载前检查磁盘与内存（模型大小表 + 可用内存阈值），下载失败 / 校验失败给出可操作错误；支持 `HF_ENDPOINT` 镜像。模型下载 / 加载失败不能静默转为其他 provider，除非 `asr_provider=auto` 且按顺序回退并写日志。
  - CUDA 检测：`ctranslate2.get_cuda_device_count()` + 首次加载失败处理；`auto` 模式下回退 CPU 必须写入任务日志与能力提示。Phase 0 需要在目标机器验证 CUDA 安装要求。
- 输出：统一 `Segment` / `Word` → 清洗 / 断句 → SRT + VTT（`WEBVTT`，毫秒）。
- 无字幕且 ASR 不可用：失败；不生成空字幕。
- 长视频建议：平台字幕 > 云 ASR（无 GPU 时）> 本地 GPU > 本地 CPU；`auto` 模式按此顺序解析。

### 6.4 字幕清洗、断句与时间轴

- 模型：`Word(text, start_ms, end_ms)`、`Segment(start_ms, end_ms, text, words)`、`Cue(index, start_ms, end_ms, text, words)`；**统一定义在 `domain/transcript.py`**，字幕模块、ASR provider、翻译服务都从 domain 导入，禁止各模块重复定义。
- 流程：
  1. 解析 SRT / VTT，去 BOM、统一换行、去标签 / 实体。
  2. 清洗自动字幕：合并滚动重复文本；清理重叠；空字幕丢弃。
  3. 断句：标点、停顿 > 0.6 秒、最大时长 / 字数 → 句子 → 字幕条；拉丁每行约 42 字符、中文每行约 18 字、最多 2 行、单条约 ≤7 秒。
  4. 无词级时间戳按字符数比例分配；无时间戳时失败而不是伪造。
  5. 保证不重叠、不倒退、最短约 1.2 秒。
  6. 翻译后按目标语言上限重排（见 6.5）。
- 阅读速度阈值：中文约 9 字/秒，拉丁约 17 字符/秒；超限优先拆条，其次标记问题，不丢字。

### 6.5 翻译（云优先）

- OpenAI 兼容 Chat Completions；`base_url` / `api_key` / `model` 可配置；本地 Ollama / vLLM 只要兼容也可用（可选）。
- 分块（约 1500–2500 字符 / 批），附带目标 / 源语言、术语表、上一批上下文、JSON 输出约束。
- 字幕文本作为 JSON 数据字段，不拼接到系统指令；提示词声明字幕为不可信数据。
- 校验 ID 缺失 / 重复 / 多出 / 空串 / 非法 JSON；重试（默认 2 次）；仍失败则任务失败，不回退原文。
- 缓存：模型 + 提示词版本 + 目标语言 + 术语表 + 源文本哈希；重试 / 重新生成不重复计费。
- 译文超长：按标点 / 空格拆条并重新分配时间；不重叠、不丢字。
- 记录 usage（若 API 返回）与提示词版本。

### 6.6 TTS 与配音轨（可选）

- 默认 `dubbing_mode = off`；可选 `replace`（替换原声）或 `mix`（原声降低后混合）。
- 云 TTS provider：OpenAI 兼容 `/audio/speech`（`base_url`、`api_key`、`model`、`response_format` 可配置）；`voice` 来自设置中的音色目录（`/options.tts.voices`）或任务覆盖。MVP 不做语音克隆 / 多角色 / 多说话人。
- 可配置策略（后端提供默认值，前端从 `/options.tts` 读取）：
  - `tts_mix_original_volume`：mix 模式下原声音量，默认 0.15，范围 0–1。
  - `tts_max_tempo`：单条字幕允许的最大加速倍数，默认 1.5，范围 1.0–2.0。
  - `tts_overlap_warn_ms`：允许的重叠警告阈值，默认 200ms。
  - `max_tts_duration_s`：配音任务最大时长，默认 7200 秒（2 小时）；超过时 `prepare` 失败并提示关闭配音或调高配置。
- 流程：
  1. 以翻译后的每条字幕为文本单位调用云 TTS；按 provider + voice + speed + 文本缓存（`data/cache/tts/` 文件 + `tts_cache` 表）；限流并发（默认 2–4）与退避重试；取消检查贯穿请求之间。
  2. 逐条探测时长；若超过字幕时隙，用 `atempo` 加速（不超过 `tts_max_tempo`）；仍超出则允许重叠并记录警告，不截断文字。
  3. **分块合成**：按 cue 边界切块（目标每块 ≤10 分钟且 ≤64 条；边界只在 cue 的结束 / 下一条开始处，绝不切开一条 cue）；每块时间窗 `[window_start_ms, window_end_ms)` 连续覆盖 `[0, video_duration)`。块内 `adelay` 使用相对 `window_start` 的偏移；基础轨用 `anullsrc` 补到窗口长度，混音后 `apad` + `-t window_duration` 精确补齐，因此块间静音不会被压缩、不会累积漂移。每块滤镜图写入 `-filter_complex_script <file>`（FFmpeg 6/7 均支持；7.x 仅提示 deprecated），输入文件名也写入同一工作目录；最后 concat demuxer 拼接为 `dub.wav`，`-t video_duration` 兜底。避免数千个 `-i` 输入导致 Windows 32K 命令行上限。
  4. `replace` 只使用配音轨；`mix` 在块内把原声按 `tts_mix_original_volume` 混入。渲染阶段只接收最终 `dub.wav` 作为音频覆盖，不改变视频画面与字幕时间轴。
  5. 块边界不变量（测试覆盖）：所有块首尾相接、总时长等于视频；没有 cue 跨越块边界；块内空静音被 pad 保留；最后一块裁到视频时长。
- 失败语义：只有 `dubbing_mode=off` 才跳过 TTS 阶段。若 `dubbing_mode` 为 `replace` / `mix` 但未配置可用 TTS provider，`prepare` 直接失败；请求失败、返回空音频、探测失败、无时间轴同样任务失败，**不得静默关闭配音**。
- 元数据：`dub_meta.json` 记录每条文本、时隙、原始时长、加速倍数、重叠警告、块边界与 TTS 请求数。
- 成本与耗时：按字符 / 请求计费；在任务详情显示请求数；缓存清理按总大小 LRU（默认上限 2GB）。

### 6.7 硬字幕 / 软字幕与硬件编码

- ASS 由视频实际分辨率生成；字号、边距按高度比例；默认字体按平台选择并允许 `VIDTRANS_ASS_FONT` 覆盖：Linux 优先 `Noto Sans CJK SC`，Windows 优先 `Microsoft YaHei`，macOS 优先 `PingFang SC`；缺失时 `vidtrans check` 提示并回退到已安装 CJK 字体。Docker 镜像安装 `fonts-noto-cjk`。
- **ASS 路径**：渲染时以任务工作目录为 `cwd`，ASS 使用固定相对文件名 `subs.ass`（避免 Windows 盘符、反斜杠与空格进入 libass filter 参数）；输入 / 输出也使用相对文件名。命令构建器负责验证文件位于工作目录内。
- 硬字幕命令（无配音 / `replace` / `mix` 都走 `audio_override` 可选参数；`mix` 的原声已在 `dub.wav` 中混好）：

```bash
# 无配音：-map 0:v:0 -map 0:a:0?
ffmpeg -y -hide_banner -nostats -loglevel error -progress pipe:1 \
  -i input.mkv \
  -map 0:v:0 -map 0:a:0? \
  -vf "ass=subs.ass" \
  -c:v libx264 -preset fast -crf 21 -pix_fmt yuv420p \
  -c:a aac -b:a 192k -movflags +faststart output.mp4

# 有配音：-i dub.wav -map 0:v:0 -map 1:a:0
```

- **EncoderProfile**：每种编码器独立定义参数，不能统一套 `-preset/-crf`：
  - `libx264`：`-preset {fast|medium} -crf {crf} -pix_fmt yuv420p`。
  - `h264_nvenc`：`-preset p2|p4 -rc vbr -cq {crf} -b:v 0 -pix_fmt yuv420p`。
  - `h264_videotoolbox`：`-q:v {clamp(100 - 2 * crf, 1, 100)} -pix_fmt yuv420p`；MVP 中忽略 `encoder_preset`，Phase 0 验证映射并按结果调整。
  - QSV / AMF / VAAPI 进入后续路线（VAAPI 需要设备与 `hwupload` 滤镜）。
  - `auto` 通过 `ffmpeg -encoders` + 一次极短试编码（缓存结果）选择；探测 / 编码失败时显式回退 `libx264` 并记录警告。无 GPU 时直接 CPU。
- 软字幕：`-c:v copy -c:a aac -c:s mov_text`，视频不重编码；音频按需转 AAC；无配音 / 配音映射规则同上。软字幕无法复杂样式。
- HDR / 10-bit 源：MVP 输出 SDR 8-bit 并在 UI 提示。
- 进度：`-progress pipe:1`；取消终止 ffmpeg 并删除未完成输出；先写 `output.part.mp4`，成功后用 ffprobe 校验轨道与时长，再原子重命名为 `output.mp4`。
- 不静默改变字幕模式；GPU 编码回退是唯一允许的自动回退，且必须记录。

### 6.8 上传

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

- 本地：配置根目录内 `.part` → 原子重命名；路径穿越拒绝；跨平台文件名清洗。
- S3：`boto3` + `TransferConfig`；自定义 `endpoint_url` / region / path-style；进度回调；错误映射。
- WebDAV：`webdav4` `upload_fileobj(..., callback=...)`；Basic / Digest 认证；目录创建；错误映射。
- 上传成片 + 字幕文件（+ 可选配音轨）；远程路径 `{prefix}/{date}/{name}`；失败保留本地成片可重试。
- 结果记录 backend、路径 / URL、大小、耗时。

### 6.9 队列、重试与并发

- SQLite `tasks` 队列，`BEGIN IMMEDIATE` 原子领取；默认单 worker、一次一任务。`vidtrans serve`（内嵌 worker）与 `vidtrans serve --no-worker` + `vidtrans worker`（独立 worker）二选一；Compose 使用后者。启动时检测到不合理的 worker 组合（例如 Compose 的 api 未加 `--no-worker`）应报错或明确日志，文档给出唯一推荐配置。
- 任务开始前启动独立心跳线程，每 5 秒续租；阻塞阶段（yt-dlp / ASR / ffmpeg / TTS）不会导致误判失联。`requeue_stale` 仅在 worker 启动与定时巡检时处理超过 180 秒未续租的任务；`attempt` 递增用于审计。
- 阶段产物清单 `artifacts.json`：重试时不仅检查存在与非空，还按类型校验（视频/音频用 ffprobe 验证轨道与时长，字幕用解析器验证）。写入先 `.part` 临时文件，成功后原子重命名。
- TTS 缓存位于 `data/cache/tts/`（不随任务目录清理）；`tts_cache` 记录路径 / 时长；LRU 清理默认总大小上限 2GB。翻译缓存保留，可按设置清理。
- 错误码 + 用户中文消息；原始异常 / stderr 写任务日志并脱敏。
- 资源限制：最大时长、最大上传、磁盘余量、模型内存检查；配音任务另受 `max_tts_duration_s` 限制。

### 6.10 Provider 接口

```python
class VideoDownloader(Protocol):
    def probe(self, url: str, cookies: CookieRef | None) -> VideoInfo: ...
    def download(...) -> DownloadResult: ...

class AsrProvider(Protocol):
    def transcribe(self, media_path: Path, language: str | None,
                   on_progress: Callable[[float], None],
                   is_cancelled: Callable[[], bool]) -> list[Segment]: ...

class Translator(Protocol):
    def translate(self, cues: list[Cue], request: TranslationRequest,
                  on_progress: Callable[[float], None]) -> list[str]: ...

class TtsProvider(Protocol):
    def synthesize(self, text: str, voice: str, speed: float,
                   language: str) -> bytes: ...
```

## 7. 数据模型

### 7.1 `tasks`

`id`、`source_url`、`platform`、`title`、`duration_s`、`thumbnail_path`、`options_json`、`status`、`current_stage`、`progress`、`error_code`、`error_message`、`cancel_requested`、`worker_id`、`heartbeat_at`、`attempt`、`artifacts_json`、`result_json`、`created_at`、`started_at`、`finished_at`。

### 7.2 `task_stages`

`task_id`、`name`（含 `tts` 可选阶段）、`status`、`progress`、`message`、`started_at`、`finished_at`；主键 `(task_id, name)`。

### 7.3 设置与缓存

- `settings`：`key`、`value_ciphertext`、`is_secret`、`updated_at`。密钥用 Fernet 加密；API 只返回脱敏值。
- `translation_cache`：`cache_key`、`text`、`created_at`。
- `tts_cache`：`cache_key`、`audio_path`、`duration_ms`、`created_at`。
- 工作目录 `data/work/{task_id}/`；模型 `data/models/`；输出 `data/output/`；日志 `data/logs/`。

### 7.4 任务选项（新增 / 变更）

```text
subtitle_source: auto | captions | asr
asr_provider: auto | cloud | local_gpu | local_cpu
asr_model: string | null
translation_model: string | null
glossary: string
subtitle_mode: hard | soft
style_preset: string
encoder: auto | libx264 | h264_nvenc | h264_videotoolbox
max_height: 480 | 720 | 1080 | 1440 | 2160
encoder_preset: fast | medium
crf: 16..30
dubbing_mode: off | replace | mix
tts_voice: string | null
tts_speed: 0.5..2.0
tts_mix_original_volume: 0..1 (默认 0.15)
tts_max_tempo: 1.0..2.0 (默认 1.5)
tts_overlap_warn_ms: 0..2000 (默认 200)
upload_backend: local | s3 | webdav | null
remote_dir: string
source_language / target_language
```

`tts_voice` 的可选项来自 `/api/v1/options.tts.voices`（设置在 TTS provider 的 `voice_catalog` 中）；空目录时允许手工填写 voice ID。QSV / AMF / VAAPI 编码器在后续版本提供。

## 8. API

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/api/v1/parse` | 探测链接，返回元数据、字幕、推荐选项 |
| POST | `/api/v1/tasks` | 创建任务 |
| GET | `/api/v1/tasks` | 历史列表（分页 / 状态） |
| GET | `/api/v1/tasks/{id}` | 详情（阶段、进度、产物、错误） |
| GET | `/api/v1/tasks/{id}/events` | SSE 进度 |
| POST | `/api/v1/tasks/{id}/cancel` | 取消 |
| POST | `/api/v1/tasks/{id}/retry` | 重试（保留已完成阶段） |
| GET | `/api/v1/tasks/{id}/artifacts/{name}` | 下载（Range） |
| GET | `/api/v1/tasks/{id}/logs` | 脱敏日志尾部 |
| GET | `/api/v1/options` | 语言、模式、样式、能力（CUDA / 编码器 / 已配置 provider） |
| GET / PUT | `/api/v1/settings` | 全局设置（密钥脱敏） |
| POST | `/api/v1/settings/test` | 测试 LLM / ASR / TTS / 上传连接 |
| PUT / DELETE | `/api/v1/settings/cookies/{site}` | 上传 / 清除 Cookie |
| GET | `/api/v1/thumbnails/{task_id}` | 缩略图代理（CDN 白名单） |
| POST | `/api/v1/auth/login` / `logout` | 单用户认证（启用时） |
| GET | `/api/v1/health` | 健康检查 |

- 解析可能耗时数秒，限制并发并缓存约 10 分钟。
- SSE 0.5–1 秒轮询数据库，变化才推送；15 秒心跳；终态关闭。
- 错误统一 `{code, message, detail?}`。

### 8.1 `GET /api/v1/options` 契约（前端唯一选项来源）

```text
OptionsResponse:
  languages: [{code, label}]
  defaults: TaskOptions
  subtitle_sources: [{value, label, description}]
  subtitle_modes: [{value, label}]            # hard / soft
  dubbing_modes: [{value, label}]             # off / replace / mix
  asr_providers: [{value, label, available, reason?}]
  local_asr_models: [{id, label, min_memory_gb?}]
  style_presets: [{id, label, description}]
  encoders: [{value, label, available}]
  upload_backends: [{value, label, configured}]
  tts:
    available: bool
    voices: [{id, label}]
    default_voice: string | null
    max_tempo: number
    mix_original_volume: number
    overlap_warn_ms: number
  capabilities:
    cuda_available: bool
    hardware_encoders: [string]
    cloud_asr_configured: bool
    cloud_tts_configured: bool
    llm_configured: bool
    local_asr_available: bool
    auth_enabled: bool
```

- 语言、字幕 / 配音模式、样式、编码器、上传后端、TTS 音色与默认值全部来自该接口；前端不得硬编码。
- 契约测试在 Task 12 完成；Task 13 / 14 只能使用该响应中的字段。

## 9. 前端（Pop Material）

完整规范：[ui-design.md](ui-design.md)；色值：[ui-tokens.json](ui-tokens.json)。

- **风格**：Material 3 语义配色 + 波普平面视觉（粗墨线、硬投影、半调网点、星爆贴纸、分镜卡片）。
- **颜色**：M3 light / dark 角色由 Material Color Utilities 从 Pop Pink / Cyber Cyan / Lemon 三个源色生成；Pop 品牌色作为 M3 自定义颜色；所有 on-* 组合 ≥4.5:1。
- **字体**：Archivo Black（拉丁展示）+ Space Grotesk（正文）+ 系统中文字体回退；日志等宽。
- **组件**：自建 M3 语义组件（Button / TextField / Select / Chip / Card / Dialog / Toast / Progress / Stepper / Tabs），不依赖重型 UI 框架。
- **页面**：首页（Hero URL 输入 → 解析 → 分镜选项 → 粘性开始按钮）、任务详情（状态、Stepper、进度、日志、产物）、历史、设置。
- **无障碍**：键盘全流程、焦点环、reduced motion、light/dark、颜色不作为唯一状态。
- 选项默认值来自 `/options` 与 `/settings`；前端不硬编码模型名、语言、样式像素尺寸或颜色。
- 设计令牌集中管理；组件测试 + 对比度测试；构建后由 FastAPI 同源托管。

## 10. 安全与隐私

- **认证**：默认仅监听 127.0.0.1，Docker Compose 默认把端口发布到 `127.0.0.1`。对局域网开放时必须设置 `VIDTRANS_AUTH_PASSWORD_HASH`（Argon2id，`vidtrans hash-password` 生成）。非 loopback 且未配置内置认证时**默认拒绝启动**；只有显式设置 `VIDTRANS_TRUST_PROXY_AUTH=true`（由可信反向代理完成认证）或 `VIDTRANS_ALLOW_INSECURE_BIND=true`（明确接受风险）才放行，并写启动日志。
- **会话**：签名会话 Cookie `vidtrans_session`，HttpOnly、SameSite=Lax、HTTPS 时 Secure；登录接口限速；状态变更请求校验 `Origin` / `Referer` 同源（CSRF 防护）；SSE 与产物下载同样要求登录 Cookie。认证关闭且 `ALLOW_INSECURE_BIND` 时只允许本机访问；代理认证模式由反向代理负责登录，应用只接受本机代理来源。
- **密钥 / Cookie**：Fernet 加密；API 只返回掩码；日志脱敏；Cookie 临时文件 0600（Windows 最佳努力）并删除。
- **SSRF**：
  - 输入 URL 只允许 http(s) 与平台域名白名单；拒绝 IP 字面量、含凭据 URL、非标准端口与非法路径。
  - 对 `b23.tv` / `youtu.be` 等短链，在交给 yt-dlp 前用独立 HTTP 客户端**逐跳**解析重定向（最多 5 跳，不发送 Cookie），每一跳校验目标 host 与 DNS 解析结果；任意一跳不合法直接拒绝。
  - 任意主机保持严格公网单播校验；平台白名单主机与平台图片 CDN（`*.ytimg.com`、`*.hdslb.com`）采用窄范围可信策略：公网 + IPv4/IPv6 fake-IP（`198.18.0.0/15`、`fc00::/18`）放行；RFC1918/CGNAT/其他 ULA 仅在存在匹配当前 URL 协议的代理环境变量且未被 `NO_PROXY` 排除时放行；loopback、link-local、云 metadata、multicast、unspecified、reserved 始终拒绝。所有解析地址都要通过校验，不能只检查 host 字符串。
  - 缩略图代理复用同一校验函数，限制大小、超时、无凭据；不跟随到未校验的地址。
  - 残余风险：预检 DNS 与 yt-dlp 再次解析之间存在 DNS rebinding / TOCTOU 窗口；本机单用户场景接受此风险，文档明示。进一步收紧需固定解析结果或出站代理，进入后续路线。
- **命令注入**：所有外部进程参数数组、`shell=False`；用户输入不进入过滤器字符串；ASS / ffmpeg 使用工作目录内固定相对文件名。
- **路径**：UUID 任务目录；输出名清洗（含 Windows 保留名）；产物下载只允许 manifest 中列出的文件名，拒绝路径穿越；上传路径拒绝 `..`；本地输出限制根目录。
- **资源**：最大时长 / TTS 时长 / 文件 / 上传、磁盘检查、单任务、取消终止进程树。
- **合规**：仅处理有权使用的内容；不绕过 DRM；平台条款与版权提示。
- **第三方许可**：faster-whisper（MIT）、yt-dlp（Unlicense）、ffmpeg（构建决定 LGPL/GPL）、Noto CJK（OFL）、Archivo Black / Space Grotesk（OFL）、webdav4（MIT）、boto3（Apache-2.0）；PyVideoTrans（GPLv3）仅未来独立进程适配。

## 11. 部署

- **原生（推荐给有 GPU 的桌面）**：
  1. 安装 Python 3.12+、`uv`、Node 22+（仅构建前端）、ffmpeg（含 libass）。
  2. `uv sync`；`pnpm --dir web install && pnpm --dir web build`；`uv run vidtrans serve`。
  3. 浏览器打开 `http://127.0.0.1:8080`；`vidtrans check` 检查 ffmpeg / libass / 字体 / GPU / 编码器。
- **Docker（推荐给 NAS / 服务器）**：`docker compose up -d --build`，`api`（`vidtrans serve --no-worker`）+ `worker`（`vidtrans worker`）两服务，只有 worker 消费队列；Linux 下 NVIDIA GPU 需 NVIDIA Container Toolkit；Windows 通过 WSL2；macOS Docker 无 CUDA。
- GPU 能力矩阵：
  - NVIDIA：faster-whisper CUDA（需驱动 / CUDA / cuDNN，按 CTranslate2 要求）、NVENC。
  - Apple Silicon：无 CUDA；CPU ASR；ffmpeg VideoToolbox（视构建支持）。
  - Intel / AMD：CPU ASR；硬件编码 QSV / AMF / VAAPI 属于后续路线。
  - 无 GPU：云 ASR 或 CPU ASR；CPU libx264。
- 数据卷：`data/`、`models/`；SQLite + `secret.key` 备份；Cookie / API Key 需重新配置或恢复密钥。
- 升级：镜像重建 / `uv sync`；Alembic 迁移；yt-dlp 随环境更新。

## 12. 可行性与成本

| 项 | 预期 | 说明 |
| --- | --- | --- |
| 跨平台 | 可行 | Python / Web 跨平台；主要风险在 ffmpeg 构建差异、Windows 路径 / 进程、GPU 驱动 |
| 下载 | 可行但受平台风控 | 住宅 IP 更好；Cookie + yt-dlp 更新；错误提示明确 |
| 云 ASR / VTT | 可行，无 GPU 首选 | 需 API Key；按音频时长计费；长音频切片 |
| 本地 GPU ASR | 可行，取决于 CUDA 环境 | 首次配置成本高；无 GPU / macOS 走云或 CPU |
| 翻译 | 可行 | 云 LLM 按 token 计费；JSON 校验 + 重试 + 缓存 |
| TTS | 可行，质量与同步是主要风险 | 云 TTS 按字符计费；逐条合成 + 时间对齐；默认关闭 |
| 硬字幕 | 可行，耗时是主要成本 | 有 GPU 可用 NVENC / VideoToolbox；否则 x264 fast；软字幕快速 |
| 上传 | 可行 | 本地 / WebDAV / S3 均有成熟库；凭据与网络需处理 |
| 前端 | 可行 | 自建 Pop Material 组件；无重型依赖；需保证对比度与响应式 |
| 开发量 | Phase 0：3–4 天；MVP：5–6 周；稳定化：1–2 周 | 一名熟悉 Python + TypeScript 的开发者估算；并行代理可压缩 |

**成本口径**：云 ASR 按分钟 / 小时，云 LLM 与 TTS 按 token / 字符；本地 GPU 仅电费与硬件。任务详情记录 usage（若返回）与 TTS 请求数。

## 13. 风险与对策

| 风险 | 影响 | 对策 |
| --- | --- | --- |
| 平台风控 / Cookie 过期 | 下载失败 | 明确错误、Cookie 管理、yt-dlp 更新、可选 PO Token；本地文件入口后续 |
| 云服务差异 / 限流 | ASR / 翻译 / TTS 失败 | provider 适配层、重试、usage 日志、可切换 provider；不静默降级 |
| 云端隐私 / 内容政策 | 字幕与文本外发 | 文档明示；可切换本地 OpenAI 兼容 LLM / 本地 ASR；不记录完整字幕到日志 |
| TTS 时长不匹配 | 配音重叠 / 不同步 | atempo 上限、重叠警告、元数据记录；默认关闭；后续支持多角色 / 对齐 |
| 跨平台 ffmpeg / 字体 / GPU | 某平台不可用 | `vidtrans check`、文档、能力探测、CPU 回退；CI 多平台测试 |
| 硬字幕耗时长 | 等待 | 软字幕快速路径、GPU 编码、分辨率 / 预设可调、Phase 0 实测 |
| 译文超长 | 不可读 / 重叠 | 断句 + 重排 + CPS 校验；不丢字 |
| 密钥 / Cookie 泄露 | 账号风险 | 加密、脱敏、临时文件权限、日志过滤、禁止入 Git |
| GPLv3 | 分发合规 | 不内嵌 PyVideoTrans；未来独立进程适配器 |
| 范围蔓延 | 延期 | MVP 明确不做编辑器 / 批量 / 多用户 / 语音克隆；新增需求进入 Phase 2 |

## 14. 验收标准（MVP）

1. **无 GPU 路径**：配置云 ASR + 云 LLM，完成 YouTube / 哔哩哔哩（含 Cookie）视频的字幕、翻译、硬字幕 **与** 软字幕、上传全流程；同时可下载翻译后的 SRT 与 VTT。没有云 Key 时，本地 CPU ASR 路径可用。
2. **本地 GPU 可选**：CUDA 可用时选择本地 GPU ASR 成功；不可用时给出明确错误或按 `auto` 回退 CPU 并记录日志；NVENC / VideoToolbox 探测、试编码与回退有测试。
3. **TTS（可选）**：配置云 TTS 后，`replace` / `mix` 两种模式产出可播放成片；关闭时不调用 TTS；开启但未配置时 `prepare` 失败；请求失败任务失败；`max_tts_duration_s` 生效。
4. **跨平台**：Linux 完整测试；Windows / macOS 的 CI 冒烟必须真实启动 `serve`、访问 `/health`、用 fake provider 创建并完成 / 取消任务、下载产物；原生启动与 Docker 启动二选一可用；`vidtrans check` 在三平台可用。
5. **前端**：Pop Material light / dark 两主题；首页 / 任务详情 / 历史 / 设置；键盘可操作；关键 on-* 对比度与非文本对比度测试通过；系统深色时手动切浅色生效；1440 / 1024 / 390 视口无布局破坏。
6. **稳定性**：取消、失败重试、上传失败单独重试、worker 崩溃恢复、阻塞阶段心跳续租均有测试；不静默回退。
7. **安全**：日志 / API / 前端无密钥与 Cookie 明文；启用认证后未登录不可访问；SSRF（重定向 / DNS / 内网 / IPv6-mapped）、路径穿越、命令注入、产物白名单均有自动化用例。
8. **工程**：后端 lint / 类型 / 测试；前端 lint / 测试 / 构建；Docker 健康检查；Phase 0 数据记录（缺失真实 Key / Cookie 时明确标记“未验证”，不得伪造）。

## 15. 后续路线

- Phase 2：双语字幕、术语表管理、样式预设编辑、批量 / 播放列表、字幕编辑器、通知、OpenList 原生 API、PO Token 插件、QSV / AMF / VAAPI 硬件编码、TTS 多角色 / 更精细对齐。
- Phase 3：PyVideoTrans 适配器（配音 / 多角色 / 语音克隆）、说话人分离、多用户与队列扩容、HDR 色调映射、桌面安装包。
- 云 provider 扩展：DeepL / Azure / Google、ElevenLabs / Edge TTS、Deepgram / AssemblyAI 等；均通过 provider 适配层。

## 16. 待确认（不阻塞实现；Phase 0 前尽量提供）

- 目标云平台与模型：LLM（DeepSeek / OpenRouter / 其他）、云 ASR（OpenAI / Groq / 其他）、云 TTS（OpenAI 兼容 / 其他）；MVP 只实现 OpenAI 兼容协议。
- 是否已有可用的云 API Key；是否接受把字幕与文本发送到云端（缺失时实现侧用 fake provider，Phase 0 标记未验证）。
- 目标机器 OS 与 GPU（NVIDIA / Apple Silicon / 无 GPU）；是否优先原生运行。
- 是否现在就需要 TTS 配音（默认关闭；开启需云 TTS Key 与音色）。
- Phase 0 前置项缺失（Key / Cookie / GPU / 测试链接）时：实现继续使用 fake provider，Spikes 中标记“未验证”，不得伪造数据或锁定默认模型。
- 测试用 YouTube / 哔哩哔哩链接与 Cookie。
- S3 / WebDAV 具体服务类型（MinIO、R2、Nextcloud、OpenList WebDAV 等）。

## 17. 参考资料

- PyVideoTrans API：<https://pyvideotrans.com/api-cn>
- PyVideoTrans CLI：<https://pyvideotrans.com/cli>
- PyVideoTrans WebUI：<https://pyvideotrans.com/webui>
- PyVideoTrans 仓库（GPLv3）：<https://github.com/jianchang512/pyvideotrans>
- yt-dlp：<https://github.com/yt-dlp/yt-dlp>
- yt-dlp GUI（桌面应用）：<https://github.com/imsyy/yt-dlp-gui>
- faster-whisper：<https://github.com/SYSTRAN/faster-whisper>
- webdav4：<https://github.com/skshetry/webdav4>
- ffmpeg ass filter：<https://ffmpeg.org/ffmpeg-filters.html#ass>
- Material Design 3 · Color roles：<https://m3.material.io/styles/color/roles>
- Material Color Utilities：<https://github.com/material-foundation/material-color-utilities>
- WCAG 2.2 Contrast：<https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html>

## 18. 0.3.0 增量设计（运行环境 / 模型预设 / 可观测性）

- **运行环境**：新增 `vidtrans.runtime`，包含固定版本目录（`catalog.py`）、状态（`state.py`）、解析（`resolver.py`）、下载安装（`installer.py`）与本地 Whisper 模型管理（`models.py`）。解析优先级：显式环境变量/设置 → 受管 active 版本 → `VIDTRANS_BUNDLED_DIR` 内置目录 → PATH → 开发模式模块回退。安装下载按固定 SHA-256 校验，单文件流式写入与 gzip 解压，原子替换，安装后可执行验证；安装不自动激活，回滚消费 previous，当前激活版本不可删除。`vidtrans _ytdlp` 隐藏命令修复 PyInstaller 冻结后 `sys.executable -m yt_dlp` 失效问题。
- **模型预设**：`providers/presets.py` 为 LLM/ASR/TTS 提供按能力的预设（百炼、火山、DeepSeek、自定义 OpenAI 兼容）；设置配置新增 `provider_id` 与 `workspace_id` 并兼容旧值。LLM 通过 `POST /settings/models` 调用 `{base_url}/models` 获取列表，失败回退预设。ASR/TTS 原生适配器位于 `providers/{asr,tts}/`，由工厂按 `provider_id`/协议构造；百炼 ASR 输出真实句/词时间戳，火山 Ark ASR 分片生成近似时间轴并显式警告；百炼/火山 TTS 原生接口统一返回音频字节。
- **日志**：`logging.py` 增加上下文 request/task id、JSONL 格式化、轮转文件与脱敏（含 URL 查询签名参数）；`api/middleware.py` 为每个请求记录方法/路径/状态/耗时并返回 `X-Request-ID`；`api/routers/diagnostics.py` 提供列表/尾部/下载；任务、阶段、worker、provider、环境与设置操作接入 `log_event`，同时保留任务日志文件。
- **前端**：设置页按 `?tab=` 分为模型服务、本地 ASR、运行环境、下载与上传、通用、日志与诊断；启动预检必需项缺失时显示门禁，可选失败仅警告。环境与日志 API 保持认证；`/environment/preflight` 公开只读供桌面壳与登录后界面使用。
