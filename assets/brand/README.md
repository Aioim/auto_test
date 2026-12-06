# AutoTest 品牌标识

参考 Lattice 品牌页的版式与材质语言，为 AutoTest 建立的一套独立标识：**圆角方形容器 + 胶囊笔画 + 单一信号蓝 + 浅色层叠**。没有复用参考稿的图形。

## 设计概念

**A / 两步执行**

- 取 AutoTest 的首字母 **A**，用两条 8.6 单位的圆头笔画构成，横杆落在 36 单位处。
- 左笔为实白，右笔为浅紫 `#C7CEF8`。浅色右笔像主执行路径旁的“下一步 / 待执行分支”，也呼应测试用例的通过态与待执行态。
- 两笔在顶部交叠，白色压住浅色，形成干净的字形尖角；在 16px 时浅色会自然退后，A 仍然成立。
- 64 × 64 基准；圆角 18；主笔画 8.6；A 宽 27、高 29；视觉重心居中。

## AI 标识

AI 不改变主标记，而是作为**可加的后缀徽章**存在，避免把核心产品名与 AI 版本绑死：

- **Sparkle**：24 × 24 的四点星，使用与 A 相同的圆头/高对比逻辑，作为 AI 的最小符号。
- **AI badge**：54 × 32 胶囊，`✦ + AI`；提供浅色、深色、实心蓝三种版本。
- **AI lockup**：`A 标记 + AutoTest + AI badge`，用于 AI 版本、AI 功能入口和 AI 结果页。
- **AI app mark**：在主标记右上角加一颗浅色 sparkle；**工具默认使用这一版**，无星主标保留为中性场景的辅助版本。

![AutoTest AI 标识](autotest-ai-brand-sheet@1600.png)

## 文件

| 文件 | 用途 |
| --- | --- |
| `autotest-brand-sheet.png` | 3200 × 2000 品牌总览，适合展示 / 打印 |
| `autotest-brand-sheet@1600.png` | 1600 × 1000 预览版 |
| `autotest-mark.svg` | 主标记，透明外角 |
| `autotest-mark-mono.svg` | 单色镂空版，深底 / 印刷 |
| `autotest-mark-glyph.svg` | 无容器纯字形，`currentColor` |
| `autotest-lockup.svg` | 横向组合（文字为实时文本） |
| `autotest-lockup-reverse.svg` | 深色底横向组合 |
| `autotest-lockup.png` | 1600px 透明底组合（位图） |
| `autotest-lockup-reverse.png` | 深色底组合 |
| `autotest-wordmark.svg` | 纯字标 |
| `autotest-app-icon.svg` | 1024 应用图标 |
| `autotest-app-icon.png` | 1024 应用图标位图 |
| `fonts/InstrumentSans-Bold.ttf` | SVG 组合所需字体（OFL，含授权文件） |
| `icons/autotest-*.png` | 1024 / 512 / 256 / 128 / 64 / 48 / 32 / 24 / 16 |
| `autotest.ico` | Windows 多尺寸图标 |

### AI 文件

| 文件 | 用途 |
| --- | --- |
| `autotest-ai-brand-sheet.png` | 3200 × 2000 AI 标识规范 |
| `autotest-ai-brand-sheet@1600.png` | 1600 × 1000 AI 规范预览 |
| `autotest-ai-spark.svg` / `autotest-ai-spark-mono.svg` | Sparkle，品牌蓝 / `currentColor` |
| `autotest-ai-badge.svg` | 浅色 AI 徽章 |
| `autotest-ai-badge-reverse.svg` | 深色底 AI 徽章 |
| `autotest-ai-badge-solid.svg` | 实心蓝 AI 徽章 |
| `autotest-ai-badge*.png` | 高分辨率透明底徽章 |
| `autotest-ai-lockup.svg` / `.png` | AI 横向组合（浅色） |
| `autotest-ai-lockup-reverse.svg` / `.png` | AI 横向组合（深色） |
| `autotest-ai-mark.svg` | 带 sparkle 的 AI 标记 |
| `autotest-ai-app-icon.svg` / `.png` | 1024 AI 应用图标 |
| `icons/ai/autotest-ai-*.png` | AI 图标 1024–32 |
| `autotest-ai.ico` | AI 图标 Windows 多尺寸 |

## 色彩

| 名称 | 值 | 角色 |
| --- | --- | --- |
| Signal Blue | `#4457E8` | 主色、标记底色、交互强调 |
| Check Pale | `#C7CEF8` | A 的右笔、次级层 |
| Deep Blue | `#2F3FC4` | 按压 / 深色强调 |
| Paper | `#FFFFFF` | 卡片、反白 |
| Ink | `#0B1220` | 文字、深色底、单色标记 |

## 字体

- 拉丁字标：**Instrument Sans Bold**，字距 -1（大字号时）。
- 中文：**Noto Sans SC Regular / Medium**。
- 技术标签：**IBM Plex Mono Regular**，全大写，字距 1.2–1.8。

`autotest-lockup.svg`、`autotest-ai-lockup.svg` 和 `autotest-ai-badge.svg` 使用实时文本，交付给第三方前建议转曲；对应的 PNG 已是位图，可直接使用。

## 使用规范

- 标记最小使用尺寸 **16px**；小于 24px 时只保留标记，不叠加字标。
- 安全空间：标记四周至少留 **25% 标记宽度**（32px 标记约 8px）。
- 不拉伸、旋转、改变 A 的笔画比例，或把浅色右笔替换成第三种颜色。
- 不加投影、描边、渐变；深色底优先使用反向组合。
- 单色印刷使用 `autotest-mark-mono.svg`；需要透明字形时使用 `autotest-mark-glyph.svg`。

### AI 使用规范

- AI badge 只用于 **AI 入口、AI 结果、AI 版本组合**，不要常驻在主标记上。
- 徽章完整高度 **≥ 32px**；小于 32px 时只使用 sparkle，不再放 `AI` 文字。
- 徽章与字标间距 **12px**，徽章四周安全空间 **8px**。
- AI app mark 是桌面端默认图标；无星主标用于需要中性表达、单色印刷或旧版兼容的场景。
- 深色底使用 `autotest-ai-badge-reverse.svg` 或 `autotest-ai-lockup-reverse.svg`。

## 工具接入

新标记已接入工具本身，桌面端默认使用带 sparkle 的 AI mark：

- `desktop/src/components/brand-mark.tsx`：共享的 20px 品牌标记，标题栏与页面共用。
- `desktop/public/favicon.svg` 与 `desktop/dist/favicon.svg`：新的浏览器 favicon。
- `desktop/src-tauri/icons/`：32 / 64 / 128 / 256 / 1024 PNG、`icon.ico`、`icon.icns` 以及 Windows Store 图标；任务栏 / 窗口图标已随二进制重建验证。
- `browser-extension/assets/icons/`：扩展的 16 / 48 / 128 图标。

![桌面端标题栏](autotest-desktop-titlebar.png)

![任务栏图标](autotest-taskbar-icon.png)

## 交付说明

- `autotest-brand-sheet.png` 为 3200 × 2000 展示版；`@1600` 为同版预览。AI 版对应 `autotest-ai-brand-sheet.png` / `@1600`。
- 所有 SVG 标记均可直接缩放；横向组合和 AI 徽章的 SVG 使用实时文本，字体已放在 `fonts/`，移动文件时请一并带走。
- 需要接入桌面端时，可将 `icons/autotest-1024.png` 用于 Tauri 图标，将 `autotest-mark.svg` 用作 favicon 源文件；AI 专属入口使用 `icons/ai/autotest-ai-*.png`。
