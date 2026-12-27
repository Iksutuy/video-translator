# GitHub 发布流程加固实现计划

> **面向 AI 代理的工作者：** 必需子技能：使用 subagent-driven-development（本计划由独立子代理并行实现、主代理集成）或 executing-plans。步骤使用复选框（`- [ ]`）跟踪进度。

**目标：** 把 v0.2.0 的 GitHub Release 从“能构建并上传”提升为带版本校验、测试门禁、产物校验、校验和、来源证明、发布后验证与回滚手册的可重复发布流程。

**架构：** 新增三个自包含 Python 发布脚本（版本校验、产物校验、校验和），由 `.github/workflows/release.yml` 在 `validate → build-desktop(matrix) → publish` 三阶段调用；发布前跑完整测试门禁，三平台构建后先校验解包产物再上传，标签触发才创建 Release，手动触发只产出构建物。发布操作手册独立成 `docs/release-process.md`。

**技术栈：** GitHub Actions、Python 3.12 标准库、Electron Builder、PyInstaller、pnpm、uv。

**规格：** 本次用户请求“继续推进完善、积极分派子代理、边推进边 Review、做好验收和门禁、完善 GitHub 发布流程”；当前仓库 `main` HEAD `5ad823a`、本地标签 `v0.2.0`、无 GitHub remote。

## 全局约束

- 不提交构建产物、密钥、证书；签名材料只通过 GitHub Secrets 注入。
- 工作流默认最小权限；只有 `publish` 需要 `contents: write`；`workflow_dispatch` 绝不发布 Release。
- 所有标签/版本必须与 `pyproject.toml`、`src/vidtrans/__init__.py`、`web/package.json`、`desktop/package.json` 一致，并存在 `docs/releases/<tag>.md`。
- 现有测试、lint、类型检查、构建门禁不得削弱；不删除/跳过失败测试。
- 跨平台（Windows/macOS/Linux）路径与 shell 命令必须在目标平台可执行；不假设 GNU 工具存在于 macOS。
- 发布流程在本地只能做 YAML/脚本/单测/产物校验；云端三平台构建仍需 GitHub 运行器验证。

## 审查重点（Review Focus）

1. 标签与清单版本不一致时发布门禁应阻止构建。
2. 缺少 release notes 文件时 `publish` 应失败而不是创建空正文 Release。
3. 产物缺失、校验和不匹配时发布应失败，不能部分上传。
4. `workflow_dispatch` 不能意外创建/覆盖 GitHub Release。
5. 三平台解包目录/可执行文件名、带空格路径（macOS `Video Translator.app`）必须被正确解析。

## Baseline（2026-12-27）

- `git status --short`：干净；分支 `main`；HEAD `5ad823a`；tag `v0.2.0`；无 remote。
- 已有验证：后端 448 passed、ruff/mypy 通过；前端 178 tests；desktop 8 tests；`vidtrans check` exit 0；Linux AppImage 371 MiB / tar.gz 413 MiB；打包 AppImage 在 Xvfb 下的 Electron 后端/SPA 烟雾通过。
- 未验证：Windows/macOS 实际构建运行、真实桌面视觉截图、签名/公证、真实云 Key/Cookie/GPU/S3/WebDAV。

---

## Task 1：发布校验脚本与测试（release-flow-agent）

- [x] 写 `scripts/check_release_version.py`：semver 标签校验 + 四处清单版本一致性 + release notes 存在性。
- [x] 写 `scripts/verify_desktop_bundle.py`：三平台解包资源定位、静态文件检查、冻结后端 `--version`/`check` 运行。
- [x] 写 `scripts/generate_release_checksums.py`：确定性 `SHA256SUMS-<platform>.txt`。
- [x] 写 `tests/test_release_scripts.py`，覆盖红-绿边界：错误 semver、版本不一致、缺 release notes、空产物、三平台目录发现、校验和。
- [x] 验证：`uv run pytest -q tests/test_release_scripts.py`、`ruff`、`mypy src`。

## Task 2：工作流门禁（release-flow-agent）

- [x] `.github/workflows/release.yml` 增加 `validate` job：版本校验、后端全量测试、ruff/mypy、前端 lint/test/build、桌面 lint/test/build。
- [x] `build-desktop` 依赖 `validate`；三平台构建后运行 `verify_desktop_bundle.py` 与 `generate_release_checksums.py`；保留 Linux Xvfb 烟雾。
- [x] `publish` 仅标签触发；下载 artifacts、校验所有校验和、检查 release notes、创建 GitHub Release。
- [x] 权限最小化：默认 `contents: read`；`publish` 单独 `contents: write`；如需 attestation，显式声明权限。
- [x] 验证：PyYAML 解析；`shellcheck`（如可用）；脚本在本地 Linux 产物/模拟目录上运行。

## Task 3：桌面包独立审查（desktop-reviewer）

- [x] 审查 `desktop/src/main.ts`、`runtime.ts`、`electron-builder.yml`、`packaging/` 的发布风险并修复高置信问题。
- [x] 增补可测的回归测试；`pnpm --dir desktop lint/test --run/build`。
- [x] 不重建 1GB 产物，除非发现阻塞缺陷；记录未运行项。

## Task 4：文档与发布手册（docs-release-reviewer + release-flow-agent）

- [x] `docs/release-process.md`：发布清单、门禁、手工触发、标签发布、签名密钥、校验和/来源证明、发布后验证、回滚/撤版、失败处理、GitHub 设置。
- [x] README / `docs/desktop.md` / 用户指南 / 发布说明与新流程一致，Windows 使用步骤可复制执行。
- [x] 链接检查；不引用不存在的文件或命令。

## Task 5：集成、独立评审与门禁（主代理）

- [x] 审阅所有子代理 diff，处理 Important/Critical 意见。
- [x] 运行全量门禁：后端 pytest/ruff/mypy；前端 lint/test/build；desktop lint/test/build；`vidtrans check`；新脚本单测；YAML 解析；脚本本地 dry-run。
- [x] 独立 review 子代理审查最终 diff（含工作流、脚本、文档）；阻塞项修复并复跑。
- [x] 提交（可拆分脚本/工作流/文档），更新 `v0.2.0` 标签到最终提交（未推送、无 remote），记录证据与未决项。
- [x] 不实际创建 GitHub Release、不推送、不伪造云端三平台运行结果。

## 验收条件

- 新脚本有通过的自动化测试；`release.yml` 逻辑上满足 `validate → build → verify → checksums → publish`，且 dispatch 不发布。
- 本地所有既有门禁通过；产物校验/校验和脚本能在已有 Linux 产物（或真实解包目录）上给出证据。
- 文档准确区分“本地已验证 / GitHub 运行器待验证 / 需签名”。
- 最终 `git status` 干净，main 与 tag 指向同一提交，未推送状态明确。
