# Token Plan Monitor 品牌与设计规范

本规范是 Token Plan Monitor 桌面端的品牌视觉与设计 Token 单一文档真源，覆盖产品定位、Obsidian Gauge 图标系统（`D-41`）、macOS Sequoia 双色体系（`D-37`）、纯整数排版（`D-32`）、动效原则（`D-45`）与 Gate `#9` 文案规范。

> **单一真源与零依赖约束**：运行时代码仅读取 `rust/crates/tpm-core/src/presentation/tokens.rs`、`palette.rs` 与 `tpm-win` 语义层；本文档与 `assets/design-tokens.json` 仅供设计对照与测试期静态一致性校验，严禁通过 `include_str!`、`include_bytes!` 或 `build.rs` 引入编译或运行时依赖。

---

## 1. 产品定位与语言语调

- **产品定位**：面向重度多模型订阅与多 CLI 开发者的本地优先（Local-First）配额与用量监控桌面工具。
- **品牌字标（Lockup）**：展开态侧栏顶栏采用双行字标 `"Token Plan"`（`12dp SubheadLatin`）+ `"Monitor"`（`10dp muted`）；窄轨态居中仅展示 `24×24dp` 图标并配 `"Token Plan Monitor"` Tooltip。
- **语言语调**：克制、精确、工程化、零夸大；明确本地数据边界，不虚构未上线能力。
- **跨平台范围边界（`D-20`）**：Wave R9 规范先落于 Windows 原生 Rust `tpm-win` 与共享 `tpm-core::presentation::tokens`；macOS 维持既有 AppKit/PyObjC 基线直至 `tpm-ffi` 迁入。

---

## 2. Soft-Bevel Obsidian Gauge 品牌图标规范（`D-46`）

### 2.1 单源资产与渲染 profile 切换
- **唯一设计源**：`assets/brand/app_icon_master.svg`（`1024×1024`，`x=52, y=52, w=920, h=920, rx=212`，透明边距 `5.08% <= 6%`）与 `assets/brand/app_icon_optical_16.svg`（`16×16`，内容线性占比 `90% >= 86%`，透明边距 `5.0% <= 6%`）。
- **衍生资产**：`assets/app.ico`（9 帧纯 RGBA32 PNG，`16/20/24/32/40/48/64/128/256`，零烤入 `feDropShadow` 阴影晕）、`assets/app.png`（`512×512`）、`assets/brand/app_icon_1024.png`（`1024×1024`）。
- **运行时共享渲染器**：纯 `tiny-skia` 实现，仅使用 2-stop `LinearGradient`（零 `RadialGradient`、零中间 `Pixmap` 分配、零 `#7E8799` 硬钢框与 `x=512` 分段接缝）。
  - **Optical 16 简版（物理像素 `<= 26px`）**：2-stop 渐变底 `#2E3440 -> #1F232C`、连续内微棱 `rgba(255,255,255,0.20) -> rgba(255,255,255,0.03)`（描边 `16px = 0.85px`、`20–24px <= 1.0px`）、底轨 `#424A5C`、270° 弧 `#1D7CF2 -> #63B3FF`（圆端帽、`2.1px`）、白色 `"T"` `#F8FAFC`。
  - **Master 精版（物理像素 `> 26px`）**：2-stop 渐变底 `#343A46 -> #1E222B`、单一连续内微棱 `stroke-width="12"` `rgba(255,255,255,0.20) -> rgba(255,255,255,0.03)`、底轨 `#424A5C`、270° 弧 `#1D7CF2 -> #63B3FF`（圆端帽）、白色 `"T"` `#F8FAFC`。
  - **侧栏 `24×24dp` 锁定策略**：`100%` DPI（`24px`）自动走 Optical 16 简版（微棱描边 `1.0px`）；`125%+` DPI（`>= 30px`）自动切换 Master 精版。

### 2.2 六点钟状态点优先级与色值
优先级严格为 **`Error > Warning / WaitingApproval > Active > Ok > Muted`**（Master 态距 `"T"` 底部 `64u >= 60u`）：

| 状态 | 顶部色 | 底部色 |
| :--- | :---: | :---: |
| `Ok` | `#30D158` | `#24B44B` |
| `Warning` | `#FF9F0A` | `#E08600` |
| `Error` | `#FF453A` | `#D93228` |
| `Active` | `#3898FF` | `#007AFF` |
| `Muted` | `#8E8E93` | `#6E6E73` |

