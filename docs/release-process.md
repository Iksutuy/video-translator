# 发布流程（Release Process）

> 仓库：https://github.com/Iksutuy/video-translator；`v0.2.0` 已通过 [Release run](https://github.com/Iksutuy/video-translator/actions/runs/52099437964) 发布：[https://github.com/Iksutuy/video-translator/releases/tag/v0.2.0](https://github.com/Iksutuy/video-translator/releases/tag/v0.2.0)。发布工作流在 GitHub Actions 运行；签名、标签/分支保护和 `release` 审批等可选设置见文末「GitHub 仓库设置」。
>
> 相关文档：[桌面版与统一发布](desktop.md)、[发布说明 0.2.0](releases/v0.2.0.md)、[第三方许可](../THIRD_PARTY_NOTICES.md)。

## 1. 版本与标签策略

- 使用语义化版本，标签格式严格为 `vMAJOR.MINOR.PATCH`（例如 `v0.2.0`）；不接受 `v0.2`、`v0.2.0-beta.1` 等格式。
- 四处版本号必须完全一致，标签去掉 `v` 后也必须等于版本号：
  - `pyproject.toml` 的 `[project].version`
  - `src/vidtrans/__init__.py` 的 `__version__`
  - `web/package.json` 的 `version`
  - `desktop/package.json` 的 `version`
- 每个标签必须有非空的发布说明 `docs/releases/<tag>.md`（例如 `docs/releases/v0.2.0.md`），正文按「新增 / 变更 / 修复 / 注意事项」组织。
- 发布说明、版本号与标签在同一次提交中更新；发布后不移动已公开的标签。需要修复时递增补丁版本重新发布。

本地自检：

```bash
uv run python scripts/check_release_version.py --tag v0.2.0
# workflow_dispatch 或开发中只检查清单一致性：
uv run python scripts/check_release_version.py
```

## 2. 发布前检查清单

1. 更新四处版本号、`docs/releases/<tag>.md`，并在相关文档/README 记录变更。
2. 本地运行完整校验：`uv run pytest -q`（需要 `ffmpeg`/`ffprobe` 在 `PATH`，并安装 CJK 字体）、`uv run ruff check`、`uv run mypy src`、`pnpm --dir web lint && pnpm --dir web test --run && pnpm --dir web build`、`pnpm --dir desktop lint && pnpm --dir desktop test --run && pnpm --dir desktop build`。
3. 本地按目标平台构建并验证（至少验证 Linux；Windows/macOS 由 CI 覆盖）：

   ```bash
   uv run --group build python scripts/build_desktop.py --platform linux
   uv run python scripts/verify_desktop_bundle.py --platform linux
   uv run python scripts/generate_release_checksums.py --platform linux
   (cd desktop/release && sha256sum -c SHA256SUMS-linux.txt)
   ```

4. 推送代码后，先在 Actions 手动触发一次 `Release`（`workflow_dispatch`）做三平台构建演练，确认全部 artifact 和日志正常。
5. 推送标签（`git tag vX.Y.Z && git push origin vX.Y.Z`），等待 `publish` job 创建 GitHub Release。
6. 按第 8 节做发布后验证。

## 3. 工作流结构与门禁

`.github/workflows/release.yml` 的 job 顺序与门禁：

| Job | Runner | 作用 / 门禁 |
| --- | --- | --- |
| `validate` | ubuntu-latest | 先跑全部校验，任一失败则后续构建不启动 |
| `build-desktop` | `ubuntu-latest` / `windows-latest` / `macos-latest`（当前 arm64） | 三平台构建，产物校验与校验和生成 |
| `publish` | ubuntu-latest | 仅 `push` 标签 `v*` 时发布 GitHub Release |

`validate` 包含：

- 安装 `ffmpeg`、`fonts-noto-cjk`；
- `uv sync --frozen --group build`；
- 标签推送时执行 `check_release_version.py --tag <tag>`（校验标签格式、四处版本号、发布说明）；`workflow_dispatch` 只执行不带 `--tag` 的清单一致性检查；
- 后端完整测试 `uv run pytest -q`（ffmpeg 在 `PATH`）、`ruff check`、`mypy src`；
- 前端 lint / test / build，桌面壳 lint / test / build（`ELECTRON_SKIP_BINARY_DOWNLOAD=1`，不下载 Electron 二进制）。

`build-desktop` 每个平台构建后依次：

1. `scripts/verify_desktop_bundle.py --platform <platform>`：检查解包目录中的后端、`web/dist/index.html`、内置 `ffmpeg`/`ffprobe`、`LICENSE`、`THIRD_PARTY_NOTICES.md`；随后用临时数据目录与内置媒体工具运行冻结后端 `--version` 和 `check`，要求 JSON 报告 `ok: true`。
   - 因为 `check` 需要 CJK 字体：Linux 构建 job 额外安装 `fonts-noto-cjk`；Windows 构建 job 在 `verify` 前把用户级 Noto Sans CJK SC 安装到 `%LOCALAPPDATA%\Microsoft\Windows\Fonts`（并写入 HKCU Fonts 注册表）；macOS 使用系统自带中文字体。
