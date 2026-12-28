# 启动性能、环境修复、百炼模型目录与 YouTube 解析修复计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（推荐）或 executing-plans 逐任务实现此计划。步骤使用复选框（`- [ ]`）语法来跟踪进度。
>
> 状态：**用户 2026-12-28 已批准实施（追加受管字体自动安装）；按计划执行中**。

**目标：** 修复 0.4.0 首次启动慢、百炼云 ASR 无法自动获取模型、可选 VideoToolbox 检查无修复动作、已安装运行时版本仍可重复安装，以及 YouTube 链接被 SSRF 误拒绝五项问题。

**架构：** 后端让环境探测只运行一次并加可失效缓存（支持强制刷新）；启动链路去除重复探测并评估懒加载；模型目录服务接入百炼原生 `/api/v1/models`；环境检查增加“是否适用 + 修复动作”与受控修复执行器；前端增加一键补全/逐项修复和版本去重安装；SSRF 对受信任平台域名做窄范围假 IP 兼容，保留安全边界。

**规格：** 本计划 + 用户 2026-12-28 的五个问题报告。根因来自当前仓库代码与本地/打包实测；用户机器的 DNS/代理和 macOS/Windows 首次启动不能在本环境直接复现，按最可能根因列出并给出确认/验收方法。

## 根因结论（调查结果）

### 1. 首次启动极其缓慢（代码级 + 平台级）
代码级（可改进）：
- `web/src/App.tsx` 首屏等待 `/options` 与 `/environment/preflight` 完成后才渲染主界面；`desktop/src/main.ts::logStartupPreflight` 又在健康检查后调用一次 preflight，与 SPA 首屏请求重复。
- `collect_checks` 依次执行 `ffmpeg --version`、`ffprobe --version`、`ffmpeg -filters`、`ffmpeg -encoders`、yt-dlp 版本探测；`build_environment_status` 随后又通过 `_tool_status` 重新探测 ffmpeg/ffprobe/yt-dlp（一次 preflight 中每项各执行两遍）。冻结版 yt-dlp 探测还启动第二个完整 `vidtrans-backend _ytdlp --version` 子进程（Linux 实测约 563 ms），所以 preflight 实测约 1.17 s 主要花在重复探测上。
- 开发/冻结模式内建 `yt_dlp` 版本可优先读 `importlib.metadata.version("yt-dlp")`（实测约 8 ms），当前却走子进程；`import yt_dlp.version` 也要约 181 ms。
- 后端 health 阶段还需约 1.2 s（进程启动 + 导入；源码导入 `vidtrans.api.app` 约 0.73 s，其中 fastapi/deps/boto3 等非首屏必需导入占主要部分）；只优化 preflight 不够，需要测量和按需加载。
- 打包启动日志中曾观察两次 `Running upgrade 0001`，但独立复核第二次 `run_migrations` 通常为 no-op（约 2.5 ms）；不把迁移共享重构作为本计划主要项。
平台级（代码无法完全消除）：
- macOS 0.4.0 产物为 ad-hoc 签名、未公证（`desktop/electron-builder.yml`：`identity: "-"`、`hardenedRuntime: false`）；首次启动 Gatekeeper 验证约 1.3 GB 解包应用包；Windows 未签名安装包有 SmartScreen/Defender 扫描。需要 Apple Developer ID 签名 + 公证凭据（仓库外）或 Windows 签名证书，且公证不保证完全消除冷启动时间；需要实测。
- 目标：显著降低代码级首屏等待，并增加阶段计时以区分 OS 级耗时；给出优化前后打包基准。

### 2. 百炼云 ASR 不能自动获取模型列表
代码级根因（确认）：`src/vidtrans/services/model_catalog_service.py::fetch_catalog` 只在 `capability == "llm"` 且 `protocol == "openai"` 时请求远端 `GET {base_url}/models`。`asr_cloud/bailian` 使用原生 `bailian_asr` 协议，直接返回预设并提示“原生协议不支持自动拉取”；前端按钮虽显示，实际不发远程模型列表请求。
接口事实（阿里云百炼文档 `https://docs.bailian.console.aliyun.com/zh/model-studio/list-models`）：`GET https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1/models`，分页 `page_no/page_size`，Bearer API Key；返回 `output.models[]`，含 `model`、`name`、`inference_metadata.request_modality/response_modality`，可按输入/输出模态筛选。当前代码未接入该接口。
关键实现细节（review 补充）：preset 的 `base_url` 含 `{WorkspaceId}` 占位符，必须先走现有 Key 复用规则（`_resolve_api_key` 依赖原始 base_url 同源判断），再替换 workspace 后拼 `/api/v1/models`；缺 workspace/key 不发请求并回退预设。TTS 接口只返回模型，音色保留预设。

