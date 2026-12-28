# 用户指南

Video Translator 把 YouTube / 哔哩哔哩链接变成带字幕的视频：粘贴链接 → 选择选项 → 下载 → 平台字幕或云 ASR → LLM 翻译 →（可选）云 TTS 配音 → 硬字幕 / 软字幕压制 → 上传到本地目录 / S3 / WebDAV。全程在一个网页里完成，单用户、单任务串行。

- 部署与配置（原生 / Docker、反向代理、备份、GPU）见 [部署指南](deployment.md)。
- 架构、接口与安全细节见 [设计方案](design.md)。

## 1. 安装与启动

### 桌面发布版（Windows / macOS / Linux，推荐）

从 GitHub Release 下载对应平台产物（Windows `VideoTranslator-0.2.0-win-x64.exe` 或 `VideoTranslator-0.2.0-win-x64.zip`；macOS arm64 `VideoTranslator-0.2.0-mac-arm64.dmg`；Linux `VideoTranslator-0.2.0-linux-x86_64.AppImage` 或 `VideoTranslator-0.2.0-linux-x64.tar.gz`），安装或解压后直接运行。桌面版会启动内置后端与内置 ffmpeg，并打开 Pop Material 窗口，无需浏览器或单独安装依赖。数据目录在系统用户数据目录（Windows `%APPDATA%\Video Translator\data`），日志在 `<userData>/logs/backend.log`。发布产物由 GitHub Release（推送 `v*` 标签由 release 工作流构建）或本地构建提供；发布页：https://github.com/Iksutuy/video-translator/releases 。完整步骤、签名提示与故障排查见 [桌面版指南](desktop.md)。

### 源码 / 浏览器

按 [部署指南](deployment.md) 完成安装后，访问 `http://127.0.0.1:8080`。常用命令：

```bash
uv run vidtrans check     # 环境自检，必需项全通过时退出码为 0
uv run vidtrans serve     # API + 内嵌 worker（一键启动）
```

Docker 用户执行 `docker compose up -d --build` 后访问同一地址。未安装 ffmpeg / libass / 字体时，任务会在准备或压制阶段失败，建议先让 `vidtrans check` 通过。

## 2. 登录

- 未配置 `VIDTRANS_AUTH_PASSWORD_HASH` 且未启用 `VIDTRANS_TRUST_PROXY_AUTH` 时无需登录，页面直接进入首页（仅适合本机使用）。桌面版默认即此模式（只监听回环地址）；如需桌面版密码，按 [桌面版指南](desktop.md) §2.1 设置 `VIDTRANS_AUTH_PASSWORD_HASH`。
- 配置 `VIDTRANS_AUTH_PASSWORD_HASH` 后，页面会跳到登录页；输入部署者设置的密码即可。登录状态保存在 HttpOnly 会话 Cookie 中，有效期 7 天，过期后重新登录。
- 启用反向代理认证（`VIDTRANS_TRUST_PROXY_AUTH=true`，见部署指南第 4 节）时，由可信反向代理携带 `X-Forwarded-User` 完成认证；未经代理直接访问会返回 401，密码登录接口返回 `proxy_auth_required`。
- 首页右上角/设置中可退出登录。

## 3. 设置页

设置保存在数据库（`settings` 表）中，密钥类字段用 `secret.key` 加密后存储；页面和 API 只显示掩码 `••••`，保存时留空或保持掩码不会覆盖已存储的密钥。每类 provider 都有「测试连接」（会先保存当前配置，再校验服务是否可用）与「保存」，测试结果会显示简短原因。

### 3.1 翻译（LLM）

任意 OpenAI 兼容的 Chat Completions 服务；设置页预置阿里云百炼、火山方舟与 DeepSeek 的当前模型和端点，并提供「自动获取模型」（LLM 从 `{base_url}/models` 读取；百炼云 ASR/TTS 从 Workspace 根地址的 `/api/v1/models` 读取并按 Audio/Text 模态过滤；失败时回退预设并显示原因）。也可继续使用 OpenAI、OpenRouter、本地 Ollama / vLLM 等自定义端点。

预设选择会填入 `provider_id`、`base_url` 与推荐模型；切换后可继续手动修改模型名。

| 字段 | 说明 |
| --- | --- |
| `base_url` | API 根地址，例如 `https://api.openai.com/v1` 或本地 `http://127.0.0.1:11434/v1` |
| `api_key` | API Key（本地服务可留任意占位值） |
| `model` | 模型名；任务里可用 `translation_model` 覆盖 |
| `json_mode` | 是否要求 JSON 输出（默认开启；若服务不支持可关闭） |
| `timeout_s` | 单次请求超时（秒），默认 120 |

