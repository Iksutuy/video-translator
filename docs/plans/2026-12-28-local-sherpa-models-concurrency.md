# 本地 ASR 模型扩展与并发协调 实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development 逐任务实现此计划。步骤使用复选框（`- [ ]`）跟踪。

**目标：** 让本地 ASR 模型可在设置页与任务页选择；加入 X-ASR、SenseVoice-Small、Qwen3-ASR-0.6B（全部 sherpa-onnx，无需 PyTorch）；增加推理线程控制、CPU/模型预检与跨进程模型操作锁，并排查/测试竞态。

**架构：** `vidtrans.runtime` 扩展多家族 ASR 模型目录、安全 tar.bz2 下载解压与模型租约锁；`AsrService` 按模型目录选择 faster-whisper 或 `SherpaAsrProvider`；`/options` 从同一目录生成模型列表；前端设置页与首页高级选项共享该列表；线程参数统一为 `local_asr.cpu_threads`。

**规格：** 本计划 + 用户 2026-12-28 选择（设置默认 + 任务级选择；X-ASR + SenseVoice + Qwen3-ASR；线程参数 + 预检 + 竞态加固）。

## 全局约束

- 不破坏现有 Whisper 模型（tiny/base/small/medium/large-v3）与 `large-v3-turbo` 旧选项；模型名以目录为唯一来源。
- 所有下载固定 URL + SHA-256 + 大小；仅 HTTPS 白名单主机；tar.bz2 安全解压（拒绝绝对路径、`..`、链接、设备、越界、超限）。
- 模型操作跨进程互斥；模型使用中禁止删除/更新；锁失败给出明确 400/409 中文信息。
- 不默认启用多任务并行；保持单 worker 串行设计。
- 新函数有 docstring；行为改动有测试；不修改无关行为；不自动发布前必须 review。

## 模型目录（固定值）

| model id | 家族 | 文件/用途 | 下载资产 | 大小 | SHA-256 |
| --- | --- | --- | --- | --- | --- |
| `x-asr-zh-en` | sherpa X-ASR | 中英 Zipformer transducer，带标点 int8 | `sherpa-onnx-x-asr-zipformer-transducer-zh-en-punct-int8-2026-06-03.tar.bz2` | 136,396,739 | `5d02c36d7b44e886b7c8f0d8e051f8713acab96c264bb6ef9e718be39a6a2224` |
| `sensevoice-small` | sherpa SenseVoice | 中英日韩粤 CTC int8 | `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09.tar.bz2` | 165,783,878 | `7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63` |
| `qwen3-asr-0.6b` | sherpa Qwen3-ASR | 52 语言/方言，0.6B int8 | `sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25.tar.bz2` | 878,702,423 | `393f8a14e2f5fb96746aaab342997a40641001fbd5bf9592a080a8329178ee96` |

- 下载根：`https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/`。
- 归档解压后目录名与资产同名（不含 `.tar.bz2`）；按文件模式定位：X-ASR `encoder*.int8.onnx/decoder*.onnx/joiner*.int8.onnx/tokens.txt`；SenseVoice `model.int8.onnx/tokens.txt`；Qwen3 `conv_frontend.onnx/encoder.int8.onnx/decoder.int8.onnx/tokenizer/`。
- Whisper 新增 `large-v3-turbo`：`mobiuslabsgmbh/faster-whisper-large-v3-turbo`，revision `0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf`，`model.bin` LFS SHA-256 `e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da`，大小约 1.62GB；保留 `large-v3`。
- 模型安装路径：Whisper 保持 `<data>/models/whisper/<name>/<revision>`；Sherpa `<data>/models/asr/<name>/<version>`。`EnvironmentModel` 增加可选字段 `kind/languages/license/notes`。

## 设置与选项契约