### 3. “可选检查未通过：VideoToolbox”没有修复入口
代码级根因（确认）：`collect_checks` 在不适用平台或 encoder 不存在时把 `videotoolbox`/`nvenc`/`cuda` 一律返回 `ok=False`；`build_environment_status` 的 `ok` 及 `EnvironmentTab`/`EnvironmentGate`/`App.tsx` 三处都按 `!required && !ok` 汇总，导致非 macOS/无 GPU 机器也显示“可选检查未通过”。环境页目前只有工具/模型下载和“重新检查”，没有环境修复 API/逐项修复动作。
VideoToolbox 是 macOS/ffmpeg 构建能力，不是可随意安装的普通工具；若 macOS 受管/内置 ffmpeg 构建确实不含 `h264_videotoolbox`，必须证实后可重装/切换，否则只能明确说明不可用原因（不能给无效按钮）。若用户设置了 `VIDTRANS_FFMPEG` 覆盖，安装受管工具也不会改变解析顺序，应提示手动移除覆盖。

### 4. 已安装版本仍能重复点击安装
代码级根因（确认）：`runtime/status.py` 的 `available` 是 `catalog.available_releases(tool, platform)` 全量列表；`EnvironmentTab` 按钮只判断 `busyKey !== null`，没有对比 `tool.installed` 与 `version.version`；安装后刷新状态按钮仍可点击。
比较必须使用 `tool.installed[].version === version.version`，不能用 `current.version`（catalog 的 `b6.1.1` 与 ffmpeg 输出 `6.1.1-static` 等解析值格式不同，会误判）；`active_version` 只用于标签“当前激活”。后端安装本身已幂等（已安装直接返回），不需要强制重装 API。

### 5. YouTube 链接解析提示“域名 www.youtube.com 解析到非公网地址”
代码级根因（确认）：`src/vidtrans/platforms/ssrf.py::resolve_allowed_url` 对每一跳调用 `assert_public_host`，`is_public_ip` 对 `198.18.0.0/15`（Clash/Surge fake-IP 常用）、RFC1918、DNS 污染地址都判定非公网并抛错。本机解析为公网 `142.251.x.x`/`2001:4860:...`，不复现；用户机器通常是代理 fake-IP 或本地 DNS 污染。当前代码无代理感知，直接拒绝，导致合法 YouTube 链接在 yt-dlp 之前被拦截。
修复边界（review 收紧）：只对固定平台白名单主机做窄范围兼容，仍必须拒绝 loopback、link-local、云 metadata（169.254.169.254）、multicast、unspecified、reserved；fake-IP `198.18/15` 可作为受信任主机的特例；RFC1918/CGNAT/ULA 仅在检测到 HTTP(S) 代理时放行，否则拒绝；字面 IP、凭据、非法端口、非白名单重定向继续拒绝；DNS 解析失败/空不自动放行。缩略图 `assert_public_url` 默认保持严格；对 fake-IP 用户可另加最小 CDN 白名单（如 `*.ytimg.com`、`*.hdslb.com`，需单独测试；本计划作为待确认项）。

## 决策点（用户已确认）

1. **字体自动修复：已确认包含**。一键补全增加受管 **Noto Sans CJK SC Regular**（OFL 1.1）下载与注册：固定提交 `f8d157532fbfaeda587e826d4cd5b21a49186f7c`，`Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf`，大小 16,437,364 字节，SHA-256 `2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b`；下载到 `<data>/fonts/`，检查器扫描该目录，硬字幕 ffmpeg `ass` 滤镜传 `fontsdir=<data>/fonts`，并用真实 ffmpeg 渲染测试验证；第三方许可补充 OFL。
2. **macOS/Windows 首次启动根治：稍后单独评估**。本版完成代码级优化并记录基准；不提供签名凭据，首次 Gatekeeper/SmartScreen 延迟仍可能存在。
3. **SSRF 缩略图：按推荐方案加入最小平台图片 CDN 白名单**（`*.ytimg.com`、`*.hdslb.com`），同样遵守危险地址拒绝规则。
4. **真实百炼 Key：无真实 Key**，以 fixture/回退测试验证，发布说明明确标注“未真实 Key 验证”；真实 Key 冒烟留待用户提供后补。