翻译会分块发送字幕、带上下文与术语表，并校验 JSON；失败会重试。

### 3.2 云端 ASR（字幕 / VTT）

支持三类协议预设：

| 预设 | 协议与模型 | 备注 |
| --- | --- | --- |
| 阿里云百炼 | 原生 Qwen-Audio-ASR，`qwen-audio-3.1-asr-flash` | 需要填写业务空间 ID（Workspace ID）；返回句/词级毫秒时间戳，用于生成 VTT |
| 火山方舟 | Ark Responses 音频理解，`doubao-seed-2-1-lite-260915` 等 | 本地音频按分片生成近似 VTT 时间轴；会显示近似时间轴警告 |
| 自定义 OpenAI 兼容 | `/audio/transcriptions`，默认 `whisper-1` | 适合 OpenAI 兼容网关 / 本地服务 |

字段包括 `provider_id`、`base_url`、`api_key`、`model`；百炼需要 `workspace_id`。仅当平台没有可用字幕且需要 ASR 时才会调用；`asr_provider=auto` 时已配置云端 ASR 会优先使用云 ASR。

### 3.3 云 TTS（可选配音）

支持阿里云百炼（`qwen-audio-3.1-tts-flash`，需 Workspace ID）、火山豆包语音（`doubao-seed-tts-3.0`，`X-Api-Key`）原生预设，以及自定义 OpenAI 兼容 `/audio/speech`。预设会提供推荐音色列表。

| 字段 | 说明 |
| --- | --- |
| `base_url` / `api_key` / `model` | 所选预设的端点/密钥/模型；自定义时为 OpenAI 兼容 `/audio/speech` |
| `voice_catalog` | 可选音色列表，每行一个：`id` 或 `id \| 显示名`（保存后出现在任务选项的音色下拉中） |
| `default_voice` | 默认音色，默认 `alloy` |
| `response_format` | 请求的音频格式，默认 `mp3` |
| `voice` | 可在设置中固定音色；为空时使用任务的 `tts_voice` 或 `default_voice` |

配音默认关闭；只有把任务的「配音模式」设为替换或混合时才会调用 TTS。未配置 TTS 时开启配音会得到明确报错。

### 3.4 本地 ASR（faster-whisper / sherpa-onnx）

| 字段 | 说明 |
| --- | --- |
| `device` | `auto`（有 CUDA 用 GPU，否则 CPU）、`cpu`、`cuda`；仅对 faster-whisper 生效，sherpa-onnx 模型固定 CPU |
| `model` | 模型 id（默认 `small`；任务里可用 `asr_model` 覆盖） |
| `compute_type` | `auto` 或显式精度（如 `int8`、`float16`）；仅对 faster-whisper 生效 |
| `cpu_threads` | 推理线程数：`0` = 自动，范围 `0–64`；同时用于 faster-whisper `cpu_threads` 与 sherpa-onnx `num_threads` |

可用模型：

- faster-whisper（faster-whisper 快照，MIT）：`tiny`、`base`、`small`、`medium`、`large-v3`、`large-v3-turbo`。精确词/句级时间戳；`device=cuda` 时可使用 NVIDIA GPU。
- **X-ASR-zh-en**（`x-asr-zh-en`，Apache-2.0）：中英双语带标点 Zipformer transducer，约 130 MB；使用 token 时间戳生成字幕时间轴，CPU 推理。
- **SenseVoice-Small**（`sensevoice-small`，FunASR Model License v1.1）：中/英/日/韩/粤，压缩包约 158 MB，解压约 227 MB；VTT 时间轴按 20 秒分片近似生成并给出警告。
- **Qwen3-ASR-0.6B**（`qwen3-asr-0.6b`，Apache-2.0）：约 52 种语言与中文方言，压缩包约 838 MB，解压约 938 MB；VTT 时间轴按 20 秒分片近似生成并给出警告。

请先在「设置 → 运行环境」下载所需模型（也可在设置页选择默认模型后，由任务在模型已安装时直接使用）。下载固定 URL、大小与 SHA-256，安全解压 tar.bz2 后原子安装到 `data/models/`；未安装的 sherpa 模型不会自动从第三方下载。内存不足、模型缺失或下载失败会给出错误，不会静默切换到其他 provider（`auto` 解析顺序除外）。任务页「高级选项」仅在 ASR 方式为本地 CPU / 本地 GPU 时显示「本地 ASR 模型」覆盖下拉；切换到云 ASR 或自动时自动清空本地模型覆盖。本地 ASR 适合没有云 Key 或隐私敏感场景；Whisper 在 GPU 上能明显加速。

