# 桌面版与统一发布（0.2.0）

从 0.2.0 起，Video Translator 提供 **Electron 桌面应用** 与 **Windows / macOS / Linux 统一发布流程**。桌面应用仍然使用 Pop Material Web UI，只是由 Electron 启动本地后端并在原生窗口中显示，无需手动打开浏览器。

- 设计背景与取舍见 [设计方案](design.md)；部署细节见 [部署指南](deployment.md)。
- 当前选择 **Electron**（而非 Tauri）：项目已有 Node/pnpm 构建链和 React SPA，Electron 可直接复用 Chromium 渲染 UI，并通过 Python sidecar 启动后端；Tauri 需要额外 Rust/系统 WebView 构建链，对跨平台打包成本更高。若后续追求更小体积或系统 WebView 集成，可再评估 Tauri。
- 版本标签：`v0.2.0`；发布说明见 [docs/releases/v0.2.0.md](releases/v0.2.0.md)，发布、签名、发布后验证与回滚操作见 [发布流程](release-process.md)。

## 1. 用户拿到的产物

| 平台 | 产物 | 说明 |
| --- | --- | --- |
| Windows x64 | `VideoTranslator-<version>-win-x64.exe`（NSIS 安装包）、`VideoTranslator-<version>-win-x64.zip`（便携版） | 安装包支持自定义目录、桌面/开始菜单快捷方式；未签名，首次运行可能被 SmartScreen 提示 |
| macOS arm64 | `VideoTranslator-<version>-mac-arm64.dmg`、`.zip` | Apple Silicon；**未使用 Developer ID 签名 / 未公证**（应用为 ad-hoc 签名），首次打开需在“隐私与安全性”中允许；Intel Mac 请用源码或 Docker |
| Linux x64 | `VideoTranslator-<version>-linux-x86_64.AppImage`、`VideoTranslator-<version>-linux-x64.tar.gz` | AppImage `chmod +x` 后直接运行；tar.gz 解压后进入 `VideoTranslator-<version>-linux-x64/` 运行 `video-translator` |

GitHub Release 另附三个校验和文件：`SHA256SUMS-linux.txt`、`SHA256SUMS-win.txt`、`SHA256SUMS-mac.txt`；Linux 可在产物目录执行 `sha256sum -c SHA256SUMS-<platform>.txt`，macOS 执行 `shasum -a 256 -c SHA256SUMS-<platform>.txt`，Windows 用 PowerShell `Get-FileHash <文件> -Algorithm SHA256` 与文件内同名行比对。

每个平台包内都包含：

- Electron 壳（`resources/app.asar`：主进程与加载页）；
- 冻结的 Python 后端 `resources/backend/vidtrans-backend[.exe]`（PyInstaller onedir）；
- 构建好的 Pop Material SPA `resources/web/dist`；
- 内置 `resources/ffmpeg/ffmpeg[.exe]` 与 `ffprobe[.exe]`（含 libass、libx264）；
- `LICENSE`、`THIRD_PARTY_NOTICES.md`、`ffmpeg/VERSION.txt` 与各平台第三方许可文件。

> 包体积较大是内置 ffmpeg + 本地 ASR 依赖（ctranslate2 / av / onnxruntime / sherpa-onnx）的结果；faster-whisper、X-ASR / SenseVoice / Qwen3-ASR 模型与受管 Noto Sans CJK SC 字体均不随包分发，需要在「设置 → 运行环境」按需下载/修复。sherpa-onnx 模型固定使用 CPU 推理，Qwen3-ASR 解压后约 938 MB。
>
> macOS 当前产物为 ad-hoc 签名、未公证；首次启动 Gatekeeper 验证大包可能较慢，需用户提供 Apple Developer ID 凭据才能签名/公证；Windows 未签名包同理。启动预检已做去重/缓存与内建 yt-dlp 版本快速读取，平台级首次扫描耗时不在代码优化范围。

## 2. Windows 使用

### 2.1 直接使用发布包（推荐）