## 全局约束

- 不改变任务 API 既有 wire 字段语义；新增字段可选/向后兼容。
- 环境修复只允许受管目录中的固定工具/版本、固定下载源；禁止任意 URL 安装；修复接口鉴权 + same-origin；复用安装锁/SHA-256。
- 启动优化不得绕过必需环境门禁；缓存必须支持强制刷新与失效，异常不缓存；`checked_at` 为实际探测时间。
- SSRF 变更不得放开任意主机/字面 IP/凭据/非法端口；必须有安全测试。
- 新增函数有 docstring；行为改动先写失败测试；不修改无关行为。
- 0.4.0 已发布；本次含新 API/UI 能力，按语义化版本评估 **0.5.0**；完成 review 后按既有授权推送/发布（若用户未重新确认发布授权则先询问）。

## 实施任务

### T1 环境探测去重与缓存/强制刷新（启动性能）
- [x] 写失败测试：一次 `/environment/preflight` 中 ffmpeg/ffprobe 各仅探测 1 次、yt-dlp 仅 1 次（memo/共享）；连续两次默认 GET 只探测一次；并发 GET single-flight；`?refresh=1`/`force=true` 强制重探；工具/模型/设置变更失效；generation 防止失效前构建写回旧状态；异常不缓存；TTL 过期；不同 data_path 不串缓存。
- [x] 在 `build_environment_status` 内共享一次探测结果给 `_tool_status`/`collect_checks`（或让 `collect_checks` 返回 probe 快照）；不要在 `collect_checks` 后重复 `_current_tool` 探测。
- [x] `runtime.status` 增加有界 TTL 缓存 + 单飞锁 + `force` 参数；`/environment`、`/environment/preflight` 接受 `refresh=1`/`force=true`（响应结构不变）；缓存返回副本；`checked_at` 使用实际探测时间。
- [x] 所有工具/模型安装、启用、回滚、删除、模型下载/删除与影响字体/路径的设置保存调用失效；`EnvironmentTab` 刷新、`App.tsx` recheck 传强制刷新。
- [x] 补充 probe 计数与缓存并发测试；不引入跨进程缓存（仅进程内）。

### T2 启动链路优化与基准
- [x] 写失败测试：内建/开发模式 yt-dlp 版本读取不启动子进程（`importlib.metadata.version("yt-dlp")`；冻结包 metadata 可用性测试）；托管二进制仍执行 `--version`；保留 `_ytdlp` 隐藏 CLI 可执行性的一次真实校验或失败回退（记录取舍）。
- [x] `_ytdlp_probe` 对 dev/冻结内建模块读 metadata 版本；`yt_dlp` 不可导入或 metadata 不可用时回退现有子进程探测；托管 yt-dlp 仍验证可执行。
- [x] `collect_checks` 独立探测（ffmpeg/ffprobe 版本、filters、encoders、yt-dlp、CUDA）在保持检查顺序稳定且共享结果的前提下并行执行（可注入 executor）；避免同一 ffmpeg 多次启动。
- [x] 启动阶段 profiling：记录 backend 进程启动→health、import 阶段、preflight、options，以及 desktop spawn→health→window shown 耗时；加结构化日志（不泄露密钥/路径敏感信息）。
- [x] 评估并按需懒加载非首屏必需导入（如 boto3/upload/provider_test_service 等；仅在 profiling 证明有效且不破坏测试/打包时实施）；不把工作简单挪到后台逃避门禁。
- [x] 桌面 `logStartupPreflight` 复用缓存或合并到 SPA 请求，避免重复冷 preflight；保留日志诊断。
- [x] 验收基准：源码与 Linux 打包后端记录优化前后 `health_ms/preflight_ms/options_ms`；目标 preflight 降至约 300–500 ms 量级（冷缓存仍受进程/导入影响）；macOS/Windows 需给复现步骤/日志，平台签名作为外部项。