2. `scripts/generate_release_checksums.py --platform <platform>`：生成 `SHA256SUMS-<platform>.txt`。
3. Linux 额外运行 Xvfb 下的 Electron 冒烟（`desktop/release/linux-unpacked/video-translator`，检查后端日志中的 `Uvicorn running`、`/api/v1/health`、`/api/v1/options`）。
4. 上传该平台安装包、归档、`.blockmap`、`latest*.yml` 与校验和文件。

macOS 构建必须使用 **arm64** runner（当前 `macos-latest` 映射到 arm64；`macos-15` 也是 arm64，但队列可能更长；绝不能用 `macos-15-intel`）。PyInstaller 不能交叉编译冻结后端，`desktop/electron-builder.yml` 也只构建 arm64 产物。

`publish` 门禁：

- 条件为 `github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')`；`workflow_dispatch` 即使在标签 ref 上触发也只构建、不发布。
- 校验发布说明文件存在且非空；
- 要求 `SHA256SUMS-linux.txt`、`SHA256SUMS-win.txt`、`SHA256SUMS-mac.txt` 均存在，并对全部 `SHA256SUMS-*.txt` 执行 `sha256sum --strict -c`；
- 使用 `docs/releases/<tag>.md` 作为正文创建 GitHub Release，上传 `dist/**`，`fail_on_unmatched_files: true`。

## 4. workflow_dispatch 演练（只构建）

GitHub Actions → Release → **Run workflow**，选择 `main` 分支运行：

- 执行 `validate` 与三平台构建、产物校验、校验和生成；
- 不运行 `publish`（条件要求 `push` 事件）；
- 在 workflow run 底部下载 `VideoTranslator-linux` / `VideoTranslator-win` / `VideoTranslator-mac` artifact 检查；
- 即使手动选择了标签 ref，也不会发布 Release，只做构建验证。

## 5. 产物与校验和

| 平台 | 产物 |
| --- | --- |
| Windows x64 | `VideoTranslator-<version>-win-x64.exe`、`VideoTranslator-<version>-win-x64.zip` |
| macOS arm64 | `VideoTranslator-<version>-mac-arm64.dmg`、`VideoTranslator-<version>-mac-arm64.zip` |
| Linux x64 | `VideoTranslator-<version>-linux-x86_64.AppImage`、`VideoTranslator-<version>-linux-x64.tar.gz` |

每个平台另有 `SHA256SUMS-<platform>.txt`，格式为 `<sha256>  <filename>`，按文件名排序，只包含发布目录顶层的安装包/归档/`.blockmap`/`latest*.yml`/`latest*.yaml`；校验和文件自身、`builder-debug*`、`builder-effective-config*`、子目录与无关文件不参与。

本地验证：

```bash
cd desktop/release
sha256sum -c SHA256SUMS-linux.txt   # macOS: shasum -a 256 -c SHA256SUMS-linux.txt
```

发布后可用 `gh release download v<version> --repo <owner>/<repo>` 下载资产后再次校验。注意 `latest*.yml` 目前仅在 electron-builder 生成时存在，工作流上传规则已兼容其缺失。

## 6. 代码签名与公证

当前发布**未使用 Developer ID/商业证书签名、未公证**：构建设置 `CSC_IDENTITY_AUTO_DISCOVERY=false`；`desktop/electron-builder.yml` 的 mac 配置为 `identity: "-"`（ad-hoc 签名，便于 Apple Silicon 本机启动，但仍未公证）、`hardenedRuntime: false`，并通过 `signIgnore: ["Contents/Resources/backend/"]` 让 electron-builder 跳过对 PyInstaller 自带 ad-hoc 签名的后端再次签名（否则嵌套 `Python.framework` 会报 `bundle format is ambiguous`）。Windows SmartScreen 与 macOS Gatekeeper 会拦截，这是预期行为；正式公开分发前按以下步骤启用。签名材料只放 GitHub Secrets，绝不提交到仓库。

- Windows（证书 `.pfx`，可用 base64 内容或路径）：
  - Secrets：`WIN_CSC_LINK`、`WIN_CSC_KEY_PASSWORD`；
  - 在 `build-desktop` 的 Build 步骤中把这两个 secret 映射为 electron-builder 的 `CSC_LINK` / `CSC_KEY_PASSWORD`（electron-builder 也直接读取 `WIN_CSC_LINK` / `WIN_CSC_KEY_PASSWORD`，且优先于 `CSC_*`），并移除 `CSC_IDENTITY_AUTO_DISCOVERY=false`。
- macOS（Developer ID Application 证书 `.p12`）：
  - Secrets：`MAC_CSC_LINK`、`MAC_CSC_KEY_PASSWORD`（映射为 electron-builder 读取的 `CSC_LINK`、`CSC_KEY_PASSWORD`）；
  - 公证 Secrets：`APPLE_ID`、`APPLE_APP_SPECIFIC_PASSWORD`、`APPLE_TEAM_ID`（或使用 App Store Connect API Key：`APPLE_API_KEY`、`APPLE_API_KEY_ID`、`APPLE_API_ISSUER`，以 electron-builder 版本支持为准）；
  - 修改 `desktop/electron-builder.yml`（不在本流程文件范围内）：将 `mac.identity: "-"` 替换为 Developer ID Application identity（或交给 `CSC_LINK` 自动发现），开启 `hardenedRuntime: true` 并启用 notarization；构建步骤移除 `CSC_IDENTITY_AUTO_DISCOVERY=false` 并映射上述环境变量。
