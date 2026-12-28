# 运行环境管理、模型预设、日志与设置分页 实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development 逐任务实现此计划。步骤使用复选框（`- [ ]`）跟踪。

**目标：** 启动时预检运行环境；在设置页管理 yt-dlp、ffmpeg/ffprobe 与本地 ASR 模型版本；为百炼/火山/DeepSeek 预置 LLM 模型并支持自动拉取，为百炼/火山接入原生 ASR/TTS 协议；所有关键操作写入可轮转、脱敏、可下载的 JSONL 日志；设置页拆分为清晰分页。

**架构：** 新增 `vidtrans.runtime` 负责工具/模型目录、解析、下载校验与安装回滚；新增 provider preset registry 与原生 ASR/TTS adapters；日志增加 JSONL 轮转 handler、请求中间件与诊断 API；Web 设置页按分页重构并在启动门禁检查环境。

**技术栈：** Python 3.12 / FastAPI / httpx / PyInstaller / Electron / React + TypeScript + Vite。

**规格：** 本计划即设计规格；用户已确认“全量执行”（2026-12-28）。

## 全局约束

- 不破坏现有设置、密钥脱敏、provider 测试、cookies、本地 ASR、上传与主题/登录行为。
- 不硬编码路径/文案/颜色；复用现有配置、主题与组件。
- 任何密钥、Cookie、Authorization 不入日志、错误信息、下载文件。
- 所有下载走 HTTPS 白名单主机并校验 SHA-256；不执行 `shell=True`；安装必须原子替换并可回滚。
- 新函数有说明用途/参数/返回值/副作用的 docstring；每个行为改动有测试。
- 不修改已有 git tag；不自动 push / 发布，除非用户后续确认。
- 工作分支：`feat/runtime-presets-logging`。

## 关键事实（2026-12-28 调研）

- 打包版 `sys.executable -m yt_dlp` 在 PyInstaller sidecar 中不可用；用隐藏 CLI `vidtrans _ytdlp` 调用内置 Python 模块修复。
- ffmpeg-static `b6.1.1` release 同时提供 `ffmpeg-<platform>.gz` 与 `ffprobe-<platform>.gz`，可移除旧 `ffprobe-static 3.1.0`。
- yt-dlp 最新 stable `2026.12.12`；资产：`yt-dlp.exe`、`yt-dlp_linux`、`yt-dlp_macos`，`SHA2-256SUMS` 校验。
- DeepSeek 当前 LLM：`deepseek-flash` / `deepseek-v4-pro`，base `https://api.deepseek.com`，`GET /models`；语音 API 存在但无时间戳/音色受限，按用户选择仅做 LLM。
- 百炼 LLM：base `https://dashscope.aliyuncs.com/compatible-mode/v1`，模型 `qwen3.7-plus`、`qwen3.8-flash`、`qwen4-max`、`qwen3.8-max` 等；`/models` 路由存在。
- 百炼 ASR 原生：`qwen-audio-3.1-asr-flash`，`POST https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation`，Base64 Data URI，返回 `output.sentence` 的 `begin_time/end_time/text/words`（毫秒），Bearer。需要 Workspace ID。
- 百炼 TTS 原生：`qwen-audio-3.1-tts-flash`，`POST https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/services/audio/tts/SpeechSynthesizer`，非流式返回 `output.audio.url`（或 `data`），`input.voice`、`format`、`rate`、`sample_rate`；默认音色 `longanhuan_v3.1`，Bearer。需要 Workspace ID。
- 火山 LLM：base `https://ark.cn-beijing.volces.com/api/v3`，模型 `doubao-seed-2-2-turbo-261215`、`doubao-seed-2-1-pro-260915`、`doubao-seed-2-1-lite-260915`；`GET /api/v3/models`。
- 火山 ASR（本地音频可行路径）：Ark Responses API `POST https://ark.cn-beijing.volces.com/api/v3/responses`，`input_audio.audio_url` 传 `data:audio/mpeg;base64,...`，模型 `doubao-seed-2-1-lite-260915`；无时间戳，按块生成近似 VTT。Bearer。
- 火山 TTS 原生：`POST https://voice.cn-beijing.volces.com/api/v3/text-to-speech/{voice_id}/streaming`，`X-Api-Key`，JSONL 事件 `{"event":"audio","audio":"<base64>"}`，`model_id: doubao-seed-tts-3.0`，默认 MP3，`voice_settings.speed`；音色示例 `multi_female_tuanzi_v3_uranus_bigtts`（以预置表为准）。
- 火山豆包语音异步文件 ASR 需要公网 `audio.url`，不适合本地文件；本计划使用 Ark Responses 方案。

## 文件结构与职责

