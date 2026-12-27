# Phase 0 可行性验证记录

> 状态：**真实环境验收未执行（阻塞项）**。本仓库当前环境没有真实云 API Key、YouTube / Bilibili Cookie、NVIDIA / Apple GPU 与真实 S3 / WebDAV 服务；因此以下表格保留“待测”，不得视为已验证。目标机器上填完并记录命令、硬件信息与真实数据后，才能锁定默认模型、编码预设与 UI 文案。

## 本环境已完成的替代验证（2026-12-27）

- ffmpeg 7.0.2 静态构建（带 libass）实测：硬字幕烧录（含空格/中文路径、竖屏 160×120 无音轨）、软字幕 `mov_text` 封装、配音轨 `replace` / `mix` 分块拼接（4 秒合成测试）、`-filter_complex_script` 在 7.x 可用；测试见 `tests/media/test_render.py`、`tests/media/test_dub.py`。
- 下载 / 云 ASR / 翻译 / TTS / 上传均使用 fake provider 完成端到端与 API 测试；真实网络、真实凭据、GPU / NVENC / VideoToolbox、真实桶 / WebDAV 均**未验证**。
- 本机可用 CJK 字体仅为 WenQuanYi Zen Hei / DejaVu，未安装 Noto Sans CJK；`VIDTRANS_ASS_FONT` 可指定已安装字体。
- 无 Docker daemon：`docker compose` 未实际运行，仅做 YAML 解析校验。
- 0.2.0 桌面发布版（本环境）：PyInstaller 冻结后端在 Linux 上构建成功并可执行 `--version` / `check` / `serve`（health、options、SPA `/`、`/history`）；Electron Linux 解包构建与 AppImage/tar.gz 构建成功（资源含 backend、web/dist、ffmpeg/ffprobe、图标/许可）；desktop 单元测试 32 passed、TypeScript 编译通过；ffmpeg-static 下载/校验路径在 Linux 实测通过。已在 Xvfb + 临时 GTK/ATK 运行库下启动打包 AppImage：Electron 主进程、内置后端健康检查、SPA 资源与 `/api/v1/options` 均成功加载（无截图/人工视觉验收）。GitHub Actions [Release run](https://github.com/Iksutuy/video-translator/actions/runs/52099437964) 已成功构建 Windows/Linux/macOS arm64 并发布 [v0.2.0](https://github.com/Iksutuy/video-translator/releases/tag/v0.2.0)（含解包产物 `check` 与 Linux Xvfb 冒烟）。未验证：Windows/macOS 目标机器人工 GUI 验收、真实桌面视觉验收、Developer ID 签名/公证、真实云 Key / Cookie / GPU / S3 / WebDAV。

## 环境与能力

| 项 | 值 |
| --- | --- |
| OS / 版本 | 待填 |
| CPU / 核数 | 待填 |
| 内存 | 待填 |
| 磁盘余量（数据目录） | 待填 |
| Python / Node / uv | 待填 |
| ffmpeg / ffprobe 版本 | 待填 |
| libass / CJK 字体 | 待测 |
| CUDA / GPU（如有） | 待测 |
| 可用硬件编码器（NVENC / VideoToolbox） | 待测 |
| Docker（如有） | 待填 |
| 网络出口 | 待填 |

## 0.2 下载与字幕

| 平台 / 视频 | Cookie | 探测结果 | 字幕类型 / 语言 | 最高画质 | 下载速度 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| YouTube 人工字幕 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |
| YouTube 自动字幕 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |
| 哔哩哔哩无字幕 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |

## 0.3 ASR：云 / 本地 GPU / 本地 CPU

| 路径 | 模型 / 服务 | 音频时长 | 处理耗时 | 实时率 | 峰值内存 | 费用 | 备注 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 云 ASR | 待测 | 待测 | 待测 | — | — | 待测 | VTT 质量 |
| 本地 GPU | faster-whisper CUDA | 待测 | 待测 | 待测 | 待测 | — | |
| 本地 CPU | faster-whisper small int8 | 待测 | 待测 | 待测 | 待测 | — | |
| 本地 CPU | faster-whisper large-v3-turbo int8 | 待测 | 待测 | 待测 | 待测 | — | 可选 |

决策：默认 `asr_provider` 顺序、默认模型、`auto` 回退策略。

## 0.4 翻译

| 模型 / 服务 | 字幕条数 | 输入 token | 输出 token | 耗时 | 费用 | JSON 合法 / 重试情况 |
| --- | --- | --- | --- | --- | --- | --- |
| 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |

决策：默认模型、分块大小、提示词版本。

## 0.5 TTS（若使用）

| 服务 / 音色 | 条数 | 字符数 | 耗时 | 费用 | 音频格式 | 超时隙比例 |
| --- | --- | --- | --- | --- | --- | --- |
| 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |

决策：默认关闭；替换 / 混合；atempo 上限；重叠警告阈值。

## 0.6 硬字幕、软字幕与上传

| 场景 | 分辨率 / 时长 | 编码器 | 预设 / CRF | 耗时 | 输出大小 | 结论 |
| --- | --- | --- | --- | --- | --- | --- |
| 硬字幕 CPU | 1080p / 60s | libx264 | fast / 21 | 待测 | 待测 | |
| 硬字幕 CPU | 1080p / 60s | libx264 | medium / 21 | 待测 | 待测 | |
| 硬字幕 GPU | 1080p / 60s | 可用硬件编码器（NVENC / VideoToolbox） | 待测 | 待测 | 待测 | |
| 软字幕封装 | 1080p / 60s | — | — | 待测 | 待测 | |

| 上传后端 | 测试服务 | 文件大小 | 耗时 | 吞吐 | 认证 / 失败行为 |
| --- | --- | --- | --- | --- | --- |
| 本地目录 | — | 待测 | 待测 | 待测 | |
| WebDAV | 待测 | 待测 | 待测 | 待测 | |
| S3 兼容 | 待测 | 待测 | 待测 | 待测 | |

## 最终决策

- 默认 ASR 路径 / 模型：
- 默认翻译模型 / 分块：
- TTS 默认状态 / 音色：
- 默认编码器 / 预设 / CRF：
- 默认最大分辨率：
- 上传后端顺序：
- 需要写入 UI 的警告：