- Linux：AppImage 可选 GPG 签名；当前未配置，如需签名请单独管理密钥与签名步骤。

## 7. 构建来源证明（Provenance）

当前**未启用** GitHub artifact attestations：本仓库为公开仓库，支持该能力，但尚未添加 `id-token` / `attestations` 权限与步骤；启用前请在公开仓库/Enterprise 条件下验证。

如后续仓库为公开仓库（或 Enterprise Cloud），可在 `build-desktop` job 增加权限 `id-token: write`、`attestations: write`（`contents: read`），在生成校验和后执行：

```yaml
- uses: actions/attest-build-provenance@v2
  with:
    subject-checksums: desktop/release/SHA256SUMS-${{ matrix.platform }}.txt
```

发布后用 `gh attestation verify <artifact> --repo <owner>/<repo>` 验证来源。

## 8. 发布后验证

1. Release 页面标题、标签、正文（`docs/releases/<tag>.md`）正确，三平台资产和三个 `SHA256SUMS-*.txt` 齐全。
2. 下载资产并校验 SHA-256；确认 `VideoTranslator-<version>-...` 版本号与标签一致。
3. 抽查安装包：Windows 安装/便携 zip 可启动；macOS dmg/zip 解压后按 Gatekeeper 提示打开（未使用 Developer ID 签名/未公证时）；Linux AppImage 可执行、tar.gz 解压后运行。至少验证 `resources/backend/vidtrans-backend --version` 与 `--platform linux` 的 Xvfb 冒烟日志。
4. 检查 `resources/ffmpeg/ffmpeg -encoders` 含 `libx264`、`-filters` 含 `ass`，并履行 `THIRD_PARTY_NOTICES.md` 的 FFmpeg GPL 义务。

## 9. 回退与撤回发布

- 发现严重问题时优先在 GitHub Release 页面删除该 Release（或改为草稿并说明），避免继续分发有问题的资产。
- 若需同时撤回标签且确认无人依赖：

  ```bash
  gh release delete v<version> --repo <owner>/<repo> --yes
  git push origin :refs/tags/v<version>
  git tag -d v<version>
  ```

- 常规修复走新补丁版本（例如撤回 `v0.2.0` 后发布 `v0.2.1`），不要强制移动已公开标签；对已下载用户说明回退到上一版本并先备份数据目录（`<userData>/data`）。
- 仅工作流偶发失败、资产本身无误时，在 Actions 中 **Re-run failed jobs**（保留 `push` 事件语义，可重新进入 `publish`），无需重打标签。

## 10. 失败处理

- **validate 失败**：没有构建与发布；根据日志修复（版本/发布说明不匹配、测试/类型/lint/前端或桌面壳失败）。仅当该标签从未推送/发布时，才可在修复后移动并重新推送标签；一旦标签已公开，递增补丁版本重新发布。
- **单平台 build-desktop 失败**：`publish` 因 `needs` 不满足而跳过，仓库不会出现半成品 Release；修复后重跑或发布新版本。检查 `verify_desktop_bundle.py` 输出中的缺失文件/`check` 必需项失败（Linux 确认已装 CJK 字体；Windows 确认 Noto Sans CJK 字体安装步骤成功）。
- **校验和或发布说明检查失败**：`publish` 在创建 Release 前退出；修复后重跑。若 Release 已创建但资产不完整，先在 Releases 页面删除该 Release，再重跑工作流或发布新补丁版本。
- **签名/公证失败**：检查 Secrets 名称、证书有效期与 Apple 公证凭据；未配置签名时保持未签名构建，不要用临时证书顶替正式证书。

## 11. 必需的 GitHub 仓库设置

1. 仓库已创建并添加 `origin`：https://github.com/Iksutuy/video-translator；推送 `main` 与 `v*` 标签可触发发布。
2. Workflow permissions：仓库已设置 `default_workflow_permissions=write`；工作流仍按最小权限运行，仅 `publish` job 请求 `contents: write`。
3. 标签保护 / Rulesets：**尚未设置**。建议保护 `v*` 标签，限制仅发布维护者可创建、移动或删除，禁止强制更新与删除。
4. 分支保护：**尚未设置**。建议保护 `main`，要求 CI 通过后再合并与打标签。
5. `release` Environment 已创建（无 required reviewers，故标签推送可自动发布）。如需人工审批，在 Settings → Environments → `release` 添加 Required reviewers；如需保护签名构建，可将签名 Secrets 放到环境或给 build job 增加审批。
6. Actions 已启用；`GITHUB_TOKEN` 由工作流 `publish` job 的 `contents: write` 权限创建 Release。