### 后端 runtime（env agent）
- `src/vidtrans/runtime/catalog.py`：工具/模型目录（pinned versions、URL、sha256、大小、许可证说明）。
- `src/vidtrans/runtime/state.py`：`data/runtimes/state.json` 读写（active/previous/installed）。
- `src/vidtrans/runtime/resolver.py`：解析 yt-dlp/ffmpeg/ffprobe，优先级：显式 env > managed active > bundled dir > PATH / dev fallback。
- `src/vidtrans/runtime/installer.py`：下载、流式哈希、校验、原子安装、验证、激活/回滚/删除、锁。
- `src/vidtrans/runtime/models.py`：faster-whisper 模型目录、Hugging Face 固定 revision 下载、LFS SHA-256 校验、删除；本地模型路径解析。
- `src/vidtrans/api/routers/environment.py`：环境状态、预检、工具安装/激活/回滚/删除、模型下载/删除。
- 修改：`platforms/ytdlp.py`（使用 resolver；打包版用 `_ytdlp`）、`cli.py`（`_ytdlp` 隐藏命令、check 复用 resolver、版本检查）、`config.py`（ffmpeg/ffprobe 解析）、`scripts/fetch_ffmpeg.py`（统一 ffmpeg-static 的 ffmpeg+ffprobe）、`desktop/src/runtime.ts`（改传 `VIDTRANS_BUNDLED_DIR`，不注入具体 ffmpeg 路径）。
- 测试：`tests/runtime/`、`tests/api/test_environment.py`、更新 check/fetch/desktop 测试。

### 后端 provider（provider agents）
- `src/vidtrans/providers/presets.py`：`CAPABILITY_PRESETS`（llm/asr_cloud/tts_cloud）+ 辅助函数。
- `src/vidtrans/providers/asr/bailian.py`、`volcengine.py`；`providers/tts/bailian.py`、`volcengine.py`。
- `src/vidtrans/providers/asr/factory.py`、`providers/tts/factory.py`：根据 `settings_service` 配置构造 provider。
- 修改：`services/settings_service.py`（新增 `provider_id`、`workspace_id` 默认值；保持旧配置兼容）、`api/routers/settings.py`（presets、models 接口）、`services/model_catalog_service.py`（自动/预设模型）、`services/provider_test_service.py`（能力感知测试）、`services/asr_service.py`、`pipeline/runtime.py`（改走 factories）、`services/options_service.py`（如需要本地 ASR 模型选项）。
- 测试：`tests/providers/`、`tests/services/test_*`、`tests/api/test_settings*`。

### 日志（logging agent）
- `src/vidtrans/logging.py`：`log_event`、JSONL formatter、轮转文件、contextvars、脱敏 secrets 注册、`configure_logging(data_dir=...)` 兼容旧签名。
- `src/vidtrans/api/middleware.py`：请求 ID、方法与路径、状态码、耗时、异常日志。
- `src/vidtrans/api/routers/diagnostics.py`：日志列表、尾部读取、下载。
- 测试：`tests/test_logging*.py`、`tests/api/test_diagnostics.py`。
- 插桩：新接口与 tasks/orchestrator（env/provider agents 在各自代码中调用 `log_event`）。

### Web（frontend agent）
- `web/src/pages/Settings.tsx`：分页容器（URL `?tab=`）。
- `web/src/components/settings/*`：模型服务（LLM/ASR/TTS 子页 + 预设 + 自动获取模型）、本地 ASR、运行环境、下载与上传、通用、日志与诊断。
- `web/src/components/EnvironmentGate.tsx`：启动预检门禁。
- 修改：`App.tsx`（启动预检）、`api/types.ts`、`api/client.ts`。
- 测试：settings 分页、预设/环境/日志、preflight。

### 集成（lead）
- `api/app.py` 注册路由/中间件/日志配置；`api/routers/__init__.py`（如有）；`desktop/src/main.ts` 预检日志；`scripts/build_desktop.py`/`packaging`/文档/版本号；最终测试、review、commit。

## API 契约

### 预设
`GET /api/v1/settings/presets`
```json
{
  "llm": [{
    "id": "bailian", "label": "阿里云百炼", "protocol": "openai",
    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "models": [{"id": "qwen3.7-plus", "label": "Qwen3.7-Plus"}, {"id": "qwen3.8-flash", "label": "Qwen3.8-Flash"}],
    "default_model": "qwen3.7-plus", "voices": [], "fields": [],
    "docs_url": "https://help.aliyun.com/zh/model-studio/", "notes": "OpenAI 兼容"
  }],
  "asr_cloud": [{
    "id": "bailian", "label": "阿里云百炼 ASR", "protocol": "bailian_asr",
    "base_url": "https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com",
    "models": [{"id": "qwen-audio-3.1-asr-flash", "label": "Qwen-Audio-3.1-ASR-Flash"}],
    "default_model": "qwen-audio-3.1-asr-flash", "voices": [], "fields": ["workspace_id"], "docs_url": "...", "notes": "原生接口，需业务空间 ID"
  }],
  "tts_cloud": [...]
}
```
- `fields` 可取 `workspace_id`；`provider_id` 默认 `openai`（自定义 OpenAI 兼容）；保留旧设置。
- `POST /api/v1/settings/models` 请求 `{capability, provider_id, base_url?, api_key?, workspace_id?}`。
  响应 `{models:[{id,label?}], voices:[{id,label?}], source:"remote"|"preset", warning?:string}`。
  LLM 走 `GET {base_url}/models` 并解析 `data[].id`；失败或原生语音能力回退预设，`warning` 给出原因。`api_key` 为 `••••`/空时使用已保存密钥（同 capability）。
