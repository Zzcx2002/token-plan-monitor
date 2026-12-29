# Token Plan Monitor 品牌与设计规范

本规范是 Token Plan Monitor 桌面端的品牌视觉与设计 Token 单一文档真源，覆盖产品定位、Soft-Bevel Obsidian Gauge 图标系统（`D-46`）、macOS Sequoia 双色体系（`D-37`）、纯整数排版（`D-32`）、Wave R10A–R10E 增量规范（`D-46..D-54`）、动效原则（`D-45` / `D-54`）与 Gate `#9` 文案规范。

> **单一真源与零依赖约束**：运行时代码仅读取 `rust/crates/tpm-core/src/presentation/tokens.rs`、`palette.rs` 与 `tpm-win` 语义层；本文档与 `assets/design-tokens.json` 仅供设计对照与测试期静态一致性校验，严禁通过 `include_str!`、`include_bytes!` 或 `build.rs` 引入编译或运行时依赖。

---

## 1. 产品定位与语言语调

- **产品定位**：面向重度多模型订阅与多 CLI 开发者的本地优先（Local-First）配额与用量监控桌面工具。
- **品牌字标（Lockup）**：展开态侧栏顶栏采用双行字标 `"Token Plan"`（`12dp SubheadLatin`）+ `"Monitor"`（`10dp muted`）；窄轨态居中仅展示 `24×24dp` 图标并配 `"Token Plan Monitor"` Tooltip。
- **语言语调**：克制、精确、工程化、零夸大；明确本地数据边界，不虚构未上线能力。
- **跨平台范围边界（`D-20`）**：Wave R9–R10E（`b3206df`）规范先落于 Windows 原生 Rust `tpm-win` 与共享 `tpm-core::presentation::tokens`；macOS 维持既有 AppKit/PyObjC 基线直至 `tpm-ffi` 迁入。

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
| **选中态底面** | `#243247`（无描边胶囊） | — | `#FFFFFF` + `1px rgba(15, 23, 42, 0.08)`（`[15, 23, 42, 20]`）抬升卡 | — |
| **选中文字** | `#F8FAFC` on `#243247` | **`12.37:1`** | `#11141B` on `#FFFFFF` | **`18.43:1`** |
| **选中图标** | `#85C2FF` on `#243247` | **`6.88:1`** | `#0058B8` on `#FFFFFF` | **`6.80:1`** |
| **选中 `3×16dp` 指示条** | `#409CFF` on `#243247` | **`4.57:1`** | `#007AFF` on `#FFFFFF` | **`4.02:1`** |
| **弱化/分组文案** | `#B4BAC6` on `#18191D` | **`9.02:1`** | `#474D59` on `#ECEEF2` | **`7.31:1`** |
| **`2px` 焦点环（底/选中）** | `#70BEFF` on `#18191D` / `#243247` | **`8.78:1` / `6.47:1`** | `#007AFF` on `#ECEEF2` / `#FFFFFF` | **`3.46:1` / `4.02:1`** |
| **Obsidian 微棱/底体** | `rgba(255,255,255,0.20)` on `#18191D` | **`1.89:1`** | `#343A46` on `#ECEEF2` | **`9.83:1`** |

> **硬规则（Light `#007AFF` 非文本禁用）**：`#007AFF` 在 `#FFFFFF` 上仅 `4.02:1`（低于 AA 正文 `4.5:1`），在 `#ECEEF2` 上仅 `3.46:1`。**严禁将 Light `#007AFF` 用于任何文字色**，仅可用于 `3×16dp` 指示条、`2px` 焦点环与非文本图形强调；文字与链接请改用 `#0058B8`（`6.80:1`）或 `#11141B`（`18.43:1`）。

### 3.3 语义徽章与品牌衬底
- **`D-35` 无描边 tonal 青色 `"Bot"` 徽章（宽 `34.0dp`）**：
  - Dark：`#153438` 底 / `#67E8F9` 前景（**`9.17:1`**）/ 无描边（`border: null` / `[0, 0, 0, 0]`）。
  - Light：`#E0F2F1` 底 / `#0D5C56` 前景（**`6.76:1`**）/ 无描边（`border: null` / `[0, 0, 0, 0]`）。
