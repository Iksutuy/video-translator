# 视频翻译一条龙工具（MVP）实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（推荐）或 executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。

**目标：** 输入 YouTube / 哔哩哔哩链接，在网页上选择选项后，一键完成下载、字幕获取或 ASR、LLM 翻译、硬字幕压制，并上传到本地目录 / WebDAV / S3。

**架构：** FastAPI + SQLite 持久队列 + 独立 worker 进程的模块化单体；前端为 React SPA；下载、ASR、翻译、压制、上传分别封装为可替换 provider，为日后接入 PyVideoTrans 留出接口。

**技术栈：** Python 3.12、FastAPI、Pydantic v2、SQLAlchemy 2、Alembic、SQLite（WAL）、yt-dlp、ffmpeg / libass、faster-whisper、OpenAI 兼容 API、boto3、webdav4、React + TypeScript + Vite + Tailwind CSS、Docker Compose。

**规格：** [设计方案](../design.md)

## 全局约束

- 运行环境：Linux 家用 PC / NAS，无 GPU；Docker Compose 部署；不引入 Redis / Postgres。
- 单用户、单任务串行；一次只处理一个视频；不处理播放列表。
- 仅接受 YouTube / 哔哩哔哩域名白名单内的链接；拒绝内网地址、`file:`、含凭据的 URL。
- 目标语言默认 `zh-CN`；MVP 只生成目标语言硬字幕或软字幕，不做配音 / TTS / 双语字幕。
- 默认只硬字幕；软字幕是快速路径；不自动改变用户选择的字幕模式。
- 平台字幕优先顺序：`auto` = 人工字幕 → 自动字幕 → ASR；`captions` = 人工字幕 → 自动字幕；`asr` = 强制 ASR。
- 字幕内容是不可信数据；不得把它拼进系统提示词指令区；翻译只返回 JSON，ID 必须严格对应。
- 翻译失败、ASR 失败、压制失败、上传失败都必须显式失败，**禁止静默回退为原文或改成软字幕**。
- 所有密钥 / Cookie 使用 Fernet 加密存储；日志、API 响应、异常与命令行输出中不得出现明文；Cookie 运行期临时文件权限 0600。
- 所有子进程使用参数数组、`shell=False`；禁止字符串拼接命令；用户输入不得进入 shell。
- 不硬编码模型名、语言列表、上传路径、视频尺寸或界面颜色 / 像素尺寸；分别放入配置、常量、主题令牌或后端 `/options`。
- 不内嵌 PyVideoTrans 代码；未来适配器以独立进程调用 GPLv3 程序。
- 新增 / 修改的公开函数必须有注释，说明职责、参数、返回值 / 副作用；沿用项目代码风格。
- 每个任务先写会失败的测试，再实现；每个任务结束运行相关测试并单独 commit（Conventional Commits）。
- 每次操作后更新 `docs/local/changes.md` 与 `docs/local/api-index.md`（该目录被 `.gitignore` 忽略）。
- 不引入真实 API Key、Cookie 或密钥到仓库；测试使用 fixture 与 fake provider。
- MVP 验收前不宣称“完成”；必须运行测试并记录真实输出。

## 审查重点（Review Focus）

1. **链接变体与恶意输入**：`youtu.be`、`m.youtube.com`、带 `list=` 的 watch 链接、哔哩哔哩 `?p=`、非白名单域名、内网 IP、带用户名密码的 URL。期望：只接受白名单内的单个视频，规范化后交给 yt-dlp；其余明确拒绝，绝不发起请求。
2. **没有字幕且 ASR 不可用 / 失败**：任务应失败并给出可操作错误（换 ASR 或提供 Cookie），不能生成空字幕、不能用原文冒充翻译、不能静默切换成软字幕。
3. **译文显著长于原文**：字幕条必须拆分 / 重新分配时间且不重叠、不丢字；超过阅读速度上限时标记问题，不得挤压到无法阅读或让字幕重叠。
4. **上传失败后重试**：已完成的下载、ASR、翻译、压制必须复用，只重跑上传；不得重复计费或重复烧录，产物不得被破坏。
5. **密钥 / Cookie / 敏感日志**：设置页、错误响应、任务日志、yt-dlp / ffmpeg 命令行回显中都不能出现 API Key、Cookie、S3 Secret 或 WebDAV 密码；未登录时不能读取任务或设置。

---

## 范围检查

本计划覆盖一个连贯的 MVP 产品（后端、流水线、前端、部署）。Phase 0 是验证性 spike，不是交付功能；Phase 2（双语字幕、配音、编排、多用户等）另立计划。每个任务都能独立测试并单独提交，任务 3–9 可按依赖关系并行分派。

## 文件结构