1. 从 GitHub Release 下载 `VideoTranslator-0.2.0-win-x64.exe` 并安装，或解压 `VideoTranslator-0.2.0-win-x64.zip` 后在解压目录运行 `video-translator.exe`。安装包支持自定义安装目录，并创建桌面 / 开始菜单快捷方式。
2. 首次启动会创建用户数据目录（`%APPDATA%\Video Translator\data`），内置后端在 `127.0.0.1` 的随机本地端口启动；Electron 等待 `/api/v1/health` 后打开界面。
3. 在界面「设置」中填写（每类 provider 可点「测试连接」验证）：
   - LLM：`base_url`、`api_key`、`model`；
   - 云 ASR（可选）：OpenAI 兼容 Whisper 接口；
   - 云 TTS（可选，默认关闭）：`/audio/speech` 兼容接口与音色；
   - 上传：本地目录、S3 或 WebDAV；
   - YouTube / Bilibili 的 Netscape `cookies.txt`（如需登录）。
4. 粘贴链接 → 「解析」→ 确认选项 → 「开始翻译」。任务完成后在任务详情下载视频 / SRT / VTT，或到上传目标查看。

- 内置 ffmpeg 已包含 libass / libx264，无需安装 ffmpeg；如安装位置特殊，可设置 `VIDTRANS_FFMPEG` / `VIDTRANS_FFPROBE` 覆盖。
- 默认不使用内置登录（仅监听回环地址）。如需为桌面版启用密码，用应用目录下的 `resources\backend\vidtrans-backend.exe hash-password` 生成 Argon2id 哈希，设置 `VIDTRANS_AUTH_PASSWORD_HASH` 后重启桌面应用。
- GPU 可选：本地 faster-whisper 的 GPU 加速需要 NVIDIA 驱动与 CUDA/cuDNN 运行时（macOS 无 CUDA，走 CPU）；编码可选 `h264_nvenc`（NVIDIA）或 `h264_videotoolbox`（macOS 原生，若 ffmpeg/硬件支持）；无 GPU 时云 ASR + CPU 编码仍可用。桌面版不捆绑、也不会自动安装 CUDA/cuDNN。
- 日志：`%APPDATA%\Video Translator\logs\backend.log`（界面提示的日志路径相同）；数据目录可用 `VIDTRANS_DATA_DIR` 覆盖，但日志目录仍固定在 Electron userData 下。
- 未签名版本首次运行：点击“更多信息 → 仍要运行”；企业分发请配置代码签名（见 §4.4）。

Windows 常用命令（PowerShell）：

```powershell
# 便携版：解压到自选目录并运行（zip 根目录即 video-translator.exe）
$dest = "$env:LOCALAPPDATA\Programs\VideoTranslator"
New-Item -ItemType Directory -Force -Path $dest | Out-Null
Expand-Archive -Path "$env:USERPROFILE\Downloads\VideoTranslator-0.2.0-win-x64.zip" -DestinationPath $dest -Force
& "$dest\video-translator.exe"

# 校验下载文件（需同时下载 SHA256SUMS-win.txt；与其中同名行哈希比对，不区分大小写）
Get-FileHash "$env:USERPROFILE\Downloads\VideoTranslator-0.2.0-win-x64.exe" -Algorithm SHA256

# 查看后端日志尾部（启动失败时）
Get-Content "$env:APPDATA\Video Translator\logs\backend.log" -Tail 100

# 打开数据目录（数据库、输出、模型缓存）
Start-Process "$env:APPDATA\Video Translator\data"
```

> 发布产物由 GitHub Release 提供（发布页：https://github.com/Iksutuy/video-translator/releases）：推送 `v*` 标签由 release 工作流构建发布，或按 §4 在本机构建；首次发布前可手动触发 `workflow_dispatch` 验证三平台构建（只构建，不发布）。操作步骤见 [发布流程](release-process.md)。

### 2.2 从源码运行（开发 / 自定义）

