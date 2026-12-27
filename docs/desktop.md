# 桌面版与统一发布（0.2.0）

从 0.2.0 起，Video Translator 提供 **Electron 桌面应用** 与 **Windows / macOS / Linux 统一发布流程**。桌面应用仍然使用 Pop Material Web UI，只是由 Electron 启动本地后端并在原生窗口中显示，无需手动打开浏览器。

- 设计背景与取舍见 [设计方案](design.md)；部署细节见 [部署指南](deployment.md)。
- 当前选择 **Electron**（而非 Tauri）：项目已有 Node/pnpm 构建链和 React SPA，Electron 可直接复用 Chromium 渲染 UI，并通过 Python sidecar 启动后端；Tauri 需要额外 Rust/系统 WebView 构建链，对跨平台打包成本更高。若后续追求更小体积或系统 WebView 集成，可再评估 Tauri。
- 版本标签：`v0.2.0`；发布说明见 [docs/releases/v0.2.0.md](releases/v0.2.0.md)。

## 1. 用户拿到的产物

| 平台 | 产物 | 说明 |
| --- | --- | --- |
| Windows x64 | `VideoTranslator-<version>-win-x64.exe`（NSIS 安装包）、`VideoTranslator-<version>-win-x64.zip`（便携版） | 安装包支持自定义目录、桌面/开始菜单快捷方式；未签名，首次运行有 SmartScreen 提示 |
| macOS arm64 | `VideoTranslator-<version>-mac-arm64.dmg`、`.zip` | Apple Silicon；**未签名/未公证**，首次打开需在“隐私与安全性”中允许；Intel Mac 请用源码或 Docker |
| Linux x64 | `VideoTranslator-<version>-linux-x86_64.AppImage`、`.tar.gz` | AppImage 可直接运行；tar.gz 解压后运行 `video-translator` |

每个平台包内都包含：

- Electron 壳（`resources/app.asar`：主进程与加载页）；
- 冻结的 Python 后端 `resources/backend/vidtrans-backend[.exe]`（PyInstaller onedir）；
- 构建好的 Pop Material SPA `resources/web/dist`；
- 内置 `resources/ffmpeg/ffmpeg[.exe]` 与 `ffprobe[.exe]`（含 libass、libx264）；
- `LICENSE`、`THIRD_PARTY_NOTICES.md`、`ffmpeg/VERSION.txt` 与各平台第三方许可文件。

> 包体积较大是内置 ffmpeg + 本地 ASR 依赖（ctranslate2 / av / onnxruntime）的结果；faster-whisper 模型不随包分发，首次本地 ASR 会下载。

## 2. Windows 使用

### 2.1 直接使用发布包（推荐）

1. 从 GitHub Release 下载 `VideoTranslator-0.2.0-win-x64.exe` 并安装，或解压 `VideoTranslator-0.2.0-win-x64.zip` 后运行 `video-translator.exe`。
2. 首次启动会创建用户数据目录（通常为 `%APPDATA%\Video Translator\data`），内置后端在 `127.0.0.1` 的随机本地端口启动；Electron 等待 `/api/v1/health` 后打开界面。
3. 在界面「设置」中填写：
   - LLM：`base_url`、`api_key`、`model`；
   - 云 ASR（可选）：OpenAI 兼容 Whisper 接口；
   - 云 TTS（可选，默认关闭）：`/audio/speech` 兼容接口与音色；
   - 上传：本地目录、S3 或 WebDAV；
   - YouTube / Bilibili 的 Netscape `cookies.txt`（如需登录）。
4. 粘贴链接 → 「解析」→ 确认选项 → 「开始翻译」。任务完成后在任务详情下载视频 / SRT / VTT，或到上传目标查看。

- 内置 ffmpeg 已包含 libass / libx264，无需安装 ffmpeg；如安装位置特殊，可设置 `VIDTRANS_FFMPEG` / `VIDTRANS_FFPROBE` 覆盖。
- 默认不使用内置登录（仅监听回环地址）。如需为桌面版启用密码，设置 `VIDTRANS_AUTH_PASSWORD_HASH`（用 `vidtrans hash-password` 生成）后重启。
- GPU 可选：本地 faster-whisper 需要 NVIDIA CUDA/cuDNN 运行时；NVENC 需要 NVIDIA 驱动；无 GPU 时云 ASR + CPU 编码仍可用。桌面版不会自动安装 CUDA。
- 日志：`%APPDATA%\Video Translator\logs\backend.log`（或界面提示的日志路径）。
- 未签名版本首次运行：点击“更多信息 → 仍要运行”；企业分发请配置代码签名（见 §4）。

### 2.2 从源码运行（开发 / 自定义）