### 2.3 对比度边界与禁用项
- **实测 WCAG 2.1 边界**：Light 底体 `#343A46` on `#ECEEF2` **`9.83:1`**（Optical `#2E3440` **`10.75:1`**，`>= 9.5:1`）；Dark 光学弧 `#3898FF` on `#18191D` **`5.94:1`**（`>= 5.0:1`）；`"T"` `#F8FAFC` on `#18191D` **`16.79:1`**（`>= 15.0:1`）；Dark 内微棱 `rgba(255,255,255,0.20)` on `#18191D` **`1.89:1`**（`<= 2.2:1`）。
- **禁用项**：禁止非等比拉伸、禁止替换黑曜石主体底色、禁止使用 `#7E8799` 硬钢框或 `x=512` 接缝、禁止在 `.ico` / PNG 中烤入 `feDropShadow` 阴影晕、禁止使用 `RadialGradient`。

---

## 3. macOS Sequoia 双色体系与 Gate `#7` 表面规范（`D-37`）

### 3.1 不透明表面与层级规则
- **Gate `#7` 不透明硬约束**：主窗口四边边缘像素保持 `alpha == 255`；`y < 32dp` 严格锁定为 `pal.surface`，`y >= 32dp` 线性过渡至 L0 底色（Dark `#1C1C1E -> #161618`，Light `#F2F2F5 -> #ECEEF2`）。
- **Inset Grouped 卡片（`r = 12dp`）**：2-stop `LinearGradient` 填充与描边 + `1px` 顶部高光沿；Dark 模式严格 **`0` 阴影**（`D-14`），Light 模式仅允许 `1px Y rgba(20,23,31,11)` 微阴影。
- **全天候黑曜石灵动岛**：无论浅/深系统主题，壳体固定 `#14161B`。
- **原生窗口控制键**：右侧标题栏仅保留 Win11 原生 `—/□/×`（`46×32dp`），严禁伪造 macOS 红黄绿交通灯。
- **侧栏 `4px` 网格与边距**：展开态 `184dp`、窄轨态 `56dp`（内边距 `8dp`，避开 `7dp` `HTLEFT` 缩放唇边）、自动折叠 `< 800dp` / 自动恢复 `>= 840dp`（`40dp` 迟滞）。

### 3.2 侧栏 WCAG 2.1 实测对比度真值表

| 角色 | Dark 色值（底色） | Dark 对比度 | Light 色值（底色） | Light 对比度 |
| :--- | :--- | :---: | :--- | :---: |
| **侧栏底色** | `#18191D`（距 `#1C1C1E` `4`） | — | `#ECEEF2`（距 `#F2F2F5` `6`） | — |
| **未选文字** | `#D5D9E2` on `#18191D` | **`12.42:1`** | `#2C303A` on `#ECEEF2` | **`11.36:1`** |
| **悬停态** | `#D5D9E2` on `#2F3036` | **`9.30:1`** | `#2C303A` on `#E3E7EE` | **`10.64:1`** |
| **选中态底面** | `#243247`（无描边胶囊） | — | `#FFFFFF` + `1px #D2D8E2` 抬升卡 | — |
| **选中文字** | `#F8FAFC` on `#243247` | **`12.37:1`** | `#11141B` on `#FFFFFF` | **`18.43:1`** |
| **选中图标** | `#85C2FF` on `#243247` | **`6.88:1`** | `#0058B8` on `#FFFFFF` | **`6.80:1`** |
| **选中 `3×16dp` 指示条** | `#409CFF` on `#243247` | **`4.57:1`** | `#007AFF` on `#FFFFFF` | **`4.02:1`** |
| **弱化/分组文案** | `#B4BAC6` on `#18191D` | **`9.02:1`** | `#474D59` on `#ECEEF2` | **`7.31:1`** |
| **`2px` 焦点环（底/选中）** | `#70BEFF` on `#18191D` / `#243247` | **`8.78:1` / `6.47:1`** | `#007AFF` on `#ECEEF2` / `#FFFFFF` | **`3.46:1` / `4.02:1`** |
| **Obsidian 微棱/底体** | `rgba(255,255,255,0.20)` on `#18191D` | **`1.89:1`** | `#343A46` on `#ECEEF2` | **`9.83:1`** |

