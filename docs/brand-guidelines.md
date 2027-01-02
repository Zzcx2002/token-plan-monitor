# Token Plan Monitor 品牌与设计规范

本规范是 Token Plan Monitor `v0.5.0` 桌面端与官网的品牌视觉与设计 Token 单一文档真源，覆盖产品定位、`E-Glass` 品牌图标系统（`D-64f`）、`D-62` 方案 B 四模式状态图标与中性板岩灰等待胶囊、`R11`/`R12`/`H1–H4` 配色与 macOS 四模式语义色板、纯整数排版、动效原则与 Gate `#9` 文案规范。

> **单一真源与零依赖约束**：运行时代码仅读取 `rust/crates/tpm-core/src/presentation/tokens.rs`、`rust/crates/tpm-win/src/render/agent_phase_colors.rs` 及 `macos-app/Sources/TokenPlanMonitorApp/{DesignTokens,Motion}.swift`；本文档与 `assets/design-tokens.json`（`v1.2.0` / `H4-B`）仅供设计对照与 `gate_r9_3` 静态一致性校验，严禁通过 `include_str!`、`include_bytes!` 或 `build.rs` 引入编译或运行时依赖。

---

## 1. 产品定位与语言语调

- **产品定位**：面向重度多模型订阅与多 CLI 开发者的本地优先（Local-First）配额与 Agent 监控原生桌面工具。
- **品牌字标（Lockup）**：展开态侧栏顶栏采用双行字标 `"Token Plan"`（`12dp SubheadLatin`）+ `"Monitor"`（`10dp muted`）；窄轨态居中仅展示 `24x24dp` 图标并配 `"Token Plan Monitor"` Tooltip。
- **语言语调**：克制、精确、工程化、零夸大；明确本地数据边界与平台差异，不虚构未上线能力。
- **双端共享规范**：Windows 原生 Rust `tpm-win` 与 macOS 原生 SwiftPM `macos-app`（`libtpm_ffi.a` ABI v2）共享 `tpm-core::presentation::tokens` 核心度量与 `D-64f` / `D-62` 视觉语言。

---

## 2. E-Glass 品牌图标规范（`D-64f`）

### 2.1 双调玻璃渐变系统与单源资产
`v0.5.0` 已将品牌主视觉从早期黑曜石仪表盘正式升级为 **`E-Glass`（`D-64f`）**：采用无外描边的全出血立体 `"T"` 穹顶造型，兼顾浅深背景辨识度与极小尺寸清晰度。

| 变体 | 用途 | 背景渐变（顶 -> 底） | `"T"` 穹顶字形渐变（顶 -> 底） | 外描边 |
| :--- | :--- | :---: | :---: | :---: |
| **Clear / Light** | 浅色桌面、官网 `apple-touch-icon.png`（不透明四角 `alpha == 255`） | `#2080C9 -> #1577B0` | `#F2F9FF -> #DFF2FF` | 无 |
| **Deep / Dark** | 深色外观 / macOS 暗色图标适配 | `#15377F -> #0C2050` | `#F2FCFF -> #9CEDFB` | 无 |

- **单源资产索引**：
  - 桌面端：`assets/app.ico`（多帧纯 RGBA32 PNG，零烤入脏阴影）、`assets/app.png`（`512x512`）、`assets/brand/` 源矢量与渲染资源。
  - 官网端：`site/src/assets/brand/app.png`（与 `assets/app.png` 逐字节同步）、`site/public/favicon-32.png`（`32x32`）、`site/public/apple-touch-icon.png`（`180x180`，全出血不透明 Clear/Light `E-Glass`）、`site/public/og/og-zh.png` 与 `og-en.png`（`1200x630`）。
- **禁用项**：禁止恢复旧版硬钢框描边、禁止在 `.ico` / PNG 中烤入 `feDropShadow` 污晕、禁止非等比拉伸、禁止在 `apple-touch-icon.png` 四角留透明通道。

### 2.2 托盘六点钟状态点优先级与色值
托盘状态角标优先级严格为 **`Error > Warning / WaitingApproval > Active > Ok > Muted`**：

| 状态 | 顶部色 | 底部色 |
| :--- | :---: | :---: |
| `Ok` | `#30D158` | `#24B44B` |
| `Warning` | `#FF9F0A` | `#E08600` |
| `Error` | `#FF453A` | `#D93228` |
| `Active` | `#3898FF` | `#007AFF` |
| `Muted` | `#8E8E93` | `#6E6E73` |

---

## 3. D-62 方案 B 四模式状态图标与中性板岩灰等待胶囊