- `local_asr` 默认增加 `cpu_threads: 0`（0=自动；范围 0..64；Whisper `cpu_threads` / sherpa `num_threads` 共用）。
- `GET /api/v1/options` 的 `local_asr_models` 从模型目录生成，顺序：Whisper tiny/base/small/medium/large-v3/large-v3-turbo，然后 x-asr/sensevoice/qwen3；每项 `{id,label,kind,languages}`。
- 任务 `asr_model` 仅 UI 在 `asr_provider` 为 `local_cpu`/`local_gpu` 时展示（「本地 ASR 模型」下拉，默认「跟随设置」）；保存 `null` 或模型 id。后端本地分支校验 model 必须在目录内；未知/未安装的 sherpa 模型给出明确错误。
- 设置页「本地 ASR」增加推理线程数；环境页模型列表显示新模型、语言/许可说明、大小与安装状态。

## 并发与竞态加固

- 使用 `filelock` 在 `<data>/models/.locks/<name>.lock` 提供跨进程模型锁：
  - 下载/删除使用非阻塞独占锁；失败返回 `ValidationError`（HTTP 400/409 文案）。
  - `AsrService.transcribe` 本地分支在构建与执行 provider 期间持有模型租约（`model_lease(settings, name)`）；删除/下载正在使用的模型失败；下载/更新中任务启动失败并提示。
  - 保留进程内 `RLock` 串行化同进程请求；`_is_complete` 校验标记/关键文件；安装原子替换。
- `runtime/installer.py` 的工具状态/安装操作增加跨进程文件锁（与现有进程内 RLock 组合），避免多 worker 同时 install/activate 丢状态。
- `FasterWhisperProvider._load_model` 与 `SherpaAsrProvider` 的懒加载/识别器创建加线程锁；每个任务独立 provider，不跨线程共享 recognizer。
- `collect_checks` 增加可选 `cpu` 检查：`{name:"cpu", label:"CPU", required:false, ok:true, value:{logical_cores, recommended_threads}, source:"system"}`；不参与必需失败门禁。环境/预检 UI 显示 CPU 信息。模型安装状态继续由环境模型列表提示；任务页禁用未安装模型。
- 竞态审计测试：同模型并发下载只下载一次；下载/删除互斥；模型被租用期间删除/下载失败；释放后可删除；多线程同时 load 只初始化一次；线程参数 clamp/透传；安装器并发状态锁（至少线程级测试 + 文件锁存在性）。

## 任务

- [x] T1 Runtime agent：catalog 新模型、tar.bz2 安全下载解压、统一模型路径/list/download/delete/model_lease、filelock、installer 状态跨进程锁、cpu 检查、测试。
- [x] T2 Provider agent：`SherpaAsrProvider`（X-ASR/SenseVoice/Qwen3，ffmpeg 解码 16k + 分片近似时间轴 + 警告）、`AsrService` 选择/线程/租约、`cpu_threads`、测试（mock sherpa/ffmpeg，真实模型可选）。
- [x] T3 Frontend agent：任务页本地模型下拉、设置页线程数字段、环境模型列表新字段/语言/大小与提示、未安装模型禁用、测试。
- [x] T4 Lead：`/options` 目录化、packaging（sherpa_onnx collect）、依赖/文档/版本 0.4.0、全量验证、review、发布。

## 审查重点

1. 新模型下载/解压不越界、不污染目录；SHA-256/大小失败不安装；tar 链接/穿越/超限被拒绝。
2. 模型租约与下载/删除锁在真实并发（多线程/多进程）下无死锁、无悬挂锁、无“删除后任务读到半成品”。
3. Qwen3/SenseVoice/X-ASR 推理输入正确（16k mono float32、ffmpeg 缺失提示、取消、长音频分片）；不静默用假时间戳。
4. 设置/任务旧模型仍可运行；未安装模型提示可操作；任务级 `asr_model` 不影响云端 ASR。
5. 线程数不会越界/为负；CPU 检查不阻断启动；PyInstaller 冻结包包含 sherpa_onnx 运行时库。