前置：Python 3.12+、[uv](https://docs.astral.sh/uv/)、Node.js 22.12+、pnpm 12.18、ffmpeg/ffprobe（带 libass）。在仓库根目录执行（仓库地址：https://github.com/Iksutuy/video-translator；已有工作副本可跳过 clone）：

```powershell
git clone <repo> video-translator
cd video-translator
uv sync
pnpm --dir web install
pnpm --dir web build
pnpm --dir desktop install
pnpm --dir desktop dev      # 启动 Electron（开发模式，后端通过 uv run 启动）
```

开发模式需要 `web/dist` 已构建，且 PATH 中有 `uv` 与 ffmpeg（也可设置 `VIDTRANS_FFMPEG` / `VIDTRANS_FFPROBE`）；也可以用 `pnpm --dir desktop exec electron .`。如果不使用 Electron，仍然可以 `uv run vidtrans serve` 后在浏览器访问。需要打包桌面安装包时再额外执行 `uv sync --group build`（见 §4）。

## 3. 桌面应用工作方式

- **Electron 主进程**（`desktop/src/main.ts`）：
  - 单实例锁；第二次启动聚焦已有窗口。
  - 选择空闲回环端口，启动后端（打包版执行 `resources/backend/vidtrans-backend serve --host 127.0.0.1 --port <port>`；开发模式执行 `uv run vidtrans serve ...`）。
  - 传入 `VIDTRANS_DATA_DIR`、`VIDTRANS_WEB_DIST_DIR`、`VIDTRANS_FFMPEG`、`VIDTRANS_FFPROBE` 等环境变量；数据目录在系统用户数据目录，输出/数据库/缓存/模型都在其下。
  - 轮询 `/api/v1/health`，就绪后加载 `http://127.0.0.1:<port>/`；加载期间显示 `loading.html`。
  - `contextIsolation: true`、`nodeIntegration: false`、`sandbox: true`；仅允许导航到本地后端 origin（包括服务端重定向）；外部 http(s) 链接交给系统浏览器，其他 scheme 不交给系统。
  - 后端异常退出时弹出错误对话框（含日志路径），用户点击“确定”后退出应用；启动失败同样显示错误与日志路径。
  - 退出时终止后端及其子进程：Windows 使用 `taskkill /T /F`；POSIX 先向独立进程组发送 SIGTERM，约 3 秒后 SIGKILL；Electron 收到 SIGINT/SIGTERM 也走同一清理路径。后端同时通过 `VIDTRANS_DESKTOP_PARENT_PID` 监视 Electron 父进程，父进程消失时终止子进程并退出，降低孤儿进程风险（`packaging/backend_entry.py`）。
- **数据目录**：Windows `%APPDATA%\Video Translator\data`；macOS `~/Library/Application Support/Video Translator/data`；Linux `~/.config/Video Translator/data`（Electron `app.getPath('userData')` 下的 `data`）。可通过 `VIDTRANS_DATA_DIR` 覆盖。
- **日志**：`<userData>/logs/backend.log`（不受 `VIDTRANS_DATA_DIR` 影响）；任务日志在 `data/work/<taskId>/task.log`，UI 任务详情可查看。
- **端口**：随机空闲回环端口，不占用固定 8080；如端口被外部占用不影响应用。浏览器源码模式仍默认 8080。

## 4. 本地构建与统一发布

### 4.1 前置

- Python 3.12+、uv 0.13.7+（`uv sync --group build` 安装 PyInstaller）；
- Node 22.12+、pnpm 12.18+；
- 在目标平台本机构建（PyInstaller 不能交叉编译；electron-builder 的跨平台打包依赖额外工具链，本项目按平台矩阵分别构建）；macOS 产物为 arm64，需在 Apple Silicon（arm64）机器或 runner 上构建；Linux 构建需要常见 Electron 运行库（构建 AppImage 还依赖 electron-builder 自动下载的工具）；
- ffmpeg 由 `scripts/fetch_ffmpeg.py` 下载或 `--ffmpeg-source` 指定本地目录。

### 4.2 一键构建

```bash
# 当前平台；默认构建 web + PyInstaller 后端 + 下载 ffmpeg + electron-builder
uv run --group build python scripts/build_desktop.py

# 指定平台 / 复用已有 web 产物 / 本地 ffmpeg
uv run --group build python scripts/build_desktop.py --platform linux --skip-web --ffmpeg-source /path/to/ffmpeg
uv run --group build python scripts/build_desktop.py --platform win
uv run --group build python scripts/build_desktop.py --platform mac

# 只构建解包目录做冒烟（不生成安装包）
uv run --group build python scripts/build_desktop.py --platform linux --skip-web --skip-ffmpeg --electron-args --dir
```

产物在 `desktop/release/`；中间资源在 `desktop/build-resources/`（已加入 `.gitignore`）。对应平台的产物：

- Windows：`VideoTranslator-<version>-win-x64.exe`、`VideoTranslator-<version>-win-x64.zip`；
- macOS：`VideoTranslator-<version>-mac-arm64.dmg`、`VideoTranslator-<version>-mac-arm64.zip`；
- Linux：`VideoTranslator-<version>-linux-x86_64.AppImage`、`VideoTranslator-<version>-linux-x64.tar.gz`。

单独步骤（以 Linux 为例；Windows 把 `--platform linux` 换成 `win`、`--linux` 换成 `--win`，macOS 换成 `mac` / `--mac`；命令逐行执行，Windows PowerShell 同样适用）：

```bash
uv run --group build pyinstaller --clean --noconfirm --distpath packaging/dist --workpath packaging/build packaging/vidtrans-backend.spec
python scripts/fetch_ffmpeg.py --platform linux --dest desktop/build-resources/ffmpeg
pnpm --dir desktop lint
pnpm --dir desktop test --run
pnpm --dir desktop build
pnpm --dir desktop exec electron-builder --linux --publish never
```

### 4.3 FFmpeg 来源与许可

`scripts/fetch_ffmpeg.py` 固定使用：

| 平台 | ffmpeg | ffprobe |
| --- | --- | --- |
| Windows x64 | `ffmpeg-static` b6.1.1 `ffmpeg-win32-x64.gz`（GPL，含 libass/libx264） | 同 release `ffprobe-win32-x64.gz` |
| Linux x64 | `ffmpeg-static` b6.1.1 `ffmpeg-linux-x64.gz`（GPL，含 libass/libx264） | 同 release `ffprobe-linux-x64.gz` |
| macOS arm64 | `ffmpeg-static` b6.1.1 `ffmpeg-darwin-arm64.gz`（GPL，含 libass/libx264） | 同 release `ffprobe-darwin-arm64.gz` |

> 三平台统一使用 `ffmpeg-static` b6.1.1 的 ffmpeg + ffprobe 双件套（同一 FFmpeg
> 版本，解压后约 80 MiB / 个）；每个归档均按固定 SHA-256 校验后再解压，并保留
> 各构建的许可文件。设置页「运行环境」下载的受管版本使用同一来源与校验规则。
> 后端解析顺序为显式环境变量/设置 > 受管 active 版本 > `VIDTRANS_BUNDLED_DIR`
> 内置目录 > PATH；桌面壳只传 `VIDTRANS_BUNDLED_DIR`，不再注入具体二进制路径。

下载后会校验 `ass` 滤镜、`libx264` 编码器与 `ffprobe -version`（仅在与目标平台相同的机器上执行），并把来源 URL、版本、SHA-256 写入 `ffmpeg/VERSION.txt`。发布包与 GPL 许可/来源说明见 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)；正式分发需按 GPL 提供对应源代码/许可文本。