前置：Python 3.12+、[uv](https://docs.astral.sh/uv/)、Node.js 22.12+、pnpm 12.18、ffmpeg/ffprobe（带 libass）。PowerShell：

```powershell
git clone <repo> video-translator
cd video-translator
uv sync --group build
pnpm --dir web install
pnpm --dir web build
pnpm --dir desktop install
pnpm --dir desktop dev      # 启动 Electron（开发模式，后端通过 uv run 启动）
```

开发模式需要 `web/dist` 已构建，且 PATH 中有 `uv` 与 ffmpeg；也可以用 `pnpm --dir desktop exec electron .`。如果不使用 Electron，仍然可以 `uv run vidtrans serve` 后在浏览器访问。

## 3. 桌面应用工作方式

- **Electron 主进程**（`desktop/src/main.ts`）：
  - 单实例锁；第二次启动聚焦已有窗口。
  - 选择空闲回环端口，启动后端（打包版执行 `resources/backend/vidtrans-backend serve --host 127.0.0.1 --port <port>`；开发模式执行 `uv run vidtrans serve ...`）。
  - 传入 `VIDTRANS_DATA_DIR`、`VIDTRANS_WEB_DIST_DIR`、`VIDTRANS_FFMPEG`、`VIDTRANS_FFPROBE` 等环境变量；数据目录在系统用户数据目录，输出/数据库/缓存/模型都在其下。
  - 轮询 `/api/v1/health`，就绪后加载 `http://127.0.0.1:<port>/`；加载期间显示 `loading.html`。
  - `contextIsolation: true`、`nodeIntegration: false`、`sandbox: true`；外部链接交给系统浏览器；仅允许导航到本地后端 origin。
  - 退出时终止后端（Windows 使用 `taskkill /T`）；后端同时通过 `VIDTRANS_DESKTOP_PARENT_PID` 监视 Electron 父进程，避免孤儿进程（`packaging/backend_entry.py`）。
- **数据目录**：Windows `%APPDATA%\Video Translator\data`；macOS `~/Library/Application Support/Video Translator/data`；Linux `~/.config/Video Translator/data`（Electron `app.getPath('userData')` 下的 `data`）。可通过 `VIDTRANS_DATA_DIR` 覆盖。
- **日志**：`<userData>/logs/backend.log`；任务日志在 `data/work/<taskId>/task.log`，UI 任务详情可查看。
- **端口**：随机空闲回环端口，不占用固定 8080；如端口被外部占用不影响应用。浏览器源码模式仍默认 8080。

## 4. 本地构建与统一发布

### 4.1 前置

- Python 3.12+、uv 0.13.7+（`uv sync --group build` 安装 PyInstaller）；
- Node 22.12+、pnpm 12.18+；
- 目标平台本机构建（PyInstaller 与 electron-builder 不支持跨平台生成可执行文件）；Linux 构建需要常见 Electron 运行库（构建 AppImage 还依赖 electron-builder 自动下载的工具）；
- ffmpeg 由 `scripts/fetch_ffmpeg.py` 下载或 `--ffmpeg-source` 指定本地目录。

### 4.2 一键构建

```bash
# 当前平台；默认构建 web + PyInstaller 后端 + 下载 ffmpeg + electron-builder
uv run --group build python scripts/build_desktop.py

# 指定平台 / 复用已有 web 产物 / 本地 ffmpeg
python scripts/build_desktop.py --platform linux --skip-web --ffmpeg-source /path/to/ffmpeg
python scripts/build_desktop.py --platform win
python scripts/build_desktop.py --platform mac

# 只构建解包目录做冒烟（不生成安装包）
python scripts/build_desktop.py --platform linux --skip-web --skip-ffmpeg --electron-args --dir
```

产物在 `desktop/release/`；中间资源在 `desktop/build-resources/`（已加入 `.gitignore`）。

单独步骤：

```bash
uv run --group build pyinstaller --clean --noconfirm \
  --distpath packaging/dist --workpath packaging/build packaging/vidtrans-backend.spec
python scripts/fetch_ffmpeg.py --platform linux --dest desktop/build-resources/ffmpeg
pnpm --dir desktop lint && pnpm --dir desktop test --run && pnpm --dir desktop build
pnpm --dir desktop exec electron-builder --linux --publish never
```

### 4.3 FFmpeg 来源与许可

`scripts/fetch_ffmpeg.py` 固定使用：

| 平台 | ffmpeg | ffprobe |
| --- | --- | --- |
| Windows x64 | `ffmpeg-static` b6.1.1 `ffmpeg-win32-x64`（GPL，含 libass/libx264） | `ffprobe-static` 3.1.0 `win32/x64/ffprobe.exe` |
| Linux x64 | `ffmpeg-static` b6.1.1 `ffmpeg-linux-x64`（GPL，含 libass/libx264） | `ffprobe-static` 3.1.0 `linux/x64/ffprobe` |
| macOS arm64 | `ffmpeg-static` b6.1.1 `ffmpeg-darwin-arm64`（GPL，含 libass/libx264） | `ffprobe-static` 3.1.0 `darwin/arm64/ffprobe` |

> 三平台统一使用 `ffmpeg-static` b6.1.1（约 43–78 MiB / 平台）；`ffprobe-static`
> 为 3.1.0（其 Linux 二进制为 4.0.2 静态构建，可满足探测需求）。下载归档在 CI 中
> 直接解压，并保留各构建的许可文件。

下载后会校验 `ass` 滤镜、`libx264` 编码器与 `ffprobe -version`（仅在与目标平台相同的机器上执行），并把来源 URL、版本、SHA-256 写入 `ffmpeg/VERSION.txt`。发布包与 GPL 许可/来源说明见 [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md)；正式分发需按 GPL 提供对应源代码/许可文本。

### 4.4 发布工作流

`.github/workflows/release.yml`：

- `push` tag `v*`：Ubuntu / Windows / macOS（arm64 runner）三平台构建，上传 artifacts；`publish` job 汇总后创建 GitHub Release，Release 正文读取 `docs/releases/<tag>.md`。
- `workflow_dispatch`：只构建并上传 artifacts，不发布 Release。
- 发布前需在仓库配置 `contents: write` 权限（工作流已声明）；本仓库当前没有 GitHub remote，因此尚未实际触发。

代码签名/公证（正式公开分发前）：

- Windows：配置 `CSC_LINK` / `CSC_KEY_PASSWORD`（或证书存储）给 electron-builder，移除 `CSC_IDENTITY_AUTO_DISCOVERY=false`；
- macOS：配置 Apple Developer ID、`APPLE_ID` / `APPLE_APP_SPECIFIC_PASSWORD` / team id，并开启 hardened runtime 与 notarization；
- Linux：AppImage 可选 GPG 签名。
- 未签名时，Windows SmartScreen 与 macOS Gatekeeper 会拦截，这是预期行为。

## 5. 版本与数据

- `0.2.0`：统一桌面发布版（Electron + 冻结后端 + 内置 ffmpeg/ffprobe）。
- 桌面版与源码/Docker 共用 SQLite 队列与设置格式；将旧 `data/` 目录复制到桌面数据目录即可迁移设置、密钥、任务与输出。
- 升级桌面版：安装新版本即可；数据目录不变。删除数据目录会丢失设置/任务/密钥。
- 备份：备份 `<userData>/data`（含 `vidtrans.db`、`secret.key`、`work/`、`output/`、`cache/`、`models/`）。

## 6. 故障排查

| 现象 | 处理 |
| --- | --- |
| 启动后提示“后端启动失败” | 打开 `<userData>/logs/backend.log` 查看后端错误；确认内置 `resources/backend` 与 `resources/ffmpeg` 存在 |
| Windows 无法启动（SmartScreen） | 更多信息 → 仍要运行；或按 §4.4 配置签名 |
| macOS 提示“已损坏/无法验证开发者” | 系统设置 → 隐私与安全性 → 仍要打开；或 `xattr -dr com.apple.quarantine /Applications/Video\ Translator.app` |
| Linux 启动报缺少 GTK/ATK 库 | 安装 `libgtk-3-0 libatk1.0-0 libatk-bridge2.0-0 libatspi2.0-0 libnss3 libxss1 libgbm1` |
| 任务卡在 ASR | 首次本地 ASR 会下载模型；检查磁盘与网络；设置页可改用云 ASR |
| 字幕硬压失败 | 检查内置 ffmpeg 是否含 libass：`resources/ffmpeg/ffmpeg -filters \| grep ass`；查看任务日志 |
| 端口/浏览器问题 | 桌面版使用随机本地端口，无需固定 8080；源码模式默认 8080 |

## 7. 已验证范围

- 本环境（Linux x64）：PyInstaller sidecar 构建并运行 `--version` / `check` / `serve`（health、options、SPA `/`、`/history`）；Electron 解包构建与最终 `VideoTranslator-0.2.0-linux-x86_64.AppImage`（371 MiB）/ `VideoTranslator-0.2.0-linux-x64.tar.gz`（413 MiB）构建成功；AppImage 内 `.desktop` 与 `video-translator.png` 存在，资源包含 backend、web/dist、ffmpeg/ffprobe、许可与图标；desktop 单元测试 8 passed、TypeScript 编译通过；`scripts/fetch_ffmpeg.py` 的 ffmpeg-static 下载/解压/校验路径在 Linux 实测通过（ffmpeg 7.0.2 + ffprobe 4.0.2，libass/libx264 校验通过）。
- **打包 AppImage 的 Xvfb 冒烟（Linux）**：在临时 GTK/ATK 运行库环境下启动 AppImage；Electron 主进程成功启动内置 frozen backend，日志显示 `Uvicorn running`、`GET /api/v1/health 200`、`GET / 200`、前端 JS/CSS/字体资源 200、`GET /api/v1/auth/status 200`、`GET /api/v1/options 200`；窗口进程在 20 秒超时内保持运行，退出后无孤儿后端进程。该测试未截屏、未做人工视觉检查。
- 未验证：Windows / macOS 构建与运行（由 GitHub Actions release 工作流首次执行；release 工作流已加入 Linux Xvfb 冒烟）、真实桌面视觉验收 / 三视口截图、代码签名与公证、真实云 Key / Cookie / GPU / S3 / WebDAV。
- 因此 `v0.2.0` 合并后仍建议先触发 `workflow_dispatch` 验证三平台构建，再打标签发布。
