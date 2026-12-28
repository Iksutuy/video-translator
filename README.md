# Video Translator

> **状态（2026-12-28）：0.5.2 已发布（字幕来源自动模式修复 `en-US`/`en`、`he`/`iw` 等区域/别名匹配：有平台字幕时直接下载并跳过 ASR；含 0.5.1 的 IPv6 fake-IP `fc00::/18` 修复）；三平台构建、解包校验与 GitHub Release 成功：[Release v0.5.2](https://github.com/Iksutuy/video-translator/releases/tag/v0.5.2) / [run](https://github.com/Iksutuy/video-translator/actions/runs/52288671963)（12 项资产）。0.5.1 因 macOS runner 容量未发布，已由 0.5.2 取代。公开上一版 0.5.0：[Release v0.5.0](https://github.com/Iksutuy/video-translator/releases/tag/v0.5.0)。Windows/macOS 安装包仍需目标机器人工安装验证；真实百炼/火山/DeepSeek Key、代理/DNS 实际连通、GPU 与桌面实机验收仍待完成。**

把 YouTube / 哔哩哔哩链接变成带字幕的视频：

**粘贴链接 → 选择选项 → 下载 → 平台字幕或云 ASR → LLM 翻译 →（可选）云 TTS 配音 → 硬字幕压制 → 上传到本地目录 / WebDAV / S3。**

## 功能

- **一条龙流水线**：解析 → 下载 → 字幕（平台字幕 / 云 ASR / 本地 GPU 或 CPU ASR）→ 翻译 → 可选配音 → 硬字幕或软字幕 → 上传；SQLite 持久队列支持心跳、重试时跳过已完成阶段、取消与进度。
- **跨平台**：Windows 10/11、macOS 13+、Linux；支持 **Electron 桌面应用**（自带 GUI）、源码运行与 Docker Compose。硬件编码仅使用 `libx264`（默认）、`h264_nvenc`、`h264_videotoolbox`；QSV / AMF / VAAPI 后续。
- **统一桌面发布**：一个版本号覆盖三平台；桌面包内置冻结 Python 后端、Pop Material SPA、ffmpeg/ffprobe（含 libass/libx264）与本地 ASR 依赖；Windows NSIS/便携 zip、macOS arm64 dmg/zip、Linux AppImage（x86_64）/tar.gz（x64）；`.github/workflows/release.yml` 先跑版本/测试门禁，再构建三平台、校验解包产物并生成 `SHA256SUMS-<platform>.txt`，仅标签推送发布 GitHub Release（手动触发只构建，不发布）。
- **云优先**：平台人工字幕 → 平台自动字幕 → 云 ASR → 本地 GPU → 本地 CPU；LLM 支持 OpenAI 兼容与百炼/火山/DeepSeek 预设，ASR/TTS 支持 OpenAI 兼容与百炼/火山原生接口。本地 GPU 是可选加速，不是启动前提。
- **翻译**：OpenAI 兼容 Chat Completions，术语表、上下文、JSON 校验、逐条缓存；译文按显示限制自动拆条 / 重排。设置页可预置百炼/火山/DeepSeek 当前模型与端点，并从 `/models` 自动获取模型列表（失败回退预设）。
- **云 ASR/TTS**：百炼 Qwen-Audio ASR（句/词级时间戳，需 Workspace ID）、火山方舟 Ark 音频理解 ASR（分片近似时间轴）、百炼 Qwen-Audio TTS、火山豆包语音 TTS 3.0；自定义 OpenAI 兼容 ASR/TTS 继续可用。DeepSeek 按能力仅提供 LLM 预设。
- **TTS 配音（默认关闭）**：OpenAI 兼容 `/audio/speech` 或百炼/火山原生接口；支持 `replace` 替换原声 / `mix` 混合原声；按 cue 边界分块，`atempo` 限速、重叠警告与元数据。开启但未配置时在 prepare 阶段失败。
- **运行环境管理与一键修复**：启动预检 yt-dlp/ffmpeg/ffprobe/libass/libx264/字体/数据目录/磁盘/内存与可选 CPU 信息；环境检查区分“不适用/可修复/手动处理”，设置页支持一键补全必需环境与逐项修复（受管 yt-dlp、ffmpeg+ffprobe、受管 Noto Sans CJK SC 字体、数据目录），并可下载、启用、回滚、删除受管工具与本地 ASR 模型；固定 SHA-256 校验、原子安装与白名单主机；硬字幕自动使用受管字体目录。预检结果带 30 秒缓存与强制刷新，探测去重/并行并读取内建 yt-dlp 元数据版本。
- **百炼模型发现**：百炼云 ASR/TTS 接入原生 `GET /api/v1/models`（Workspace 根地址、分页、模态过滤）；模型列表与预设回退均给出明确原因；LLM 兼容 `/models` 行为保留。
- **网络兼容**：YouTube/Bilibili 固定平台白名单支持 IPv4/IPv6 代理 fake-IP（`198.18.0.0/15`、`fc00::/18`）；RFC1918/CGNAT/其他 ULA 仅在匹配协议的代理环境下放行；loopback/link-local/metadata 等仍严格拒绝；平台图片 CDN 最小白名单。
- **本地 ASR 模型**：除 faster-whisper（tiny / base / small / medium / large-v3 / large-v3-turbo）外，新增 **X-ASR-zh-en**（中英带标点，token 时间戳）、**SenseVoice-Small**（中英日韩粤）与 **Qwen3-ASR-0.6B**（约 52 语言/中文方言），后三者通过 sherpa-onnx 在 CPU 本地推理、无需 PyTorch；设置页可选默认模型，任务「高级选项」在本地 ASR 模式下可按任务覆盖；SenseVoice / Qwen3 的时间轴按固定分片近似并显式警告。
- **线程与并发协调**：`local_asr.cpu_threads`（0–64，Whisper `cpu_threads` / sherpa `num_threads` 共用）；模型下载、删除与推理使用跨进程文件锁和模型租约，正在使用的模型禁止删除/更新，下载/更新中的模型禁止任务加载；运行环境状态操作加跨进程锁；仍保持单 worker 串行任务模型。
- **可观测性**：每个 HTTP 请求带 `X-Request-ID` 并记录到 JSONL；任务/阶段/worker/provider/环境/设置操作均结构化插桩；`logs/app.jsonl` 轮转、设置页查看与下载、密钥/Cookie/签名 URL 自动脱敏。
- **设置分页**：模型服务（LLM / 云 ASR / 云 TTS）、本地 ASR、运行环境、下载与上传、通用、日志与诊断；支持 `?tab=` 深链。
- **上传**：本地目录、S3 兼容存储（boto3）、WebDAV（webdav4）；SSRF 校验 URL 与短链跳转、DNS 公网检查；Cookie 加密存储。
- **前端 Pop Material**：波普风格 + Material 3 语义令牌（唯一来源 `docs/ui-tokens.json`），light / dark，显式主题覆盖与系统偏好兜底，WCAG AA 对比度，`prefers-reduced-motion`；首页、任务详情（SSE）、历史、设置四个页面。
- **安全**：可选单用户 Argon2id 登录、签名 HttpOnly Session Cookie、同源 CSRF 检查；非回环监听必须配置认证或显式 opt-in；日志对密钥 / Cookie / Authorization / 签名 URL 脱敏。
- 单用户、单任务串行；适合个人电脑、家用 PC / NAS。

## 技术栈

| 层 | 选型 |
| --- | --- |
| 后端 | Python 3.12+、FastAPI、Pydantic v2、SQLAlchemy 2、SQLite（WAL）、Alembic |
| 任务执行 | 持久 SQLite 队列 + worker（`vidtrans serve` 内嵌线程或独立 `vidtrans worker`），无 Redis |
| 下载 | yt-dlp（Python 模块）+ Cookie 管理 |
| ASR | 平台字幕、OpenAI 兼容云 ASR、faster-whisper（CPU / CUDA） |
| 翻译 / TTS / ASR | OpenAI 兼容 Chat Completions / `/audio/speech` / `/audio/transcriptions`；百炼、火山方舟、DeepSeek 预设；百炼/火山原生语音接口 |
| 媒体处理 | ffmpeg / ffprobe（ffmpeg-static b6.1.1）/ libass；可选 NVENC / VideoToolbox；受管版本可下载/回滚 |
| 上传 | 本地目录、boto3（S3）、webdav4（WebDAV） |
| 前端 | React + TypeScript + Vite + Tailwind CSS + React Router；自建 Pop Material 组件 |
| 桌面端 | Electron 45 + 内置本地后端 sidecar（PyInstaller）；`electron-builder` 打包 NSIS / zip / dmg / AppImage / tar.gz |
| 部署 | 原生 `uv`；桌面统一发布版；可选 Docker Compose（api + 单个 worker） |

## 文档

- [设计方案](docs/design.md)：可行性、架构、数据流、接口、风险与取舍
- [Pop Material 视觉规范](docs/ui-design.md) 与 [色值令牌](docs/ui-tokens.json)
- [实施计划](docs/plans/2026-12-27-video-translator-implementation.md) 与 [Phase 0 实测记录](docs/spikes.md)
- [桌面版与统一发布指南](docs/desktop.md)：Electron 架构、Windows 使用、三平台打包、FFmpeg 打包与签名
- [发布说明 0.5.0](docs/releases/v0.5.0.md)、[发布说明 0.4.0](docs/releases/v0.4.0.md)、[发布说明 0.3.0](docs/releases/v0.3.0.md)、[发布说明 0.2.0](docs/releases/v0.2.0.md) 与 [第三方许可说明](THIRD_PARTY_NOTICES.md)
- [发布流程与回滚手册](docs/release-process.md)：版本/标签策略、测试门禁、手动演练、签名、校验和、发布后验证与回滚
- [部署指南](docs/deployment.md) 与 [用户指南](docs/user-guide.md)
- 本地实现索引（不进入 Git）：`docs/local/api-index.md`、`docs/local/changes.md`

## 快速开始

### 方式 A：桌面发布版（推荐给 Windows / macOS 用户）


从 GitHub Release 下载对应平台产物（见 [桌面版指南](docs/desktop.md)；发布页：https://github.com/Iksutuy/video-translator/releases）：

- **Windows**：`VideoTranslator-0.4.0-win-x64.exe`（安装包）或 `VideoTranslator-0.4.0-win-x64.zip`（便携版）。安装包安装后从快捷方式启动，便携 zip 解压后运行其中的 `video-translator.exe`；无需安装 Python、Node 或 ffmpeg；在界面「设置」中填 provider / Cookie 即可开始。未签名版本首次运行可能被 SmartScreen 提示，选择“更多信息 → 仍要运行”。
- **macOS arm64**：`VideoTranslator-0.4.0-mac-arm64.dmg`（或 `.zip`；未使用 Developer ID 签名、未公证，macOS 应用为 ad-hoc 签名，首次需在“隐私与安全性”允许；Intel Mac 请用源码或 Docker）。
- **Linux x64**：`VideoTranslator-0.4.0-linux-x86_64.AppImage`（`chmod +x` 后运行）或 `VideoTranslator-0.4.0-linux-x64.tar.gz`（解压后运行 `VideoTranslator-0.4.0-linux-x64/video-translator`）。

桌面版数据目录位于系统用户数据目录（Windows `%APPDATA%\Video Translator\data`、macOS `~/Library/Application Support/Video Translator/data`、Linux `~/.config/Video Translator/data`），日志在 `<userData>/logs/backend.log`（Windows 为 `%APPDATA%\Video Translator\logs\backend.log`）；内置 ffmpeg/ffprobe，无需另装。仓库：https://github.com/Iksutuy/video-translator；推送 `v*` 标签会触发 `.github/workflows/release.yml` 构建发布（首次可先手动触发 `workflow_dispatch`，只构建不发布），也可按桌面指南在本地构建；三平台产物随附 `SHA256SUMS-<platform>.txt`。

### 方式 B：源码运行（浏览器访问 / 开发）

前置：Python 3.12+、[uv](https://docs.astral.sh/uv/)、Node 22+（Vite 8 要求 ≥22.12）与 pnpm 12、带 libass 的 ffmpeg / ffprobe；如需本地 ASR 或 GPU，额外安装对应依赖（见部署指南）。

```bash
# 1. 后端依赖
uv sync

# 2. 构建前端（产物在 web/dist，后端会自动托管）
pnpm --dir web install
pnpm --dir web build

# 3. 启动（默认 API + 内嵌 worker）
uv run vidtrans serve
# 打开 http://127.0.0.1:8080
```

- 只启动 API（worker 单独运行，Docker Compose 即此模式）：`uv run vidtrans serve --no-worker`，另开终端 `uv run vidtrans worker`。
- 指定 ffmpeg / 数据目录 / 端口：

```bash
VIDTRANS_FFMPEG=/path/to/ffmpeg VIDTRANS_FFPROBE=/path/to/ffprobe \
VIDTRANS_DATA_DIR=./data uv run vidtrans serve --port 8080
```

- 环境无 ffmpeg 时可用项目内的静态构建（本机开发路径）：`PATH="/root/Projects/.tools/ffmpeg:$PATH"`。
- 首次启动后在网页「设置」中填写 LLM / 云 ASR / 云 TTS / 上传配置；YouTube / Bilibili 登录 Cookie 也在设置页上传（Netscape 格式 `cookies.txt`）。

### 方式 C：Docker Compose（可选）

```bash
docker compose up --build
# 打开 http://127.0.0.1:8080
```

Compose 中 `api` 使用 `vidtrans serve --no-worker`，`worker` 使用 `vidtrans worker`，只有一个 worker；数据通过卷持久化。默认只发布到 `127.0.0.1`。GPU / 反向代理 / HTTPS 说明见 [部署指南](docs/deployment.md)。

## 配置

环境变量前缀 `VIDTRANS_`；也可写 `.env`。完整 provider 与 Cookie 配置通过网页设置页写入 SQLite（密钥加密保存、接口脱敏）。

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `VIDTRANS_DATA_DIR` | `./data` | SQLite、workdir、缓存、日志、本地输出根目录 |
| `VIDTRANS_DATABASE_URL` | 从 data dir 推导 | 自定义 SQLAlchemy URL |
| `VIDTRANS_SECRET_KEY` | 自动生成到 `data/secret.key` | Fernet 密钥，用于加密 provider 密钥与 Cookie |
| `VIDTRANS_REQUIRE_SECRET_KEY` | `false` | 生产环境可设 `true` 强制显式提供密钥 |
| `VIDTRANS_HOST` / `VIDTRANS_PORT` | `127.0.0.1` / `8080` | 监听地址与端口 |
| `VIDTRANS_AUTH_PASSWORD_HASH` | 空 | 设置后启用单用户登录；用 `vidtrans hash-password` 生成 Argon2id 哈希 |
| `VIDTRANS_TRUST_PROXY_AUTH` | `false` | 信任本机反向代理的 `X-Forwarded-User`（必须配合认证代理） |
| `VIDTRANS_ALLOW_INSECURE_BIND` | `false` | 显式允许非回环无认证监听（不推荐） |
| `VIDTRANS_FFMPEG` / `VIDTRANS_FFPROBE` | PATH | ffmpeg / ffprobe 显式覆盖（`_BIN` 别名也可用）；未设置时按受管 active → `VIDTRANS_BUNDLED_DIR` → PATH 解析 |
| `VIDTRANS_BUNDLED_DIR` | 空 | 桌面包内置 ffmpeg/ffprobe 目录（通常由桌面壳注入 `resources/ffmpeg`） |
| `VIDTRANS_YTDLP` | 空 | yt-dlp 可执行文件显式覆盖；未设置时按受管 active → 内置/开发模块解析 |
| `VIDTRANS_ASS_FONT` | 平台默认 | 字幕字体覆盖（Linux `Noto Sans CJK SC` / Windows `Microsoft YaHei` / macOS `PingFang SC`） |
| `VIDTRANS_MAX_DURATION_S` | `14400` | 单视频最大时长（秒） |
| `VIDTRANS_MAX_UPLOAD_BYTES` | `21474836480` | 单任务上传大小上限 |
| `VIDTRANS_MAX_TTS_DURATION_S` | `7200` | 开启配音时的最大视频时长 |
| `VIDTRANS_WEB_DIST_DIR` | 仓库 `web/dist` | 前端构建产物目录（Docker 中设为 `/app/web/dist`） |
| `VIDTRANS_WORKER_POLL_INTERVAL_S` | `1.0` | worker 轮询间隔 |
| `VIDTRANS_HEARTBEAT_INTERVAL_S` | `5.0` | 任务心跳间隔 |
| `VIDTRANS_STALE_AFTER_S` | `180` | 无心跳多久后重新入队 |

### 认证与监听

- 单用户模式：`vidtrans hash-password` 生成哈希，设置 `VIDTRANS_AUTH_PASSWORD_HASH`；登录使用 HttpOnly + SameSite=Lax 的签名 Cookie（HTTPS 下自动 Secure）。
- 非回环监听（如 `0.0.0.0`）未配置认证时必须显式设置 `VIDTRANS_TRUST_PROXY_AUTH=true` 或 `VIDTRANS_ALLOW_INSECURE_BIND=true`，否则拒绝启动。
- 写操作校验 `Origin` / `Referer` 同源；反向代理需正确传递 Host 与 HTTPS 头。

## 开发与测试

```bash
# 后端全量（含 ffmpeg 集成与真实 HTTP fake-provider e2e）
PATH="/root/Projects/.tools/ffmpeg:$PATH" UV_CACHE_DIR=/root/Projects/.cache/uv uv run pytest -q
UV_CACHE_DIR=/root/Projects/.cache/uv uv run ruff check
UV_CACHE_DIR=/root/Projects/.cache/uv uv run mypy src

# 前端
pnpm --dir web lint
pnpm --dir web test --run
pnpm --dir web build

# 环境检查
uv run vidtrans check
```

- fake provider 冒烟：`tests/e2e/test_smoke.py`（真实 HTTP + worker；不依赖 ffmpeg / 网络 / 外部服务）。
- ffmpeg 集成测试标记为 `integration`，需要 PATH 中存在 ffmpeg / ffprobe；无 ffmpeg 环境自动 skip。
- 本环境无真实 API Key、YouTube / Bilibili Cookie、NVIDIA / Apple 硬件，Phase 0 项目见 [docs/spikes.md](docs/spikes.md) 与部署指南，均标记为未验证。
- 本环境 0.5.0 验证（2026-12-28，Release run [52244047426](https://github.com/Iksutuy/video-translator/actions/runs/52244047426) 三平台构建/校验/发布成功，12 项资产；PR #3 CI 全平台通过）：后端 `1212 passed`（含真实 ffmpeg 7.0.2 的受管字体/特殊字符 `fontsdir` 渲染测试，无跳过）、`ruff` / `mypy src`（101 files）通过；前端 `248 tests`、`npm run build`、`npm run lint` 通过；desktop `33 tests`、`lint` 通过；源码 preflight 基准：首次约 113 ms（优化前打包后端约 1.17 s）、缓存命中约 0.3 ms、强制刷新约 25 ms，检查项探测去重；受管 Noto Sans CJK SC 字体下载/校验/渲染测试、环境修复/缓存/适用性测试、百炼原生模型列表 fixture/回退测试、SSRF fake-IP/代理/危险地址测试通过。真实百炼 Key、用户机器代理/DNS 实际连通、Windows/macOS 首次启动与签名、跨平台字体渲染实机未在本环境执行。
- 本环境 0.4.0 验证（2026-12-28）：后端 `850 passed`（含 ffmpeg 7.0.2 集成，无跳过）、`ruff` / `mypy src`（99 files）通过；前端 `227 tests`、`npm run build`、`npm run lint` 通过；desktop `33 tests`、`lint` 通过；`vidtrans check` 退出码 0；`/options.local_asr_models` 目录化与 `installed` 字段验证。真实模型冒烟（ffmpeg 7.0.2 + sherpa_onnx 2.0.4）：X-ASR-zh-en（136 MB，中文/英文/中英混读，token 时间戳分句）、SenseVoice-Small（压缩 158 MB / 解压 227 MB）、Qwen3-ASR-0.6B（压缩 838 MB / 解压 938 MB，阿拉伯语样例）均返回识别文本；PyInstaller 冻结 sidecar 已确认收集 `sherpa_onnx` 与 native 库；竞态测试覆盖模型租约/下载/删除、跨进程锁、并发下载单次执行、线程锁与安装器状态锁。GitHub Actions Release [run](https://github.com/Iksutuy/video-translator/actions/runs/52222814885) 成功：`validate` + Windows/Linux/macOS arm64 构建 + 解包校验 + 校验和 + `publish`（0.4.0，12 项资产）；真实百炼/火山/DeepSeek Key、云语音接口、GPU 推理与 Windows/macOS 实机安装未在本环境执行。
- 本环境 0.3.0 验证（2026-12-28）：后端 `727 passed`（含 ffmpeg 7.0.2 集成，无跳过）、`ruff` / `mypy src`（98 files）通过；前端 `209 tests`、`npm run build`、`npm run lint` 通过；desktop `33 tests`、`lint`、`build` 通过；`vidtrans check` 退出码 0；`/api/v1/environment/preflight`（认证关闭模式）、`/presets`、`/settings/models`、`/diagnostics/logs` 冒烟通过；真实下载 yt-dlp 2026.12.12 并通过 SHA-256 校验安装。GitHub Actions Release [run](https://github.com/Iksutuy/video-translator/actions/runs/52208349844) 成功：`validate` + Windows/Linux/macOS arm64 构建 + 解包校验 + 校验和 + `publish`；真实百炼/火山/DeepSeek Key、原生 ASR/TTS 云调用、Whisper 模型实际下载、ffmpeg 受管下载、Windows/macOS 实机安装未在本环境执行。
- 本环境已完成的验证（2026-12-27）：后端 `481 passed`（含静态 ffmpeg 7.0.2 的硬/软字幕与配音轨集成、真实 HTTP fake-provider e2e 与 32 项发布脚本测试；需 `ffmpeg`/`ffprobe` 在 `PATH`，未安装时 3 个媒体集成用例会跳过）、`ruff` / `mypy src`（80 files）通过；前端 `pnpm lint`、`pnpm test --run`（178 tests）、`pnpm build` 通过；desktop `pnpm lint`、`test --run`（32 tests）、`pnpm build` 通过；`vidtrans check` 退出码 0；原生 `vidtrans serve` 与桌面冻结 sidecar 的 `/api/v1/health`、`/api/v1/options`、SPA `/`、`/history` 均经 curl 验证；Electron Linux 解包构建与 AppImage（371 MiB）/ tar.gz（414 MiB）产物构建成功（含 backend、web/dist、ffmpeg/ffprobe、图标与许可文件）；打包 AppImage 在 Xvfb 下启动成功（Electron 窗口进程 + 内置后端健康检查 + SPA 资源与 `/api/v1/options` 加载，无桌面截图）；FFmpeg ffmpeg-static 下载路径在 Linux 实测通过；`scripts/generate_ui_tokens.py --check` 通过。GitHub Actions Release [run](https://github.com/Iksutuy/video-translator/actions/runs/52099437964) 成功：`validate` + Windows/Linux/macOS arm64 构建 + `verify_desktop_bundle` + `SHA256SUMS-*` + Linux Xvfb 冒烟 + `publish`；[v0.2.0 Release](https://github.com/Iksutuy/video-translator/releases/tag/v0.2.0) 已发布（含 exe/zip、dmg/zip、AppImage/tar.gz 与三平台校验和）。
- 未验证：Windows/macOS 安装包在目标机器上的人工 GUI 验收（CI 已成功构建并运行解包产物 `check`，但未做桌面窗口/安装流程视觉验收）、Docker 镜像构建与 `docker compose up`（无 Docker daemon）、真实桌面视觉验收（Xvfb 烟雾测试不等同于人工视觉检查；无 390/1024/1440 截图）、Developer ID 签名/公证、真实云 Key / Cookie / GPU / NVENC / VideoToolbox / S3 / WebDAV。上述项目需在具备条件的环境补验收。

## 更新说明 / Release Notes

### 0.3.0 — 运行环境、模型预设与可观测性

**新增 / Added**

- 启动环境预检与「设置 → 运行环境」：检查 yt-dlp / ffmpeg / ffprobe / libass / libx264 / 字体 / 数据目录 / 磁盘 / 内存；可下载/启用/回滚/删除受管 yt-dlp（2026.12.12）、ffmpeg+ffprobe（b6.1.1 双件套）与本地 faster-whisper 模型（tiny/base/small/medium/large-v3），固定 SHA-256 校验与原子安装。
- LLM 预设与自动拉取：阿里云百炼、火山方舟、DeepSeek 当前模型/端点；`POST /api/v1/settings/models` 从 `/models` 获取模型，失败回退预设。
- 云 ASR/TTS 原生适配：百炼 Qwen-Audio-ASR（时间戳 VTT，需 Workspace ID）、百炼 Qwen-Audio-TTS、火山方舟 Ark 音频理解 ASR（分片近似时间轴）、火山豆包 TTS 3.0；DeepSeek 仅 LLM 预设。
- 结构化 JSONL 日志 + 轮转 + `X-Request-ID` + 设置页「日志与诊断」（列表/尾部/下载）；任务、阶段、worker、provider、环境与设置操作插桩；密钥/Cookie/签名 URL 脱敏。
- 设置页分页：模型服务（LLM/云 ASR/云 TTS）、本地 ASR、运行环境、下载与上传、通用、日志与诊断；`?tab=` 深链；启动预检门禁。
- 桌面主进程启动预检日志；新增 `/api/v1/environment*`、`/api/v1/diagnostics/logs*`、`/api/v1/settings/presets`、`/api/v1/settings/models`。

**变更 / Changed**

- 版本 `0.2.0` → `0.3.0`；设置新增 `provider_id`、`workspace_id`，旧配置自动补齐。
- ffprobe 由 `ffprobe-static 3.1.0`（4.0.2）改为 `ffmpeg-static` b6.1.1 同版本 ffprobe；桌面壳改传 `VIDTRANS_BUNDLED_DIR`。
- `/api/v1/environment/preflight` 与环境管理、日志接口统一要求认证；写操作保持同源校验，避免未认证探测与路径暴露。

**修复 / Fixed**

- 修复 PyInstaller 打包版 yt-dlp 的 `sys.executable -m yt_dlp` 失效问题（新增隐藏 `vidtrans _ytdlp`）。
- 修复 `vidtrans check` / provider 测试假阳性（实际执行工具、按能力测试原生 ASR/TTS）。
- 修复日志中预签名下载 URL 查询参数可能泄露的问题，并降低 httpx/httpcore 请求 URL 日志级别。

**注意事项 / Notes**

- 百炼 ASR/TTS 需 Workspace ID；火山 ASR 时间轴为近似值；原生云接口需真实 Key 复核。`docs/releases/v0.3.0.md` 含完整中英说明与限制。
- 受管 yt-dlp 独立二进制仅按需下载（GPLv3+）；ffmpeg/ffprobe 为 GPL 构建，见 `THIRD_PARTY_NOTICES.md`。
- 0.3.0 尚未执行三平台发布构建；Windows/macOS 安装包、代码签名/公证状态与 0.2.0 相同（未签名/未公证）。

### 0.2.0 — 统一桌面发布版

**新增 / Added**

- Electron 桌面应用：启动本地后端并打开 Pop Material 界面；单实例、导航限制、退出清理、父进程监视防孤儿进程；保留浏览器访问。
- 统一跨平台发布：Windows NSIS/便携 zip、macOS arm64 dmg/zip、Linux AppImage（x86_64）/tar.gz（x64）；同一版本号、同一发布工作流。
- 内置 ffmpeg/ffprobe（三平台统一 ffmpeg-static b6.1.1 的 ffmpeg+ffprobe 双件套，含 libass/libx264）与冻结 Python 后端 sidecar（PyInstaller，含 yt-dlp Python 模块、faster-whisper、云 provider、上传 provider）。
- **统一发布工作流**：`.github/workflows/release.yml` 先执行 `validate` 门禁（校验四处清单版本一致，标签推送还校验 tag 与 `docs/releases/<tag>.md` 存在；后端全量测试、`ruff`/`mypy`、前端与桌面 lint/test/build），再构建 Linux / Windows / macOS 15 arm64 三平台、校验解包资源并生成 `SHA256SUMS-<platform>.txt`；仅 `v*` 标签推送创建 GitHub Release，`workflow_dispatch` 只构建不发布。
- 桌面构建与发布脚本：`scripts/build_desktop.py`、`scripts/fetch_ffmpeg.py`、`scripts/check_release_version.py`、`scripts/verify_desktop_bundle.py`、`scripts/generate_release_checksums.py`；桌面单元测试与 CI desktop job。
- 文档：[桌面版与统一发布指南](docs/desktop.md)、[发布流程与回滚手册](docs/release-process.md)、[发布说明](docs/releases/v0.2.0.md)、[第三方许可](THIRD_PARTY_NOTICES.md)。

**变更 / Changed**

- 版本号 `0.1.0` → `0.2.0`；桌面数据目录使用系统用户数据目录（Windows `%APPDATA%\Video Translator\data`），不污染仓库。
- 包体积因内置 ffmpeg 与本地 ASR 依赖而增大；faster-whisper 模型不随包分发，首次按需下载。
- 未配置正式代码签名/公证：Windows 未签名，macOS 为 ad-hoc 签名且未公证，Windows SmartScreen 与 macOS Gatekeeper 可能提示；正式分发前需按桌面指南配置。

**修复 / Fixed**

- 桌面启动使用动态空闲本地端口 + `/api/v1/health` 健康检查；启动失败显示日志路径，退出时终止后端及其子进程并监视父进程，降低孤儿进程风险。
- （0.1.0 已包含的后端修复：secret.key 合法 Fernet 密钥、代理认证、错误脱敏、产物校验等，详见 0.1.0 与提交记录。）

**注意事项 / Notes**

- Windows/macOS 实际发布构建需由 GitHub Actions 或目标机器执行；本环境已验证 Linux 解包构建、AppImage/tar.gz 产物与冻结 sidecar，并在 Xvfb + 临时 GTK/ATK 运行库下完成打包 AppImage 冒烟（无截图/人工视觉验收）。普通桌面环境仍需具备 GTK/ATK 等 Electron 运行库。
- 发布仓库：[https://github.com/Iksutuy/video-translator](https://github.com/Iksutuy/video-translator)；推送 `v*` 标签由 release 工作流构建发布，或按 [桌面版指南](docs/desktop.md) 本地构建；首次发布前可手动触发 `workflow_dispatch` 验证三平台构建（只构建，不发布）。操作步骤与回滚见 [发布流程与回滚手册](docs/release-process.md)；产物随附的 `SHA256SUMS-<platform>.txt` 仅用于完整性校验，不等同代码签名。
- 未配置正式代码签名/公证（Windows 未签名，macOS 为 ad-hoc 签名、未公证）；macOS 仅 arm64；Intel Mac 请用源码或 Docker。
- 内置 FFmpeg 为 GPL 构建，分发需遵守 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 与 GPL 义务。

### 0.1.0 — MVP

**新增 / Added**

- 完整视频翻译流水线：YouTube / Bilibili 解析下载、平台字幕与云/本地 ASR、LLM 翻译、可选云 TTS 分块配音、硬/软字幕压制、本地/S3/WebDAV 上传。
- FastAPI API：任务、SSE 进度、产物 Range 下载、日志、设置与 Cookie 管理、provider 连接测试、`/options` 能力契约。
- 单用户 Argon2id 认证、签名 Cookie、同源 CSRF 校验、SSRF 逐跳与 DNS 校验、日志脱敏、SQLite 加密 secrets。
- 持久队列 worker、心跳租约、失败重试续跑、取消、启动时清理 stale 任务；`serve` 内嵌 worker 与独立 `worker` 两种运行方式。
- Pop Material React 前端：首页、任务详情、历史、设置；light/dark、响应式、键盘与 reduced motion。
- Dockerfile、Docker Compose（api + 单 worker）、GitHub Actions 三平台 CI、`vidtrans check` 环境检查与运维文档。

**变更 / Changed**

- 以 v2.1 评审通过方案执行：云优先、本地 GPU 可选、TTS 默认关闭、硬件编码限定 NVENC / VideoToolbox。
- 任务选项在创建时快照；完成后修改设置只影响新任务。
- SPA 由 FastAPI 同源托管；API 路径固定 `/api/v1`。

**修复 / Fixed**

- 修复字幕超长、ASS 注入、跨平台文件名、取消 / 重试竞态、Cookie 密钥脱敏等实现期问题（详见 `docs/local/changes.md` 与提交记录）。

**注意事项 / Notes**

- 真实云 ASR / LLM / TTS、YouTube / Bilibili Cookie、CUDA / NVENC / VideoToolbox、真实 S3 / WebDAV 尚未在本环境验收；请按 [部署指南](docs/deployment.md) 与 [Phase 0 清单](docs/spikes.md) 自测后再用于生产。
- 本地 ASR 首次使用会下载 faster-whisper 模型，需额外磁盘与时间。
- TTS 开启但未配置会明确失败；不需要配音请保持默认「关闭」。
- 单任务串行；多用户 / 队列扩容不在 MVP 范围。

---

## 许可

禁止商用；商用需申请授权。

## English summary

Video Translator turns a YouTube or Bilibili link into a subtitled video in one web flow: download, platform captions or cloud-first ASR (with optional local GPU/CPU fallback), OpenAI-compatible translation, optional cloud TTS dubbing, hard or soft subtitles, and upload to local storage, S3 or WebDAV. Version 0.2.0 adds an Electron desktop app and a unified Windows/macOS/Linux release pipeline that bundles the frozen Python backend, Pop Material SPA, and ffmpeg/ffprobe (including local ASR dependencies). It also supports native `uv` and optional Docker Compose, uses a persistent SQLite queue with a background worker, and ships a Pop Material React UI with light/dark themes. The MVP backend is verified with fake providers, ffmpeg integration tests and a real-HTTP smoke test; the Linux desktop AppImage/tar.gz builds, frozen sidecar and a headless Xvfb smoke of the packaged AppImage were verified locally, while Windows/macOS release builds, GitHub Actions cloud runs, code signing, real cloud keys, cookies and GPU hardware still require target-environment acceptance (see `docs/desktop.md`, `docs/spikes.md` and `docs/deployment.md`). The release workflow runs version/test validation, bundle verification and SHA-256 checksums before publishing, and only tag pushes create a GitHub Release (manual dispatch builds without publishing). License: non-commercial use; commercial use requires authorization.