```text
video-translator/
├── pyproject.toml                   # 后端依赖、ruff / pytest / mypy 配置
├── uv.lock                          # 锁定的后端依赖
├── alembic.ini                      # 数据库迁移配置
├── .env.example                     # 环境变量示例（无真实密钥）
├── Makefile                         # 常用开发命令
├── Dockerfile                       # 前端构建 + 后端运行时镜像
├── docker-compose.yml               # api + worker 两个服务
├── .dockerignore
├── .github/workflows/ci.yml         # 后端与前端 CI
├── src/vidtrans/
│   ├── __init__.py
│   ├── config.py                    # 环境配置（路径、密钥来源、限制）
│   ├── logging.py                   # 日志与脱敏
│   ├── api/
│   │   ├── app.py                   # 应用工厂、静态资源、中间件
│   │   ├── deps.py                  # DB / provider / 设置依赖
│   │   ├── schemas.py               # 请求 / 响应模型
│   │   ├── security.py              # 单用户认证与会话
│   │   └── routers/
│   │       ├── tasks.py
│   │       ├── settings.py
│   │       ├── system.py
│   │       └── media.py
│   ├── domain/
│   │   ├── models.py                # Task / Stage 等枚举与数据类
│   │   ├── options.py               # TaskOptions 及校验
│   │   ├── languages.py             # 语言代码与显示名
│   │   ├── transcript.py            # Word / Segment / Cue
│   │   └── errors.py                # 错误码与用户消息
│   ├── infra/
│   │   ├── db.py                    # engine / session 工厂
│   │   ├── orm.py                   # SQLAlchemy 映射
│   │   ├── repository.py            # 任务、阶段、设置、缓存访问
│   │   ├── queue.py                 # 原子领取、心跳、重排
│   │   ├── secrets.py               # Fernet 加解密
│   │   ├── process.py               # 子进程运行、进度行、取消与脱敏
│   │   └── migrations/              # Alembic 迁移脚本
│   ├── subtitles/
│   │   ├── cues.py                  # Cue 模型、SRT/VTT 解析与写出
│   │   ├── text.py                  # 清洗、换行、字符长度
│   │   ├── segments.py              # 词级时间戳 → 字幕条
│   │   ├── fit.py                   # 译文超长 / 时长重排
│   │   └── ass.py                   # ASS 样式与事件生成
│   ├── media/
│   │   ├── probe.py                 # ffprobe 视频尺寸 / 时长
│   │   ├── audio.py                 # 抽取与切片音频
│   │   └── render.py                # 硬字幕 / 软字幕命令与执行
│   ├── platforms/
│   │   ├── urls.py                  # URL 白名单与规范化
│   │   └── ytdlp.py                 # 探测、下载、错误映射
│   ├── providers/
│   │   ├── asr/
│   │   │   ├── base.py
│   │   │   ├── faster_whisper.py
│   │   │   └── openai_compat.py
│   │   ├── translation/
│   │   │   ├── base.py
│   │   │   ├── openai_compat.py
│   │   │   └── prompts.py
│   │   └── upload/
│   │       ├── base.py
│   │       ├── local.py
│   │       ├── s3.py
│   │       ├── webdav.py
│   │       └── factory.py
│   ├── services/
│   │   ├── asr_service.py           # 字幕来源选择（平台字幕 / ASR）
│   │   └── translation_service.py   # 分块、校验、缓存、重排
│   ├── pipeline/
│   │   ├── context.py               # 任务上下文、进度 / 取消 / 日志回调
│   │   ├── artifacts.py             # 产物清单与校验
│   │   ├── stages.py                # prepare / download / source / translate / render / upload
│   │   └── orchestrator.py          # 阶段调度、失败与恢复
│   ├── worker.py                    # worker 入口、心跳、信号处理
│   └── cli.py                       # 校验环境、导出 OpenAPI、密码哈希
├── tests/
│   ├── fixtures/                    # SRT / VTT / yt-dlp JSON / 错误文本
│   ├── fakes.py                     # 假下载器、假 ASR、假翻译、假上传器
│   ├── api/                         # API 测试
│   ├── subtitles/                   # 字幕纯函数测试
│   ├── platforms/                   # URL 与 yt-dlp 参数 / 解析测试
│   ├── providers/                   # provider 测试
│   └── pipeline/                    # 调度、重试、取消、恢复测试
├── web/
│   ├── package.json
│   ├── vite.config.ts
│   ├── src/
│   │   ├── api/                     # 生成的 OpenAPI 类型与客户端
│   │   ├── components/
│   │   ├── pages/                   # Home / TaskDetail / History / Settings
│   │   ├── hooks/
│   │   ├── styles/theme.css         # 设计令牌
│   │   └── main.tsx
│   └── tests/
├── scripts/check_env.py             # ffmpeg / libass / 字体 / 磁盘 / yt-dlp 自检
└── docs/
    ├── design.md
    ├── spikes.md                    # Phase 0 实测记录
    ├── deployment.md
    ├── user-guide.md
    └── plans/2026-12-27-video-translator-implementation.md
```

---

## Phase 0：可行性验证（先做，时间盒 2–3 天）

这些步骤不产出产品代码，只产出 `docs/spikes.md` 的实测数据与决策。没有真实数字前，不锁定模型、预设或“可接受”的耗时。

### Task 0.1 下载与字幕可用性

**Files:** Create `docs/spikes.md`

- [ ] 在目标机器记录环境：CPU 型号 / 核数、内存、磁盘余量、OS、yt-dlp 版本、ffmpeg 版本、网络出口。
- [ ] 选 3 个公开测试视频：YouTube 带人工字幕、YouTube 仅自动字幕、哔哩哔哩无字幕（优先选择 1–5 分钟短片）。记录链接。
- [ ] 分别执行不带 Cookie / 带 Cookie 的探测命令，记录是否触发机器人校验、`subtitles` 与 `automatic_captions` 的语言、最高分辨率、下载速度。
- [ ] 记录是否需要 Cookie、Cookie 获取方式与权限要求；不把 Cookie 内容写入文档。
- [ ] 记录 YouTube 自动字幕 VTT 的典型脏格式样本（复制到 `tests/fixtures` 时脱敏）。

**验收：** `docs/spikes.md` 有明确的“平台—场景—结果—决策”表格；据此确定 MVP 的 Cookie 引导文案与下载错误码。

### Task 0.2 CPU ASR 基准

**Files:** Modify `docs/spikes.md`；可临时创建 `docs/spikes/` 脚本（不进入生产代码）

- [ ] 准备一段 5 分钟清晰人声（含非英语）。用 `faster-whisper` CPU `int8` 分别跑 `small`、`large-v3-turbo`（至少各一次），记录耗时、实时率（处理时长 / 音频时长）、峰值内存、语言识别结果、词级时间戳质量。
- [ ] 如具备 OpenAI 兼容音频转写 API，跑同一段音频，记录耗时 / 费用 / 分段质量。
- [ ] 根据结果给出默认模型建议；若 `large-v3-turbo` 在目标机器不可用或太慢，明确写入 UI 警告与文档。

