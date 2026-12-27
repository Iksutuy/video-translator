# Video Translator

> **状态：设计方案与实现计划已评审通过（2026-12-27），进入 MVP 实现阶段。**

把 YouTube / 哔哩哔哩链接变成带字幕的视频：

**粘贴链接 → 选择选项 → 下载 → 平台字幕或云 ASR → LLM 翻译 →（可选）云 TTS 配音 → 硬字幕压制 → 上传到本地目录 / WebDAV / S3。**

## 目标

- 一个网页完成全流程，不需要手工拼接 yt-dlp、Whisper、翻译器、TTS、ffmpeg 和网盘工具。
- **跨平台**：Windows 10/11、macOS 13+、Linux 原生运行；Docker Compose 可选。
- **云优先**：字幕翻译、ASR/VTT、TTS 默认使用云平台；本地模型为可选后备。
- **本地 GPU 可选**：有 NVIDIA CUDA 时加速 faster-whisper；ffmpeg 可选 NVENC / VideoToolbox 编码（QSV / AMF / VAAPI 后续）；无 GPU 时云 ASR + CPU 编码完整可用。
- 优先复用平台已有字幕（人工字幕优先），没有字幕时再走 ASR。
- 翻译由 OpenAI 兼容 LLM 完成，支持术语表、上下文、JSON 校验与缓存。
- 硬字幕烧录进视频，同时保留可下载的 SRT / VTT；可选软字幕快速路径。
- 可选云 TTS 配音：替换原声或混合原声；默认关闭。
- **Pop Material 前端**：波普风格 + Material 3 语义配色，light / dark，WCAG AA 对比度。
- 上传后端可插拔：本地目录、S3 兼容存储、WebDAV。
- 单用户、单任务串行；适合个人电脑、家用 PC / NAS。

## 技术栈

| 层 | 选型 |
| --- | --- |
| 后端 | Python 3.12+、FastAPI、Pydantic v2、SQLAlchemy 2、SQLite、Alembic |
| 任务执行 | 持久 SQLite 队列 + worker（`vidtrans serve` 线程或独立进程），无 Redis |
| 下载 | yt-dlp（Python 模块）+ Cookie 管理 |
| ASR | 云 ASR（OpenAI 兼容）优先、faster-whisper（CPU 或 CUDA）、平台字幕 |
| 翻译 | OpenAI 兼容 Chat Completions（DeepSeek / OpenRouter / Ollama 等） |
| TTS | OpenAI 兼容 `/audio/speech`（可选，默认关闭） |
| 媒体处理 | ffmpeg / ffprobe / libass；可选 GPU 编码 |
| 上传 | 本地目录、boto3（S3）、webdav4（WebDAV） |
| 前端 | React + TypeScript + Vite + Tailwind CSS + TanStack Query；自建 Pop Material 组件 |
| 部署 | 原生 `uv` 启动；可选 Docker Compose |

## 文档

- [设计方案](docs/design.md)：可行性、架构、数据流、接口、风险与取舍
- [Pop Material 视觉规范](docs/ui-design.md)：波普风格 + Material 3 配色、字体、组件、无障碍
- [色值令牌](docs/ui-tokens.json)：light / dark 的 M3 角色与 pop 品牌色
- [实施计划](docs/plans/2026-12-27-video-translator-implementation.md)：Phase 0 验证项与逐任务 TDD 计划
- [Phase 0 实测记录](docs/spikes.md)：待执行

## 当前阶段

1. **Phase 0（待执行，需要真实环境 / Key）**：在目标机器实测下载、云/本地 ASR、翻译、TTS、硬字幕/硬件编码与上传。
2. **Phase 1（进行中）**：实现 MVP（后端、流水线、Pop Material 前端、跨平台启动与可选 Docker）；缺失真实 Key 的部分用 fake provider 测试并标记未验证。
3. **Phase 2（未开始）**：双语字幕、字幕编辑器、播放列表、多用户、QSV/AMF/VAAPI、语音克隆等。

构建、运行、测试和配置说明将在 MVP 实现时补齐；当前命令以计划文档为准。

## 许可

禁止商用；商用需申请授权。详见 [LICENSE](LICENSE)。