- **统一双主题品牌图标池（`BrandIconPool`）**：共 **`42` 枚内置 PNG（`26` 基础 + `16` 对 `DARK_PAIR_IDS` 自适应暗色变体）**：`xiaomi_mimo`、`cursor`、`opencode`、`openai`、`kimi`、`orca`、`hermes`、`windsurf`、`openclaw`、`qoder`、`qwen`、`trae`、`codex`、`gemini_cli`、`kiro`、`zcode`（R10B 新增 `zcode` / `zcode_dark`）。取消桌面端局部白底贴纸衬底与 `1px` 硬霜边，仅灵动岛圆形 `openclaw` 徽章保留 `rgba(255, 255, 255, 90/255)`（~35%）无描边圆底托；`>= 2×` 缩小统一走 `downsample_box_premul` 并缓存（`<= 256 KB`）。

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
- **零豆腐块符号与零 `U+2192`**：禁止在生产渲染代码与面向用户的渲染文案中使用易缺字的 Unicode 符号字面量（如箭头、实/空心圆点、齿轮、警告、锁）及 `U+2192`（右箭头字符），统一以纯矢量图形原语或 `>` 绘制。

---

## 6. Wave R10A–R10E 增量设计契约（`b3206df`）

> `assets/design-tokens.json` 在 P2 阶段保持 `0 diff`（护住 `gate_r9_sidebar_tests.rs:310-405` 静态一致性断言）；下列常量均以 `b3206df` 运行时实装代码为真源。

### 6.1 R10A 柔化高程、开关轨道与 Pass-2 不透明 L3 浮层
- **Toggle OFF 轨道**：Dark `#6D7280`、Light `#C6CCD8`。
- **`field_outline` 输入框描边**：Light `#757D8F`、Dark `#6F7788`。
- **Pass-2 不透明 L3 浮层**：Light `#FFFFFF`、Dark `#2C2E36`，严格 `alpha == 255`（零透底）；阴影外扩 `OVERLAY_SHADOW_PAD_DP = 8.0dp`；`FluentSelect` 行高 `28dp`、最大弹层高 `224dp`、内边距 `4dp`。

### 6.2 R10B 9-CLI Hookup 目标注册顺序（`HOOKUP_TARGET_ORDER`）
`claude`, `codex`, `hermes`, `openclaw`, `opencode`, `kimi_code`, `zcode`（`requires_process_stopped = true`，运行中禁止写入）, `minimax_code`, `qwen_code`。

### 6.3 R10C 离线缓存与「重置待确认」琥珀徽章（WCAG AA `>= 4.5:1`）
- **Light**：`AMBER_PILL_BG_LIGHT = [217, 119, 6, 31]` / `AMBER_PILL_FG_LIGHT = #92400E`（混合 `#FFFFFF` 后 `>= 4.5:1`）。
- **Dark**：`AMBER_PILL_BG_DARK = [255, 159, 10, 41]` / `AMBER_PILL_FG_DARK = #FFBE63`（混合 `#25262B` 后 `>= 4.5:1`）。
- **文案**：概览态 `"缓存"`（高 `22dp`，最小宽 `40dp`，`well_inset` 底）+ `"上次更新 MM-DD HH:MM"`；桌面卡片 `"缓存 · HH:MM"`（`10.5dp`，兜底 `"缓存"`）；重置待确认统一 `"重置待确认"`（桌面卡片高 `18dp`，零 `"后重置"` 后缀）。

### 6.4 R10D `agent_row_grid` 固定列几何
- **灵动岛展开态（`392dp`，5 列，`outer_pad = 12dp`）**：`phase_cx = +12`、`brand_x = +27`、`col3_base = +50`（子行 `rail_x = +50`, `col3_x = +62`）、`status_w = 52.0dp`、`elapsed_w = 42.0dp`、`min_gap = 6.0dp`、`action_min_w = 96.0dp`。
- **主窗口概览态（`704dp` / 窄版 `380dp` `sub_wrap`，6 列）**：父行 `phase_cx = +34`、`brand_x = +45 (16dp)`、`role_x = +69`、`title_x = +125`；子行 `phase_cx = +57.5` vs `rail_end = +50.25`（间距 `>= 4.5dp`）、`brand_x = +68 (14dp)`、`role_x = +90`、`title_x = +146`；右侧 `status_w = 56.0dp`、`elapsed_w = 42.0dp`、右内距 `14.0dp`、列距 `8.0dp`。
- **紧凑 `[Bot]` 徽章宽**：`34.0dp`；缺失耗时占位符：`"—"`（`U+2014`，灵动岛弱化色 `[0x7A, 0x82, 0x94]`）。