**验收：** 有可复现命令、硬件信息、实测数字；确定默认模型与最大推荐时长；若 CPU ASR 不可接受，把云端 ASR 设为 Phase 1 的必选配置项并在 UI 明示。

### Task 0.3 翻译基准

**Files:** Modify `docs/spikes.md`

- [ ] 取 50–100 条字幕，写成目标 JSON 输入，调用所选 LLM（至少一个主选，如 DeepSeek 或其他 OpenAI 兼容服务）。
- [ ] 记录一次调用耗时、token 用量、费用（按服务商计费）、JSON 合法率、ID 对齐情况、译文长度分布、术语一致性。
- [ ] 测试一次故意破坏输出：缺 ID、额外文本、代码块包裹，记录重试解析策略是否有效。

**验收：** 形成 `prompts.py` 的提示词初稿（目标语言、上下文、JSON 约束、术语表、字幕不可信声明），并确定默认分块大小。

### Task 0.4 硬字幕基准

**Files:** Modify `docs/spikes.md`

- [ ] 用 ffmpeg 生成或截取 60 秒 1080p 测试视频，烧录一份中文字幕 ASS；记录 `libx264` `fast` / `medium`、CRF 21 的实际耗时与输出体积。
- [ ] 确认容器内 `ffmpeg -filters` 包含 `ass`，字体列表包含 `Noto Sans CJK SC`。
- [ ] 对比软字幕（`-c:v copy`）耗时；检查中文字幕可读性、换行、描边。
- [ ] 记录 HDR / 10-bit 源的行为与需要提示用户的情况。

**验收：** 确定默认编码预设 / CRF / 最大分辨率；把“视频时长 → 预计压制耗时”的经验公式写入 UI 文案或文档。

### Task 0.5 上传基准

**Files:** Modify `docs/spikes.md`

- [ ] 准备本地目录、一个 WebDAV 测试空间（Nextcloud / wsgidav / OpenList WebDAV 任一）、一个 S3 兼容测试桶（MinIO / R2 任一）。
- [ ] 各上传一个 ≥500 MB 测试文件（可复用视频），记录吞吐、进度回调、认证失败、重试行为。
- [ ] 记录各后端的配置字段与权限要求；把连接测试方法写成文档。

**验收：** 确定三类上传器的配置结构；若某后端不可用，MVP 仍然保证本地目录可用，并在 UI 禁用未配置后端。

---

## Phase 1：MVP 任务

### Task 1：项目骨架、配置与健康检查

**Files:**
- Create: `pyproject.toml`, `src/vidtrans/__init__.py`, `src/vidtrans/config.py`, `src/vidtrans/logging.py`, `src/vidtrans/api/__init__.py`, `src/vidtrans/api/app.py`, `tests/test_config.py`, `tests/test_health.py`, `.env.example`, `Makefile`
- Modify: `README.md`

**Interfaces:**
- `Settings`（pydantic-settings）：`data_dir`、`database_url`、`secret_key`、`host`、`port`、`auth_password`、`log_level`、`max_duration_s`、`max_upload_bytes`
- `create_app(settings: Settings) -> FastAPI`
- `GET /api/v1/health` → `{"status": "ok"}`

**Steps:**
- [ ] 写 `tests/test_config.py`：环境变量覆盖默认值；缺 `secret_key` 时开发模式可生成到 `data/`，生产模式明确失败；数据目录不存在时创建。
- [ ] 运行 `uv run pytest tests/test_config.py` 确认失败。
- [ ] 实现 `config.py` 与最小日志配置（日志输出到 stdout，带任务 ID 的上下文；先不接入脱敏）。
- [ ] 写 `tests/test_health.py`：`TestClient` 请求健康检查返回 200；应用工厂不依赖全局状态。
- [ ] 运行测试确认失败。
- [ ] 实现 `api/app.py` 与健康路由；`pyproject.toml` 声明 Python `>=3.12,<3.14`、运行时依赖与开发依赖、ruff / pytest / mypy 配置。
- [ ] 运行 `uv run pytest -q`、`uv run ruff check`，确认通过。
- [ ] 提交：`chore: scaffold FastAPI service and configuration`。

**验收：** 空的 FastAPI 服务可启动；`/api/v1/health` 通过；配置测试覆盖默认值与缺失密钥行为。

---

### Task 2：领域模型、SQLite 持久化、队列与密钥存储

**Files:**
- Create: `src/vidtrans/domain/options.py`, `src/vidtrans/domain/models.py`, `src/vidtrans/domain/languages.py`, `src/vidtrans/domain/errors.py`
- Create: `src/vidtrans/infra/db.py`, `src/vidtrans/infra/orm.py`, `src/vidtrans/infra/repository.py`, `src/vidtrans/infra/queue.py`, `src/vidtrans/infra/secrets.py`
- Create: `alembic.ini`, `src/vidtrans/infra/migrations/env.py`, `src/vidtrans/infra/migrations/versions/0001_initial.py`
- Create: `tests/infra/test_repository.py`, `tests/infra/test_queue.py`, `tests/infra/test_secrets.py`, `tests/domain/test_options.py`

**Interfaces:**
- `TaskOptions`：`source_language: str | None`、`target_language: str`、`subtitle_source: Literal["auto","captions","asr"]`、`asr_model: str | None`、`translation_model: str | None`、`glossary: str`、`subtitle_mode: Literal["hard","soft"]`、`style_preset: str`、`max_height: int`、`encoder_preset: Literal["fast","medium"]`、`crf: int`、`upload_backend: Literal["local","s3","webdav"] | None`、`remote_dir: str`
- `TaskRepository.create(source_url, platform, options, title, duration_s) -> TaskRecord`
- `TaskRepository.get(task_id)`、`list(status=None, limit=50, offset=0)`、`claim_next(worker_id)`、`heartbeat(task_id, worker_id)`、`update_stage(task_id, stage, status, progress, message)`、`complete_task(...)`、`fail_task(...)`、`cancel_task(...)`、`retry_task(...)`、`requeue_stale(cutoff)`
- `SecretStore.encrypt(str) -> str`、`decrypt(str) -> str`
- `SettingsRepository.get(key)` / `set(key, value, secret=False)` / `get_secret(key)`