### 3.5 运行环境与依赖

- 应用启动时会自动做环境预检：yt-dlp、ffmpeg、ffprobe、libass、libx264、字体、数据目录、磁盘与内存为必需项；CUDA/硬件编码/CPU 逻辑核心与推荐线程数为可选项（CPU 信息不阻断启动）。必需项缺失时显示门禁，点击「前往设置」进入「运行环境」。
- 「运行环境」页列出检测结果与来源（内置 / 受管 / PATH / 开发模式）；可安装受管 yt-dlp（固定 2026.12.12）与 ffmpeg/ffprobe（b6.1.1 双件套），并执行启用、回滚、删除。安装不会自动启用；当前激活版本不可删除。
- 本地 ASR 模型列表显示是否已安装、大小、版本、类型、语言与许可；可下载或删除。下载需要访问 GitHub / Hugging Face，并占用额外磁盘空间（Qwen3-ASR 解压后约 938 MB）。推理（模型租约）期间禁止删除/更新该模型；下载/更新期间任务无法加载该模型，等待结束后重试。
- 环境检查区分“适用/不适用”“可修复/手动处理”：设置页提供「一键补全环境」（仅修复失败的必需项）与每项「修复」按钮；可自动安装/启用受管 yt-dlp、ffmpeg/ffprobe、受管 Noto Sans CJK SC 字体并创建数据目录。非 macOS 的 VideoToolbox、无对应硬件的 NVENC/CUDA 标记为“不适用/无需修复”，不再作为失败提示；`VIDTRANS_FFMPEG/YTDLP` 等路径覆盖或真实硬件不可用时会提示手动处理。
- 环境状态默认缓存 30 秒；点击刷新/重新检查会强制重新探测。启动预检与后续检查共用去重探测，内建 yt-dlp 版本不再额外启动后端进程。

- 字幕来源默认为「自动（人工字幕 → 自动字幕 → ASR）」：解析链接后先显示平台人工/自动字幕；任务探测到可用平台字幕时会直接下载对应语言字幕并进入翻译，跳过音频抽取与 ASR。即使 yt-dlp 返回的区域码（如 `en-US`）与字幕轨道键（`en`）不一致，也会按基础语言匹配。只有没有可用平台字幕（或字幕为空/解析失败）时才回退 ASR；选择「强制 ASR」才会忽略平台字幕。
- 下载使用固定 SHA-256 校验与白名单主机；校验失败不会启用。桌面版内置 ffmpeg/ffprobe 仍可离线使用，受管版本会覆盖内置版本。

### 3.6 日志与诊断

- 后端将结构化事件写入 `<数据目录>/logs/app.jsonl`（默认 10 MiB × 5 轮转），stdout 同时输出人类可读日志；HTTP 请求带 `X-Request-ID`。
- 「设置 → 日志与诊断」可查看日志尾部（最近 500 行）并下载文件；`backend.log`（桌面壳捕获的后端子进程输出）也会出现在列表中。
- 日志自动脱敏 API Key、Cookie、Authorization、Bearer 与签名 URL 参数；任务日志文件仍按任务保留。

### 3.7 YouTube / 代理与 DNS

- 平台白名单（YouTube / Bilibili / 短链）与平台图片 CDN 允许代理 fake-IP 解析：IPv4 `198.18.0.0/15`、IPv6 `fc00::/18`（Clash/Mihomo、sing-box、Surge TUN 常用默认段）；RFC1918/CGNAT/其他 IPv6 ULA 仅在检测到与当前 URL 协议匹配的 `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY` 且未被 `NO_PROXY` 排除时放行；loopback、link-local/云 metadata、multicast 等仍拒绝。
- 如果 `www.youtube.com` 被 DNS 污染为 `127.0.0.1/0.0.0.0` 或不在 fake-IP 段的 ULA，应用仍会拒绝并提示解析地址；请修改 DNS/代理或使用 TUN 模式。若使用自定义 IPv6 fake-IP 段（非 `fc00::/18`），可设置与协议匹配的代理环境变量。无代理/TUN 时即使绕过校验也可能无法实际连通。
- 缩略图仅对平台图片 CDN（`*.ytimg.com`、`*.hdslb.com`）应用同样规则，其他主机保持严格公网校验。

### 3.7 上传