### 6.5 R10E（`D-54`）动效、单调相位图标与共享微缓冲
- **时钟节拍**：空间弹簧 `15ms`；单调相位图标 `30ms`（空闲、隐藏或 `reduced_motion` 即停表，零空闲 CPU）。
- **单调相位图标（零 `RadialGradient`）**：`R-A`（`T = 1200ms`, `snap_u = 0.25`, `#007AFF` / `#60A5FA`）、`W-A`（`T = 1800ms`, `snap_u = 0.22`, `#C2600A` / `#FBBF24`, 双波纹 `u < 0.65`）、`W-C`（`T = 1500ms`, `snap_u = 0.45`, 概览子行 `8.5dp`, 卡片徽章 `8.0dp`）、`ErrorCross`（`#DC2626` / `#F87171`）。
- **共享微缓冲与 `ULWIndirect` Phase 2**：`48×48×4 = 9,216 B` + `(16 + 8 + 5) = 29` 槽 × `<= 48 B`（`1,392 B`）= **`10,608 B`（`10.36 KB <= 16 KB` 预算）**；`UpdateLayeredWindowIndirect`（x64 `80 B` / x86 `40 B`，自动回退 Phase 1）。
- **临界阻尼弹簧（`ζ ≈ 1.0`，零堆分配 `Copy`）**：`PRESET_SCROLL`（`k=380, c=39.0`, `rubberband=0.55`, `max=42dp`, 含 EDIT 页签禁用）、`PRESET_CARD_QUOTA`（`310/35.21`, 死区 `0.5%`）、`SIDEBAR_WIDTH_SPRING`（`480/43.8`）、`PRESET_HOOKUP_DROPDOWN`（`420/41.0`）、`PRESS_REBOUND`（`900/60.0`, `0.5px` 吸附）、`PRESET_ISLAND_OPEN`（`340/29`）、`PRESET_ISLAND_CLOSE`（`560/47.3`）、`PRESET_THUMB_HEIGHT`（`520/46`）、`PRESET_CARD_THUMB_HEIGHT`（`510/45.17`）、`PRESET_QUOTA_COUNTER`（`280/34`）。结构体上限：`MainAnimState == 116 B`、`SlotQuad == 24 B`、`SidebarState == 48 B`、`CardAnimState <= 120 B`、`IslandMorphTracker <= 120 B`。
- **过渡与校验动效**：主窗口悬停 **`90ms` in / `140ms` out**（`main_window/anim.rs:19-20`）；桌面卡片悬停 `55/120ms`（`card_anim.rs:30-31`）；校验抖动 `260ms` 阻尼正弦（`5.0 * e^(-9.5t) * sin(2π * 5.5t)`，`reduced_motion` 为 `0px`）；分层菜单 `110/85ms`；Pass-2 `FluentSelect` `130/95ms`、`HoverTooltip` `3dp / 100ms`、`ExportToast` `10dp / 160/120ms`；转圈收尾 `120ms`；卡片滚轮交叉淡入 `140ms`；磁吸抛投 `d=0.99`, max `280px`。
- **已知漂移对齐备注（供后续版本收敛）**：`tpm-core/src/presentation/tokens.rs:202-203` 与 `assets/design-tokens.json:103-104` 仍记录早期 `HOVER_IN_MS = 55` / `HOVER_OUT_MS = 115`（`motion.rs:281` `PRESET_HOVER_OUT = 130ms`），而主窗口实际运行态为 `90/140ms`（`main_window/anim.rs:19-20`）。因 P2 严格保持 `rust/**` 与 `assets/design-tokens.json` `0 diff`，该数值对齐留待后续版本同步更新。

---

## 7. 文件索引

- L1 原始常量：`rust/crates/tpm-core/src/presentation/tokens.rs`
- 语义色板（冻结 `0 B` 增量）：`rust/crates/tpm-core/src/presentation/palette.rs`
- 三层机器可读真源：`assets/design-tokens.json`
- 品牌图标源：`assets/brand/app_icon_master.svg`、`assets/brand/app_icon_optical_16.svg`