### 4.4 发布工作流与签名

完整发布、签名、发布后验证与回滚操作手册见 [发布流程](release-process.md)。`.github/workflows/release.yml`：

- 触发：推送 `v*` 标签 → 发布；`workflow_dispatch` → 只构建，不发布（即使在标签 ref 上手动触发也不会创建 Release）。
- `validate` 门禁（三平台构建之前）：版本/标签一致性（`scripts/check_release_version.py`；标签推送校验 `pyproject.toml`、`src/vidtrans/__init__.py`、`web/package.json`、`desktop/package.json` 与 `docs/releases/<tag>.md`，手动触发只校验四处清单版本一致）；后端全量测试（含 ffmpeg）、`ruff check`、`mypy src`；前端 lint/test/build；桌面 lint/test/build。
- `build-desktop`（依赖 `validate`）：Linux（ubuntu-latest）、Windows（windows-latest）、macOS arm64（macos-latest）三平台分别构建；构建后运行 `scripts/verify_desktop_bundle.py` 校验解包资源并执行冻结后端 `--version` / `check`（`check` 需要 CJK 字体，工作流会在 Linux / Windows runner 安装 Noto CJK），再由 `scripts/generate_release_checksums.py` 生成 `SHA256SUMS-<platform>.txt`；Linux 额外运行 Xvfb 无头冒烟（启动打包应用并检查后端日志中的 health/options）；上传产物与校验和。
- `publish`（仅 `v*` 标签 push，依赖 `build-desktop`）：下载三平台 artifacts，确认 `docs/releases/<tag>.md` 非空，逐平台用 `sha256sum --strict -c` 校验 `SHA256SUMS-<platform>.txt`，然后以该 release notes 为正文创建 GitHub Release。工作流默认 `contents: read`，仅 `publish` job 声明 `contents: write`。
- 权限与环境：`publish` job 绑定 GitHub Environment `release`（建议在仓库 Settings → Environments 配置 required reviewers，使标签推送不能无人审核直接发布），使用 `secrets.GITHUB_TOKEN`。仓库已推送至 GitHub；上述云端步骤由 release 工作流执行，签名/审批等可选设置见 [发布流程](release-process.md)。
- 打标签发布前，建议先手动触发 `workflow_dispatch` 跑完整 `validate` + 三平台构建（只构建，不发布），确认产物与校验和后再推送 `v*` 标签。
- 当前未启用 GitHub artifact attestations / 构建来源证明；校验和只验证下载完整性。启用方式见 [发布流程](release-process.md) 第 7 节。