| 字段 | 说明 |
| --- | --- |
| `backend` | 默认上传后端：`local` / `s3` / `webdav`，默认 `local` |
| `local.root` | 本地上传根目录，默认 `<数据目录>/output` |
| `s3.endpoint_url` / `region` / `access_key` / `secret_key` / `bucket` / `prefix` / `path_style` | S3 兼容存储（AWS S3、MinIO、R2 等）；自建服务通常启用 `path_style` |
| `webdav.base_url` / `username` / `password` / `root_path` | WebDAV（支持 Basic / Digest，自动创建目录） |

任务选项里的 `upload_backend` 为空时使用这里的默认后端；`remote_dir` 作为远程子目录（拒绝 `..` 等路径穿越片段）。

### 3.8 Cookies（YouTube / 哔哩哔哩）

平台要求登录或出现机器人校验时，需要上传对应站点的 Cookie：

- 支持站点：`youtube`、`bilibili`，分别上传 / 清除。
- 文件必须是 **Netscape 格式**的 `cookies.txt`（首行通常为 `# Netscape HTTP Cookie File` 或包含制表符分隔字段），UTF-8 编码，最大 1 MB。
- Cookie 按站点加密存储，API 不会回传内容；下载任务运行时才写入 0600 临时文件（Windows 上为最佳努力），任务结束删除。
- Cookie 会过期，也可能触发平台风控；下载失败且提示 `bot_check` / `login_required` 时，请重新导出并上传 Cookie，或稍后重试 / 升级 yt-dlp。
- 请仅处理你有权使用的内容，遵守平台条款与当地法律；本工具不绕过 DRM。

## 4. 创建第一个任务

1. 在「译制台」首页粘贴视频链接。只接受 `youtube.com`、`youtu.be`、`bilibili.com`、`b23.tv` 等白名单域名；不支持播放列表，不接受 `file:`、内网地址或含凭据的 URL。
2. 点击「解析链接」。应用会探测标题、时长、字幕语言与可用性，并给出推荐选项。解析失败时按提示检查链接、Cookie 或网络。
3. 调整选项（不调整则使用默认值），点击「开始翻译」。任务进入持久队列；同一时间只运行一个任务，后续任务排队。
4. 进入任务详情查看阶段进度、日志与产物；关闭页面不影响后台任务，重新打开可继续查看。

### 4.1 选项说明

| 选项 | 取值 / 默认 | 说明 |
| --- | --- | --- |
| 源语言 `source_language` | 自动 / 支持的语言 | 留空自动识别；与目标语言不能相同 |
| 目标语言 `target_language` | 默认 `zh-CN` | 支持简体中文、繁体中文、英语、日语、韩语、法语、德语、西班牙语、俄语、葡萄牙语、意大利语、阿拉伯语、土耳其语、印地语、越南语、泰语、印尼语、马来语、荷兰语、波兰语、瑞典语、乌克兰语、捷克语、匈牙利语、罗马尼亚语、希腊语、希伯来语、波斯语 |
| 字幕来源 `subtitle_source` | `auto`（默认）/ `captions` / `asr` | `auto`：平台人工字幕 → 平台自动字幕 → ASR；`captions`：只用平台字幕，没有则失败；`asr`：强制语音识别 |
| ASR 方式 `asr_provider` | `auto`（默认）/ `cloud` / `local_gpu` / `local_cpu` | `auto`：云 ASR 已配置则用云，否则有 CUDA 用 `local_gpu`，否则 `local_cpu`。显式选 `local_gpu` 但无 CUDA 会报错，不会静默改道 |
| ASR 模型 `asr_model` | 默认用设置中的本地模型 | 覆盖本地 ASR 模型（如 `small`、`x-asr-zh-en`、`sensevoice-small`、`qwen3-asr-0.6b`）；仅在本地 ASR 模式生效，切换云 ASR/自动时由界面清空 |
| 翻译模型 `translation_model` | 默认用设置中的模型 | 覆盖 LLM 模型名 |
| 术语表 `glossary` | 空 | 每行或逗号分隔的术语 / 译法，随翻译请求发送，帮助专有名词一致 |
| 字幕模式 `subtitle_mode` | `hard`（默认）/ `soft` | 硬字幕烧录进画面；软字幕封装为可选字幕轨，速度快、可关闭 |
| 字幕样式 `style_preset` | `standard`（默认）/ `large` / `minimal` | ASS 字号、边距与描边样式；按视频实际分辨率生成 |
| 编码器 `encoder` | `auto`（默认）/ `libx264` / `h264_nvenc` / `h264_videotoolbox` | `auto` 优先可用硬件编码器；编码失败或显式指定的编码器不可用时回退 `libx264` 并写日志 / 警告 |
| 最大高度 `max_height` | `1080`（默认）；480 / 720 / 1080 / 1440 / 2160 | 输出转码高度上限 |
| 编码预设 `encoder_preset` | `fast`（默认）/ `medium` | 速度 / 体积权衡 |
| 质量 `crf` | `21`（16–30） | 数值越小画质越高、文件越大 |
| 配音模式 `dubbing_mode` | `off`（默认）/ `replace` / `mix` | 替换原声；或混合配音与原声 |
| 配音音色 `tts_voice` | 默认用设置中的音色 | 云 TTS 音色 |
| 语速 `tts_speed` | `1.0`（0.5–2.0） | TTS 合成语速 |
| 原声音量 `tts_mix_original_volume` | `0.15`（0–1） | 仅 `mix` 模式：原声混入音量 |
| 配音最大加速 `tts_max_tempo` | `1.5`（1.0–2.0） | 为对齐字幕时隙，允许的最大 `atempo` 加速倍率；仍超出时记录重叠警告 |
| 重叠警告阈值 `tts_overlap_warn_ms` | `200`（0–2000） | 配音片段超出时隙超过该毫秒数时告警 |
| 上传后端 `upload_backend` | 空 / `local` / `s3` / `webdav` | 空则使用设置页的默认上传后端 |
| 远程目录 `remote_dir` | 空 | 上传目标子目录（相对各后端根 / 前缀），不允许 `.`、`..` 与路径穿越 |