为避免「等待」与「运行」在色觉或高对比模式下混淆，双端统一采用 **`D-62` 方案 B 纯矢量轮廓**：
- **Running**：6 辐旋弧
- **Waiting**：静态三点（`0.00%` 空闲 CPU）
- **WaitingApproval**：圆角等边三角感叹号
- **Completed**：实心对勾圆形
- **Error**：红叉告警图标

### 3.1 四模式状态色表（对齐 `agent_phase_colors.rs` 与 `Motion.swift`）

| 阶段 | Standard Light | Standard Dark | HC Light | HC Dark |
| :--- | :---: | :---: | :---: | :---: |
| `running` | `#007AFF` | `#60A5FA` | `#083EA0` | `#78C8FF` |
| `waiting` | `#5E6776` | `#A3ACBC` | `#353840` | `#CBD2DF` |
| `waitingApproval` | `#C2600A` | `#FBBF24` | `#964600` | `#FCD34D` |
| `completed` | `#1E7A34` | `#34D399` | `#116329` | `#4ADE80` |
| `error` | `#DC2626` | `#F87171` | `#B91C1C` | `#FF8A8A` |
| `idle` | `#646975` | `#8E96A6` | `#353840` | `#CBD2DF` |
| `cutout`（挖空） | `#FFFFFF` | `#14161B` | `#FFFFFF` | `#0E1015` |

### 3.2 中性板岩灰等待胶囊

| 场景 | 前景色 | 背景色 |
| :--- | :---: | :---: |
| 灵动岛 / 悬浮胶囊（恒暗 `#14161B` 壳体） | `#BAC2D0` | `#252936` |
| Standard Light 卡片 | `#47505E` | `#ECEDEF` |
| Standard Dark 卡片 | `#B8C0CE` | `#393B42` |

---

## 4. R11 / R12 / H1–H4 表面与四模式色板体系

### 4.1 Windows `tpm-win` 表面与 6 套双主题色板
- **Gate `#7` 不透明硬约束**：主窗口四边边缘像素保持 `alpha == 255`；`y < 32dp` 锁定为 `pal.surface`，L0 线性过渡（Dark `#1C1C1E -> #161618`，Light `#F2F2F5 -> #ECEEF2`）；全天候悬浮胶囊壳体固定 `#14161B`。
- **Toggle OFF 轨道与输入框描边（`assets/design-tokens.json v1.2.0` 已同步）**：Light `toggleOffTrack = #8A92A3`、Dark `#6D7280`；`fieldOutline` Light `#757D8F`、Dark `#6F7788`。
- **Bento v2 与 6 套配色**：支持「Bento 看板 / 经典单列」切换；内置 6 套双主题色板（`blue` / `graphite` / `indigo` / `teal` / `warm` / `hc`），其中 `teal` Light 主按钮 `#0B6E65`、`hc` Light `#083EA0` / `#353840`、`hc` Dark `#78C8FF` + `#000000` 均满足实算 WCAG/AAA 对比度。
- **硬规则（Light `#007AFF` 非文本禁用）**：`#007AFF` 在 `#FFFFFF` 上仅 `4.02:1`，**严禁用于浅色模式正文或链接文字**；仅可用于指示条、焦点环与非文本图形强调，文字/链接改用 `#0058B8` 或 `#0055C4`。

### 4.2 macOS 四模式语义色板（`DesignTokens.swift`）

| Token | Standard Light | Standard Dark | HC Light | HC Dark |
| :--- | :---: | :---: | :---: | :---: |
| `page` | `#F2F2F5` | `#1C1C1E` | `#EBEBF0` | `#141416` |
| `card` | `#FFFFFF` | `#25262B` | `#FFFFFF` | `#1E1F24` |
| `cardBorder` | - | - | `#5E626E` | `#8E94A4` |
| `well` | `#EAEEF5` | `#181A20` | `#E2E4EB` | `#121317` |
| `wellBorder` | `#757D8F` | `#6F7788` | `#353840` | `#9BA3B4` |
| `hudSlot` | - | `#1A1D24` | `#FFFFFF` | `#15161B` |
| `rtFill` | `#ECEEF2` | `#18191D` | `#E0E0E6` | `#0E0E10` |
| `text` | `#171A21` | `#F2F4F8` | `#000000` | `#FFFFFF` |
| `sub` | `#5A6272` | `#9BA3B4` | `#353840` | `#CBD2DF` |
| `link` | `#0055C4` | `#70BEFF` | `#083EA0` | `#8CD0FF` |
| `buttonFill` | `#0055C4` | `#60A5FA` | `#083EA0` | `#78C8FF` |
| `buttonText` | `#FFFFFF` | `#11141B` | `#FFFFFF` | `#000000` |
| `accentNonText` | `#007AFF` | `#60A5FA` | `#083EA0` | `#78C8FF` |