### T3 百炼原生模型列表
- [x] 写失败测试：fixture 覆盖 `output.models` 混杂 ASR/TTS/LLM、分页、缺 `inference_metadata`/字符串或列表模态、空结果、401/404/超时；ASR 过滤（request Audio + response Text）与 TTS 过滤（request Text + response Audio）；Key 脱敏；缺 Workspace/Key 直接回退不请求。
- [x] `model_catalog_service` 增加原生适配：对 `bailian_asr`/`bailian_tts`，先按现有规则解析可复用 API Key，再替换 `{WorkspaceId}` 占位（校验 workspace 格式与最终 host），调用 `{workspace_base}/api/v1/models?page_no=...&page_size=100`，Bearer；分页终止/上限；解析 `output.models[]`；按模态/能力过滤；`model` 作 id、`name` 作 label；去重并保留当前模型。
- [x] 远程 0 个匹配/缺模态信息/接口异常均回退预设并给出可操作 warning（区分远程失败/不支持/无匹配/缺 Workspace/Key）；TTS `voices` 保留预设并提示（接口不返回音色）。
- [x] 前端“自动获取模型”对百炼 ASR/TTS 显示远程模型数量与名称；失败回退显示 warning；补 UI 测试。
- [x] 真实百炼 Key 冒烟作为发布前门禁（或用户确认标注未验证）；保存文档 URL 与响应 fixture。

### T4 环境检查适用性与修复执行器（含 VideoToolbox）
- [x] 写失败测试：非 macOS `videotoolbox` 不适用且不出现在 optionalFailed/全局失败汇总；无 NVIDIA 的 `nvenc`/`cuda` 同样不制造“未通过”；macOS 缺编码器时的动作仅在实际可修复时出现（先验证受管/内置 ffmpeg 产物是否含 `h264_videotoolbox`）；`VIDTRANS_FFMPEG/YTDLP` 覆盖导致无法修复时返回 manual + 提示；受管二进制损坏时可强制重装。
- [x] 扩展检查 DTO（可选字段，向后兼容）：`applicable: bool`、`repair: {kind, label, target?, hint?} | null`；定义适用性矩阵（videotoolbox=darwin；nvenc/cuda 依真实探测），`status.ok` 排除不适用项；三处 UI 消费点（EnvironmentTab、EnvironmentGate、App 横幅）共用 helper，不各自判断。
- [x] 新增 `services/environment_repair.py` + `POST /api/v1/environment/repair`（`{check?: string}`；空=一键补全**必需**失败项/可修复工具；逐项可修可选检查；鉴权 + same-origin）：
  - `yt_dlp` → 安装并启用最新受管 yt-dlp；
  - `ffmpeg`/`ffprobe`/`libass`/`libx264` → 安装并启用最新受管 ffmpeg 双件套；
  - `font` → 下载并注册受管 Noto Sans CJK SC（固定 URL/SHA-256/OFL），写入 `<data>/fonts/`，成功后检查通过；失败回退 manual 指引；
  - `data_dir_writable` → `ensure_dirs()` 后重试；
  - `disk`/`memory`/`cuda`/`nvenc`/`videotoolbox`（硬件不可用）→ manual/不适用，说明原因，不伪造修复。
  - 返回每项 `{check, status: repaired|failed|manual|skipped, message}` 与刷新后状态；复用安装锁/SHA-256；修复前检查是否已有可用版本，避免重复下载；修复后强制刷新环境缓存。
- [x] 后端测试覆盖成功/部分失败/幂等/未知 check/无权限/env 覆盖/损坏二进制/工具目录篡改；不执行真实网络。

### T5 环境页修复 UI
- [x] 检查行显示“不适用/不可用（无需修复）/手动修复”原因；只有 `applicable && !ok` 进入“可选检查未通过”；全局 `status.ok` 与门禁/横幅一致。
- [x] 环境检查卡片增加“一键补全环境”按钮；每个有 `repair` 的检查行显示单独“修复”按钮；显示执行中、逐项结果、失败信息、重新检查（强制刷新）。
- [x] 修复后刷新 `/environment`、`/environment/preflight`、`/options` 与本地缓存状态；不重复安装；补充组件测试（VideoToolbox 不适用、可修复、manual、一键补全部分失败）。
- [x] 无障碍：按钮可键盘操作、结果区域 `aria-live`、不渲染 `[object Object]`。

