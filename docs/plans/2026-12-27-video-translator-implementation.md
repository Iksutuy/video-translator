# 视频翻译一条龙工具（MVP）实现计划（v2.1 评审修订版）

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（推荐）或 executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 跨平台（Windows / macOS / Linux）的本地网页工具：输入 YouTube / 哔哩哔哩链接，云优先完成字幕 / ASR、LLM 翻译、可选 TTS 配音、硬字幕或软字幕压制，并上传本地目录 / WebDAV / S3。

**架构：** FastAPI + SQLite 持久队列 + worker（线程或独立进程）的模块化单体；React SPA 使用 Pop Material 设计系统；下载、ASR、翻译、TTS、压制、上传均为可替换 provider；本地 GPU 与硬件编码可选；Docker Compose 可选。

**技术栈：** Python 3.12+、FastAPI、Pydantic v2、SQLAlchemy 2、Alembic、SQLite（WAL）、yt-dlp（Python 模块）、ffmpeg / libass、faster-whisper（CPU / CUDA）、OpenAI 兼容 API（LLM / ASR / TTS）、boto3、webdav4、psutil、React + TypeScript + Vite + Tailwind CSS、Docker Compose。

**规格：** [设计方案](../design.md) · **UI 规格：** [Pop Material](../ui-design.md) · **色值：** [ui-tokens.json](../ui-tokens.json)

