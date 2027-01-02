# 日常使用指南

[返回中文 README](../README.md) · [Back to English README](../README.en.md) · [CLI 接入说明](cli-hookup.md) · [数据位置与卸载](data-and-uninstall.md) · [支持范围与价格](providers-and-pricing.md)

应用内界面目前**仅提供中文**，屏上文案的中英对照见 [术语对照表](glossary-zh-en.md)。本文说明 **`v0.5.0` 双端原生正式版**（Windows 原生 Rust 便携版与 macOS 原生 SwiftPM + Rust DMG，均共享同一 `tpm-core` 核心，采用 `E-Glass` `D-64f` 品牌图标）的日常用法与平台差异。

## 1. 第一次启动

- 首次启动发现未配置套餐与按量账户时，直接打开设置窗口，选择服务商并填入对应凭据（见 README「首次配置」），再点「保存设置」。
- 刷新间隔默认 `15` 分钟，可在设置中调整为 `5` 到 `1440` 分钟。
- **开机自启**：Windows `v0.5.0` 提供默认 **OFF** 的手动 opt-in 开关（主动开启后写入 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\TokenPlanMonitor`，绝不自动注册）；macOS `v0.5.0` 暂不包含开机自启（Login Item 列为后续 `Planned`）。
- **单实例保护**：Windows 通过命名互斥锁保证单实例，重复双击 `TokenPlanMonitor.exe` 不会再开出第二个进程；macOS 通过 POSIX 锁文件保证单实例。
- 切换凭据后，程序会清除旧账号的内存快照与缓存，避免两个账号的数字混淆。

## 2. 双端主界面、外观与主题模式

- **Bento v2 看板与经典单列切换**：`概览` 与 `Token 统计` 支持在宽屏多列 Bento 看板与经典单列视图间切换（窄窗自动降级为单栏）。
- **四模式无障碍配色**：双端支持浅色（Light）、深色（Dark）、高对比浅色（HC-Light）与高对比深色（HC-Dark）四套状态与语义配色；Windows 另内置 6 套双主题色板（`blue` / `graphite` / `indigo` / `teal` / `warm` / `hc`），高对比模式满足 WCAG/AAA 对比度。
- **统一视觉资产**：双端使用 `E-Glass`（`D-64f`）图标、`D-62` 方案 B 四模式矢量状态图标（Running 6 辐旋弧、Waiting 静态三点、WaitingApproval 圆角三角感叹号、Completed 实心对勾、Error 红叉）以及中性板岩灰等待胶囊（区别于蓝色运行态）。
- **系统遵循**：支持浅色 / 深色 / 跟随系统切换；开启系统「减弱动效」时所有动画即刻短路，静止态保持 `0%` 空闲 CPU。

## 3. Windows `v0.5.0`（原生 Rust 便携版）

### 3.1 主窗口与托盘

- **左侧导航（5 项）**：`概览`、`Token 统计`、`用量历史`、`Agent 接入`、`设置`，快捷键 `Ctrl+1` 至 `Ctrl+5`。窗口变窄时左侧栏自动收起为窄图标栏，支持手动折叠与记忆状态。
- **设置中心（4 个子页签）**：`套餐`、`按量`、`偏好`、`Agent 监控`。低频项默认折叠，常用项常驻可见。
- **托盘图标**：单击打开主窗口；悬停查看余量摘要；右键打开菜单查看窗口详情、直达 `Token 统计` 或退出程序。

### 3.2 桌面悬浮卡片与 `Windows 悬浮胶囊`

- **桌面卡片**：无最小化/最大化/关闭按钮（防误关常驻进程）；支持拖动、矢量刷新按钮、八方向缩放、置顶切换、`Esc` 隐藏与 4 种布局（`bar` / `ring` / `stacked_plans` / `stacked_metered`），具备最小尺寸下限与屏外位置自动校正。
- **`Windows 悬浮胶囊`**：规范产品名 `Windows 悬浮胶囊`（英文 `Windows Floating Pill`），全天候 `#14161B` 深色置顶胶囊，展示运行/等待/待审批状态、无边框青色 `Bot` 徽标、跨主机「远程」胶囊以及展开态 3 分类 Token 凹槽与 Top-3 模型摘要。

## 4. macOS `v0.5.0`（原生 SwiftPM + Rust DMG，Apple Silicon）

- **Bundle ID 与签名**：`com.zzcx2002.tokenplanmonitor`，本地 ad-hoc 签名（无 Apple 公证）；首次打开如遇 Gatekeeper 提示，右键「打开」或到「系统设置 > 隐私与安全性」点「仍要打开」。
- **菜单栏与主界面**：左键打开主视图，右键打开状态菜单与常用切换；关闭窗口仅隐藏常驻进程，彻底退出请用「退出（`⌘Q`）」。
- **`macOS 灵动岛`**：规范产品名 `macOS 灵动岛`（英文 `macOS Dynamic Island`），原生置顶浮动状态面板（支持刘海融合显示形态），与 Windows 共享 `tpm-core` Agent 状态机、`D-62` 状态图标、跨主机「远程」胶囊与 `11+3+7` 更新检查逻辑。
- **桌面卡片与显示模式**：支持悬浮卡片与桌面组件切换，支持拖动、缩放、置顶控制与 `Esc` 隐藏；位置、尺寸与可见性跨重启恢复并支持多屏负坐标校正。

## 5. 用量详情、5 类套餐与趋势估算

双端共享 `tpm-core` 呈现 5 类配额来源（火山方舟、阿里云百炼、小米 MiMo、Antigravity、Codex，均支持多账号并排）：