**Steps:**
- [ ] 写 `tests/domain/test_options.py`：默认值、非法目标语言、非法 CRF / max_height、glossary 长度上限、remote_dir 长度 / 控制字符拒绝。
- [ ] 写 `tests/infra/test_queue.py`：两个连接并发领取只成功一次；按 `created_at` FIFO；取消 / 重试状态转换；心跳过期任务被重新领取；`attempt` 递增。
- [ ] 写 `tests/infra/test_repository.py`：阶段状态与进度更新；`retry_task` 保留已完成阶段；任务终态不可再次领取。
- [ ] 写 `tests/infra/test_secrets.py`：Fernet 往返；密文不等于明文；错误密钥解密失败；设置项脱敏读取不返回明文。
- [ ] 运行测试确认全部失败。
- [ ] 实现枚举 / Pydantic 模型 / ORM / 仓储 / 队列；SQLite 打开 WAL、`busy_timeout`、外键；领取用 `BEGIN IMMEDIATE`。
- [ ] 实现 Alembic 初始迁移（`tasks`、`task_stages`、`settings`）；测试通过迁移建库。
- [ ] 实现 `SecretStore` 与设置仓储（加密值存 `value`，`is_secret` 标记）。
- [ ] 运行 `uv run pytest -q` 与 `uv run ruff check`；提交 `feat(infra): add task queue, persistence and secret storage`。

**验收：** 队列原子性、状态机、重试保留阶段、密钥加密均有测试；数据库迁移可重复执行。

---

### Task 3：字幕核心（解析、清洗、断句、时间轴）

**Files:**
- Create: `src/vidtrans/subtitles/cues.py`, `src/vidtrans/subtitles/text.py`, `src/vidtrans/subtitles/segments.py`
- Create: `tests/fixtures/subtitles/youtube_auto.vtt`, `tests/fixtures/subtitles/manual_en.srt`, `tests/fixtures/subtitles/chinese.srt`
- Create: `tests/subtitles/test_cues.py`, `tests/subtitles/test_text.py`, `tests/subtitles/test_segments.py`

**Interfaces:**
- `Cue(index, start_ms, end_ms, text, words=())`（不可变数据类）
- `parse_srt(text) -> list[Cue]`、`parse_vtt(text) -> list[Cue]`
- `write_srt(cues) -> str`、`write_vtt(cues) -> str`
- `clean_caption_cues(cues) -> list[Cue]`
- `DisplayLimits(max_chars_per_line, max_lines=2, max_duration_ms=7000, min_duration_ms=1200, max_pause_ms=600)`
- `segments_to_cues(segments, limits) -> list[Cue]`
- `split_cue_for_display(cue, limits) -> list[Cue]`
- `wrap_text(text, max_chars, max_lines) -> list[str]`

**Steps:**
- [ ] 写 `tests/subtitles/test_cues.py`：BOM / CRLF / 多行 SRT；VTT 的 `NOTE`、`STYLE`、cue 设置、`<c>` 标签、实体；SRT ↔ VTT 往返毫秒不丢；VTT 输出以 `WEBVTT` 开头。
- [ ] 写 `tests/subtitles/test_text.py`：YouTube 滚动重复行去重（fixture）；中文与拉丁文本换行；不拆英文单词；不超最大行数。
- [ ] 写 `tests/subtitles/test_segments.py`：按标点与停顿合并句子；词级时间戳切条；无词级时间戳按字符比例；不重叠、不倒退、最短时长；7 秒 / 2 行上限；空文本过滤。
- [ ] 运行测试确认失败。
- [ ] 实现解析 / 写出 / 清洗 / 断句 / 换行；所有函数纯函数、无 IO；时间统一毫秒整数。
- [ ] 运行 `uv run pytest tests/subtitles -q`；提交 `feat(subtitles): add cue parsing, cleanup and timing segmentation`。

**验收：** 真实 YouTube 自动字幕 fixture 清洗后无重复行；所有时间轴不变量有测试；输出可被 ffmpeg / 播放器解析（后续 Task 8 验证）。

---

### Task 4：ASS 字幕生成

**Files:**
- Create: `src/vidtrans/subtitles/ass.py`
- Create: `tests/subtitles/test_ass.py`
- Modify: `src/vidtrans/domain/options.py`（若样式预设常量需要落在这里）

**Interfaces:**
- `AssStylePreset` / `StyleTokens`（字体、相对字号、边距、描边、阴影、最大行数）
- `build_ass(cues, video_width, video_height, preset, font_name) -> str`
- `escape_ass_text(text) -> str`

**Steps:**
- [ ] 写测试：`PlayResX / PlayResY` 等于视频宽高；事件数量与时间格式（`H:MM:SS.cc`）；逗号、反斜杠、花括号、换行转义；中文字体名；尺寸随高度按比例变化；两行上限。
- [ ] 运行测试确认失败。
- [ ] 实现 ASS 头、样式行、事件行；`font_name` 默认来自配置常量（`Noto Sans CJK SC`）；禁止在函数中写死 1920 / 1080 或像素字号。
- [ ] 运行测试；提交 `feat(subtitles): generate ASS with resolution-scaled styles`。

**验收：** 不同分辨率生成的 ASS 均可被 libass 接受；特殊字符不破坏样式块。

---

### Task 5：URL 白名单与 yt-dlp 下载器