代码签名/公证（当前工作流未接线；正式公开分发前配置，签名材料只放 GitHub Secrets）：

- Windows：配置 Secrets `WIN_CSC_LINK`、`WIN_CSC_KEY_PASSWORD`（映射为 electron-builder 的 `CSC_LINK` / `CSC_KEY_PASSWORD`），并移除构建步骤中的 `CSC_IDENTITY_AUTO_DISCOVERY=false`。
- macOS：配置 Secrets `MAC_CSC_LINK`、`MAC_CSC_KEY_PASSWORD`（映射为 `CSC_LINK` / `CSC_KEY_PASSWORD`）与 `APPLE_ID` / `APPLE_APP_SPECIFIC_PASSWORD` / `APPLE_TEAM_ID`；同时把 `desktop/electron-builder.yml` 的 `mac.identity` 从 `-`（ad-hoc）改为 Developer ID 身份，并开启 hardened runtime 与 notarization；产物目标为 arm64。
- Linux：AppImage 可选 GPG 签名，当前未配置。
- 未配置正式代码签名/公证时，Windows SmartScreen 与 macOS Gatekeeper 可能提示或拦截，这是预期行为；`SHA256SUMS-*.txt` 只能验证下载完整性，不能证明发布者身份。

## 5. 版本与数据

- `0.2.0`：统一桌面发布版（Electron + 冻结后端 + 内置 ffmpeg/ffprobe）。
- 桌面版与源码/Docker 共用 SQLite 队列与设置格式；将旧 `data/` 目录复制到桌面数据目录即可迁移设置、密钥、任务与输出。
- 升级桌面版：安装新版本即可；数据目录不变。删除数据目录会丢失设置/任务/密钥。
- 备份：备份 `<userData>/data`（含 `vidtrans.db`、`secret.key`、`work/`、`output/`、`cache/`、`models/`）。
- 日志：`<userData>/logs/backend.log` 为追加写入、不自动轮转；长期使用请定期清理或归档。

