# 前端视觉与交互规范：Pop Material（波普 × Material 3）

- 日期：2026-12-27
- 适用范围：`web/` 全部页面与组件
- 关联：[设计方案](design.md) · [实施计划](plans/2026-12-27-video-translator-implementation.md) · [色值令牌](ui-tokens.json)

## 1. 方向

**Pop Material = Material 3 的语义化配色与可用性 + 波普艺术的平面、粗描边、半调网点、硬投影和贴纸感。**

- **M3 负责“能不能用”**：颜色角色（primary / on-primary / surface / container / outline / error）、明暗主题、形状与状态、对比度。
- **波普负责“有没有个性”**：高饱和色块、2px 墨线、硬边偏移投影、Ben-Day 网点、星爆贴纸、漫画分镜式卡片、粗体展示字。
- 不堆装饰：正文区域、设置表单、日志区保持安静；装饰集中在首页 Hero、状态徽章、空状态、进度与任务卡片。
- 中文为主，英文/数字用展示字体；所有文案为简体中文。

## 2. 颜色

### 2.1 生成方式

- 使用 [Material Color Utilities](https://github.com/material-foundation/material-color-utilities)（Python `materialyoucolor` 3.1.2）从三个源色生成 M3 角色：`DynamicScheme(spec_version="2021", variant=VIBRANT)`，配三套自定义 TonalPalette 与中性色度 4 / 8；角色值由 `MaterialDynamicColors` 读取（包含库附带的 dim 角色）。
- 源色：**Pop Pink `#FF2D95`**（primary 调色板）、**Cyber Cyan `#00C2FF`**（secondary）、**Lemon `#FFD400`**（tertiary）。
- **`docs/ui-tokens.json` 是唯一令牌来源并已冻结**（颜色 + effects + shape + typography + custom-semantic + pop）。生成配方仅用于审计；如重生成，必须重新跑对比度测试并同步 `tokens.css`，否则不得替换现有值。
- 完整 53 个角色（light / dark）见 [ui-tokens.json](ui-tokens.json)；`scripts/generate_ui_tokens.py` 生成 CSS 变量，禁止在组件中手写色值。
- 这是静态 Material 3 配色（非壁纸动态取色）；支持 light / dark 两套，跟随系统并可手动切换。

### 2.2 关键角色（light）

| 角色 | 值 | 用途 |
| --- | --- | --- |
| primary | `#B90067` | 主按钮填充、活动状态、链接 |
| on-primary | `#FFFFFF` | primary 上的文字 / 图标 |
| primary-container | `#FFD9E3` | 主色浅底徽章、选中态 |
| on-primary-container | `#8D004E` | primary-container 上的文字 |
| secondary | `#006688` | 次按钮、焦点环 |
| secondary-container | `#C2E8FF` | 次级浅底、信息提示 |
| tertiary | `#715D00` | 强调文字 / 图标 |
| tertiary-container | `#FFE177` | 高亮块、警告以外的高能标签 |
| surface | `#FFF8F8` | 页面底色 |
| surface-container-lowest … highest | `#FFFFFF` → `#EBE0E1` | 卡片、面板层级 |
| on-surface / on-surface-variant | `#201A1C` / `#514347` | 主文字 / 次文字 |
| outline | `#837377` | 交互控件边界、分隔线（对 surface 4.28:1） |
| outline-variant | `#D5C2C6` | 仅装饰性分隔（对 surface 1.62:1，不做控件边界） |
| error / error-container | `#BA1A1A` / `#FFDAD6` | 错误 |
| inverse-surface | `#352F30` | 反色提示、Toast |

### 2.3 关键角色（dark）

| 角色 | 值 |
| --- | --- |
| primary / on-primary | `#FFB0CA` / `#640035` |
| primary-container / on-primary-container | `#8D004E` / `#FFD9E3` |
| secondary / on-secondary | `#75D1FF` / `#003548` |
| secondary-container / on-secondary-container | `#004D67` / `#C2E8FF` |
| tertiary / on-tertiary | `#EBC300` / `#3B2F00` |
| tertiary-container / on-tertiary-container | `#554500` / `#FFE177` |
| surface / on-surface | `#171213` / `#EBE0E1` |
| on-surface-variant | `#D5C2C6` |
| outline | `#9E8C90` | 交互控件边界，分隔线（对 surface 5.84:1） |
| outline-variant | `#514347` | 仅装饰性分隔（对 surface 1.98:1） |

> 其余角色（surface-container-*、inverse、fixed、dim 等）全部从 `docs/ui-tokens.json` 读取。

### 2.4 波普品牌色（M3 自定义颜色角色）

这些是 M3 允许的“自定义颜色”，不替代语义角色；用于大色块、贴纸、装饰条，**文字一律用 on-pop-* 的墨色**。

| Token | 值 | 文字色 | 对比度（文字/底） | 用法 |
| --- | --- | --- | --- | --- |
| pop-pink | `#FF2D95` | pop-ink `#111111` | 5.45:1 | 首页主视觉、完成徽章 |
| pop-cyan | `#00C2FF` | pop-ink | 9.14:1 | 解析卡片、信息块 |
| pop-yellow | `#FFD400` | pop-ink | 13.19:1 | 高亮贴纸、运行中状态 |
| pop-red | `#FF3B30` | pop-ink | 5.32:1 | 强调数字、危险装饰（错误文字仍用 M3 error） |
| pop-paper | `#FFF7E6` | pop-ink | 17.71:1 | 波普纸感卡片底（light） |
| pop-ink | `#111111` | pop-paper | 17.71:1 | 墨线、硬投影、深色装饰 |

- 禁止在 pop-pink / pop-cyan / pop-red 上放白色小字（对比度不足）；白色只放在 M3 primary / secondary / error 等通过校验的 `on-*` 组合上。
- 自定义语义色：success（light `#2E7D32` / on `#FFFFFF`，container `#C8E6C9` / on `#1B5E20`）与 warning（light `#805600` / on `#FFFFFF`，container `#FFE082` / on `#3E2E00`），dark 对应值见 tokens JSON；均已 ≥4.5:1。
- 状态不能只靠颜色：必须同时有文字或图标（如“运行中”“成功”）。

### 2.5 主题规则

- 颜色与特效只通过 CSS 变量引用：`var(--md-sys-color-primary)`、`var(--pop-pink)`、`var(--pop-line)`；Tailwind 只做变量映射（`bg-primary`、`border-pop-line` 等）。组件中不允许出现裸 hex / rgb。
- effects 令牌按主题取值（见 tokens JSON）：浅色 `pop-line = #111111`、深色 `pop-line = #F5E9E1`（奶油线）；`pop-shadow-color` 浅色 `#111111`、深色 `#000000`；深色下 pop 色块仍用墨色文字。
- 主题选择：`:root` 为 light（`color-scheme: light`）；`@media (prefers-color-scheme: dark)` 仅在未显式指定 `data-theme` 时生效；`[data-theme="light"]` 与 `[data-theme="dark"]` 必须显式覆盖系统媒体查询。
- 页面背景：`surface`；卡片：`surface-container-low` / `surface-container`；Hero 使用 pop 色块 + 半调网点，不把网点铺在正文后面。
- 焦点环：3px `secondary` + 2px 偏移（对 surface 6.15:1 / 深色 10.88:1）；悬停不得只改变颜色（加位移 / 阴影变化）。
- 交互控件（输入框、按钮、下拉、焦点环）的边界必须使用 `outline` 或 `secondary`（≥3:1）；`outline-variant` 只用于装饰性分隔线。

## 3. 字体与排版

| 令牌 | 字体 | 用途 |
| --- | --- | --- |
| font-display | `Archivo Black`（拉丁）+ 900 字重 CJK 回退 | 首页大标题、数字、徽章 |
| font-body | `Space Grotesk Variable`（拉丁）+ `Noto Sans SC` / `PingFang SC` / `Microsoft YaHei` | 正文、表单、按钮 |
| font-mono | `JetBrains Mono Variable` 或系统等宽 | 日志、命令、技术信息 |

- 通过 `@fontsource` 自托管 `Archivo Black`、`Space Grotesk Variable`（可选 `JetBrains Mono Variable`）；CJK 使用系统字体回退，避免打包超大中文字体。
- 字号/行高使用 `--text-display`、`--text-headline`、`--text-title`、`--text-body`、`--text-label`、`--text-caption` 令牌；最小正文 16px，移动端不缩小到 14px 以下；CJK 行高 ≥1.6。
- 标题可全大写拉丁 + 中文并列（如 “READY / 开始翻译”），但不要牺牲信息层级。
- 字体授权：Archivo Black、Space Grotesk、JetBrains Mono 均为 OFL；部署时保留许可声明。

## 4. 形状、描边、投影与图案

- 圆角令牌沿用 M3：`shape-xs 4px`、`shape-sm 8px`、`shape-md 12px`、`shape-lg 16px`、`shape-xl 28px`；按钮用 `shape-full`。
- **墨线**：`--pop-line-width: 2px`；大卡片可用 3px；输入框聚焦 3px。
- **硬投影**：`box-shadow: var(--pop-shadow-x) var(--pop-shadow-y) 0 var(--pop-shadow-color)`，默认 4px/4px，卡片 6px/6px；不使用 M3 柔和 elevation 作为主要层级。
- **半调网点**：CSS `radial-gradient(var(--pop-dot-color) var(--pop-dot-size), transparent var(--pop-dot-size))` + `background-size: var(--pop-dot-gap)`；`pop-dot-size` / `pop-dot-gap` 来自 effects 令牌；只用于 Hero、空状态、进度背景。
- **星爆贴纸**：SVG / `clip-path` 的 12 角星爆，`aria-hidden`，用于 Logo、完成态、“NEW”标签；不要用来承载关键文字。
- **分镜条**：任务卡片顶部 6px 色条；进度条可用分段块；避免渐变和拟物纹理。
- 动效：hover 位移 2px、按钮按压 1px、进度条纹；遵守 `prefers-reduced-motion: reduce`（移除位移与循环动画）。

## 5. 组件规范

### 5.1 基础组件（`web/src/components/ui/`）

| 组件 | 外观 | 状态与要求 |
| --- | --- | --- |
| Button | filled（primary 底 + 墨线 + 硬投影）、tonal、outlined、text、danger；高度 44px | hover 位移、active 按压、disabled 降饱和、loading 保留宽度；键盘焦点环 |
| IconButton | 44×44，圆形/方形 | aria-label；tooltip |
| TextField / TextArea | surface-container-lowest 底、2px 描边、圆角 12px | label、helper、error、字符计数（如 glossary）；错误用 error 文字 + 图标 |
| Select | M3 下拉 + 墨线 | 键盘可用；选项来自 `/options`，不硬编码 |
| Checkbox / Switch | M3 形状，墨线 | 44px 点击区；label 可点击 |
| Chip / Badge | 圆角 full，墨线；状态 chip 含图标 | queued / running / succeeded / failed / cancelled 映射到 M3 角色 |
| Card | surface-container + 2px 墨线 + 6px 硬投影 + 16px 圆角 | 可交互卡片有 hover；不可交互不加 cursor |
| Dialog | 居中，遮罩用 scrim，顶部 6px 色条 | Escape 关闭、焦点陷阱、返回焦点 |
| Toast / Snackbar | inverse-surface 或 success/error 容器 | 自动消失但可读屏；错误不自动消失 |
| Tabs | 顶部或分段 pill | 活动项 primary-container + 墨线 |
| Progress | 线性进度 + 分段/条纹 | `role=progressbar`、aria-valuenow；终态停止动画 |
| Stepper | 阶段编号贴纸 + 连接线 | 每阶段状态文字；当前阶段星爆/高亮 |
| Skeleton | 浅色块 + 网点 | 减少动效时静态 |

### 5.2 布局与页面

- **AppShell**：左侧/顶部导航（`译制台`、`任务`、`设置`），右侧主题切换与能力徽章（云 ASR / 云翻译 / 本地 GPU 可用）；移动端底部 Tab。
- **首页**：
  1. Hero 分镜面板：大标题 + 一句说明 + 星爆装饰；URL 输入是首屏最大控件。
  2. 解析结果卡片：封面、标题、时长、平台、字幕语言 chip。
  3. 选项区：三个分镜卡片——字幕来源 / 翻译与 TTS / 输出与上传；可折叠“高级”（模型、术语表）。
  4. 底部粘性操作条：预计时长/能力提示 + “开始翻译”主按钮。
- **任务详情**：顶部状态卡（标题 + 状态 chip + 取消/重试）；阶段 Stepper；总进度；当前阶段日志（等宽、可折叠）；产物下载；上传位置。
- **历史**：按日期分组的任务卡片；状态过滤；空状态用波普贴纸插画（CSS/SVG）。
- **设置**：分区卡片（LLM / 云 ASR / 云 TTS / 本地 ASR / 上传 / Cookie）；密钥只显示掩码；每个 provider 有“测试连接”；保存按钮固定在分区底部。
- 所有页面：加载、空、错误、成功四态齐全；错误信息给下一步操作（例如“更新 Cookie 后重试”）。

### 5.3 状态色映射

| 状态 | 背景 / 文字 | 附加图标 |
| --- | --- | --- |
| queued | secondary-container / on-secondary-container | 时钟 |
| downloading / running | tertiary-container / on-tertiary-container | 旋转/条纹 |
| succeeded | success-container / on-success-container | 对勾 + 星爆 |
| failed | error-container / on-error-container | 警示 |
| cancelled | surface-container-high / on-surface-variant | 暂停 |

## 6. 无障碍

- 所有 `on-*` 文本组合满足 WCAG AA（正文 ≥4.5:1，大号 ≥3:1）；`docs/ui-tokens.json` 的生成与校验脚本必须包含对比度检查测试。
- 键盘可完成全流程；弹窗焦点陷阱；关闭后焦点归还；拖拽不是唯一操作方式。
- 进度、错误、任务状态用 `aria-live="polite"` / `role="status"`；日志面板可滚动。
- 支持 `prefers-reduced-motion`；支持 `prefers-color-scheme` + 手动主题切换并持久化。
- 文本可缩放至 200% 不破版；触摸目标 ≥44×44px；颜色不是唯一信息载体。
- 表单错误与字段关联（`aria-describedby`），错误摘要可聚焦。

## 7. 实现约束与验收

- **令牌来源**：`docs/ui-tokens.json`（唯一来源，包含颜色 / effects / shape / typography）→ `scripts/generate_ui_tokens.py` → `web/src/styles/tokens.css`；包含 `:root`、`[data-theme="light"]`、`[data-theme="dark"]` 与媒体查询兜底；测试校验生成结果与源一致。
- **Tailwind**：只扩展语义名（`primary`、`on-primary`、`surface-container-high`、`pop-pink` 等）到 CSS 变量；禁止组件内 `bg-[#...]`、`text-[#...]`、`w-[...]` 之类的魔法值。
- **页面骨架测试**：首页解析→选项→开始；任务详情 SSE 进度与取消；设置密钥脱敏；主题切换。
- **视觉验收**：Chrome / Safari / Firefox 最新稳定版；1440px、1024px、390px 三个视口；light / dark；无横向滚动、无遮挡、无不可读文字。
- **自动化**：对比度单元测试（所有 on-* 配对 ≥4.5:1、`outline`/`secondary` 对 surface ≥3:1、pop 色块文字 ≥4.5:1）；组件测试（ARIA / 类名 / 主题切换，覆盖系统深色下手动切浅色）；Playwright 截图（可选，作为人工视觉验收辅助）。
- **性能**：只加载用到的字体字重；图片用 WebP/AVIF（封面由后端缓存）；避免大块 SVG 内联；首屏 JS 按路由拆分。

## 8. 参考

- Material Design 3 · Color roles：<https://m3.material.io/styles/color/roles>
- Material Design 3 · Design tokens：<https://m3.material.io/foundations/design-tokens>
- Material Color Utilities：<https://github.com/material-foundation/material-color-utilities>
- WCAG 2.2 Contrast：<https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html>
- Pop Art 视觉元素：Ben-Day 网点、粗墨线、硬边投影、高饱和平面色块、漫画分镜，作为风格参考而非复制具体作品。