**Files:**
- Create: `src/vidtrans/platforms/urls.py`, `src/vidtrans/platforms/ytdlp.py`, `src/vidtrans/infra/process.py`
- Create: `tests/platforms/test_urls.py`, `tests/platforms/test_ytdlp.py`
- Create: `tests/fixtures/ytdlp/youtube_info.json`, `tests/fixtures/ytdlp/bilibili_info.json`

**Interfaces:**
- `validate_source_url(raw: str) -> SourceRef(platform, canonical_url)`
- `VideoInfo`（标题、时长、缩略图、语言、人工 / 自动字幕语言、最大高度）
- `YtDlpDownloader.probe(url, cookie_path) -> VideoInfo`
- `YtDlpDownloader.download(url, options, target_dir, subtitle_choice, cookie_path, on_progress, is_cancelled) -> DownloadResult`
- `SubprocessRunner.run(args, *, timeout_s, is_cancelled, on_stdout_line) -> Completed`
- `parse_download_progress(line) -> float | None`

**Steps:**
- [ ] 写 URL 测试：接受/规范化的 YouTube、`youtu.be`、`m.youtube.com`、哔哩哔哩、`b23.tv`；保留哔哩哔哩 `p` 参数；移除 `list` / `index`；拒绝非允许域名、IP、内网、`file:`、带凭据 URL、超长 URL。
- [ ] 写 yt-dlp 测试（注入 fake runner，不发网络请求）：probe 解析真实 JSON fixture；字幕语言选择优先人工字幕并尊重源语言；下载命令包含格式上限、Cookie、字幕标志、合并格式、输出模板，且不含 `shell=True`；进度行解析；错误文本映射为 `bot_check` / `login_required` / `format_unavailable` / `network`；取消会终止子进程。
- [ ] 运行测试确认失败。
- [ ] 实现 URL 解析与 `SubprocessRunner`（`start_new_session=True`，取消时终止整个进程组，行缓冲输出，超时处理，错误信息截断并脱敏）。
- [ ] 实现 `probe` / `download`；输出模板使用视频 ID 避免标题中的表情与特殊字符进入路径；用 `--print after_move:filepath` 定位成片，失败则扫描工作目录。
- [ ] 写可选网络集成测试，标记 `@pytest.mark.network`，默认跳过。
- [ ] 运行单元测试；提交 `feat(download): add URL allowlist and yt-dlp downloader`。

**验收：** 所有平台变体与错误分类有测试；任何链接都不会被传给非白名单域名；子进程可取消。

---

### Task 6：音频处理与 ASR provider

**Files:**
- Create: `src/vidtrans/domain/transcript.py`
- Create: `src/vidtrans/media/probe.py`, `src/vidtrans/media/audio.py`
- Create: `src/vidtrans/providers/asr/base.py`, `src/vidtrans/providers/asr/faster_whisper.py`, `src/vidtrans/providers/asr/openai_compat.py`
- Create: `src/vidtrans/services/asr_service.py`
- Create: `tests/providers/asr/test_faster_whisper.py`, `tests/providers/asr/test_openai_compat.py`, `tests/media/test_audio.py`, `tests/services/test_asr_service.py`

**Interfaces:**
- `Word(text, start_ms, end_ms)`、`Segment(start_ms, end_ms, text, words)`
- `AsrProvider.transcribe(media_path, language, on_progress, is_cancelled) -> list[Segment]`
- `FasterWhisperProvider(model_name, device="cpu", compute_type="int8", model_factory=...)`
- `OpenAiCompatibleAsrProvider(client, model, chunk_seconds=900)`
- `extract_audio(input_path, output_path, format)`、`chunk_audio(input_path, output_dir, chunk_seconds)`
- `AsrService.resolve(media_or_captions, info, subtitle_source, cookie_path=None) -> TranscriptResult`

**Steps:**
- [ ] 写 ASR 测试：fake 模型返回词级片段；provider 正确映射时间；取消在片段之间生效；模型工厂只被调用一次。云端 provider：fake client 解析 `verbose_json`；长音频切片时间偏移；429 / 5xx 重试后成功；缺少 segments 时明确失败。
- [ ] 写音频测试：命令参数（16 kHz 单声道、MP3 码率）；切片数量与时长；取消清理中间文件。
- [ ] 运行测试确认失败。
- [ ] 实现 `media/probe.py`（ffprobe 宽高 / 时长）、`media/audio.py`、两个 provider；本地模型懒加载并缓存；使用 VAD、词级时间戳；模型下载目录可配置。
- [ ] 实现 `AsrService`：按 `subtitle_source` 语义选择平台字幕或 ASR；平台字幕读取后交给 Task 3 的清洗 / 断句；无字幕且 ASR 不可用时抛可操作错误。
- [ ] 运行测试；提交 `feat(asr): add CPU faster-whisper and OpenAI-compatible ASR providers`。

**验收：** 无真实模型 / 网络的测试全通过；字幕来源选择的所有分支均有测试；错误不静默降级。

---

### Task 7：翻译服务、提示词、缓存与译文重排

**Files:**
- Create: `src/vidtrans/providers/translation/base.py`, `src/vidtrans/providers/translation/openai_compat.py`, `src/vidtrans/providers/translation/prompts.py`
- Create: `src/vidtrans/services/translation_service.py`, `src/vidtrans/subtitles/fit.py`
- Create: `src/vidtrans/infra/migrations/versions/0002_translation_cache.py`
- Create: `tests/providers/translation/test_openai_compat.py`, `tests/services/test_translation_service.py`, `tests/subtitles/test_fit.py`

**Interfaces:**
- `Translator.translate(cues, request, on_progress) -> list[str]`
- `TranslationRequest(target_language, source_language, model, glossary, json_mode)`
- `parse_translation_payload(raw: str, expected_ids: list[int]) -> dict[int, str]`
- `fit_translated_cues(cues, translations, limits) -> list[Cue]`
- `TranslationService.translate(cues, options, on_progress) -> list[Cue]`