### 4.3 语义徽章与品牌图标池
- **无描边 tonal 青色 `"Bot"` 徽章**：Dark `#153438` 底 / `#67E8F9` 前景（`9.17:1`）；Light `#E0F2F1` 底 / `#0D5C56` 前景（`6.76:1`）。
- **跨主机「远程」胶囊**：只读 Orca 远程派发会话渲染靛蓝「远程」标签，悬停显示主机名。
- **双主题品牌图标池**：内置 **`48` 枚品牌 PNG**（覆盖全部 21 个内置 Agent 及双态暗色变体，含 `github_copilot`、`cline`、`roo_code`、`zcode` 等），`>= 2x` 缩小走预乘盒式滤波缓存。

---

## 5. 排版阶梯、网格与动效原则

- **字体族**：Windows 拉丁/数字用 `Segoe UI`（OpenType `tnum`），CJK 用 `Microsoft YaHei UI`，`Mono` 回退 `Cascadia Mono -> Consolas -> Microsoft YaHei UI`；macOS 使用系统原生字体与等宽数字。
- **纯整数基础字阶（dp）**：`{18, 15, 14, 13, 12, 11, 10}`。
- **桌面大屏扩展字阶（`desktopTypeScaleDp`）**：`[28, 22, 14, 12, 11]` dp，主数值上限 `30dp`（`metricHero: 28`, `metricHeroMax: 30`, `metricKpi: 22`, `sectionTitle: 14`, `bodyLabel: 12`, `metaBadge: 11`）。
- **间距与圆角阶梯（dp）**：间距 `{4, 8, 12, 16, 24}`，圆角 `{4, 6, 8, 10, 12, 16}`。
- **动效原则**：单一按需定时器（结算或隐藏即停表，`0%` 空闲 CPU）；系统减弱动效 / 快照 / 非激活测试模式统一 `0ms` 短路；禁止首屏入场动画、图标常驻呼吸/摇摆、全局主题交叉淡入、快捷键过渡延迟与 `RadialGradient` 交叉淡入。
- **固定列几何**：展开态悬浮胶囊（`392dp` 5 列）与主窗概览（6 列）统一采用定宽状态与耗时列，缺失耗时以弱色 `—`（`U+2014`）占位。

---

## 6. Gate `#9` 纯中文文案与零下划线规范

- **零内部标识符泄露**：面向用户的界面文案严禁出现 `snake_case` 或宽泛 `UPPER_SNAKE` token；仅闭集允许环境变量（如 `HTTPS_PROXY`、`OPENAI_API_KEY`）、`--flag` 参数、`agent-hook ...` 命令段、真实文件路径与快照占位符 `[EDIT]`。
- **Token 分类铁律（`D-28`）**：界面统一展示 `输入` / `输出`（推理计入输出行内附注）/ `缓存读` 3 类构成，禁止在面向用户 UI 中显示第四维分类标签，统一使用 `"Token 统计"` / `"Token"`（非复数 `"Tokens"`）。
- **零豆腐块符号与零 `U+2192`**：禁止在渲染文案与文档正文使用 `U+2192` 右箭头字符或易缺字特殊符号，统一使用矢量原语或 ASCII `->` / `>`。

---

## 7. 文件索引与历史兼容说明

- L1 原始常量：`rust/crates/tpm-core/src/presentation/tokens.rs`
- 状态图标四模式色值：`rust/crates/tpm-win/src/render/agent_phase_colors.rs`、`macos-app/Sources/TokenPlanMonitorApp/Motion.swift`
- macOS 四模式语义色板：`macos-app/Sources/TokenPlanMonitorApp/DesignTokens.swift`
- 机器可读真源：`assets/design-tokens.json`（`v1.2.0` / `H4-B` 严格增量更新：修复 `semantic.r10Soft.light.toggleOffTrack` 为 `#8A92A3`，新增 `eGlass`、`desktopTypeScaleDp`、`phaseIconsOptionB` 与 `macos4Mode`，保留旧版静态断言兼容键 `obsidianGauge` / `obsidianBevel` 仅作 `gate_r9_3` 回归护栏，不再作为活跃主视觉规范）
- 历史归档备注：`obsidianGauge` 与 `obsidianBevel` 属于早期已退役图标体系的静态断言兼容键；对外视觉与新界面开发一律以第 2 节 `E-Glass`（`D-64f`）为准。