### 4.2 阶段与进度

任务依次经过：`prepare`（能力/资源校验）→ `download`（下载视频、平台字幕、缩略图）→ `source`（字幕提取或 ASR）→ `translate`（LLM 翻译）→ `tts`（可选配音）→ `render`（硬字幕/软字幕压制）→ `upload`（上传）→ `finalize`。任务详情通过 SSE 实时刷新阶段、进度和日志；任务日志会脱敏（已知密钥与常见密钥格式替换为 `[REDACTED]`），但请勿把日志文件公开分享。

## 5. 任务详情、取消与重试

- **取消**：排队中的任务立即变为已取消；运行中的任务会收到取消请求，worker 终止当前子进程（含 ffmpeg / yt-dlp 进程树）后标记为已取消。已经生成的临时产物可能保留在任务工作目录。
- **重试**：仅失败或已取消的任务可重试。重试会保留已成功或已跳过的阶段，只重新执行未完成的阶段（例如下载成功后翻译失败，重试不会重复下载）；若配置或网络已变，也可删除任务后新建。
- **日志**：任务详情可查看脱敏后的日志尾部（最多 5000 行）。
- **产物下载**：任务完成后，详情页列出产物并可直接下载（视频支持 Range 播放 / 拖动）。常见产物：
  - `output.mp4`：压制后的成片（硬字幕已烧录，或软字幕已封装）；
  - `translated.srt`、`translated.vtt`：翻译后的目标语言字幕；
  - `source.srt`、`source.vtt`：源语言字幕（平台字幕或 ASR 结果）；
  - `dub.wav`（开启配音时）：合成的配音轨；`subs.ass` / `subs.srt`：实际嵌入 / 烧录的字幕文件。
- **上传结果**：上传阶段会把成片与字幕复制到所选后端，命名规则为 `{清洗后的标题}.{目标语言}.mp4`、`.{目标语言}.srt`、`.{目标语言}.vtt`、`.source.srt`、`.source.vtt`。本地上传默认落在数据目录的 `output/<remote_dir>/` 下。

## 6. 历史记录

导航中的「任务」进入任务历史页，按时间倒序显示任务，可按状态筛选（排队 / 运行 / 完成 / 失败 / 已取消）并分页浏览；点击任意任务回到任务详情，可查看产物、日志，或对失败/已取消任务重试。任务与阶段状态保存在 SQLite 中，重启服务或重新打开页面不会丢失。

## 7. 外观与无障碍

界面遵循 Pop Material 设计：支持 light / dark 主题切换（跟随系统并可手动覆盖）、键盘完整操作、焦点可见、`prefers-reduced-motion` 降级；颜色不作为唯一状态标识。主题与界面文案来自统一样式令牌，不硬编码颜色值。

## 8. 常见问题（FAQ）

