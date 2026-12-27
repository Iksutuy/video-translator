# Video Translator

> **状态：方案设计阶段，尚未实现。** 本仓库目前只包含可行性调研、架构设计和实施计划。

把 YouTube / 哔哩哔哩链接变成带中文字幕的视频：

**粘贴链接 → 选择选项 → 下载 → 获取字幕或 ASR → LLM 翻译 → 压制硬字幕 → 上传到 WebDAV / S3 / 本地目录。**

## 目标

- 一个网页完成全流程，不需要手工拼接 yt-dlp、Whisper、翻译器、ffmpeg 和网盘工具。
- 优先复用视频平台已有字幕（人工字幕优先），没有字幕时再用 ASR。
- 翻译由 OpenAI 兼容的 LLM 完成，支持术语表和上下文。
- 硬字幕烧录进视频，同时保留可下载的 SRT / VTT 字幕。
- 默认面向无 GPU 的家用 PC / NAS，单用户、单任务串行执行。
- 上传后端可插拔：本地目录、S3 兼容存储、WebDAV。

## 技术栈（拟）

| 层 | 选型 |
| --- | --- |
| 后端 | Python 3.12、FastAPI、Pydantic v2、SQLAlchemy 2、SQLite、Alembic |
| 任务执行 | 独立 worker 进程 + SQLite 持久队列（单机、无 Redis） |
| 下载 | yt-dlp + Cookie 管理 |
| ASR | 平台字幕、faster-whisper（CPU int8）、OpenAI 兼容音频转写 API |
| 翻译 | OpenAI 兼容 Chat Completions（DeepSeek / OpenRouter / Ollama 等） |
| 媒体处理 | ffmpeg / ffprobe / libass |
| 上传 | 本地目录、boto3（S3）、webdav4（WebDAV） |
| 前端 | React + TypeScript + Vite + Tailwind CSS + TanStack Query |
| 部署 | Docker Compose（api + worker），无 GPU 依赖 |

## 文档

- [设计方案](docs/design.md)：可行性结论、架构、数据流、接口、风险与取舍
- [实施计划](docs/plans/2026-12-27-video-translator-implementation.md)：Phase 0 验证项与逐任务 TDD 计划

## 当前阶段

1. **Phase 0（待执行）**：在目标机器上实测下载、CPU ASR、翻译、硬字幕压制和上传，确定默认模型和编码参数。
2. **Phase 1（未开始）**：实现 MVP。
3. **Phase 2（未开始）**：稳定性、质量与部署完善。

构建、运行、测试和配置说明将在 Phase 1 实现时补齐；当前所有命令均未验证。

## 许可

禁止商用；商用需申请授权。详见 [LICENSE](LICENSE)。