> **0.2.0 增补（2026-12-27）：** 在 Task 1–15 之上新增 Electron 桌面应用与 Windows/macOS/Linux 统一发布流程（内置冻结后端与 ffmpeg/ffprobe），并增加 GitHub 发布流程加固（版本/测试门禁、产物校验、校验和、发布后验证与回滚手册）；详见 [桌面版指南](../desktop.md)、[发布说明](../releases/v0.2.0.md)、[发布流程](../release-process.md) 与 [发布加固计划](2026-12-27-github-release-hardening.md)。
>
> **执行状态（2026-12-27）：** Task 1–15 与 0.2.0 桌面增补均已实现。验证证据：后端 `481 passed`（含 ffmpeg 7.0.2 集成、fake-provider 真实 HTTP e2e 与 32 项发布脚本测试；需 `ffmpeg`/`ffprobe` 在 `PATH`）、`ruff` / `mypy src` 通过；前端 `pnpm lint`、`pnpm test --run`（178 tests）、`pnpm build` 通过；desktop `pnpm lint`、`test --run`（32 tests）、`pnpm build` 通过；`vidtrans check` 退出码 0；原生 `vidtrans serve` 与桌面冻结 sidecar 经 curl 验证 health/options/SPA；Linux AppImage（371 MiB）/ tar.gz（414 MiB）构建成功，打包 AppImage 在 Xvfb 下冒烟通过（无截图/人工视觉验收）。已完成项（2026-12-27）：GitHub Actions [Release run](https://github.com/Iksutuy/video-translator/actions/runs/52099437964) 成功，三平台构建与 [v0.2.0 Release](https://github.com/Iksutuy/video-translator/releases/tag/v0.2.0) 发布。未执行项：Docker 镜像构建与 Compose 运行（无 Docker daemon；Compose YAML 已解析校验）、Windows/macOS 目标机器人工 GUI 验收、Developer ID 签名/公证、真实浏览器截图、真实云 Key / Cookie / GPU / NVENC / VideoToolbox / S3 / WebDAV；Phase 0 项目在 `docs/spikes.md` 保留“待测”，不得视为已验证。本地 ASR 模型选择已通过 `TaskOptions.asr_model` 接线；`max_height` 已在下载格式选择中生效。

## 全局约束

- **跨平台**：Windows 10/11 x64、macOS 13+、Linux x86_64；使用 `pathlib`、`sys.executable`、UTF-8、`shell=False`；进程树取消用 `psutil`；不依赖 POSIX-only API；文件名清洗覆盖 Windows 保留名、结尾空格 / 点、Unicode 归一化；字体探测不得依赖 POSIX-only 的 `fc-list`。
- **云优先**：字幕翻译、ASR/VTT、TTS 默认走云 provider；平台字幕优先；本地 GPU/CPU ASR 与本地 OpenAI 兼容 LLM 是可选后备。没有云 Key 时给出可操作提示。
- **GPU 可选**：存在 NVIDIA CUDA 时可使用本地 faster-whisper；ffmpeg 硬件编码在 MVP 仅支持 NVENC（`h264_nvenc`）与 VideoToolbox（`h264_videotoolbox`），QSV / AMF / VAAPI 后续路线；无 GPU 时云 ASR + CPU 编码必须完整可用。任何回退必须写日志，不得静默。
- **原生优先，Docker 可选**：`vidtrans serve` 启动 API + worker 线程；`vidtrans worker` 独立运行；Docker Compose 为可选部署。默认监听 127.0.0.1，除非显式配置认证。
- **单用户、单任务串行**；一次一个视频；不处理播放列表；默认不并行运行 `serve` 线程 worker 与独立 worker。
- 仅接受 YouTube / 哔哩哔哩域名白名单内的链接；拒绝内网地址、`file:`、含凭据 URL、非 http(s)；短链重定向逐跳校验，DNS 解析结果拒绝私网 / 回环 / 链路本地 / metadata / IPv6-mapped。
- 目标语言默认 `zh-CN`；字幕输出 SRT 与 VTT；MVP 不做双语字幕。
- 字幕来源顺序：`auto` = 人工字幕 → 自动字幕 → ASR（按 `asr_provider` 解析）；`captions` = 人工 → 自动；`asr` = 强制 ASR。
- ASR 解析：`auto` = 云已配置 → 本地 GPU（CUDA 可用）→ 本地 CPU；`cloud` / `local_gpu` / `local_cpu` 强制对应模式，不可用则失败。
- 默认 `dubbing_mode=off`；可选 `replace` / `mix`。TTS 策略字段：`tts_mix_original_volume`（默认 0.15）、`tts_max_tempo`（默认 1.5）、`tts_overlap_warn_ms`（默认 200）；全局 `max_tts_duration_s` 默认 7200。只有 `off` 才跳过 TTS；非 `off` 且无可用 TTS provider / 请求失败 / 空音频 / 无时间轴 → 任务失败，不得静默关闭配音。
- 字幕内容是不可信数据；只作为 JSON 数据字段进入翻译提示词；只接受 ID 严格对应的 JSON 译文。
- 翻译失败、ASR 失败、TTS 失败、压制失败、上传失败都必须显式失败；**禁止静默回退为原文或改变字幕模式**。GPU 编码显式回退 CPU 是唯一例外，且必须记录。
- 所有密钥 / Cookie 使用 Fernet 加密存储；日志、API、异常与进程输出不得出现明文；Cookie 运行时临时文件 0600（Windows 最佳努力）并在 finally 删除。
- 不硬编码模型名、语言列表、上传路径、视频尺寸、颜色或像素尺寸；分别放入配置、常量、主题令牌或后端 `/options`（契约见设计 8.1）。
- **前端**：Pop Material（波普风格 + Material 3 配色）；颜色、特效、字体与形状令牌来自唯一来源 `docs/ui-tokens.json` 生成的 CSS 变量；显式 `[data-theme="light"]` / `[data-theme="dark"]` 覆盖与媒体查询兜底；交互边界 / 焦点使用 `outline` / `secondary`，`outline-variant` 只做装饰；不出现裸 hex、`bg-[#...]`、魔法像素值；所有 on-* 对比度 ≥4.5:1、非文本 ≥3:1；支持 reduced motion。
- 不内嵌 PyVideoTrans 代码；未来适配器以独立进程调用 GPLv3 程序。
- 新增 / 修改的公开函数必须有注释，说明职责、参数、返回值 / 副作用；沿用项目风格。
- 每个任务先写会失败的测试，再实现；每个任务结束运行相关测试并单独 commit（Conventional Commits）。
- 每次操作后更新 `docs/local/changes.md` 与 `docs/local/api-index.md`（目录被 `.gitignore` 忽略）。
- 不引入真实 API Key、Cookie 或密钥；测试使用 fixture 与 fake provider。
- 验收前不宣称“完成”；必须运行测试并记录真实输出。

## 审查重点（Review Focus）

1. **跨平台路径与进程**：Windows 路径分隔符、盘符、保留文件名（`CON`、`NUL`）、结尾点 / 空格、Unicode、大小写不敏感文件名、带空格的可执行路径。期望：输出与任务目录始终合法；子进程树可取消；缺失 ffmpeg 时给出可操作错误而不是崩溃。
2. **无字幕且 ASR 不可用 / 失败**：云 Key 缺失、云 ASR 报错、CUDA 不可用、本地模型加载失败。期望：明确失败或按 `auto` 记录的 CPU 回退；不得生成空字幕或用原文冒充译文。
3. **译文 / 配音超长**：译文远长于原文、TTS 音频超出字幕时隙。期望：字幕拆分重排且不重叠、不丢字；配音用 atempo 上限并记录重叠警告；字幕时间轴不被配音改变。
4. **上传失败后重试**：已完成的下载、ASR、翻译、TTS、压制必须复用，只重跑上传；不得重复计费、重复 TTS 或重复烧录。
5. **密钥 / Cookie / 日志**：设置页、错误、任务日志、yt-dlp / ffmpeg 参数回显与前端状态中不出现 API Key、Cookie、S3 Secret、WebDAV 密码；未登录不能读取任务或设置。

### UI 审查重点（在 Task 13 / 14 执行）

- 任何组件不出现裸 hex / rgb / 魔法像素值；颜色来自 tokens CSS。
- 深色主题下墨线、硬投影、pop 色块文字仍可读；pop 色块上不使用白色小字。
- 390px 视口无横向滚动；键盘可完成“解析 → 选项 → 开始 → 取消 / 重试”；焦点可见。
- 状态不仅靠颜色区分；进度 / 错误区域有 `aria-live`；减少动效时无循环动画。
- 首页首屏只强调一件事：粘贴链接；选项区不压过主 CTA。

---

## 范围检查

本计划覆盖一个完整的 MVP：后端、云/本地模型 provider、TTS 可选阶段、Pop Material 前端、跨平台启动与可选 Docker。Phase 0 是实测验证；Phase 2（双语、编辑器、多用户、语音克隆等）另立计划。任务 3–10 可按依赖并行。

## 文件结构

```text
video-translator/
├── pyproject.toml / uv.lock         # Python 依赖与工具配置
├── alembic.ini
├── .env.example / Makefile
├── Dockerfile / docker-compose.yml / .dockerignore
├── .github/workflows/ci.yml         # Linux / Windows / macOS 单元测试矩阵
├── src/vidtrans/
│   ├── config.py                    # 环境配置、路径、ffmpeg / ffprobe
│   ├── logging.py                   # 日志与脱敏
│   ├── cli.py                       # serve / worker / check / hash-password
│   ├── worker.py                    # worker 循环、心跳、信号
│   ├── api/                         # app、deps、schemas、security、routers
│   ├── domain/
│   │   ├── models.py / options.py / languages.py / transcript.py / errors.py
│   │   └── filenames.py             # 跨平台安全文件名
│   ├── infra/
│   │   ├── db.py / orm.py / repository.py / queue.py / secrets.py
│   │   ├── process.py               # 子进程、进度行、psutil 进程树、取消
│   │   ├── device.py                # CUDA / 硬件编码器探测缓存
│   │   └── migrations/
│   ├── subtitles/                   # cues / text / segments / fit / ass
│   ├── media/                       # probe / audio / dub / render
│   ├── platforms/                   # urls / ssrf / ytdlp
│   ├── providers/
│   │   ├── asr/                     # base / faster_whisper / openai_compat
│   │   ├── translation/             # base / openai_compat / prompts
│   │   ├── tts/                     # base / openai_compat
│   │   └── upload/                  # base / local / s3 / webdav / factory
│   ├── services/                    # asr_service / translation_service / tts_service
│   └── pipeline/                    # context / artifacts / stages / orchestrator
├── tests/                           # fixtures / fakes / 单元 / 集成 / API / 流水线 / e2e 冒烟
├── web/
│   ├── package.json / vite.config.ts / tsconfig.json
│   ├── src/
│   │   ├── api/                     # OpenAPI 生成类型与客户端
│   │   ├── components/ui/           # Pop Material 基础组件
│   │   ├── components/              # 业务组件
│   │   ├── pages/                   # Home / TaskDetail / History / Settings
│   │   ├── hooks/                   # SSE、主题、查询
│   │   ├── styles/tokens.css        # 由 docs/ui-tokens.json 生成
│   │   └── styles/theme.css         # 字体、动效、工具类
│   └── tests/
├── scripts/check_env.py             # 环境自检
├── scripts/generate_ui_tokens.py    # docs/ui-tokens.json → web/src/styles/tokens.css
└── docs/                            # design / ui-design / ui-tokens / spikes / deployment / user-guide / plans
```

---

## Phase 0：实测验证（时间盒 3–4 天）

产出 `docs/spikes.md` 的真实数据与决策；不写产品代码。没有实测不锁定默认模型 / 编码器 / 耗时承诺。

**前置输入**：真实云 API Key、测试链接 / Cookie、目标 OS 与 GPU。任一缺失时：对应项标记“未验证”，不得伪造数据；实现侧改用 fake provider 继续，默认值标为“待实测确认”。

### Task 0.1 目标环境与跨平台自检

- [ ] 记录目标机器 OS、CPU / 核数、内存、磁盘、Python、Node、ffmpeg 版本、yt-dlp 版本、是否 Docker。
- [ ] 检查 `ffmpeg -filters` 含 `ass`、`ffmpeg -encoders` 是否含 `libx264` / `h264_nvenc` / `h264_videotoolbox`；按平台检查 CJK 字体（字体目录 / 注册表，不依赖 `fc-list`）。
- [ ] 运行一次最小 Python 子进程 + 进程树取消验证（`psutil`），确认 Windows / macOS / Linux 行为差异。
- [ ] 记录 `vidtrans check` 需要提示的所有缺失项。

**验收：** `docs/spikes.md` 有环境表与“缺什么、怎么装”的结论。

### Task 0.2 下载与平台字幕

- [ ] 选 3 个公开测试视频：YouTube 人工字幕、YouTube 自动字幕、哔哩哔哩无字幕（1–5 分钟）。
- [ ] 记录无 Cookie / 有 Cookie 的探测结果、机器人校验、字幕语言、最高分辨率、下载速度。
- [ ] 复制典型自动字幕 VTT 到 `tests/fixtures/subtitles/`（脱敏）。

**验收：** Cookie 是否必需、`subtitles` / `automatic_captions` 结构、错误文案有结论。

### Task 0.3 ASR：云 vs 本地 GPU vs 本地 CPU

- [ ] 5 分钟非英语清晰人声：云 ASR（若可用）、faster-whisper GPU CUDA（若可用）、CPU int8（`small` / `large-v3-turbo`）各跑一次。
- [ ] 记录耗时、实时率、峰值内存、词级时间戳、VTT 质量、费用。
- [ ] 记录 CUDA 安装依赖与失败模式（无 NVIDIA / macOS / 驱动缺失）。

**验收：** 默认 `asr_provider` 与模型策略；`docs/spikes.md` 记录。

### Task 0.4 翻译

- [ ] 50–100 条字幕，云 LLM（主选 + 备选）测耗时、token、费用、JSON 合法率、ID 对齐、译文长度。
- [ ] 故意制造缺 ID / 代码块 / 额外文本，验证重试解析策略。

**验收：** 确定提示词初稿与分块大小。

### Task 0.5 TTS 与配音同步（若使用云 TTS）

- [ ] 取 10 条译文，调用云 TTS；记录音色、格式、时长、费用、限流。
- [ ] 用 `adelay` + `amix` 生成一条替换轨，检查是否超出字幕时隙；记录 atempo 上限建议与分块方案（10 分钟 / 64 条）的验证结果。
- [ ] 无 TTS Key 时记录“默认关闭”的 UI 文案。

**验收：** TTS provider 配置字段、替换 / 混合方案、已知限制。

### Task 0.6 压制与上传

- [ ] 60 秒 1080p 视频：libx264 fast / medium；若 GPU 可用，测 NVENC 或 VideoToolbox 中可用的一个（需实际试编码，不仅是 `-encoders` 列表）；记录耗时与体积。
- [ ] 本地 / WebDAV / S3 各上传 ≥500MB（可复用视频），记录吞吐、进度、认证失败、重试。
- [ ] 校验 CJK 字幕可读、换行、描边。

**验收：** 默认编码器 / 预设 / CRF；上传配置结构；无 GPU 时 CPU 预设。

---

## Phase 1：MVP 任务

### Task 1：项目骨架、配置、跨平台 CLI 与健康检查

**Files:**
- Create: `pyproject.toml`, `src/vidtrans/__init__.py`, `src/vidtrans/config.py`, `src/vidtrans/logging.py`, `src/vidtrans/cli.py`, `src/vidtrans/api/__init__.py`, `src/vidtrans/api/app.py`, `src/vidtrans/worker.py`（最小入口）、`tests/test_config.py`, `tests/test_health.py`, `tests/test_cli.py`, `.env.example`, `Makefile`
- Modify: `README.md`

**Interfaces:**
- `Settings`：`data_dir`、`database_url`、`secret_key`、`host`、`port`、`auth_password_hash`（Argon2，可由 `vidtrans hash-password` 生成）、`log_level`、`max_duration_s`、`max_upload_bytes`、`ffmpeg_bin`、`ffprobe_bin`、`max_tts_duration_s`
- `create_app(settings: Settings, providers: ProviderContainer | None = None) -> FastAPI`：默认构造真实 provider；测试注入 fake provider（不需要生产环境测试开关）。
- CLI：`vidtrans serve`（API + 内嵌 worker 线程）、`vidtrans serve --no-worker`（仅 API，供 Compose api 使用）、`vidtrans worker`（独立 worker）、`vidtrans check`、`vidtrans hash-password`
- `GET /api/v1/health`

**Steps:**
- [ ] 写 `tests/test_config.py`：默认数据目录、环境变量覆盖、`VIDTRANS_FFMPEG` 覆盖、缺少 secret key 的生产失败 / 开发生成、Windows 风格路径处理（`pathlib`）。
- [ ] 写 `tests/test_cli.py`：`serve` / `serve --no-worker` / `worker` 参数解析、`check` 命令存在；不实际启动长生命周期服务（注入 fake runner）；`--no-worker` 时不启动 worker 线程。
- [ ] 写 `tests/test_health.py`：`TestClient` 健康检查 200；应用工厂无全局状态。
- [ ] 运行测试确认失败。
- [ ] 实现配置、日志、最小应用；`pyproject.toml` 声明 Python `>=3.12,<3.14`、依赖（含 `psutil`、`faster-whisper`、`openai`、`boto3`、`webdav4`、`sse-starlette` 等）与 ruff / pytest / mypy 配置；dev 依赖含 `moto`、`pytest`、`httpx`。
- [ ] CLI 使用 `argparse`；`serve` 暂不接 worker（Task 11 接入）；`check` 在 Task 1 就实现最小真实检查（ffmpeg / ffprobe 存在、数据目录可写、ffmpeg 含 `ass` 滤镜），Task 15 扩展字体 / CUDA / 编码器；测试返回码与输出。
- [ ] 运行 `uv run pytest -q`、`uv run ruff check`；提交 `chore: scaffold cross-platform FastAPI service`。

**验收：** 空服务可启动；CLI 入口在 Linux 可用；配置测试覆盖平台路径与缺失密钥。

---

### Task 2：领域模型、SQLite 持久化、队列、密钥与选项

**Files:**
- Create: `src/vidtrans/domain/options.py`, `models.py`, `languages.py`, `transcript.py`, `errors.py`
- Create: `src/vidtrans/infra/db.py`, `orm.py`, `repository.py`, `queue.py`, `secrets.py`
- Create: `alembic.ini`, `src/vidtrans/infra/migrations/env.py`, `versions/0001_initial.py`
- Create: `tests/domain/test_options.py`, `tests/domain/test_transcript.py`, `tests/infra/test_repository.py`, `tests/infra/test_queue.py`, `tests/infra/test_secrets.py`

**Interfaces:**
- `TaskOptions`（默认值见设计文档 7.4）：`source_language`、`target_language`、`subtitle_source`、`asr_provider`、`asr_model`、`translation_model`、`glossary`、`subtitle_mode`、`style_preset`、`encoder`、`max_height`、`encoder_preset`、`crf`、`dubbing_mode`、`tts_voice`、`tts_speed`、`tts_mix_original_volume`、`tts_max_tempo`、`tts_overlap_warn_ms`、`upload_backend`、`remote_dir`
- **`Word` / `Segment` / `Cue`（唯一所有权）**：定义在 `domain/transcript.py`，所有字幕 / ASR / 翻译 / 流水线模块从此导入，不得重复定义。
- `TaskRepository` / `Queue`：`create`、`get`、`list`、`claim_next`、`heartbeat`、`update_stage`、`complete_task`、`fail_task`、`cancel_task`、`retry_task`、`requeue_stale`
- `SecretStore.encrypt/decrypt`；`SettingsRepository.get/set/get_secret`
- `TaskStageName` 包含 `prepare`、`download`、`source`、`translate`、`tts`、`render`、`upload`、`finalize`

**Steps:**
- [ ] 写 options 测试：默认值；非法语言 / CRF / max_height / tts_speed / tts_mix_original_volume / tts_max_tempo / tts_overlap_warn_ms；encoder 枚举（仅 auto/libx264/h264_nvenc/h264_videotoolbox）；dubbing_mode；glossary 长度；remote_dir 控制字符拒绝。
- [ ] 写 transcript 测试：Word / Segment / Cue 不可变数据类、时间单位、空文本 / 负数时间校验。
- [ ] 写队列测试：原子领取；FIFO；状态转换；心跳过期重排；`attempt` 递增；重试保留成功阶段；阻塞阶段心跳独立续租（fake clock）。
- [ ] 写 secrets 测试：Fernet 往返；错误密钥失败；设置脱敏读取。
- [ ] 写仓储测试：阶段进度、产物 JSON、终态不可领取。
- [ ] 运行测试确认失败；实现 ORM / 仓储 / 队列 / 密钥；SQLite WAL、`busy_timeout`；Alembic 初始迁移。
- [ ] 运行 `uv run pytest -q`；提交 `feat(infra): add cross-platform queue, persistence and secret storage`。

**验收：** 所有状态机、队列、加密测试通过；迁移可从空库建库。

---

### Task 3：字幕核心（解析、清洗、断句、时间轴）

**Files:**
- Create: `src/vidtrans/subtitles/cues.py`, `text.py`, `segments.py`（仅解析 / 清洗 / 时间轴函数；数据模型从 `domain/transcript.py` 导入）
- Create: `tests/fixtures/subtitles/youtube_auto.vtt`, `manual_en.srt`, `chinese.srt`
- Create: `tests/subtitles/test_cues.py`, `test_text.py`, `test_segments.py`

**Interfaces:**
- 从 `domain.transcript` 导入 `Cue`、`Word`、`Segment`（Task 2 已定义）
- `parse_srt` / `parse_vtt` / `write_srt` / `write_vtt`
- `clean_caption_cues`、`DisplayLimits`、`segments_to_cues`、`split_cue_for_display`、`wrap_text`

**Steps:**
- [ ] 写测试：BOM / CRLF / 多行 SRT；VTT NOTE / STYLE / 设置 / `<c>` / 实体；SRT↔VTT 毫秒往返；YouTube 滚动重复行 fixture；中文 / 拉丁换行；句子合并；词级时间戳切条；无词级按比例；不重叠、不倒退、最短时长；7 秒 / 2 行上限。
- [ ] 运行测试确认失败；实现纯函数；时间统一毫秒整数。
- [ ] 运行 `uv run pytest tests/subtitles -q`；提交 `feat(subtitles): add cue parsing, cleanup and timing segmentation`。

**验收：** 真实自动字幕 fixture 清洗无重复；时间轴不变量有测试。

---

### Task 4：ASS 字幕生成

**Files:**
- Create: `src/vidtrans/subtitles/ass.py`；`tests/subtitles/test_ass.py`
- Modify: `src/vidtrans/domain/options.py`（样式预设常量）

**Interfaces:**
- `AssStylePreset`；`build_ass(cues, video_width, video_height, preset, font_name) -> str`；`escape_ass_text`

**Steps:**
- [ ] 写测试：PlayRes 等于宽高；事件时间 `H:MM:SS.cc`；特殊字符转义；字体名；尺寸随高度比例；最多两行；字体选择按平台（Linux Noto / Windows Microsoft YaHei / macOS PingFang SC）且可被 `VIDTRANS_ASS_FONT` 覆盖。
- [ ] 运行失败 → 实现 → 运行通过；提交 `feat(subtitles): generate resolution-scaled ASS`。

**验收：** 1080p / 720p / 竖屏生成的 ASS 可被 libass 接受。

---

### Task 5：URL 白名单与 yt-dlp 下载器（跨平台子进程）

**Files:**
- Create: `src/vidtrans/platforms/urls.py`, `ssrf.py`, `ytdlp.py`, `src/vidtrans/infra/process.py`, `src/vidtrans/infra/device.py`（最小能力探测）
- Create: `tests/platforms/test_urls.py`, `test_ssrf.py`, `test_ytdlp.py`, `tests/infra/test_process.py`
- Create: `tests/fixtures/ytdlp/youtube_info.json`, `bilibili_info.json`

**Interfaces:**
- `validate_source_url(raw) -> SourceRef`
- `resolve_allowed_url(url, *, client, resolver, max_hops=5) -> str`：校验每一跳 host + DNS 解析 IP（拒绝 loopback / private / link-local / multicast / unspecified / IPv6-mapped），最多 5 跳；`assert_public_ip(host)`。
- `VideoInfo`、`YtDlpDownloader.probe/download`
- `SubprocessRunner.run(args, *, timeout_s, is_cancelled, on_stdout_line)`
- `parse_download_progress(line) -> float | None`

**Steps:**
- [ ] URL 测试：YouTube / `youtu.be` / `m.youtube.com` / 哔哩哔哩 / `b23.tv`；保留 `p`，移除 `list` / `index`；拒绝非白名单、IP、内网、`file:`、凭据、超长 URL。
- [ ] SSRF 测试（注入 fake client / resolver）：短链重定向到白名单 → 通过；重定向到内网 / 非白名单 / 超过 5 跳 → 拒绝；DNS 返回 `127.0.0.1`、`10.0.0.1`、`169.254.169.254`、`::1`、`::ffff:127.0.0.1` → 拒绝；正常公网解析 → 通过。
- [ ] 下载测试（fake runner）：probe 解析 fixture；字幕选择；命令包含格式、Cookie、字幕、输出模板；调用 `sys.executable -m yt_dlp`；进度解析；错误映射（bot / login / format / network）；取消调用 `psutil` 终止进程树（fake）；传给 yt-dlp 的必须是通过 `resolve_allowed_url` 规范化后的 URL。
- [ ] 进程测试：Windows 带空格路径、超时、行缓冲、stderr 截断、取消；不依赖 `os.killpg`。
- [ ] 运行失败 → 实现 → 测试通过；可选 `@pytest.mark.network` 集成测试默认跳过。
- [ ] 提交 `feat(download): add URL allowlist and cross-platform yt-dlp downloader`。

**验收：** 平台变体与错误分类有测试；无 shell 字符串拼接；可取消。

---

### Task 6：云 ASR 优先与本地 GPU/CPU ASR

**Files:**
- Create: `src/vidtrans/media/probe.py`, `audio.py`
- Create: `src/vidtrans/providers/asr/base.py`, `faster_whisper.py`, `openai_compat.py`
- Create: `src/vidtrans/services/asr_service.py`
- Create: `tests/providers/asr/test_faster_whisper.py`, `test_openai_compat.py`, `tests/media/test_audio.py`, `tests/services/test_asr_service.py`

**Interfaces:**
- `AsrProvider.transcribe(media_path, language, on_progress, is_cancelled) -> list[Segment]`
- `FasterWhisperProvider(model_name, device="auto", compute_type="auto", model_factory=...)`
- `OpenAiCompatibleAsrProvider(client, model, chunk_seconds=900)`
- `AsrService.resolve(video, captions, subtitle_source, asr_provider, capabilities) -> TranscriptResult`
- `detect_cuda() -> bool`（缓存，测试注入）

**Steps:**
- [ ] 测试：fake 模型词级片段；provider 映射；取消；模型懒加载 / 缓存；`detect_cuda` 为真用 CUDA、为假用 CPU；`local_gpu` 无 CUDA 时失败；`auto` 选择云 → GPU → CPU 的顺序；云 ASR 解析 `verbose_json`、长音频切片偏移、429 重试；无 segments 失败。
- [ ] 音频测试：16k 单声道 MP3 命令；切片数量 / 偏移；取消清理。
- [ ] 运行失败 → 实现 → 通过；提交 `feat(asr): add cloud-first ASR with optional CUDA and CPU fallback`。

**验收：** 云 / 本地 GPU / 本地 CPU 三条路径与所有解析顺序均有测试；无真实模型 / 网络依赖。

---

### Task 7：翻译服务、提示词、缓存与译文重排

**Files:**
- Create: `src/vidtrans/providers/translation/base.py`, `openai_compat.py`, `prompts.py`
- Create: `src/vidtrans/services/translation_service.py`, `src/vidtrans/subtitles/fit.py`
- Create: `src/vidtrans/infra/migrations/versions/0002_translation_cache.py`
- Create: `tests/providers/translation/test_openai_compat.py`, `tests/services/test_translation_service.py`, `tests/subtitles/test_fit.py`

**Interfaces:**
- `Translator.translate(cues, request, on_progress) -> list[str]`；`translate` 失败抛 `TranslationError`
- `parse_translation_payload(raw, expected_ids) -> dict[int, str]`
- `fit_translated_cues(cues, translations, limits) -> list[Cue]`

**Steps:**
- [ ] 写提示词 / 解析 / 重试 / 重排 / 缓存测试（覆盖 Review Focus 3）。
- [ ] 失败 → 实现 chunk、上下文、校验、重试、缓存、fit → 通过。
- [ ] 提交 `feat(translation): add validated cloud translation with cache and cue fitting`。

**验收：** 无任何路径返回原文冒充译文；超长译文测试覆盖中英文；缓存键包含提示词版本。

---

### Task 8：云 TTS 与配音轨（可选阶段）

**Files:**
- Create: `src/vidtrans/providers/tts/base.py`, `openai_compat.py`
- Create: `src/vidtrans/services/tts_service.py`, `src/vidtrans/media/dub.py`
- Create: `src/vidtrans/infra/migrations/versions/0003_tts_cache.py`
- Create: `tests/providers/tts/test_openai_compat.py`, `tests/services/test_tts_service.py`, `tests/media/test_dub.py`

**Interfaces:**
- `TtsRequest`（`voice`、`speed`、`language`、`mix_original_volume`、`max_tempo`、`overlap_warn_ms`、`max_duration_s`）
- `TtsProvider.synthesize(text, voice, speed, language) -> bytes`
- `TtsService.synthesize_cues(cues, request, on_progress, is_cancelled) -> list[TtsClip]`；缓存位于 `data/cache/tts/` + `tts_cache`
- `TtsClip(text, start_ms, end_ms, audio_path, duration_ms, tempo)`
- `plan_dub_chunks(clips, video_duration_ms, *, max_chunk_s=600, max_clips=64) -> list[DubChunk]`：切点只在 cue 边界，块窗口连续覆盖视频，不能有 cue 跨越边界。
- `build_dub_track(clips, duration_ms, mode, original_audio, output_path, *, mix_volume, on_progress, is_cancelled) -> DubResult`：每块 `-filter_complex_script` 文件 + `anullsrc` / `apad` 补齐窗口 + concat + `-t` 裁切。

**Steps:**
- [ ] 写测试：fake TTS 合成 / 缓存命中 / 429 重试 / 空音频失败；超时隙触发 atempo 上限并记录重叠警告；`replace` / `mix` 参数；取消；`dubbing_mode=off` 时零调用；非 `off` 但无 provider 时失败；TTS 请求 / 空音频 / 探测失败不回退。
- [ ] 写分块测试：100+ cue 按 10 分钟 / 64 条切块，切点只在 cue 边界，块窗口首尾相接且总时长等于视频；块内 `adelay` 用相对窗口起点；`anullsrc` / `apad` + `-t` 保留静音；滤镜图写入 `-filter_complex_script` 文件；不构建单个数千输入的命令。用真实 ffmpeg 做两块的集成测试，覆盖块间空洞、跨块边界 cue 与 `mix` 模式，断言输出时长与音频在边界处不漂移。
- [ ] 失败 → 实现 provider、服务、media/dub；`dub_meta.json` 记录；必要时用 ffmpeg 真实生成 2 秒视频的集成测试（无 ffmpeg 跳过）。
- [ ] 提交 `feat(tts): add optional cloud TTS with chunked dub track`。

**验收：** TTS 关闭时零调用；开启但未配置时 `prepare` 失败；开启时替换 / 混合两种模式有命令测试；100+ cue 分块、重叠警告与时长策略有测试；缓存目录不随任务清理。

---

### Task 9：硬字幕 / 软字幕渲染与硬件编码

**Files:**
- Create: `src/vidtrans/media/render.py`；`tests/media/test_render.py`
- Modify: `src/vidtrans/infra/device.py`（编码器探测）

**Interfaces:**
- `EncoderProfile`：`name`、`quality_args(preset, crf)`、`pix_fmt`、`requires_device`；仅 `libx264`、`h264_nvenc`、`h264_videotoolbox`。
- `build_hard_subtitle_command(workdir, input_name, ass_name, output_name, *, encoder_profile, preset, crf, audio_override_name=None)`：命令使用工作目录内相对文件名与 `cwd=workdir`；分别处理无配音 / 有配音（`-map 0:a:0?` vs `-i dub.wav -map 1:a:0`）。
- `build_soft_subtitle_command(workdir, ...)`
- `select_encoder(requested, capabilities) -> str`：`auto` 仅探测 NVENC / VideoToolbox；试编码失败回退 `libx264` 并返回警告。
- `render_hard/render_soft(...)`：输出 `output.part.mp4` → ffprobe 校验轨道 / 时长 → 原子重命名。

**Steps:**
- [ ] 测试：ASS 使用相对路径 `-vf ass=subs.ass`；Windows 带空格 / 盘符目录通过 `cwd` 工作；无配音 / 有配音映射分别断言；`libx264` 用 `-preset/-crf`、`h264_nvenc` 用 `-rc vbr -cq`、`h264_videotoolbox` 用 `-q:v`（`clamp(100 - 2 * crf, 1, 100)`，preset 忽略）；不出现硬件编码器 + `-crf` 的错误组合；探测失败回退 CPU 并返回 warning；软字幕 copy + AAC；`output.part.mp4` 失败清理。
- [ ] 集成测试（有 ffmpeg）：2 秒 320x240 视频 + ASS，断言输出 / 时长 / 进度；无配音与传入 dub 两种；取消清理。
- [ ] 失败 → 实现 → 通过；提交 `feat(render): add hard/soft subtitles with optional hardware encoding`。

**验收：** 无 GPU 时 CPU 路径可用；NVENC / VideoToolbox 参数与回退有测试；命令不依赖绝对 ASS 路径；产物原子写入。

---

### Task 10：上传 provider 与跨平台文件名

**Files:**
- Create: `src/vidtrans/domain/filenames.py`
- Create: `src/vidtrans/providers/upload/base.py`, `local.py`, `s3.py`, `webdav.py`, `factory.py`
- Create: `tests/domain/test_filenames.py`, `tests/providers/upload/test_local.py`, `test_s3.py`, `test_webdav.py`, `test_factory.py`

**Interfaces:**
- `sanitize_filename(name, max_len=...) -> str`
- `Uploader.upload(local_path, remote_dir, name, on_progress, is_cancelled) -> UploadResult`
- `LocalConfig` / `S3Config` / `WebDavConfig` / `build_uploader`

**Steps:**
- [ ] 文件名测试：Windows 保留名、结尾点 / 空格、路径分隔符、控制字符、Unicode 归一化、长度、空名回退、大小写碰撞。
- [ ] 上传测试：本地 `.part` 原子重命名 / 路径穿越；S3 使用 moto / fake client 的回调与错误；WebDAV 使用 fake client / 本地测试服务器的认证与进度；factory 缺字段拒绝。
- [ ] 失败 → 实现 → 通过；提交 `feat(upload): add local, S3 and WebDAV uploaders`。

**验收：** Review Focus 1 的文件名与跨平台路径测试覆盖；凭据不出现在 repr / 日志。

---

### Task 11：流水线、恢复、取消、TTS 接入与 worker

**Files:**
- Create: `src/vidtrans/pipeline/context.py`, `artifacts.py`, `stages.py`, `orchestrator.py`
- Create: `tests/fakes.py`, `tests/pipeline/test_orchestrator.py`, `test_recovery.py`, `test_cancel.py`, `test_tts_stage.py`
- Modify: `src/vidtrans/worker.py`, `src/vidtrans/cli.py`（`serve` 启动 worker 线程）

**Interfaces:**
- `PipelineContext`、`ArtifactManifest`、`run_task`
- 阶段：`prepare → download → source → translate → [tts] → render → upload → finalize`
- `WorkerLoop`：任务开始前启动独立心跳线程（5 秒续租），可在当前进程线程或独立进程运行；`vidtrans serve` 默认启动线程 worker；`vidtrans serve --no-worker` 不启动 worker；Compose `api` 使用 `--no-worker`、`worker` 使用 `vidtrans worker`。
- `ArtifactManifest.validate()`：文件存在、非空、类型校验（视频 / 音频 ffprobe、字幕解析）。
- `prepare` 校验：`dubbing_mode != off` 且无可用 TTS provider → 立即失败；`max_tts_duration_s` 超限失败；ffmpeg / 磁盘 / 模型检查。

**Steps:**
- [ ] fake providers；测试完整流程 / 平台字幕跳过 ASR / 无字幕失败 / 强制 ASR / TTS 关闭跳过 / TTS 开启 / 非 off 且无 TTS provider 失败 / 进度单调。
- [ ] 恢复测试：上传失败重试不重复下载 / ASR / 翻译 / TTS / 渲染（Review Focus 4）；产物被删重跑；非空但损坏的 `output.mp4` 通过 ffprobe 校验后重跑；心跳过期重排。
- [ ] 心跳测试（fake clock）：阻塞阶段期间独立心跳线程持续续租，不误判失联；worker 退出后任务可被重排。
- [ ] 取消测试：在 ASR 分段、TTS 请求、渲染子进程、上传回调中取消；状态 `cancelled`；临时 Cookie 删除；不留下半成品；取消后心跳线程停止。
- [ ] 缓存测试：TTS 缓存位于 `data/cache/tts/`，任务工作目录清理后仍可命中。
- [ ] 失败 → 实现 → 通过；提交 `feat(pipeline): add resumable pipeline with optional TTS and heartbeat lease`。

**验收：** 所有 Stage 组合与重试 / 取消有测试；`serve` 线程 worker 与独立 worker 都可运行；心跳线程覆盖阻塞阶段；TTS 失败语义正确。

---

### Task 12：API、设置、能力、认证与 SSE

**Files:**
- Create: `src/vidtrans/api/schemas.py`, `deps.py`, `security.py`
- Create: `src/vidtrans/api/routers/tasks.py`, `settings.py`, `system.py`, `media.py`
- Create: `tests/api/test_tasks.py`, `test_settings.py`, `test_capabilities.py`, `test_auth.py`, `test_sse.py`, `test_media.py`
- Modify: `src/vidtrans/api/app.py`

**Interfaces:**
- 既有接口（见设计 8）；`GET /api/v1/options` 完整返回设计 8.1 的 `OptionsResponse`（languages / defaults / subtitle_sources / subtitle_modes / dubbing_modes / asr_providers / local_asr_models / style_presets / encoders / upload_backends / tts / capabilities）。
- `Settings` 结构：LLM、云 ASR、云 TTS（`base_url` / `api_key` / `model` / `voice_catalog` / `default_voice`）、本地 ASR（device / model）、上传、Cookie、`max_tts_duration_s`。
- 认证：Argon2id 哈希；`vidtrans_session` Cookie（HttpOnly、SameSite=Lax、HTTPS 时 Secure）；`Origin` 同源校验；SSE / 产物下载要求登录。
- `/settings/test` 覆盖 LLM / ASR / TTS / 三种上传后端；`/artifacts/{name}` 只允许 manifest 文件名并支持 Range。

**Steps:**
- [ ] API 测试（fake provider）：解析、创建、详情、取消、重试、产物、日志、404；产物 name 路径穿越 / 非 manifest 名拒绝；Range 请求。
- [ ] `OptionsResponse` 契约测试：所有字段、默认值、`subtitle_modes`（hard/soft）、`dubbing_modes`（off/replace/mix）、TTS 音色来自配置、能力字段、未配置 provider 的 `available=false` / reason；前端可只依赖此接口。
- [ ] 设置测试：密钥掩码 / 空白不覆盖 / 清除；Cookie Netscape 校验；LLM / ASR / TTS / 本地 / S3 / WebDAV 测试连接不泄露凭据。
- [ ] 能力测试：CUDA / 编码器探测注入；未配置云 provider 的状态正确；`hardware_encoders` 仅 NVENC / VideoToolbox。
- [ ] SSE / 认证 / CSRF / 静态 SPA fallback / 缩略图白名单 + SSRF 测试；未认证访问 SSE / 产物被拒；非 loopback 且无认证默认拒绝启动，显式 `VIDTRANS_TRUST_PROXY_AUTH` / `VIDTRANS_ALLOW_INSECURE_BIND` 才放行。
- [ ] 失败 → 实现 → 通过；提交 `feat(api): add full options contract, capabilities, TTS settings, auth and SSE`。

**验收：** 前端所有接口可用；`/options` 契约测试完成；权限与脱敏测试通过；OpenAPI 可导出。

---

### Task 13：Pop Material 设计系统实现

**Files:**
- Create: `web/package.json`, `web/vite.config.ts`, `web/tsconfig.json`, `web/index.html`, `web/src/main.tsx`
- Create: `web/src/styles/tokens.css`（由 `docs/ui-tokens.json` 生成并提交）、`web/src/styles/theme.css`
- Create: `web/src/components/ui/`：`Button.tsx`、`IconButton.tsx`、`TextField.tsx`、`Select.tsx`、`Chip.tsx`、`Card.tsx`、`Dialog.tsx`、`Toast.tsx`、`Progress.tsx`、`Stepper.tsx`、`Tabs.tsx`、`Skeleton.tsx`
- Create: `web/src/components/AppShell.tsx`, `ThemeToggle.tsx`, `PopDecor.tsx`
- Create: `web/src/hooks/useTheme.ts`, `web/src/lib/cn.ts`, `web/tests/tokens.test.ts`, `web/tests/ui/*.test.tsx`
- Create: `web/src/styles/fonts.css`（`@fontsource` 引入）
- Create: `scripts/generate_ui_tokens.py`（读取唯一来源 `docs/ui-tokens.json`，生成 `tokens.css`；包含颜色 + effects + shape + typography 令牌）
- Modify: `docs/ui-design.md`（如实现时调整令牌）

**Steps:**
- [ ] 先写 `tokens.test.ts`：light / dark 的 `on-*` 对比度 ≥4.5:1；交互边界 `outline` vs surface、焦点 `secondary` vs surface ≥3:1；`outline-variant` 不用于控件边界；pop 色块文字对比度；关键 token 存在；显式 `[data-theme="light"]` 覆盖深色系统设置。
- [ ] 组件测试：Button 变体 / 禁用 / loading、TextField label / error / helper、Card 结构、Progress ARIA、Stepper 状态、Dialog 焦点、ThemeToggle 持久化。
- [ ] 写生成脚本：从 `docs/ui-tokens.json` 生成 `tokens.css`，包含 `:root`（light，含 `color-scheme: light`）、`@media (prefers-color-scheme: dark)`（未指定 `data-theme` 时）、`[data-theme="light"]`、`[data-theme="dark"]`、effects / shape / typography；测试生成结果与源一致。
- [ ] 实现 Tailwind 主题映射与基础组件；样式只使用语义变量；支持 `prefers-reduced-motion`；无裸 hex；字体探测不依赖 `fc-list`（前端使用 CSS 字体栈）。
- [ ] 添加 `@fontsource/archivo-black`、`@fontsource-variable/space-grotesk`（可选 `@fontsource-variable/jetbrains-mono`）；CJK 回退栈。
- [ ] 运行 `pnpm --dir web lint`、`pnpm --dir web test --run`、`pnpm --dir web build`；提交 `feat(web): add Pop Material design system`。

**验收：** 全部组件测试 / 对比度测试通过；主题切换和 reduced motion 正常；组件中无硬编码色值；tokens.css 与 docs/ui-tokens.json 同步。

---

### Task 14：前端页面与一条龙流程

**Files:**
- Create: `web/src/api/`（OpenAPI 生成的类型 / 客户端）、`web/src/hooks/useTaskEvents.ts`
- Create: `web/src/pages/Home.tsx`、`TaskDetail.tsx`、`History.tsx`、`Settings.tsx`
- Create: `web/src/components/UrlForm.tsx`、`OptionsPanel.tsx`、`CapabilityBadges.tsx`、`TaskCard.tsx`、`StagePanel.tsx`、`ArtifactList.tsx`、`SettingsForms.tsx`、`SecretInput.tsx`
- Create: `web/tests/pages/*.test.tsx`、 `web/tests/flow.test.tsx`
- Modify: `src/vidtrans/api/app.py`（静态资源与 SPA fallback 最终接入）

**Steps:**
- [ ] 组件 / 页面测试：首页解析 → 选项（含 TTS / GPU 能力显示）→ 开始；任务详情 SSE 进度 / 取消 / 重试；设置密钥脱敏；历史筛选；错误状态。
- [ ] 实现 Home / TaskDetail / History / Settings；SSE 断线重连、终态停止；产物下载；上传目标显示；TTS 开关与音色；ASR provider 选择（云 / GPU / CPU）。
- [ ] 响应式：390 / 1024 / 1440；light / dark；键盘导航；aria-live。
- [ ] 运行 lint / test / build；提交 `feat(web): add one-click translation flow and Pop Material pages`。

**验收：** 用户从粘贴链接到开始只需 2 次点击（解析 + 开始）；无页面级硬编码颜色 / 尺寸；视觉规范第 5 节全部落地。

---

### Task 15：跨平台打包、Docker、CI、文档与验收

**Files:**
- Create: `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `.github/workflows/ci.yml`
- Create: `scripts/check_env.py`、`docs/deployment.md`、`docs/user-guide.md`、`tests/e2e/test_smoke.py`（fake provider 冒烟，跨平台）
- Modify: `README.md`, `docs/spikes.md`（实测结果）、`docs/local/changes.md`, `docs/local/api-index.md`

**Steps:**
- [ ] 实现 `vidtrans check`：ffmpeg / libass / yt-dlp / 数据目录 / 磁盘 / 内存 / CUDA / NVENC / VideoToolbox；字体探测按平台（Linux 查找字体目录、Windows 查字体目录 / 注册表、macOS 查系统字体目录），不依赖 `fc-list`；跨平台输出与退出码。
- [ ] 实现 `tests/e2e/test_smoke.py`：用 `create_app(settings, providers=fake_provider_container)` 在随机端口启动 uvicorn（真实 HTTP），**并在同进程启动注入同一 fake providers 的 `WorkerLoop` 线程**；访问 `/health`，创建 fake 任务、轮询到完成 / 取消、下载产物；Windows / macOS / Linux 均可运行，不依赖 ffmpeg / 网络。
- [ ] Dockerfile：Node 构建前端；Python 3.12 运行时安装 ffmpeg、字体、依赖；非 root；健康检查；Compose 的 api（`vidtrans serve --no-worker`）+ worker（`vidtrans worker`）；CI 断言 Compose 中只有一个 worker；默认端口只发布到 `127.0.0.1`；GPU 可选说明（Linux NVIDIA Container Toolkit / WSL2；macOS 无 CUDA）。
- [ ] CI：Linux / Windows / macOS 后端单元测试矩阵；**三平台 fake-provider 冒烟**（启动 `serve`、health、创建任务、取消 / 完成、产物下载）；Linux ffmpeg 集成；前端 lint / test / build；Docker 构建。
- [ ] 本地验证命令：`uv run pytest -q`、`uv run ruff check`、`uv run mypy src`、`pnpm --dir web test --run`、`pnpm --dir web build`、`python scripts/check_env.py`；无 Docker 时用 YAML 解析验证 Compose 并记录未运行。
- [ ] 真实环境验收：至少一个云 ASR + 云 LLM 路径；若可用，本地 GPU ASR / NVENC / VideoToolbox；TTS 开启 / 关闭；三上传后端；硬字幕 / 软字幕；SRT / VTT 下载；Pop Material light / dark / 三视口截图检查。
- [ ] 更新 README（中文 + 简短英文）、部署 / 用户指南、API 索引与本地变更；写 Hindsight 记忆。
- [ ] 提交 `chore(deploy): add cross-platform packaging, CI and docs`。

**验收：** `vidtrans serve` 原生启动成功；`docker compose` 可选；三平台 CI 冒烟通过；验收清单与实测记录完整（缺失真实 Key / Cookie 的项目明确标记未验证）。

---

## 并行与执行顺序

- **所有权**：`Word/Segment/Cue` 只在 Task 2 的 `domain/transcript.py` 定义；字幕、ASR、翻译、流水线均从 domain 导入。
- **依赖图**：Task 2 →（Task 3、Task 5、Task 10）；Task 3 →（Task 4、Task 6、Task 7）；Task 5 → Task 6；Task 7 → Task 8；Task 4/6 → Task 9；Task 3–10 → Task 11 → Task 12；Task 12 → Task 13/14 → Task 15。
- **可并行**：Task 3 / Task 5 / Task 10；Task 4 / Task 6 / Task 7；Task 8 / Task 9；Task 13 与 Task 14 可先后或并行（文件不重叠）；Task 12 的 `/options` 契约必须先冻结供 Task 13/14。
- 并行任务文件范围互不重叠；集成前主代理运行全量测试、diff review 与 UI 视觉检查。
- 每个任务完成即提交；不把多个任务混进同一 commit。

## 阶段门与回退方案

- **Gate 1（Task 1–6）**：真实链接探测 / 下载、URL / Cookie 错误、云 ASR 与本地 GPU 选择逻辑、SSRF 逐跳校验通过；否则先修下载 / ASR。
- **Gate 2（Task 8–9）**：TTS 关闭 / 开启 / 未配置失败、分块配音轨、硬字幕 CPU / GPU 编码、回退可见；否则调整默认编码与 TTS 文案。
- **Gate 3（Task 12）**：`/options` 契约冻结，前端并行；之后改接口需同步生成类型。
- **Gate 4（Task 15）**：Linux 全量、Windows / macOS CI 冒烟、Pop Material 视觉与真实端到端验收。
- 回退：云 ASR 不可用 → 平台字幕或本地 GPU / CPU；CUDA 不可用 → CPU 并记录；硬件编码失败 → libx264 并记录；TTS 不可用 → 默认关闭并提示（开启时失败）；WebDAV / S3 不可用 → 本地目录必保。

## 风险与缓解

- **云服务波动 / 限流**：重试、退避、provider 可切换、usage 记录；不静默降级。
- **TTS 同步**：atempo 上限、重叠警告、元数据；默认关闭；后续对齐 / 多角色。
- **跨平台差异**：`vidtrans check`、CI 矩阵、CPU 回退、路径 / 进程测试。
- **GPU 驱动**：CUDA 环境复杂；自动检测 + 明确错误 + 云后备；不把 GPU 作为启动前提。
- **UI 可访问性**：令牌对比度测试、键盘测试、reduced motion、视觉验收。
- **下载风控**：Cookie、yt-dlp 更新、明确错误、后续 PO Token / 本地文件入口。
- **资源与范围**：时长 / 磁盘限制；MVP 不做编辑器 / 批量 / 多用户 / 语音克隆。

## 不在本计划范围

双语字幕、字幕编辑器、播放列表 / 批量、说话人分离、语音克隆、多角色配音、多用户 / 队列扩容、OpenList 原生 API、HDR 色调映射、桌面安装包、移动端原生 App、PyVideoTrans 适配器实现。