## 6. 故障排查

| 现象 | 处理 |
| --- | --- |
| 启动后提示“Video Translator 启动失败”或“后端服务已退出” | 打开 `<userData>/logs/backend.log` 查看后端错误；确认内置 `resources/backend` 与 `resources/ffmpeg` 存在 |
| Windows 无法启动（SmartScreen） | 更多信息 → 仍要运行；或按 §4.4 配置签名 |
| macOS 提示“已损坏/无法验证开发者” | 系统设置 → 隐私与安全性 → 仍要打开；或 `xattr -dr com.apple.quarantine /Applications/Video\ Translator.app` |
| Linux 启动报缺少 GTK/ATK 库 | 安装 GTK/ATK 运行库：Ubuntu 24.04+ 用 `libgtk-3-0t64 libatk1.0-0t64 libatk-bridge2.0-0t64 libatspi2.0-0t64 libnss3 libxss1 libgbm1 libasound2t64`；旧版用不含 `t64` 的包名 |
| 任务卡在 ASR | 检查所选本地模型是否已在「设置 → 运行环境」安装；模型被删除/更新时任务会提示暂不可用；检查磁盘与网络；设置页可改用云 ASR |
| 字幕硬压失败 | 检查内置 ffmpeg 是否含 libass：`resources/ffmpeg/ffmpeg -hide_banner -filters`（Windows：`resources\ffmpeg\ffmpeg.exe -hide_banner -filters \| findstr ass`）确认输出含 `ass`；查看任务日志 |
| 端口/浏览器问题 | 桌面版使用随机本地端口，无需固定 8080；源码模式默认 8080 |

## 7. 已验证范围

- 本环境（Linux x64）：PyInstaller sidecar 构建并运行 `--version` / `check` / `serve`（health、options、SPA `/`、`/history`）；Electron 解包构建与最终 `VideoTranslator-0.2.0-linux-x86_64.AppImage`（371 MiB）/ `VideoTranslator-0.2.0-linux-x64.tar.gz`（414 MiB）构建成功；AppImage 内 `.desktop` 与 `video-translator.png` 存在，资源包含 backend、web/dist、ffmpeg/ffprobe、许可与图标；desktop 单元测试 32 passed（runtime 24 + main 8）、TypeScript 编译通过；`scripts/fetch_ffmpeg.py` 的 ffmpeg-static 下载/解压/校验路径在 Linux 实测通过（ffmpeg 7.0.2 + ffprobe 4.0.2，libass/libx264 校验通过）。
- **打包 AppImage 的 Xvfb 冒烟（Linux）**：在临时 GTK/ATK 运行库环境下启动 AppImage；Electron 主进程成功启动内置 frozen backend，日志显示 `Uvicorn running`、`GET /api/v1/health 200`、`GET / 200`、前端 JS/CSS/字体资源 200、`GET /api/v1/auth/status 200`、`GET /api/v1/options 200`；窗口进程在 20 秒超时内保持运行，退出后无孤儿后端进程。该测试未截屏、未做人工视觉检查。
- GitHub Actions：[Release run](https://github.com/Iksutuy/video-translator/actions/runs/52099437964) 成功完成 validate、Windows/Linux/macOS arm64 构建、解包产物校验、校验和与发布；[v0.2.0 Release](https://github.com/Iksutuy/video-translator/releases/tag/v0.2.0) 已发布。Windows/macOS 安装包在目标机器上的人工 GUI 验收、真实桌面视觉验收 / 三视口截图、Developer ID 签名/公证、真实云 Key / Cookie / GPU / S3 / WebDAV 仍未验证。
- `v0.2.0` 已通过上述工作流发布；后续版本发布前建议先手动触发 `workflow_dispatch` 跑完整 `validate` + 三平台构建（只构建，不发布），确认产物与校验和后再推送标签。