**没有云 API Key 能用吗？**
可以。翻译可接本地 OpenAI 兼容 LLM（如 Ollama）；字幕可走本地 faster-whisper（CPU 或 CUDA，首次会下载模型）；编码使用 CPU `libx264`。也可以只配置 LLM，字幕优先用平台自带字幕。完全没有云 Key 时，需要至少一个本地 LLM 或可用的平台字幕 / 本地 ASR。

**为什么没有用平台字幕而是走了 ASR？**
字幕来源为 `auto` 时，只有平台确实提供可用字幕才会复用；若解析失败或没有字幕就回退 ASR。想强制只用平台字幕选 `captions`，想强制 ASR 选 `asr`。

**硬字幕和软字幕怎么选？**
硬字幕兼容性最好（任何播放器都能看到字幕），但需要重新编码、耗时更长；软字幕只是封装字幕轨，速度快、可开关，但部分播放器 / 平台不显示。默认是硬字幕。

**下载失败 / 提示 bot_check？**
常见原因：平台要求登录、Cookie 过期、地区或 IP 风控、yt-dlp 过旧。在设置页更新对应站点的 `cookies.txt`；更新 yt-dlp（`uv lock --upgrade-package yt-dlp && uv sync` 或重建镜像）；稍后重试。请遵守平台条款。

**任务一直显示排队？**
确认 worker 在运行：原生模式默认 `vidtrans serve` 已含内嵌 worker；若使用 `serve --no-worker`，必须同时运行 `vidtrans worker`；Docker 检查 `docker compose ps` 与 `docker compose logs worker`。同一数据目录只应有一个 worker。

**为什么 CUDA / NVENC / VideoToolbox 没有生效？**
它们是可选能力：`vidtrans check` 的 `cuda` / `nvenc` / `videotoolbox` 只报告可用性，不影响退出码。没有 NVIDIA GPU / 驱动或容器未挂载设备时用云 ASR + CPU 编码即可；macOS 原生才可能使用 VideoToolbox（Docker 中不可用）。详见 [部署指南](deployment.md) 的 GPU 章节。

**登录后仍提示未认证 / 反复跳登录页？**
确认请求经 HTTPS 反向代理时保留了 `Host` 与 `X-Forwarded-Proto`，并按部署指南设置 `FORWARDED_ALLOW_IPS`；确认 `VIDTRANS_AUTH_PASSWORD_HASH` 在 `.env` 中用单引号包裹（哈希含 `$`）；清除旧 Cookie 后重试。

**为什么开启配音后任务失败？**
需要先在设置页配置云 TTS（`base_url`、`api_key`、`model`），并在任务中确认音色；视频超过 `VIDTRANS_MAX_TTS_DURATION_S`（默认 2 小时）会被拒绝。TTS 片段超出时隙会记录重叠警告，可提高 `tts_max_tempo` 或关闭配音。

**上传失败怎么排查？**
先在设置页点「测试连接」：本地后端检查目录可写，S3 检查 bucket / 凭据，WebDAV 检查地址与账号；修正后在任务详情点重试，已完成阶段不会重跑。

**数据存在哪里？如何备份 / 迁移？**
原生在 `data/`，Docker 在命名卷 `video-translator_vidtrans-data`，桌面版在系统用户数据目录的 `data/`（Windows `%APPDATA%\Video Translator\data`，macOS `~/Library/Application Support/Video Translator/data`，Linux `~/.config/Video Translator/data`）。至少备份 `vidtrans.db` 与 `secret.key`；API Key、Cookie、上传凭据用 `secret.key` 加密，丢失后需重新填写。详见 [部署指南](deployment.md) 第 5 节与 [桌面版指南](desktop.md) §5。

**支持播放列表、多任务并行、双语字幕或字幕编辑吗？**
MVP 不支持。当前是单用户、单任务串行，只处理单个视频链接；双语字幕、字幕编辑器、播放列表、多用户与 QSV/AMF/VAAPI 在后续路线中。

**日志或界面会泄露 API Key / Cookie 吗？**
不会。设置接口只返回掩码，日志会脱敏，Cookie 临时文件运行结束即删除；但仍请保护数据目录、`.env` 与备份文件，不要将它们提交到 Git 或公开分享。

**任务失败后重试会重复下载 / 重复付费吗？**
重试保留已成功的阶段，因此已完成的下载、翻译、TTS 不会重跑；失败阶段之后的部分才会重新执行。翻译 / TTS 有缓存目录（`data/cache/`），相同的字幕与选项可复用缓存，但缓存清理或更换模型后可能重新请求云端。