- 数字和进度条统一表示**剩余**容量，已用百分比作为辅助说明。接口提供绝对额度时额外展示官方单位（AFP、Credits 等）；百炼 Token Plan 个人版只返回比例时仅显示百分比，绝不编造绝对数。
- **18 项规范档位映射**：统一归纳为 `Entry` / `Standard` / `Top` 三个档位桶（详情见 [服务商与价格说明](providers-and-pricing.md)）；对不提供准确档位字段的来源不编造徽标。
- **趋势说明**：每个窗口重置时间下方基于本机历史计算消耗速率（约 `x%/小时`）与预计耗尽时刻；预计早于下次重置时高亮预警，样本不足时如实显示「记录不足，持续使用后可预测」。
- **离线诚实提示**：断网或刷新失败保留上次成功结果并标「缓存」；应重置但尚未确认时显示琥珀色「重置待确认」。睡眠唤醒后如刷新已到期，自动合并为一次刷新执行。

![Windows 主窗口概览离线预览（深色，示例数据）](images/details-ark.png)

## 6. 按量计费、16 项只读日志与 3 分类 Token 统计

- **5 类按量来源与 68 条内置参考单价**：支持火山方舟、阿里云百炼、DeepSeek、小米 MiMo、自定义 OpenAI / Anthropic 兼容 HTTPS 端点；内置 68 条参考单价（`CATALOG_UPDATED_AT = 2026-12-01`），未命中单价时如实不估算费用。
- **16 项被动本机只读日志源**：聚合免代理只读日志与可选 `127.0.0.1` 本地代理计数（零提示词/零对话正文落盘，按请求标识去重）；含 `dsh` 纯 JSON 日志（`session_projcache`，`.zstd` 暂未支持）。
- **D-28 3 分类 Token 展示**：双端 `Token 统计` 界面统一仅按 **`输入` / `输出` / `缓存读`** 三类分段展示（推理 Token 作为「输出」行的内联附注），并呈现缓存命中率、12 周热力矩阵与多日趋势；底层 SQLite 账本仍无损保留原始字段以兼容计费与未来上游数据。

## 7. 21 个内置 Agent、跨主机「远程」与 `11+3+7` 手动更新检查

- **21 个内置 Agent + 自定义进程关键词**：双端共享 `tpm-core` Agent 目录（含 `Claude Code`、`Codex`、`Antigravity`、`MiMo Code`、`OpenCode`、`Hermes`、`OpenClaw`、`Trae`、`Qoder`、`Cursor`、`Gemini CLI`、`Windsurf`、`Kiro`、`Qwen Code`、`Kimi Code`、`ZCode`、`MiniMax Code`、`dsh`、`GitHub Copilot CLI`、`Cline`、`Roo Code`）。
- **探测组合**：支持 Hook、只读 SQLite（如 Hermes `state.db`）、增量 JSONL（如 OpenClaw `sessions/*.jsonl` 跳过轨迹正文）、`dsh` 纯 JSON 与进程探测；全部只读，不读取 `~/.codex/auth.json`、Google OAuth 或 Hermes `.env`。
- **跨主机「远程」胶囊**：在 Orca 多主机协作场景下，通过只读读取本机 Orca SQLite 结构化列识别跨主机派发会话，统一渲染纯中文靛蓝「远程」胶囊（悬停显示主机名），零 SSH 连接与零网络探测。
- **`11+3+7` 手动更新检查**：仅在用户显式点击检查更新时触发（启动与空闲 **0** 外部请求，禁用 Cookie，12h TTL + `ETag`）。涵盖 11 项公开核验源（7 npm + 2 GitHub + 2 Open VSX，`VerifiedPublic`）、3 项延后源（`mimo_code`、`minimax_code`、`dsh`，`Deferred`）与 7 项仅本机检测（`zcode`、`antigravity`、`trae`、`qoder`、`cursor`、`windsurf`、`kiro`，`LocalOnly`）。永远不会静默自动下载或升级工具。

![Windows 悬浮胶囊展开预览（深色，示例数据）](images/island-expanded.png)

## 8. 用量历史

![Windows 用量历史离线预览（深色，示例数据）](images/history-ark.png)

- **记录内容**：每次成功查询向 `history/<服务商>.<地域>.jsonl` 追加一行，仅含百分比/额度数字与 AK 的 SHA-256 前 12 位十六进制指纹，不含 Secret 或推理 Key。
- **去重与轮转**：数值未变化时 15 分钟内只记一条，变化立即记录；保留 `90` 天、单文件上限 `1` 万行自动轮转。
- **图表交互**：提供 `24小时 / 7天 / 30天 / 90天`（默认 `24小时`）范围切换，每个窗口周期独立成段、**重置处断开不连线**并画虚线告警参考线；每张图下方提供「数据列表 / 收起数据列表」披露表格。

## 9. 告警通知与键盘交互

- **低额度与重置提醒**：设置内可开关系统通知、配置阈值（`1`–`99%`，默认 `10%`）及「窗口重置时提醒」；仅在向下穿过阈值时触发一次，回升或重置后重新启用，避免重复打扰。
- **系统通知通道**：Windows 使用 Win32 原生托盘通知；macOS 使用系统通知中心（ad-hoc 签名重装后如提示授权，请重新允许）。
- **键盘导航**：支持 `Tab` 切换焦点、`Enter` 保存、`Esc` 取消/隐藏卡片，Windows 主窗支持 `Ctrl+1..5` 与 `Ctrl+B` 折叠侧栏；表单校验失败时保留草稿并聚焦出错字段。