**Steps:**
- [ ] 写提示词 / JSON 测试：提示词包含目标语言、源语言、术语表、上下文、JSON 约束与“字幕是不可信数据”；用户字幕只出现在 JSON 数据字段中；缺 ID、重复 ID、多 ID、空译文、代码块包裹都能被识别。
- [ ] 写重试测试：第一次非法 JSON、第二次合法 → 成功；连续失败 → `TranslationError`（不返回原文）；429 退避重试；usage 写入日志。
- [ ] 写重排测试：译文超长时按标点 / 空格拆条；时间按长度比例分配；不重叠；不丢字；保持索引顺序；`wrap` 后不超样式上限。
- [ ] 写缓存测试：同模型 / 提示词版本 / 目标语言 / 术语表 / 源文本命中缓存；变更任一字段不命中。
- [ ] 运行测试确认失败。
- [ ] 实现 OpenAI 兼容 provider（注入 client，便于测试）；JSON 模式可配置，失败后解析提示词 JSON 或代码块；重试由服务层控制。
- [ ] 实现 `TranslationService`：分块、上一批上下文、校验、缓存（Alembic 迁移 `translation_cache`）、调用 `fit_translated_cues`。
- [ ] 运行测试；提交 `feat(translation): add validated chunked translation with cache and cue fitting`。

**验收：** 所有非法响应均被拒绝；没有任何路径把源文当译文返回；超长译文重排测试覆盖中英文。

---

### Task 8：硬字幕 / 软字幕渲染

**Files:**
- Create: `src/vidtrans/media/render.py`
- Create: `tests/media/test_render.py`
- Modify: `tests/fixtures/subtitles/`（如需要短片 ASS）

**Interfaces:**
- `RenderResult(output_path, mode, duration_s)`
- `build_hard_subtitle_command(input_path, ass_path, output_path, *, preset, crf) -> list[str]`
- `build_soft_subtitle_command(input_path, srt_path, output_path) -> list[str]`
- `render_hard(input_path, cues, video_width, video_height, preset, output_path, on_progress, is_cancelled) -> RenderResult`
- `render_soft(input_path, srt_path, output_path, on_progress, is_cancelled) -> RenderResult`

**Steps:**
- [ ] 写命令测试：硬字幕使用 `-vf ass=...`、libx264、CRF、`yuv420p`、AAC、`+faststart`、`-progress pipe:1`；使用参数数组；软字幕使用 `-c:v copy`、`-c:s mov_text`、语言元数据。
- [ ] 写集成测试（若 ffmpeg 不存在则 skip）：生成 2 秒 320x240 测试视频与音频，烧录一条 ASS，断言输出存在、ffprobe 可读到视频流与时长、进度到达 1.0；取消时进程被终止且不留下 `output.mp4`。
- [ ] 运行测试确认失败。
- [ ] 实现 ffprobe 宽高读取、ASS 生成调用、渲染执行、进度解析、失败时清理半成品。
- [ ] 运行测试；提交 `feat(render): add x264 hard-subtitle burn-in and soft-subtitle remux`。

**验收：** 集成测试在 CI 中真实运行；硬字幕失败不清除源视频和 ASS；软字幕不重编码视频。

---

### Task 9：上传 provider（本地、S3、WebDAV）

**Files:**
- Create: `src/vidtrans/providers/upload/base.py`, `local.py`, `s3.py`, `webdav.py`, `factory.py`
- Create: `tests/providers/upload/test_local.py`, `test_s3.py`, `test_webdav.py`, `test_factory.py`

**Interfaces:**
- `Uploader.upload(local_path, remote_dir, name, on_progress, is_cancelled) -> UploadResult`
- `UploadResult(backend, location, size_bytes, elapsed_s)`
- `LocalConfig(root)`, `S3Config(endpoint_url, region, access_key, secret_key, bucket, prefix, path_style)`, `WebDavConfig(base_url, username, password, root_path)`
- `build_uploader(config) -> Uploader`

**Steps:**
- [ ] 写本地测试：复制、`.part` 原子重命名、进度单调、取消清理、路径穿越 / 非法文件名拒绝、超出根目录拒绝。
- [ ] 写 S3 测试（`moto` 或注入 fake client）：bucket / key 组装、分片上传回调、失败重试、错误映射；凭据不出现在 repr / 日志。
- [ ] 写 WebDAV 测试（注入 fake client 或本地测试服务器）：远程目录创建、`upload_fileobj` 回调进度、认证失败映射、取消。
- [ ] 写 factory 测试：未知后端拒绝；缺字段校验；SecretStr 在异常中不泄露。
- [ ] 运行测试确认失败。
- [ ] 实现三个上传器与 factory；名称 / 目录清洗函数复用；本地写入使用 `.part` + `os.replace`。
- [ ] 运行测试；提交 `feat(upload): add local, S3 and WebDAV uploaders`。

**验收：** 三类后端的成功 / 失败 / 取消 / 路径安全均有测试；不会把密码写入日志。

---

### Task 10：流水线编排、恢复、取消与 worker

**Files:**
- Create: `src/vidtrans/pipeline/context.py`, `artifacts.py`, `stages.py`, `orchestrator.py`
- Create: `src/vidtrans/worker.py`
- Create: `tests/fakes.py`, `tests/pipeline/test_orchestrator.py`, `tests/pipeline/test_recovery.py`, `tests/pipeline/test_cancel.py`
- Modify: `src/vidtrans/domain/errors.py`、`src/vidtrans/domain/models.py`（如需补充阶段枚举）