- 设置新增字段：`provider_id`、`workspace_id`；`settings_service` 提供默认值与合并，不暴露密钥。

### 运行环境
`GET /api/v1/environment`（`POST /refresh` 可选）与 `GET /api/v1/environment/preflight` 返回同一结构：
```json
{
  "ok": true, "required_ok": true, "checked_at": "ISO", "platform": "linux-x64",
  "checks": [{"name":"ffmpeg","label":"ffmpeg","ok":true,"required":true,"value":"...","detail":"","path":"...","source":"bundled|managed|env|path|dev|missing"}],
  "tools": [{
    "id": "yt-dlp", "label": "yt-dlp", "description": "...", "notes": "...",
    "current": {"version":"2026.12.12","path":"...","source":"dev|managed|bundled|env|missing","ok":true,"message":""},
    "active_version": null, "previous_version": null,
    "installed": [{"version":"2026.12.12","path":"...","size_bytes":123,"installed_at":"ISO"}],
    "available": [{"version":"2026.12.12","label":"latest","size_bytes":123,"notes":""}]
  }],
  "models": [{"name":"small","label":"Small","installed":true,"size_bytes":123,"download_bytes":483000000,"revision":"...","installed_at":"ISO"}]
}
```
- 工具 id：`yt-dlp`、`ffmpeg`（ffmpeg+ffprobe 成对）。
- `POST /environment/tools/{tool}/install` body `{"version": "..."}`（空=目录最新/内置可用）；返回 EnvironmentStatus。
- `POST /environment/tools/{tool}/activate` body `{"version":"..."}`；`POST /environment/tools/{tool}/rollback`；`DELETE /environment/tools/{tool}/versions/{version}`；均返回 EnvironmentStatus。
- `POST /environment/models/{name}/download`；`DELETE /environment/models/{name}`；返回 EnvironmentStatus。
- 长操作同步完成，超时由前端提示；失败返回 4xx/5xx 错误 JSON（沿用现有错误处理）。
- 本地 ASR 模型可用名：`tiny`、`base`、`small`、`medium`、`large-v3`（目录带固定 revision 与大小；`turbo` 可后续加）。

### 诊断日志
- `GET /api/v1/diagnostics/logs` -> `{dir, files:[{name,size_bytes,modified_at}]}`
- `GET /api/v1/diagnostics/logs/{name}?tail=500` -> `{name, lines:[string], total_lines, truncated}`
- `GET /api/v1/diagnostics/logs/{name}/download` -> `text/plain` 附件；仅允许日志目录内 `.jsonl`/`.log` 及轮转后缀。
- 默认 `app.jsonl` 轮转：10 MiB × 5；同时保留 stdout 人类可读日志。

## 任务

- [x] T1 Runtime/env agent：runtime 包 + APIs + yt-dlp 修复 + ffmpeg/ffprobe 目录与 fetch 脚本 + config/CLI/desktop runtime + 测试。
- [x] T2 Provider presets agent：presets 注册表、settings 字段、presets/models API、模型拉取/回退、测试、插桩。
- [x] T3 Provider adapters agent：百炼 ASR/TTS、火山 Ark ASR、火山 TTS 原生适配器 + factories + ASR/TTS/测试连接接入 + 测试、插桩。
- [x] T4 Logging agent：JSONL 轮转日志、请求中间件、诊断 API、tasks/orchestrator 插桩、测试。
- [x] T5 Frontend agent：设置分页、模型预设/自动拉取、运行环境、本地 ASR、日志诊断、启动预检门禁、测试。
- [x] T6 Lead：路由/中间件接线、desktop 预检日志、打包/文档、版本评估、全量验证、独立 review、提交。

## 审查重点

1. 打包版（PyInstaller）yt-dlp 能真正探测/下载，不因 `sys.executable -m` 失败。
2. 下载/解压/安装不越界（工具名、版本、模型名白名单；zip slip/路径穿越；校验失败不激活；并发下载锁）。
3. 原生 provider 的 ASR 能产出带时间戳的 VTT；无时间戳路径明确标记近似时间轴且不静默吞错。
4. 设置迁移：旧配置（无 provider_id）仍可保存/测试/运行；密钥掩码不被写回；自动拉取失败有可操作提示。
5. 启动预检不因可选能力缺失阻塞；必需缺失能进入设置修复；日志与错误信息不泄露密钥/Cookie。