### T6 运行时版本安装去重
- [x] 写失败测试：`available` 版本等于 `installed[].version` 时安装按钮禁用并标注“已安装/当前激活”；`current.version` 与 catalog 版本格式不同不误判；不同版本可点击；安装完成后刷新状态按钮自动禁用；点击回调不得发起重复安装。
- [x] 前端 helper（建议 `web/src/lib/runtimeTools.ts`）按 `installed` 版本集合比较；`active_version` 仅用于标签；补充 `EnvironmentTab` 测试（含真实 ffmpeg 输出格式 fixture）。
- [x] 后端安装 API 保持幂等，不做强制重装接口。

### T7 YouTube / SSRF 可信主机窄策略
- [x] 写失败测试：fake resolver 返回 `198.18.0.1` 时 `www.youtube.com`/`youtu.be` 通过；返回 `127.0.0.1`、`169.254.169.254`、`0.0.0.0`、multicast 对白名单主机仍拒绝；RFC1918/CGNAT/ULA 无代理时拒绝、有代理时按策略；字面 IP/凭据/非法端口/非平台重定向仍拒绝；DNS 失败/空不通过；缩略图最小 CDN 白名单（如批准决策 3）测试。
- [x] `ssrf` 增加源 URL 专用可信主机策略（仅 `ALLOWED_HOSTS`；短链每跳仍经 `validate_source_url`；保留字面 IP/凭据/端口限制）；不要全局放宽 `assert_public_host`；`assert_public_url` 缩略图默认严格，如批准则仅放行最小 CDN 白名单并同样拒绝危险地址。
- [x] 错误信息在真正失败时附带解析地址、代理/DNS 提示（脱敏）；无代理/TUN 路由时明确说明仍可能网络失败。
- [x] 更新 docs 说明 fake-IP/VPN/DNS 场景与安全边界；记录未验证项。

### T8 文档、版本与验收
- [x] 更新 README、用户指南、桌面指南、第三方许可（新增 Noto Sans CJK SC / OFL）、`docs/local/`、`docs/releases/v0.5.0.md`；版本号 0.5.0，四清单/uv lock 一致。
- [x] 本地验证：后端全量 + ruff/mypy；Web 测试/build/lint；desktop 测试/lint/build；打包后端启动基准与 probe 计数；SSRF/修复接口/e2e 冒烟。
- [x] 独立 review（安全/竞态/性能/UI），修复 Critical/Important；按用户既有授权在 review 完成后推进 PR/Release（0.5.0）。
- [x] 无法在本环境验证的项如实列出：用户机器 DNS/代理真实连通、Windows/macOS 首次启动和签名、真实百炼 Key 模型列表、真实字体/视频渲染。

## 审查重点（Review Focus）

1. **启动探测/缓存正确性**：一次 preflight 是否确实只探测一次？`refresh` 是否真的绕过缓存？generation 并发失效是否不会写回旧状态？异常是否不缓存？
2. **启动优化边界**：内建 yt-dlp 读 metadata 后是否仍能保证 `_ytdlp` 可执行（或明确回退）；profiling 是否覆盖 health/import/window shown；不把工作挪到后台绕过必需门禁。
3. **修复接口安全与有效性**：仅固定工具/版本、鉴权/same-origin、env 覆盖与损坏二进制处理、幂等；VideoToolbox 是否有真实有效修复（验证 ffmpeg 产物后再给按钮）。
4. **百炼解析**：workspace 占位替换顺序、Key 复用/脱敏、分页/模态过滤/缺字段/空结果/回退；TTS 音色保留；真实 Key 验证门禁。
5. **SSRF 放宽边界**：只对固定平台白名单/最小 CDN 放行，loopback/link-local/metadata/multicast/unspecified 永远拒绝，RFC1918 仅代理场景；短链每跳与缩略图策略有测试。
6. **UI/版本状态**：installed 版本比较不误用 current 格式；三处环境聚合共用 helper；一键补全只修必需失败项，可选 VideoToolbox 走逐项修复。