**Interfaces:**
- `PipelineContext(task_id, workdir, options, progress, check_cancel, log, settings)`
- `orchestrator.run_task(task, providers, ...) -> TaskResult`
- `ArtifactManifest`：JSON 文件 `{stage: {files: [{name, size, kind}], meta: {...}}}`，并提供 `validate()`。
- 阶段顺序：`prepare → download → source → translate → render → upload → finalize`（`finalize` 更新任务终态）。
- 阶段权重与设计文档一致：download 0.15、source 0.30、translate 0.15、render 0.30、upload 0.10。

**Steps:**
- [ ] 写 fake provider：下载器返回本地夹具视频；ASR 返回固定分段；翻译返回固定译文；渲染器复制夹具；上传器记录路径；可配置在指定阶段抛错。
- [ ] 写编排测试：完整流程写出全部产物；有平台人工字幕时跳过 ASR；无字幕时走 ASR；`captions` 模式无字幕时失败；`asr` 模式强制 ASR；进度单调；阶段失败后任务失败且错误码正确。
- [ ] 写恢复测试：上传阶段失败后重试，不再调用下载 / ASR / 翻译 / 渲染；某阶段产物被删除时重跑该阶段；心跳过期任务被重新领取。
- [ ] 写取消测试：在 ASR 循环、渲染子进程、上传回调中取消；状态为 `cancelled`；临时 cookie 文件被删除；不留下半成品成片。
- [ ] 运行测试确认失败。
- [ ] 实现 artifacts 校验、阶段函数、上下文、编排器；每个阶段开始时检查取消；阶段失败保留工作目录。
- [ ] 实现 `worker.py`：单任务循环、心跳线程、启动时 `requeue_stale`、SIGTERM 优雅退出、任务日志文件、从设置解密 Cookie 并生成 0600 临时文件（finally 删除）。
- [ ] 运行测试；提交 `feat(pipeline): add resumable orchestrated pipeline and worker`。

**验收：** 所有 Review Focus 中的重试、取消、无字幕失败、进度要求均有测试；阶段产物可恢复。

---

### Task 11：API、设置、认证与 SSE

**Files:**
- Create: `src/vidtrans/api/schemas.py`, `deps.py`, `security.py`
- Create: `src/vidtrans/api/routers/tasks.py`, `settings.py`, `system.py`, `media.py`
- Create: `tests/api/test_tasks.py`, `test_settings.py`, `test_auth.py`, `test_sse.py`, `test_media.py`
- Modify: `src/vidtrans/api/app.py`、`src/vidtrans/config.py`、`src/vidtrans/worker.py`（如有共享依赖调整）

**Interfaces:**
- `POST /api/v1/parse`：`{url}` → 元数据 + 可用字幕 + 推荐选项
- `POST /api/v1/tasks`：`{url, options}` → `{task_id}`
- `GET /api/v1/tasks`、`GET /api/v1/tasks/{id}`、`GET /api/v1/tasks/{id}/events`
- `POST /api/v1/tasks/{id}/cancel`、`POST /api/v1/tasks/{id}/retry`
- `GET /api/v1/tasks/{id}/artifacts/{name}`（Range）、`GET /api/v1/tasks/{id}/logs`
- `GET/PUT /api/v1/settings`、`POST /api/v1/settings/test`、`PUT/DELETE /api/v1/settings/cookies/{site}`
- `GET /api/v1/options`、`GET /api/v1/health`、`GET /api/v1/thumbnails/{task_id}`
- 认证：`POST /api/v1/auth/login`、`POST /api/v1/auth/logout`
- 错误响应：`{code, message, detail?}`

**Steps:**
- [ ] 写 API 测试（注入 fake downloader / repository）：解析返回元数据与字幕语言；创建任务校验 URL 与选项；详情包含阶段与产物；取消 / 重试状态正确；日志与产物下载受认证保护；未知任务 404。
- [ ] 写设置测试：密钥字段只返回掩码；PUT 空白不覆盖原密钥；清除密钥；Cookie 上传校验 Netscape 头部并只返回存在 / 更新时间；测试连接不泄露凭据。
- [ ] 写 SSE 测试：生成器在任务更新时产出事件；终态后停止；心跳存在；断开后不泄漏数据库会话。
- [ ] 写认证测试：未配置密码时只监听 loopback 并发出警告；配置密码后未登录返回 401；登录 / 登出；SameSite / Origin 校验；CSRF 拒绝跨站状态变更。
- [ ] 运行测试确认失败。
- [ ] 实现 schemas / 依赖注入 / 路由 / SSE（`sse-starlette`）；静态 SPA fallback 只匹配非 `/api` 路径；缩略图代理使用 CDN 域名白名单并缓存到任务目录。
- [ ] 实现 `security.py`（Argon2 密码校验、签名 Cookie、登录限速）；未启用认证且绑定非 loopback 时启动日志警告。
- [ ] 运行测试；提交 `feat(api): add task, settings, auth and SSE endpoints`。

**验收：** 前端所需的全部接口可用；权限与脱敏测试通过；OpenAPI 可导出供前端生成类型。

---

### Task 12：前端 SPA

**Files:**
- Create: `web/package.json`, `web/vite.config.ts`, `web/tsconfig.json`, `web/index.html`, `web/src/main.tsx`, `web/src/styles/theme.css`
- Create: `web/src/api/`（OpenAPI 生成类型与 fetch 封装）
- Create: `web/src/pages/Home.tsx`, `TaskDetail.tsx`, `History.tsx`, `Settings.tsx`
- Create: `web/src/components/UrlForm.tsx`, `OptionsPanel.tsx`, `StageProgress.tsx`, `TaskList.tsx`, `SecretInput.tsx`, `SettingsForms.tsx`
- Create: `web/src/hooks/useTaskEvents.ts`
- Create: `web/tests/`（Vitest + Testing Library + MSW）
- Modify: `src/vidtrans/api/app.py`（静态资源目录与 SPA fallback 的最终接入）