> **硬规则（Light `#007AFF` 非文本禁用）**：`#007AFF` 在 `#FFFFFF` 上仅 `4.02:1`（低于 AA 正文 `4.5:1`），在 `#ECEEF2` 上仅 `3.46:1`。**严禁将 Light `#007AFF` 用于任何文字色**，仅可用于 `3×16dp` 指示条、`2px` 焦点环与非文本图形强调；文字与链接请改用 `#0058B8`（`6.80:1`）或 `#11141B`（`18.43:1`）。

### 3.3 语义徽章与品牌衬底
- **`D-35` 青色 `"Bot"` 徽章**：
  - Dark：`#153438` 底 / `#67E8F9` 前景（**`9.17:1`**）/ `rgba(45, 212, 191, 140)` 描边。
  - Light：`#E0F2F1` 底 / `#0D5C56` 前景（**`6.76:1`**）/ `#0F766E` 描边。
- **统一双主题品牌图标池（`BrandIconPool`）**：全部 15 对自适应图标（含 `openclaw`、`qoder`、`qwen`、`trae`、`codex`、`gemini_cli`、`kiro`）提供透明 RGBA32 `*_dark.png` 变体，取消局部白底贴纸衬底与 `1px` 硬霜边；`>= 2×` 缩小统一走 `downsample_box_premul` 并缓存（`<= 256 KB`）。

---

## 4. 排版阶梯（`D-32`）、网格与动效原则（`D-45`）

- **字体族**：拉丁与数字（`< 0x2100`）使用 `Segoe UI` 并开启 OpenType `tnum` 等宽数字；CJK（`>= 0x2100`）使用 `Microsoft YaHei UI`；`SubheadLatin` 为 `Segoe UI` SemiBold `600`；`Mono` 依次回退 `Cascadia Mono -> Consolas -> Microsoft YaHei UI`。
- **纯整数语义字阶（零 `.5dp`）**：`{18, 15, 14, 13, 12, 11, 10}` dp；CJK 次级胶囊回落 `400 Regular`。
- **间距阶梯（dp）**：`{4, 8, 12, 16, 24}`（侧栏采用 `8dp` 网格，保障 `100/125/150/175/200%` DPI 整数像素）。
- **圆角阶梯（dp）**：`{4, 6, 8, 10, 12, 16}`。
- **动效原则（`D-45`）**：复用单一按需定时器（结算或隐藏即停表，`0%` 空闲 CPU）；系统减弱动效 / 快照 / 非激活测试模式统一 `0ms` 短路；**严禁 6 项反模式**：首屏入场动画、图标常驻呼吸/摇摆、全局主题交叉淡入、快捷键过渡延迟、容器+子项批量 stagger、滚轮惯性及 `RadialGradient` / 双 `Pixmap` 交叉淡入。

---

## 5. Gate `#9` 纯中文文案与零下划线规范

- **零内部标识符泄露**：面向用户的界面文案严禁出现 `snake_case` 或宽泛 `UPPER_SNAKE` token；仅闭集允许精确白名单项：环境变量（`HTTPS_PROXY`、`HTTP_PROXY`、`NO_PROXY`、`OPENAI_API_KEY`、`ANTHROPIC_API_KEY`）、`--flag` CLI 参数、`agent-hook ...` 命令段、含 `/`/`\` 或 `.json`/`.toml`/`.yaml`/`.env` 后缀的路径与文件名，以及快照占位符 `[EDIT]`。
- **术语一致性**：禁止面向用户的复数 `"Tokens"` 标签，统一使用 `"Token 统计"` / `"Token"`。
- **零豆腐块符号**：禁止在生产渲染代码中使用易缺字的 Unicode 符号字面量（如箭头、实/空心圆点、齿轮、警告、锁），统一以纯矢量图形原语绘制。

---

## 6. 文件索引

- L1 原始常量：`rust/crates/tpm-core/src/presentation/tokens.rs`
- 语义色板（冻结 `0 B` 增量）：`rust/crates/tpm-core/src/presentation/palette.rs`
- 三层机器可读真源：`assets/design-tokens.json`
- 品牌图标源：`assets/brand/app_icon_master.svg`、`assets/brand/app_icon_optical_16.svg`