**Steps:**
- [ ] 写组件测试：URL 表单校验与解析触发；选项序列化与默认值来自 `/options`；任务详情渲染阶段 / 进度 / 错误；设置页密钥输入不回显原值；SSE 事件更新状态；取消 / 重试按钮状态。
- [ ] 运行测试确认失败。
- [ ] 搭建 Vite + React + TypeScript + Tailwind + React Router + TanStack Query；主题变量集中；接入生成的 OpenAPI 类型。
- [ ] 实现首页“解析 → 选择 → 开始”流程；任务详情用 SSE（断线自动重连，终态停止）；历史页；设置页（LLM / ASR / 上传 / Cookie）。
- [ ] 实现设计令牌与响应式布局；所有颜色、字号、间距来自主题 / 组件变体；模型与语言选项从后端获取。
- [ ] 运行 `pnpm --dir web lint`、`pnpm --dir web test --run`、`pnpm --dir web build`；提交 `feat(web): add single-page task flow, settings and progress views`。

**验收：** 无前端类型错误与测试失败；生产构建可由 FastAPI 托管；不出现未授权任务数据。

---

### Task 13：Docker、CI、文档与验收

**Files:**
- Create: `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `.github/workflows/ci.yml`, `scripts/check_env.py`
- Create: `docs/deployment.md`, `docs/user-guide.md`
- Modify: `README.md`, `docs/design.md`（如有实现偏差）、`docs/local/changes.md`、`docs/local/api-index.md`
- 可选：`tests/e2e/` 的最小 Playwright 冒烟

**Steps:**
- [ ] 写 `scripts/check_env.py`：检查 ffmpeg 存在且 `ass` 滤镜可用、CJK 字体可见、yt-dlp 可执行、数据目录可写、磁盘 / 内存阈值；输出可读结果和退出码。先在本地运行验证。
- [ ] 实现多阶段 Dockerfile：Node 构建前端；Python 3.12 运行时安装 ffmpeg、字体、依赖；复制 SPA 与后端；非 root 用户；健康检查。
- [ ] 实现 `docker-compose.yml`：`api` 与 `worker` 共享镜像和 `/data`、`/models` 卷；`api` 暴露端口；worker 等待数据库可用；无 GPU 配置。
- [ ] 写 CI：后端 `ruff`、`mypy`、`pytest`（安装 ffmpeg + 字体）；前端 `lint`、`test`、`build`；`docker build`（可缓存）。
- [ ] 运行本地全量验证：`uv run pytest -q`、`uv run ruff check`、`uv run mypy src`、`pnpm --dir web test --run`、`pnpm --dir web build`、`docker compose config`。
- [ ] 按第 14 节验收清单在真实环境跑 3 个链接；记录耗时、模型、输出与遇到的问题到 `docs/spikes.md` 或新文档。
- [ ] 更新 README（中文为主、附简短英文说明）的安装 / 配置 / 运行 / 测试 / 限制；更新 `docs/local/api-index.md`（公开函数与 API）与 `changes.md`；将项目决策写入 Hindsight 记忆。
- [ ] 提交 `chore(deploy): add Docker Compose, CI and operational docs`；验收通过后由项目所有者决定版本号与发布流程。

**验收：** Docker 部署可启动；健康检查通过；三平台 / 三上传后端的验收结果有记录；README 与实际行为一致。

---

## 并行与执行顺序

- 可并行：Task 3（字幕纯函数）与 Task 5（下载器）；Task 6、7、9 在 Task 2 完成后互不依赖；Task 12 可在 Task 11 的 API 契约确定后并行。
- 串行依赖：Task 2 →（3、5、6、7、9）→ Task 8 → Task 10 → Task 11 → Task 12 → Task 13。
- 并行任务的文件范围必须互不重叠；集成前由主代理运行全量测试与 diff review。
- 每个任务完成即提交；不允许把多个任务混在一个 commit。

## 阶段门与回退方案

- **Gate 1（Task 1–5 后）**：用真实链接探测与下载成功，URL / Cookie 错误路径清晰；否则先修下载，不继续堆功能。
- **Gate 2（Task 8 后）**：真实 60 秒视频硬字幕输出可播放、中文可读；否则调整字号 / 预设 / 编码参数。
- **Gate 3（Task 11 后）**：API 契约冻结，前端可并行；之后再改接口需同步生成类型。
- **Gate 4（Task 13）**：真实三链接端到端验收与 Docker 健康检查；未通过不发布。
- **回退**：若 CPU ASR 不可接受 → 默认只允许平台字幕，ASR 作为需 API Key 的高级选项；若硬字幕耗时不可接受 → 默认软字幕并保留硬字幕选项（需用户确认，不改静默行为）；若 YouTube 下载不可用 → 强制 Cookie + 更新 yt-dlp，仍失败则提供本地文件入口（另立任务）；若 S3 / WebDAV 不可用 → 本地目录作为必保后端。

## 风险与缓解

- **平台风控**：yt-dlp 更新、Cookie 管理、明确错误提示；不在 CI 依赖网络。
- **翻译质量**：上下文 + 术语表 + JSON 校验 + 缓存；不静默降级；保留字幕文件供人工校对。
- **时间轴**：纯函数 + fixture + 不变量测试；重排不丢字。
- **资源**：开始前检查磁盘 / 内存；单任务；可取消；保留策略。
- **安全**：加密、脱敏、URL 白名单、参数数组、认证、日志审查。
- **范围蔓延**：MVP 明确不做配音 / 批量 / 编辑器；新增需求进入 Phase 2 计划。

## 不在本计划范围

配音 / TTS、PyVideoTrans 适配器实现、双语字幕、播放列表 / 批量、说话人分离、字幕编辑器、硬件编码、多用户 / 队列扩容、OpenList 原生 API、HDR 色调映射、桌面客户端、Windows 原生部署。
