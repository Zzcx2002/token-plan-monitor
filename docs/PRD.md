# Token Plan 用量监控（`token-plan-monitor`）产品需求文档与官网单一信息源

> 本文档为 `token-plan-monitor` 项目的**活文档主 PRD（Living Master PRD）**与**产品官网 / 双语 README 单一信息源（Single Source of Truth）**。文档内全部功能、数字、路径、性能基线与安全边界均以代码基线核验与团队冻结契约为唯一依据；未确认的商业或远期假设一律显式标注 `[待确认]`。

---

## 1. 文档元信息、状态图例与变更日志

### 1.1 文档元信息

| 字段 | 内容 |
| :--- | :--- |
| **产品名称** | Token Plan 用量监控（英文：Token Plan Quota Monitor；包名：`token-plan-monitor`） |
| **应用版本** | `0.4.0`（单一真源：`src/token_plan_monitor/__init__.py::__version__`；macOS `CFBundleVersion="8"`；Windows 清单 `0.4.0.0`） |
| **代码基线** | `main @ 0f421be`（Python `>=3.11`，MIT 许可） |
| **官网部署** | `https://zzcx2002.github.io/token-plan-monitor/`（`/` 中文，`/en/` 英文，Astro 静态站） |
| **文档路径** | `docs/PRD.md`（与 `docs/development.md` 平级） |
| **维护与审校角色** | 主编：产品经理（PM）；联合审校：架构师（Architect-Designer）、核心研发（Coder）、双端 UI/官网设计（UI Designer）；最终裁定：项目主人（Owner） |
| **最后核验日期** | `2026-12-22` |

### 1.2 生命周期状态图例

文档内每一项功能、集成渠道、界面载体与官网口径均严格标注以下五类状态之一：

| 状态标签 | 精确定义 |
| :--- | :--- |
| `Implemented (main)` | 已合入当前代码基线 `main @ 0f421be` 并可运行验证的能力。 |
| `In-Flight` | 实施契约已冻结，当前在独立分支实施中，尚未验收合入 `main`。 |
| `Contract Frozen` | 架构与 UI/UX 契约已获拍板冻结并排队，待按契约启动开发实施（可附工作流标签，如 `Contract Frozen (IA 收口)`）。 |
| `Planned` | 明确进入路线图的方向性能力，尚未冻结实施契约。 |
| `[待确认]` | 涉及产品策略、发版节奏或商业边界的开放假设，待项目主人拍板确认。 |

### 1.3 变更日志

| 版本 | 日期 | 变更摘要 | 基线 / 审校 |
| :--- | :--- | :--- | :--- |
| `v1.0` | `2026-12-21` | 首版主 PRD 与官网单一信息源落盘：完整整合全仓只读盘点、架构分层与 SLA、双端运行态基线、UI/UX 与官网 8 组信息源字段，以及 Hermes / OpenClaw 三态冻结契约；校准既有文档/代码漂移（含 `pyproject.toml` 实测 `ui_tk/` 24 模块 + `macos/` 5 模块、凭据键与卸载说明偏差）。 | `main @ 6ffca67` · 全角色输入对齐 |
| `v1.1` | `2026-12-22` | 写入主人三项拍板决策（`D-09` / `D-10` / `D-11`），收口 `A-01` / `A-02` / `A-03` / `A-05` 开放假设，并 fast-forward 合入本地 `main`。 | Owner 拍板（Item 45） |
| `v1.2` | `2026-12-22` | 基线同步至 `main @ 0f421be`（Hermes/OpenClaw 批次 1+2 全量转 `Implemented (main)`，校准 `mypy` 154 源、`7` 本机日志源、`11` 来源筛选、`4-CLI` 切源与 `HOOKUP_PROVIDERS` 现状，收口 `A-04`）；合并 Architect-Designer 终版冻结实施契约（`Batch A → Batch B` 严格分批 + 独立只读盲审 + 3 项架构护栏），补录窗口 IA 收口、套餐直连 Agent 接入与标准分层折叠规范（§4.1、§5.4.3、§5.5、§6.4、§8.1、`D-12`/`D-13`）；同步 `account` 页微调（`plan_label` 与全服务商 `region` 留 L1、L2 仅折叠 `plan_scope`）。 | `main @ 0f421be` · Owner 拍板（Item 56）& 终版实施契约 |
| `v1.3` | `2026-12-22` | 整合 Owner Item 62 拍板（`D-14` / `D-15` / `D-16`）与 Architect-Designer 终版冻结实施契约（3-Track 顺序 `Track 1 → Track 2 → Track 3`），补录 Track 1（新建 `core/orca_orchestration.py` 与 `agent/orca_fusion.py` 守住 `700 LOC` 红线、Orca `orchestration.db` 跨引擎子代理树、`waiting` 5 阶段状态机与防僵尸边界、双端 Agent 空间自适应展开）、Track 2（Win11 中性灰配色去深色卡片阴影留白、统一原生 `8px` `DWMWCP_ROUND` / `4px` `DWMWCP_ROUNDSMALL`、贴右上角 Fluent 矩形三键与全量 Canvas AA）与 Track 3（Batch A 合入后收口 `settings_agents_page.py`）。 | `main @ d7eb57d` · Owner 拍板（Item 62）& Architect-Designer / UI 终版冻结契约 |

---

## 2. 产品定位、愿景、JTBD 核心价值主张与非目标边界（Non-Goals）

### 2.1 一句话定位与产品愿景

- **一句话定位**：一款**本地优先、零遥测、原生轻量**的 Windows 托盘与 macOS 菜单栏桌面工具，将多订阅套餐余量、按量 API 多余额与账单、分模型 Token 统计、本地 AI Agent 实时活跃状态及多 CLI 一键切源汇聚于一处。
- **产品愿景**：成为 AI 编程开发者的「低打扰基础设施 HUD」——常驻不抢焦点，只在配额临近耗尽、Agent 等待审批或切换推理服务商时提供确定、诚实、可验证的本地视图。

### 2.2 核心价值主张（JTBD）

1. **看清余量与重置节奏**：在 5 小时、每周、每月三个滚动/账单窗口内，随时确认各云端套餐与本机配额还剩多少、哪项最紧、何时重置、按当前消耗速率是否会在重置前耗尽。
2. **掌控多 Agent 并行态势**：在同一台开发机上同时运行多个 CLI/IDE AI Agent（含子代理与 Orca 托管会话）时，通过顶部灵动岛/悬浮胶囊即时感知「运行中 / 待审批 / 已完成」状态与 `+Δ` Token 脉冲，不错过审批阻塞。
3. **透明核算按量花费与缓存收益**：无需把聊天正文交给第三方 SaaS，通过本地只读日志与可选 `127.0.0.1` 代理精确拆分输入、纯输出、思考、缓存读/写 Token 与缓存命中率，并以官方日账单自动校准估算费用。
4. **安全一键切换 CLI 模型源**：免去手工复制 Base URL、粘贴 Key 与排查环境变量覆盖冲突，在逐项确认清单与自动备份护航下，安全合并写入本地 CLI 配置文件。

### 2.3 严格非目标边界（Hard Non-Goals）

以下红线在任何版本均**绝不突破**：

1. **无 Electron 重运行时**：坚持双端原生轻外壳（Windows Python + Tkinter/Win32 + `pystray`；macOS 原生 AppKit + CoreAnimation），严格守护空载低 CPU 与零 GDI 泄漏。
2. **绝不为本地 Agent 虚构云端配额卡**：Hermes、OpenClaw 等本地 Agent 运行时本身不具备云端订阅额度接口，严禁为其伪造独立 Provider/Plan 配额卡；严格保持「Agent 活跃监控」与「按量本地只读账本」双轨分离。
3. **绝不换算或编造绝对数字**：不把 AFP、Credits 或百分比强行换算为 Token 数；接口仅返回百分比时仅显示百分比；未命中单价规则时诚实返回 `estimated_cost=None`，绝不编造默认单价。
4. **零遥测与零正文落盘**：无任何分析统计上报；本地只读日志与可选代理仅提取 Token 计数、模型与请求元数据，严禁读取或落盘对话正文（如 `messages.content`）与源代码。
5. **绝不窃取第三方登录态**：绝不读取 Google OAuth 凭据或请求 `cloudcode-pa.googleapis.com`；绝不读取或修改 `~/.codex/auth.json`（保护 ChatGPT OAuth 会话）；不依赖、不读写 CC Switch 或百炼 CLI 的私有配置与数据库。
6. **系统凭据库不可用时严禁明文降级**：所有控制面 AK/SK、套餐 Key、按量 API Key 与推理 Key 仅存于系统凭据库（macOS 登录钥匙串 / Windows 凭据管理器），访问被拒或后端不可用时直接报错，绝不回落为明文文件（唯一明文例外为经用户逐项确认的主动 CLI 配置写入，且必做备份与 `0600` 权限收紧）。

### 2.4 当前明确不包含能力（Current Exclusions）

| 能力项 | 当前状态 | 说明 |
| :--- | :--- | :--- |
| 开机自启（Login Item / 注册表启动项） | 不包含 | 明确不自动注册开机启动项，保持便携与低侵入原则；已确认为远期候选规划（`Planned`，见 `D-11`）。 |
| 内置自动更新检查与下载器 | 不包含 | 通过 GitHub Releases 与官网下载页发布，并提供 `.sha256` 校验文件。 |
| 多语言 UI（英文等 i18n） | 不包含 | 应用界面目前**仅支持简体中文**；英文官网与 `README.en.md` 附中英词汇表，不改变应用内语言；英文界面已确认为远期候选规划（`Planned`，见 `D-11`）。 |
| macOS Intel（`x86_64`）与旧系统 | 不包含 | macOS 仅支持 Apple Silicon（`arm64`）且最低 **macOS 14.0**。 |
| 商业代码签名与 Apple 公证 | 不包含 | macOS 仅本地 ad-hoc 签名（首次触发 Gatekeeper）；Windows 未购买代码签名证书（首次触发 SmartScreen）；商业代码签名与 Apple 公证视社区规模与成本再定（见 `D-11`）。 |

---

## 3. 目标用户画像与核心使用旅程（Personas & Journeys）

### 3.1 目标用户画像

| 画像 | 典型特征与工具栈 | 核心痛点 | 核心诉求 |
| :--- | :--- | :--- | :--- |
| **画像 A：多套餐重度 AI 编程开发者** | 同时订阅火山方舟 Agent/Coding Plan、阿里云百炼 Token Plan、小米 MiMo、Antigravity 或 Codex，日常高频编码 | 各家控制台分散、5 小时滚动窗口与月额度易撞墙、不知何时重置 | 桌面常驻轻卡片一眼看清最低余量、重置前提前告警、查看 24h–90d 消耗趋势 |
| **画像 B：多 Agent 并行工作流工程师** | 同时开启 Claude Code、Codex、Antigravity、Hermes、OpenClaw、Trae 或 Orca 多工作区子代理 | 切窗口易遗漏「等待工具审批」导致空转；不清楚哪些 Agent 正在后台跑 | 顶部灵动岛/悬浮胶囊按严重度置顶提醒审批与完成，支持子代理树与 `+Δ` Token 联动 |
| **画像 C：混合用源与成本敏感开发者** | 套餐与按量 API（DeepSeek、方舟、百炼、MiMo、自定义中转）并用，关注缓存命中与实付账单 | 难以区分模型级 Token 构成、本地估算与云端 T+1 实付对不上、手动改 CLI 配置繁琐易错 | 本地只读日志 + 可选代理统一汇总分模型 Token，官方账单自动覆盖估算，一键切源且保留备份 |

### 3.2 四条核心端到端使用旅程

1. **旅程 1：首次启动与零向导直达配置**
   - 用户启动便携版 exe 或 `.app`（单实例锁防重开）→ 首次水合发现所有套餐源未配置且无真实付费按量账户 → **无独立向导页，直接打开设置中心** → 按需录入云端控制面 AK/SK / `tp-…` Key 或直接启用免密钥本机探测（Antigravity / Codex）→ 点击「保存并查询」→ 凭据落 OS 凭据库，桌面悬浮卡与托盘/菜单栏立即呈现真实余量。
2. **旅程 2：桌面轻扫与灵动岛实时态势**
   - 日常编码中桌面卡片常驻角落（支持条形/圆环、单套餐/多套餐同屏、按量多余额同屏）；悬停 350ms 弹出 304 宽摘要预览，单击（Win）或点击菜单栏图标（macOS）进入详情。
   - 本地运行任意受监控 Agent 时，顶部灵动岛/悬浮胶囊浮现；若某会话进入「等待审批」，胶囊立即提升至最高优先级（琥珀态）并触发系统通知；伴随 `+Δ` Token 2.4s 脉冲，悬停 180ms 展开最多 6 行主/子代理树及 Top-3 活跃模型直跳。
3. **旅程 3：Token 统计归因与官方账单对账**
   - 用户打开「Token 统计」（Win 顶栏 Tab / macOS `⌘T`），无需启动代理即可通过只读本机日志看到分模型输入、纯输出、思考、缓存读/写与缓存命中率圆环；开启可选 `127.0.0.1` 代理后精确计量中转与按量请求并自动去重；云端官方日账单同步后自动覆盖同日估算并标记 `official` / `reconciled`，支持按时间/来源/模型筛选并导出防公式注入 CSV/JSON。
4. **旅程 4：CLI 一键切源与安全备份恢复**
   - 用户进入「设置 → Agent 接入」，选择目标 CLI（Claude Code / Codex / Hermes / OpenClaw）与预设服务商，点击拉取在线模型目录并选定主模型/子代理/分类模型或推理强度 → 点击应用后先审查**逐项变更确认清单**（含解析后的绝对路径与明文风险提示）→ 确认后自动带时间戳 `.bak.*` 备份并以 `0600` 原子合并写入；支持一键恢复默认（Codex / Hermes / OpenClaw 均已支持；IA 收口阶段将补齐从套餐卡/账号页直达带入）。

---

## 4. 产品信息架构与功能全景矩阵

### 4.1 信息架构与五大域功能全景表

| 能力域 | 核心子模块 | 状态 | 数据源 / 协议 | 双端对等状态 |
| :--- | :--- | :--- | :--- | :--- |
| **1. 套餐配额监控（Plans）** | 火山方舟、阿里云百炼、小米 MiMo、Antigravity 2.0、Codex 多账号轮询、趋势与低额度告警、在线模型目录 | `Implemented (main)` | 官方 HTTPS OpenAPI / 控制台网关 + 本机 `127.0.0.1` RPC / `codex app-server` + 只读会话日志 | 核心 100% 对等；macOS 历史窗多旧版地域归属迁移 |
| **2. 本机 Agent 监控（Agent Island）** | 14 内置 Agent + 自定义进程关键字 + Orca 宿主联动、4 阶段状态机、5 项子代理追踪、灵动岛/悬浮胶囊、Hook 装卸 | `Implemented (main)` | 2 Hook + 4 只读 SQLite + 3 只读 JSONL + 5 进程探测 | 核心状态机对等；macOS 独有刘海融合/全屏隐藏/多屏/Space 跟随 |
| **2+. Agent 设置页发现探测与微标** | `core/agent_discovery_probe.py` 单次只读探测、2×7 绿/灰发现点与来源微标胶囊、免 Hook 说明、暗底 `openclaw` 微底托 | `Implemented (main)` | 纯 stdlib 只读路径探测 + `shutil.which` + Hook 状态入参（仅开设置页 1 次） | 双端已同步落地（Win Tk 245–260px 列宽 / macOS 214pt<=216pt） |
| **3. 按量 API 与 Token 统计（Metered）** | 5 类按量服务商、可选 `127.0.0.1` 代理、7 项本机被动日志 + Orca、双轨账单对账、68 条参考单价与 FX、Token Stats（11 类来源过滤）& 导出 | `Implemented (main)` | 官方余额/日账单 HTTPS + 本地代理 + 7 项只读日志（4 JSONL + 3 SQLite） | 双端对等（Win 内嵌 Tab / macOS 独立窗） |
| **3+. Hermes / OpenClaw Token 日志** | 7 源单一声明表 `metered/log_sources.py`、`hermes_sqlite_reader.py`、OpenClaw 非 trajectory 解析、`OPENCLAW_HOME`、2×4 设置网格 | `Implemented (main)` | Hermes `state.db`（`session_model_usage`）+ OpenClaw `agents/<id>/sessions/*.jsonl`（硬滤 `*.trajectory.jsonl`） | 双端已同步落地；来源过滤已扩至 11 类 |
| **4. CLI 一键切源（CLI Hookup）** | Claude Code（`settings.json` + `~/.claude.json`）、Codex CLI（`config.toml`，绝不碰 `auth.json`） | `Implemented (main)` | 本地配置合并 + 外部锁 + 时间戳备份 + `0600` 原子替换 | 双端逻辑、确认清单与写入规则完全一致 |
| **4+. 4-CLI 统一声明式切源** | `HookupTargetSpec` / `AgentHookupState` / `hookup_prefs.json` + Hermes（零 PyYAML Rung 3）+ OpenClaw（三文件合并）+ 4 段动态面板 | `Implemented (main)` | 声明式引擎 + 协议级模型目录复用 + 双端下拉切换面板（`agent_hookup_page.py`） | 双端已同步落地（Win `ui_hookup.py` / macOS `hookup_settings.py`） |
| **5. 桌面载体、设置与运维** | 悬浮卡/悬停预览、托盘/菜单栏、5 页签设置、三态主题、单实例锁、`agent-hook` / `--self-check` / 脱敏诊断 | `Implemented (main)` | 本地 JSON/JSONL + OS 凭据库 + 原生系统 API | 细节差异见 4.2 节完整对照表 |
| **5+. 双端统一折叠原语与 5 页签标准分层** | `ui_tk/tk_collapsible.py`（`<=130 LOC`）/ `macos/collapsible.py`（`<=160 LOC`）预构建仅切显隐、动态摘要胶囊、校验与 `proxy_error` 自动展开、5 页签 L1/L2 标准分层与 3 项架构护栏 | `Contract Frozen / In-Flight（IA 收口 Batch A）` | 纯 UI 原语 + 表单字段映射，零额外 GDI 句柄与零布局抖动 | 双端同步冻结（按量 `-71%` / Agent 监控 `-58%` / Agent 接入 `-53%` 首屏高度；统一 5 页签命名） |
| **5++. 套餐/本地代理直连 Agent 接入与缺陷修复** | `core/hookup_presets.py`（`<=220 LOC`）+ 双端 `hookup_source_bar.py`（各 `<=130 LOC`）（正向「接入 Agent ▾ / 应用到 CLI ▾」+ 反向双行紧凑头部）、`plan_inference:{account_id}` 与 MiMo 官方域名显式复用 `tp-`、3 处接入缺陷修复 | `Contract Frozen / In-Flight（IA 收口 Batch B）` | 纯 `core` 预设推导（零 `core -> metered/agent`）+ 双端共享来源选择条 | 双端同步冻结；聚焦 3 云端可接入套餐 + 全量已启用按量代理账号 |
| **5+++. 按量概览模型拆解直跳 Token 统计** | 按量概览模型拆解行可点击（悬停底色 + 右箭头 `›`），直跳 `open_token_stats(model_filter=mrow.model)` | `Contract Frozen / In-Flight（IA 收口 Batch A）` | 复用既有 `open_token_stats(model_filter=...)` 视图入口 | 双端同步冻结（Win `popup_metered.py` 轻封装防破 `700 LOC` / macOS `details_metered.py`） |

### 4.2 Windows vs macOS 双端差异对照表

| 对比维度 | Windows（`ui_tk/` + PyInstaller） | macOS（`macos/` + `py2app`） | 差异性质与处理口径 |
| :--- | :--- | :--- | :--- |
| **主窗口形态** | 统一 4-Tab 主窗（默认 `600×500`，顶栏：`概览` / `Token 统计` / `用量历史` / `设置`，切页自动扩缩）；`Contract Frozen (Track 1/2)`：恢复 Win11 原生 `8px` `DWMWCP_ROUND` + `1px` 边框与原生阴影、贴右上角 Fluent 矩形三键（废除正圆按钮）及 Agent 空间自适应展示 | 独立多窗体系：菜单栏左键开**用量详情**（`480×520`），**Token 统计**（`580×600`，`⌘T`）、**用量历史**（`600×500`）、**设置**（宽 `500pt`）均为独立原生窗；`Contract Frozen (Track 1)`：同步 Agent 空间自适应展示与 `waiting` 静态语义态 | 遵循各 OS 交互范式，功能对等 |
| **桌面悬浮卡交互** | **单击打开主窗口**（拖动防误触）；八方向缩放、置顶开关；`Contract Frozen (Track 1/2)`：统一 Win11 原生 `8px` `DWMWCP_ROUND` + `1px` 边框（彻底废除 1-bit `CreateRoundRectRgn` 与异色外角，Win10 回退直角或 `1px` 描边），Agent 状态条按卡宽自适应 `2–6` 芯片 | **单击不打开窗口**；`Esc` 隐藏、右下角独立刷新钮；`NSVisualEffectMaterialPopover` 原生材质；独有**「显示模式：悬浮卡片 / 桌面组件」**（桌面组件落桌面层、全屏不显示、禁用置顶） | 平台特性差异，文档与官网均如实说明 |
| **灵动岛 / 悬浮胶囊** | 独立顶置可自由拖动胶囊（高 `32dp`、顶部居中磁吸、浅/深随主题）；`Contract Frozen (Track 1/2)`：统一 Win11 原生 `8px` `DWMWCP_ROUND` + `1px` 边框（废除 1-bit `CreateRoundRectRgn`），展开态按屏幕高度动态 `6–14` 行、宽 `360–480dp` 并支持 `waiting` 驻留；右键菜单：打开详细用量 / 吸附到顶部中央 / Agent 监控设置… / 隐藏悬浮胶囊 | 硬件刘海凹耳双翼融合（强制纯黑 `#000000`、`CAShapeLayer` 弹簧形变、休眠悬停 180ms 唤醒）；独有「切换桌面空间跟随」「全屏自动隐藏」「显示屏幕选择」；`Contract Frozen (Track 1)`：同步展开态动态行预算与 `waiting` 驻留 | 文档保持「macOS 灵动岛 / Windows 悬浮胶囊」客观标注；页签空格统一未随 Batch 2 落地，已顺延至 IA 收口迭代（见 `D-10`/`D-12`） |
| **系统通知通道** | `pystray` 托盘气泡（8 条去重）；受 `pystray 0.19.5` 限制，**点击气泡无法唤起应用** | `UNUserNotificationCenter`（低额度 `timeSensitive` 穿透专注模式、8 条未授权缓冲、**点击直达详情**；被拒降级 legacy API 并实报授权状态） | Windows 气泡无点击回调为上游库固有限制 |
| **设置页签命名** | `账号` / `按量` / `偏好` / `Agent 监控` / `Agent 接入`（带空格） | `套餐` / `按量` / `偏好` / `Agent` / `Agent接入`（无空格） | 语义 1:1 对应，IA 收口迭代统一空格；偏好页 macOS 额外提供条形/圆环卡片预览 |
| **外观与 DPI / 缩放** | 每 2s 轮询注册表跟随系统主题；`PerMonitorV2` DPI + FreeType 2D AA 混排；系统关透明时退回实心背景 | 原生动态 `NSColor`（`TokenPlanMonitor.<name>`）与系统强调色、遵循「降低透明度」与「减弱动态效果」 | 视觉语言原生适配 |
| **历史窗特有功能** | 24h/7d/30d/90d、套餐/按量双视图、重置断点、数据列表、导出 CSV/JSON | 全部同左，**额外支持**为当前账号旧版无地域历史记录一次性指派地域 | macOS 历史兼容功能 |
| **单实例锁与唤起** | Windows 命名互斥锁 `Local\TokenPlanMonitor.SingleInstance.<hash>` + `Raise` 事件（失败弹 `MessageBoxW`） | 非阻塞 `fcntl.flock`（`instance-<hash>.lock`，退出不 unlink）+ `NSDistributedNotificationCenter` | 均按 `data_dir` SHA-256 前 16 位隔离 |
| **公开 Release 状态** | `site/src/data/release.json` 当前公开便携 zip 仍为 **`v0.3.0`**（2026-11-17，未签名）；源码与清单已升至 `0.4.0` | 公开 DMG 为 **`v0.4.0`**（2026-12-02，arm64-only，ad-hoc 签名）；`0f421be` 合入后待真机重打与回归 | 已拍板：待 IA 收口与 macOS 真机收尾后双端同步发版并刷新 `release.json`（见 `D-10`） |
| **工程收尾债** | `ui_tk/ui.py` 已清零 `__getattr__` | `macos/ui.py` 暂留 `__getattr__` 兼容垫片（仅服务于 Windows CI 跳过的约 24 项 macOS-only 测试，源码零依赖） | 待 macOS 真机环境迁移测试后删除垫片并重跑 `macos_preview --smoke-test` 与 `build_macos.py` |

---

## 5. 核心功能模块详细需求与可测验收标准

### 5.1 订阅套餐配额监控（Plans） — `Implemented (main)`

#### 5.1.1 支持的 5 个套餐/配额来源（3 云端 + 2 本机无密钥）

单一代码真源：`src/token_plan_monitor/providers/registry.py::PROVIDERS`、`core/provider_constants.py`。

| # | Provider ID | 显示名 | 分类与认证方式 | 地域与 `plan_scope` | 采集配额维度、周期与展示口径 | 刷新与容错机制 | CLI 接入 |
| :-: | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `volcengine` | 火山方舟 | 云端套餐 · `ak_sk`（火山 V4 签名 `open.volcengineapi.com`） | 默认 `cn-beijing`（接受合法地域格式）；`all` / `agent_plan` / `coding_plan` | **Agent Plan**（`GetAFPUsage`）：5h/周/月剩余% + 绝对 AFP + 重置时间 + 档位；**Coding Plan**（`GetCodingPlanUsage`）：5h/周/月剩余% + 重置时间 | `UsageMonitor` 后台并发轮询、单 flight 合并、缺套餐 TTL 负缓存（手动刷新清缓存）、失败保留快照标过期 | 4-CLI ✅ |
| 2 | `bailian` | 阿里云百炼 | 云端套餐 · `ak_sk`（ACS3-HMAC-SHA256 换取内存态 Console Token，TTL `1800s`，调控制台网关） | 严格限定 `cn-beijing`；`all` / `token_plan` / `coding_plan` | **Token Plan 个人版**：5h/周/月比例 + 重置时间 + `specCode` 档位（缓存 `3600s`，绝不虚构绝对值）；**Coding Plan（旧版）**：5h/周/账单月比例与绝对额度 | 同上；Token 仅驻留内存，401 自动重新签发一次；不含新人免费额度与团队版 | 4-CLI ✅ |
| 3 | `xiaomi_mimo` | 小米 MiMo | 云端套餐 · `api_key`（专属 `tp-…` / `ttp-…`，区分按量 `sk-…`，GET `token-plan-{region}.xiaomimimo.com/v1/platform/token_plan`） | `cn` / `sgp` / `ams`（默认 `cn`）；`all` / `token_plan` | 单周期 Credits 总量、已用、剩余%与周期重置（周期 `>45` 天标「当前周期」）；档位 Lite / Pro / Max / Ultra | 同上；keepalive 自动重试 | 4-CLI ✅ |
| 4 | `antigravity` | Antigravity | 本机无密钥 · `local_ls`（发现本机 `antigravity`/`agy`/`language_server` 进程与 `127.0.0.1` 回环 Connect-RPC） | 固定 `local`；`all` / `antigravity_plan` | 按 `RetrieveUserQuotaSummary → GetUserStatus → GetCommandModelConfigs` 解析 5h / Gemini 主模型、每周 / Claude·GPT 及可用 Credits（排除 Google One）与重置时间 | 进程未运行时保留上次成功快照并标过期；绝不读 Google OAuth | ❌ |
| 5 | `codex` | Codex | 本机无密钥 · `local_cli`（Tier 1 `codex app-server` JSON-RPC `account/rateLimits/read`；Tier 2 离线回退只读 `~/.codex/sessions/`） | 固定 `local`；`all` / `codex_plan` | Primary（5 小时）与 Secondary（每周）订阅剩余%与重置时间；不编造绝对额度 | 结合 `OrcaDiscoveryCache` 与 `MtimeDirCache`；绝不读 `~/.codex/auth.json` | ❌ |

#### 5.1.2 核心业务规则

- **多账号与固定排序**：代码无硬性账号数上限；`account_id` 唯一且符合 `[A-Za-z0-9][A-Za-z0-9._-]{0,63}`。账号按用户配置顺序展示；单账号下多套餐固定按 `agent_plan → coding_plan → token_plan → antigravity_plan → codex_plan` 排序；窗口固定按 `five_hour → weekly → monthly` 排序；同名账号自动附加 region 或序号消歧。
- **轮询与告警**：刷新间隔可配 `5–1440` 分钟（默认 `15` 分钟）；休眠唤醒若已到期仅合并触发一次刷新。低额度告警阈值 `1–99%`（默认 `10%`），可选「窗口重置时提醒」；任一窗口剩余下穿阈值触发一次通知，回升至阈值以上或窗口重置后自动重武装（防重复轰炸）。
- **在线模型目录（`core/model_catalog.py` → `models.json`）**：静态内置百炼 10 项（含 `lightweight` 标记）与小米 MiMo 3 项；在线拉取支持 OpenAI `/models`、Anthropic `/v1/models`（最多 5 页游标）、火山方舟 AK/SK 套餐模型接口及本地代理 `/p/<id>/v1/models`，过滤图像/视频/语音/决策模型，失败静默回退静态列表且禁止重定向防 Key 泄露。

#### 5.1.3 可测验收标准

- [ ] 5 个来源均可通过配置/无密钥探测成功产出 `UsageSnapshot`，且只报百分比的百炼 Token Plan / Codex 界面与导出均不出现虚构绝对额度。
- [ ] 配置多账号同名套餐时自动消歧，切换套餐/账号不清空另一账号历史，更改凭据后立即清除旧账号内存快照防串号。
- [ ] 网络断开或鉴权失败时保留上次成功快照并明确标示过期，鉴权错引导「检查凭据」、网络错引导「重试」。
- [ ] 任一窗口剩余下穿告警阈值仅发 1 次通知，窗口重置或回升后再次下穿可重新触发。

---

### 5.2 本地 AI Agent 活跃监控与灵动岛（Agent Island）

#### 5.2.1 14 个内置 Agent 完整分类表（`core/agent_prefs.py::AGENT_CATALOG`，`AGENT_CATALOG_VERSION = 2`）

| # | `agent_id` | 规范显示名 | 简称 | V2 默认启用 | 活跃探测主通道（`main`） | 子代理追踪（`main`） | 本机 Token 统计状态 | 设置页单次只读探测规则（`Implemented (main)`） |
| :-: | :--- | :--- | :--- | :-: | :--- | :--- | :--- | :--- |
| 1 | `claude_code` | Claude Code | Claude | ✅ | **Hook** + 只读 JSONL + 进程 | ✅ Hook + JSONL | `Implemented (main)` | `~/.claude/projects` 存在或 `inspect_claude_hooks()` |
| 2 | `codex` | Codex | Codex | ✅ | **只读 JSONL** + 进程 | ✅ JSONL + 通用 Hook | `Implemented (main)` | `~/.codex/sessions` 存在 |
| 3 | `antigravity` | Antigravity | Antigravity | ✅ | **Hook** + 只读 brain + 进程 | ✅ Hook + lineage | `Implemented (main)` | `~/.gemini/antigravity/brain` 存在或 `inspect_antigravity_hooks()` |
| 4 | `mimo_code` | MiMo Code | MiMo | ✅ | **只读 SQLite**（`mimocode.db`）+ 进程 | 仅进程兜底 | `Implemented (main)` | `mimocode.db` 存在 |
| 5 | `cursor` | Cursor | Cursor | ❌ | **进程探测**（IDE 宿主，CPU 12%） | ❌ | 经本地代理 | 活跃快照或 `shutil.which("cursor")` |
| 6 | `opencode` | OpenCode | OpenCode | ❌ | **只读 SQLite**（`opencode.db`）+ 进程 | 仅进程兜底 | `Implemented (main)` | `opencode.db` 存在 |
| 7 | `gemini_cli` | Gemini CLI | Gemini | ❌ | **进程探测** | 仅通用 Hook/进程 | 经本地代理 | 活跃快照、`shutil.which("gemini")` 或 `~/.gemini` |
| 8 | `hermes` | Hermes | Hermes | ✅ (V2) | **只读 SQLite**（`state.db`）+ 进程 | ✅ `parent_session_id` + `async_delegations` | `Implemented (main)` | `default_hermes_db_paths()` 任一文件存在 |
| 9 | `trae` | Trae | Trae | ✅ (V2) | **只读 SQLite**（`state_5.sqlite`）+ 进程 | ✅ `threads.parent_thread_id` | 经本地代理 | `default_trae_db_paths()` 任一文件存在 |
| 10 | `qoder` | Qoder | Qoder | ✅ (V2) | **只读 JSONL**（`logs/sessions`）+ 进程 | ❌ | 经本地代理 | `default_qoder_log_roots()` 任一目录存在 |
| 11 | `openclaw` | OpenClaw | OpenClaw | ✅ (V2) | **只读 JSONL**（`agents/*/sessions/*.jsonl`）+ 进程 | ❌ | `Implemented (main)` | `default_openclaw_roots()` 任一目录存在 |
| 12 | `windsurf` | Windsurf | Windsurf | ❌ | **进程探测**（IDE 宿主，CPU 12%） | ❌ | 经本地代理 | 活跃快照或 `shutil.which("windsurf")` |
| 13 | `kiro` | Kiro | Kiro | ❌ | **进程探测**（IDE 宿主，CPU 12%） | ❌ | 经本地代理 | 活跃快照或 `shutil.which("kiro-cli"/"kiro")` |
| 14 | `qwen_code` | Qwen Code | Qwen | ❌ | **进程探测** | ❌ | 经本地代理 | 活跃快照或 `shutil.which("qwen")` |

- **汇总口径**：2 个 Hook（支持设置页一键装卸）+ 4 个免 Hook 只读 SQLite + 3 个免 Hook 只读 JSONL + 5 个进程探测 = **14 个内置 Agent**；外加支持逗号/换行分隔的**自定义进程关键字**（`CustomAgentSpec`，单条 `<=40` 字符）与 **Orca 宿主会话识别**（工作区标签与托管目录自动发现，含 `HERMES_HOME` 与 `OPENCLAW_HOME`）。

#### 5.2.2 状态机、通知、Orca 跨引擎子代理树与设置页发现探测

- **现网 4 阶段状态机（`Implemented (main)`）**：`waiting_approval`(0) > `running`(1) > `completed`(2) > `idle`(3)；托盘角标状态简化为 `waiting_approval` > `running` > `none`。
- **5 阶段优先级状态机与 `waiting` 规格（`Contract Frozen (Track 1)`）**：
  - 在 `agent/models.py` 新增独立 `waiting` 阶段，纳入 `ACTIVE_PHASES` 与 `visible_hud_sessions(include_idle=False)`；统一优先级锁定为 **`waiting_approval`(0) > `running`(1) > `completed`(2) > `waiting`(3) > `idle`(4)**，组聚合取 `min(parent, *children)`（父等待 + 子运行显示 `running`，父等待 + 子待审批显示 `waiting_approval`，瞬态 `completed` 高于独立静置 `waiting`）；**`waiting`（等待中）严禁与 `waiting_approval`（等待审批）混淆**。
  - **严格排除与静默红线**：`waiting` 严格排除出 `has_live_activity`、`PulseDriver`、`MeteredMonitor.live_boost`、托盘活跃角标及系统通知，且 `completed -> waiting` 单调转移（防回跳重复通知），守住 `< 1%` 空载 CPU 与零额外打扰。
  - **`waiting` 触发与防僵尸退出边界**：
    1. **协同等待子代理**：父会话存在活跃子代理（`waiting_approval` / `running` / `waiting`）时随子代理生命周期无限保活（**不受 `MAX_LOOKBACK_SECONDS = 180s` 限制**）；全部子代理结束后宽限 `30s` 供父会话收尾，超时自动退出。
    2. **Orca 活会话等待回复**：`agent_session_records` 满足 `lease.claimStatus == 'live'` 且 `lastTurn.state == 'settled'` 时，结合 `ownerProcess.pid` 存活校验提供 **`600s` 滑动窗口**保活为 `waiting`；一旦 `lease` 变为 `released`、写入 `sleptAt` 或进程退出则**即时退出**。
    3. **Hook 存活 PID 等待输入**：Hook 存活 PID 超过 `12s` **不删盘**，单调降级为 `waiting` 并受 **`300s` 滑动窗口**约束；一旦 PID 死亡或收到 `SessionEnd` 则**即时删盘退出**。
    4. **CLI 进程兜底（`detector.py`）**：仅对近期 `300s` 活跃过且非 IDE 宿主、非 daemon、非子代理的存活 CLI 进程产出 `waiting`，并由同 PID/同会话的 `hook` / `session_log` / `orca_session` 覆盖去重。
- **Orca `orchestration.db` 与跨引擎父子树（`Contract Frozen (Track 1)` · 守住 `700 LOC` 红线）**：
  - **新建纯 stdlib 只读模块 `core/orca_orchestration.py`**（`<= 250 LOC`，保护 `core/orca_discovery.py` `691/700 LOC`）：强制 `?mode=ro` + `PRAGMA query_only=ON` + `is_unsafe_path()` 与双文件（`.db` + `-wal`）`mtime/size` 缓存，只读接入 `%APPDATA%\orca\orchestration.db` 的 `dispatch_contexts` / `worker_dispatches` / `worker_presence` / `worker_dock_delegations` / `bot_requests`；**严禁读取 `body`/`progress_note`/`spec`/`prompt`/`message` 等任何正文列**。
  - **`core/orca_discovery.py` 兼容性与发现修复**：动态探测表列兼容缺失的 `adopted_native_id`、读取 `journal_items`（`subagent_row` / `subagent_group_key` / `producer_parent_ref`）与 `journal_item_subagent_names` 元数据、补 `GEMINI_HOME`、修复 `agy-sessions` 顶层目录 `mtime` 缓存漏更及候选 `[:64]` 截断风险、升级双文件 WAL `mtime/size` 缓存。
  - **新建 `agent/orca_fusion.py`**（`<= 220 LOC`，保护 `agent/activity.py` `695/700 LOC`）：赋予 `orchestration.db` 最高归属优先级（**覆盖 `has_explicit_user=True` 切断逻辑**），支持跨 `agent_id` 按 `parent_orca_session_id` 挂载父子树（例如 Antigravity 主协调器下挂载 Codex / Claude Code / Hermes 子 Worker）并对 `session_log` 就地提升去重合一。
- **6 类信号源融合**：`hook`、`state_file`、`session_log`、`orca_session`、`process_active`、`process`，支持 Hook 子代理提升与日志去重；进程扫描严格按 `enabled_agents` 裁剪。
- **任务通知与冷却**：独立开关「Agent 完成任务（默认开）」「子代理完成（默认关）」「等待审批（默认开）」，同类通知冷却 `5–600s`（默认 `30s`）。
- **设置页发现探测与来源微标（`Implemented (main)`）**：
  - 纯只读单次探测模块 `core/agent_discovery_probe.py`（`152 LOC`，严禁导入 `agent/`，Hook 检测结果由设置页经 `extra_detected_ids` 传入，全部路径走 `is_unsafe_path()`）；**仅在打开/构建设置页时执行 1 次并缓存于表单周期，严禁接入后台主循环**。
  - 双端「监控的 Agent」2×7 网格呈现 `[6px 绿/灰发现状态点] + [16px 品牌图标 + Checkbox] + [右对齐来源微标胶囊 Hook/SQLite/JSONL/进程]`，并在 Hook 区下方附免 Hook 说明文案。

#### 5.2.3 可测验收标准

- [ ] `waiting_approval` 会话始终排在灵动岛首行并触发审批提醒；关闭某 Agent 后进程探测不再匹配其进程。
- [ ] Hermes（`state.db`）与 Trae（`state_5.sqlite`）均能以纯只读方式识别主/子代理树且不锁写数据库。
- [ ] `core/agent_discovery_probe.py` 零导入 `agent/`、通过 `test_core_never_imports_agent`，双端 2×7 网格无截断（macOS 列宽严格 `<= 216pt`）。
- [ ] `[Track 1]` Orca 派发的 `structworker_*` 与跨引擎子代理（如 Antigravity 派发 Codex/Claude/Hermes）均正确挂载于父主树下并展示各自引擎品牌图标，界面不直接暴露 `structworker_*` 等原始内部句柄，且与 `session_log` 无双重重复条。
- [ ] `[Track 1]` 主 Agent 进入 `waiting` 后在灵动岛、悬浮卡与主弹窗稳态可见不消失，视觉与文案均与 `waiting_approval` 严格区隔（零通知、零托盘告警角标、零脉动）。
- [ ] `[Track 1]` 防僵尸退出闭环生效：Orca `lease` 释放/`sleptAt` 或 Hook 关联 PID 退出时即时退出 `waiting`；子代理全部结束后宽限 `30s` 退出；单会话等待超 `300s`/`600s` 滑动窗自动退化为 `idle`。
- [ ] `[Track 1]` 窗口空间充足时主弹窗、灵动岛与悬浮卡均按视口自适应展示全部活跃与等待 Agent，不再出现无视窗口尺寸的 `[:6]` 或 `max_visible=2` 硬截断。

---

### 5.3 按量 API、本机代理与 Token/费用统计（Metered & Token Stats）

#### 5.3.1 5 类按量服务商（`Implemented (main)`）

| Provider ID | 显示名 | 认证与凭据复用 | 官方余额 | 官方日账单 | 积分/赠金 | 默认上游地址 |
| :--- | :--- | :--- | :-: | :-: | :-: | :--- |
| `volcengine_metered` | 火山方舟 · 按量 | AK/SK（可复用套餐凭据） | ✅ | ✅（T+1） | ✅ | `https://ark.cn-beijing.volces.com/api/v3`（Anthropic：`/api/compatible`） |
| `bailian_metered` | 阿里云百炼 · 按量 | AK/SK（`AliyunBSSReadOnlyAccess`，可复用套餐凭据） | ✅ | ✅ | ✅ | `https://dashscope.aliyuncs.com/compatible-mode/v1`（Anthropic：`/apps/anthropic`） |
| `deepseek` | DeepSeek 官方 | API Key（`sk-…`） | ✅ | ❌ | ✅ | `https://api.deepseek.com`（Anthropic：`/anthropic`） |
| `xiaomi_mimo` | 小米 MiMo 官方 | 按量 API Key（`sk-…`，非 `tp-…`） | ✅ | ✅ | ✅ | `https://api.xiaomimimo.com/v1`（Anthropic：`/anthropic`） |
| `openai_compatible` | 通用 OpenAI / Anthropic 兼容 | 可选 API Key + 自定义 HTTPS Base URL | ❌ | ❌ | ✅ | 用户配置（默认 USD） |

- **SSRF 防护**：所有上游地址经 `validate_upstream_url` + `validate_resolved_host` 校验——强制 `https://`、拒绝 userinfo/query/fragment、阻断 loopback/私网/链路本地/保留 IP 与 DNS rebinding（显式企业代理 `HTTPS_PROXY`/`ALL_PROXY` 环境变量可按设置透传）。

#### 5.3.2 本机被动只读日志源（`Implemented (main)`，7 源）

| # | 账号标识（`LOCAL_LOG_ACCOUNT_IDS`） | 日志源名称 | 扫描路径与读取方式 | 状态 | 去重与防双算要点 |
| :-: | :--- | :--- | :--- | :--- | :--- |
| 1 | `local_claude_log` | Claude Code | `$CLAUDE_CONFIG_DIR/projects/**/*.jsonl`（JSONL 增量尾读） | `Implemented (main)` | 按 `request_id` 与时间/模型窗口与代理去重 |
| 2 | `local_codex_log` | Codex | `$CODEX_HOME/sessions/**/*.jsonl`（JSONL 增量尾读） | `Implemented (main)` | 同上 |
| 3 | `local_antigravity_log` | Antigravity | `~/.gemini/antigravity/brain`（仅解析 `PLANNER_RESPONSE` 计数） | `Implemented (main)` | 同上；零正文读取 |
| 4 | `local_mimocode_log` | MiMo Code | `mimocode.db`（只读 SQLite） | `Implemented (main)` | mtime/`-wal` 签名跳过 + 游标节流 |
| 5 | `local_opencode_log` | OpenCode | `opencode.db`（只读 SQLite） | `Implemented (main)` | 同上 |
| 6 | `local_hermes_log` | Hermes（副标 `state.db`） | `metered/hermes_sqlite_reader.py`（`217 LOC`），主源 `session_model_usage`（复合 PK `(session_id, model, billing_provider, billing_base_url, billing_mode, task)` 高水位 delta 游标，回退重置基线防负，冷启动按留存天数过滤，缺表回退 `sessions`） | `Implemented (main)` | **严禁读 `messages.token_count`（实测全 NULL）或消息正文**；设 `reasoning_included_in_output=True`；`urlparse(billing_base_url)` 命中本机代理端口时跳过该行防双算；`open_sqlite_readonly` + `is_unsafe_path()` |
| 7 | `local_openclaw_log` | OpenClaw（副标 `sessions/*.jsonl`） | `default_openclaw_roots()` + Orca 发现的 `OPENCLAW_HOME` 下 `agents/<id>/sessions/*.jsonl` | `Implemented (main)` | **硬过滤跳过 `*.trajectory.jsonl`**（防 2× 重复计数）；仅解析 `type=="message"` 且 `role=="assistant"` 的 `usage`；映射 `message.responseId -> request_id` 走 1:1 代理去重；费用统一走 `estimate_cost()`（不直接信任日志 `usage.cost`） |

- **7 源单一声明表（`Implemented (main)`）**：`metered/log_sources.py`（`108 LOC`）统一驱动 `token_sources.py`、`state_builder.py` 及双端设置页 2×4 平铺网格（分割线下方放独立 Orca 开关，底部放单条代理去重提示）。

#### 5.3.3 本地计量代理、双轨对账、定价、告警与留存

- **本地 HTTP 代理（`metered/proxy.py`）**：默认**关闭**，严格绑定 `127.0.0.1`，默认端口 `18765`（可配 `1024–65535`）；路由 `/p/<account_id>/v1` 与 `/p/<account_id>/anthropic`；支持 `inject_stream_usage=True` 自动注入流式 usage、`X-TPM-Proxy-Token` 鉴权、可选密钥注入或透传；最大请求体 `32MB`、客户端超时 `60s`、事件队列 `4096`（溢出写入 `events.log` `10MB` 轮转并在下次启动回放）；**端口冲突时不崩溃、不自动换端口**，写 `MeteredViewState.proxy_error` 并在概览/历史页告警（`Contract Frozen / In-Flight（IA 收口 Batch A）`：同步在按量设置页顶部补齐 `proxy_error` 告警横幅并自动展开代理参数区）。
- **双轨对账（`metered/reconciler.py`）**：Track A（官方余额与日账单）与 Track B（本地代理 + 本机只读日志）按 `request_id` 与时间窗口去重；同日存在官方日账单时自动以官方实付覆盖估算（桶状态：`official` / `reconciled` / `estimated`）；国内厂商统一按 `UTC+8` 账单日切分；`LOCAL_LOG_ACCOUNT_IDS` 与真实付费账本严格分离。
- **费用估算与 FX（`metered/pricing.py`）**：内置 **68 条**模型参考单价（DeepSeek 4、MiMo 3、火山 8、百炼 11、通用国产/开源 11、Claude 12、OpenAI 12、Gemini 7），支持 `metered_pricing.json` 用户自定义覆盖；内置 DeepSeek UTC 峰谷 5 折与缓存节省额计算；未命中规则返回 `estimated_cost=None`；可选手动参考汇率（`FxConversionConfig`）跨币种汇总，强制前置 `≈` 标记。
- **按量告警与留存**：支持 6 类告警（余额低于阈值、日预算 80%/100%、月预算 80%/100%、10 分钟消费突增带 30 分钟冷却）；明细留存 `METERED_RETENTION_DAYS = 90` 天，单月事件文件上限 `50,000` 条；套餐历史 `HISTORY_MAX_AGE_DAYS = 90` 天，单文件上限 `10,000` 行，数值无变化 `15` 分钟去重。
- **Token Stats 与导出**：拆分输入、纯输出、思考（按 `reasoning_included_in_output` 守恒不双算）、缓存读、缓存写与缓存命中率圆环；支持 5 档时间（`本次会话` 可重置 / `今日` / `7 天` / `30 天` / `90 天`）、来源筛选（**11 类**，`metered/token_sources.py`）、按模型筛选与 5 种排序；导出提供 UTF-8-SIG 且经 `sanitize_csv_cell` 防公式注入的 CSV 与格式化 JSON。

#### 5.3.4 可测验收标准

- [ ] 同一请求既经本机代理又落本机日志时，按 `request_id` / `responseId` / `billing_base_url` 严格去重，Token 与费用不双算。
- [ ] 同日官方账单到达后自动覆盖本地估算，且未匹配单价的模型诚实显示无估算价而非 `0` 或编造价。
- [ ] 本地代理端口被占用时界面出现明确告警且主进程保持稳定，绝不静默漂移端口。
- [ ] Hermes 复合 PK 游标回退不产负数、不触碰 `messages` 表；OpenClaw `*.trajectory.jsonl` 被 100% 跳过。

---

### 5.4 多 CLI 套餐/模型一键切源配置（CLI Hookup）

#### 5.4.1 Claude Code 与 Codex CLI 切源实现（`Implemented (main)`）

| 维度 | Claude Code（`core/claude_code.py`） | Codex CLI（`core/codex_cli.py`） |
| :--- | :--- | :--- |
| **支持预设源** | 火山方舟（Agent/Coding Plan）、阿里云百炼（Token Plan）、小米 MiMo（Token Plan）、本地代理 `/p/<id>/anthropic` | 火山方舟（Agent/Coding Plan）、阿里云百炼（Token/Coding Plan）、小米 MiMo（Token Plan）、本地代理 `/p/<id>/v1` |
| **目标文件** | `$CLAUDE_CONFIG_DIR/settings.json`（默认 `~/.claude/settings.json`）+ `~/.claude.json`（`hasCompletedOnboarding: true`） | `$CODEX_HOME/config.toml`（默认 `~/.codex/config.toml`）；非密选择落 `codex.json` |
| **核心写键** | `env.ANTHROPIC_BASE_URL`/`ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_MODEL`、顶层 `model`、删 `ANTHROPIC_API_KEY`、别名档位更新/其余空填、可选 `CLAUDE_CODE_SUBAGENT_MODEL` 与 `CLAUDE_CODE_AUTO_MODE_MODEL` | `model_provider`、`model`、可选 `model_reasoning_effort`（`low`/`medium`/`high`）、`[model_providers.<id>]`（`name`/`base_url`/`wire_api`: `responses`\|`chat`、`requires_openai_auth`、`experimental_bearer_token` 或 `env_key`） |
| **备份与安全** | 逐项确认弹窗、外部文件锁、防符号链接、时间戳 `.bak.*`（最多留 **5 份**，`BACKUP_KEEP_COUNT = 5`）并收紧 `0600`（含历史备份）；JSONC 解析，坏文件直接中止 | 同左，写入前经 `tomllib.loads` 校验；保留用户注释及 `notify` / `[mcp_servers.*]` 无关段落；**绝不读取或修改 `~/.codex/auth.json`** |
| **一键恢复默认** | **无**（通过时间戳备份手工恢复） | **支持**（一键恢复 OpenAI 默认，不碰 `auth.json`） |

#### 5.4.2 统一声明式 4-CLI 切源实现（Hermes / OpenClaw，已合入 `Implemented (main)`）

- **统一声明式架构**：已落地 `core/hookup_targets.py`（`HookupTargetSpec`）、`core/hookup_state.py`（`AgentHookupState`）与统一偏好文件 `hookup_prefs.json`（保留现有 `claude.json` / `codex.json` 不破坏兼容）；协议级复用 `openai` / `anthropic` 在线模型目录。
- **预设 Provider 范围（实测校准）**：`core/hookup_targets.py:16-20` 与 `providers/registry.py:362` 中 `HOOKUP_PROVIDERS` 当前包含 **3 个预设服务商**（火山方舟、阿里云百炼、小米 MiMo，排除免密探测的 Antigravity / Codex）+ 本地计量代理路由；自定义 HTTPS 兼容端点当前通过手动编辑 `Base URL` 支持（非官方域名写入前强制二次警示），尚无独立「自定义」预设下拉项。
- **Hermes 写入器（`core/hermes_cli.py`）**：
  - **零新依赖**（不引入 PyYAML），定向补丁写入保留原有 YAML 注释。
  - 写入 Rung 3 具名 `providers.<slug>`（`tpm-volcengine` / `tpm-bailian` / `tpm-mimo` / `tpm-custom`）+ `model.{provider, default}`（彻底规避裸 `custom` 忽略 `codex_responses` 与 401 劫持陷阱）。
  - 支持 3 种 `api_mode`、2 种 `auth_style`（`api_key` / `env_key`）与可选 `reasoning_effort`；**绝不修改 `.env`**；支持一键恢复默认。
- **OpenClaw 写入器（`core/openclaw_cli.py`）**：
  - **三文件安全合并**：① `openclaw.json`（强制保持 `models.mode="merge"` 并保留 `fallbacks`）；② `auth-profiles.json`（仅维护 `<pid>:default`，**严禁碰 OAuth 等无关 profile**）；③ 仅当既有 `models.json` 已存在且包含托管 `<pid>` 时同步更新以破除 merge 旧值遮蔽（不存在则不创建）。
  - 支持 Gateway 热加载（`kind: "hot"`）与一键恢复默认。
- **双端 UI 面板**：已落地 `ui_tk/agent_hookup_page.py` / `ui_tk/ui_hookup.py` 与 `macos/agent_hookup_page.py` / `macos/hookup_settings.py`；顶部采用「带 16px 品牌图标下拉选择器（保持 `0=claude, 1=codex, 2=hermes, 3=openclaw` 兼容索引）+ 右侧状态胶囊」，固定 4 段动态骨架。

#### 5.4.3 双向套餐 / 本地代理直连 Agent 接入与现网断点修复（`Contract Frozen / In-Flight（IA 收口 Batch B）`）

- **纯逻辑桥接与双端来源条**：新增纯推导模块 `core/hookup_presets.py`（`<= 220 LOC`，零循环依赖、零 `core -> metered/agent` 逆向导入，一次性抽干 14 处重复逻辑——4 处 `_PLAN_PRESETS`、4 处火山 `plan_type` 推导与 6 处本地代理回填，**净减 ~180–240 LOC**）及双端共享组件 `ui_tk/hookup_source_bar.py`、`macos/hookup_source_bar.py`（各 `<= 130 LOC`，防止撑爆既有近 700 LOC 文件）。
- **范围边界锁定**：来源列表严格锁定为「**3 云端可接入套餐**（火山方舟 / 阿里云百炼 / 小米 MiMo，单账号多套餐展开为独立预设；**严格排除 `antigravity` / `codex`**）+ **全量已启用按量代理账号**」；本轮**不扩展 `HOOKUP_PROVIDERS`** 做 DeepSeek / MiMo `sk-` 无代理直连，Codex 面板本轮先复用 `core/hookup_presets.py` 去重，**不强行合并进 `GenericHookupPanel`**。
- **入口 A（正向推送）**：在多套餐概览卡片（`ui_tk/popup_plans_overview.py`、`macos/details_plans.py`）、单卡详情与账号设置页（非新建且 `supports_claude_hookup=True`）展示轻量下拉按钮「接入 Agent ▾」（账号页标「应用到 CLI ▾」），Antigravity / Codex 严格隐藏；点击弹出带 `14px` 品牌图标的 4-CLI 选择菜单（`Claude Code` / `Codex` / `Hermes` / `OpenClaw`），选中后一步直达 `claude` 页签锁定目标 CLI 并带入服务商、地域、套餐端点与协议模式。
- **入口 B（反向拉取 · 双行紧凑头部）**：适配 Win `600px` / macOS `500pt`，顶部收口为两行等宽对齐结构：
  1. 第 1 行（目标行）：左对齐标签「目标 CLI」（Win `~108px` / macOS `~104pt`）+ 带 `16px` 品牌图标 4-CLI 下拉（保持 `0=claude, 1=codex, 2=hermes, 3=openclaw` 索引兼容）+ 右侧状态胶囊（`已切源` / `原生默认` / `未检测到`）。
  2. 第 2 行（来源行，`hookup_source_bar.py`）：等宽标签「配置来源」+ 统一下拉（`手动配置` / 已记录套餐列表 / 本地计量代理）；既无可用套餐且代理未启用时自动隐藏第 2 行。
- **凭据安全红线与多账号隔离**：
  - **多账号推理 Key 独立槽位**：`core/credential_vault.py` 与 `core/storage.py` 扩展 `load_inference_key` / `save_inference_key` 支持 `plan_inference:{account_id}` 独立槽位，读取兼容只读回退旧 `{provider}_inference_api_key` 单槽，防同厂多账号串号且 100% 向后兼容。
  - **火山方舟 / 阿里云百炼**：控制面 AK/SK 与推理 API Key 严格独立绝不可自动转换复用；选中套餐来源后在来源行下显示内联提示「监控 AK/SK 与推理 Key 独立，请确认下方 API Key」并聚焦输入框。
  - **小米 MiMo**：监控凭据本身即 `tp-…` / `ttp-…` Token Plan Key，仅当 `base_url` 严格匹配官方域名（`https://token-plan-{region}.xiaomimimo.com/...`）时提供显式复选框「复用已保存的 Token Plan 监控 Key（`tp-…`，仅限官方域名）」——**受限内存态候选、关窗 `clear_secrets()` 清零、零明文回显至输入框或落盘草稿、改自定义域名自动取消勾选、严禁混用按量 `sk-` Key**，写入前逐项确认弹窗显式标明复用来源账号别名与官方域名。
  - **本地计量代理**：推导本机代理 URL 与运行时临时 `proxy_token`（保持内存临时态，绝不入钥匙串或覆盖服务商密钥）。
- **同步修补 3 处现网接入缺陷**（按量设置页顶部 `proxy_error` 横幅同步归属 Batch A）：
  1. 双端 Codex `fill_codex_metered_proxy` 漏用 `HOOKUP_TO_METERED_PROVIDER` 映射（`ui_tk/ui_codex.py:303-308`、`macos/codex_settings.py:384-389`），并修补 `macos/codex_settings.py:410,456-458` 误读 `proxy.allow_unauthenticated_passthrough` 与 `_stored_codex_key` 笔误；
  2. 火山方舟 `Hermes`/`OpenClaw` 传空 `plan_type`（`ui_tk/agent_hookup_page.py:224,241-243`、`macos/agent_hookup_page.py:158-161`）及阿里云百炼全 4-CLI 漏读 `plan_type`（Coding Plan 自动填 Coding 端点并切 Codex `wire_api="chat"`）；
  3. 全 4-CLI 统一从 `settings.effective_accounts()` 读取多账号 `PlanAccountConfig.region`（不再仅读遗留 `settings.region`）。

#### 5.4.4 可测验收标准

- [ ] 任何外部配置写入前必先弹出逐条变更清单（显示解析后绝对路径与明文风险），取消则零磁盘写入。
- [ ] Codex 写入与恢复全过程对 `~/.codex/auth.json` 的读取/修改次数均为 0。
- [ ] Hermes 写入不依赖 PyYAML 且零修改 `.env`；OpenClaw 写入保持 `models.mode="merge"` 且 OAuth profile 字节级无损。
- [ ] `[IA 收口]` 火山/百炼套餐直连不将 AK/SK 填入推理 Key；小米 MiMo 切换非官方域名后自动取消监控 Key 复用勾选；Antigravity / Codex 套餐卡不出现「接入 Agent ▾」按钮；4-CLI 正确带入多账号 `region` 与活跃 `plan_type`。

---

### 5.5 桌面常驻载体、设置中心与运维诊断（`Implemented (main)`）

- **托盘 / 菜单栏聚合规则**：严重度优先级 `error > warning > ok > unconfigured`（忽略未配置项，除非全未配置）；悬停摘要多套餐最多展示前 4 个最低窗口，超出折叠为「…另 N 个套餐」。
- **CLI 参数与内建探针（`src/token_plan_monitor/__main__.py`）**：
  1. 无参数：启动桌面 GUI（单实例锁保护）。
  2. `agent-hook [--agent <id>] [--event <name>] [--phase <phase>] [--detail <text>] [--data-dir <dir>] [--marker <str>]`：快速通道（早于 UI/keyring/storage 导入，失败静默退出 0；`antigravity` 恒输出 `{}`）。
  3. `--self-check`（仅 Windows frozen exe，输出 `self-check-result.txt`，共 **9 项探针**）：① frozen/`win32` 环境；② 核心模块与 `sqlite3` `SELECT 1`；③ `WinVaultKeyring` 后端；④ 便携 `data/` 与 `logs/` 邻接 exe；⑤ 打包图标与 CA 证书包；⑥ `logs/app.log` 创建；⑦ 临时目录 `config.json` 与 `history/*.jsonl` 往返；⑧ Windows 凭据管理器真实读写删往返（`TokenPlanMonitor.SelfCheck`）；⑨ 子进程实跑 frozen `agent-hook`。
  4. `--notify-probe`（仅 macOS 调试）：经 LaunchServices 校验通知授权与点击回环。
- **数据与日志目录（`core/paths.py`）**：支持 `TOKEN_PLAN_MONITOR_DATA_DIR` 覆盖。Windows 便携版写 `<exe>/data/` 与 `<exe>/logs/`（不可写回退 `%LOCALAPPDATA%\TokenPlanMonitor`）；macOS 固定 `~/Library/Application Support/TokenPlanMonitor/` 与 `~/Library/Logs/TokenPlanMonitor/`。
  - 核心 JSON：`config.json`、`claude.json`、`codex.json`、`hookup_prefs.json`、`models.json`、`agents.json`、`metered.json`、`metered_pricing.json`、`widget.json`、`window_geometry.json`、`appearance.json`。
  - 子目录：`snapshots/<provider>/<region>/<account>.json`、`history/<provider>.<region>.jsonl`、`metered/bills/*.json`、`metered/events/*.jsonl`、`agent-state/*.json`、`locks/`（macOS 含 `instance-<hash>.lock`）。
  - 日志：`app.log`（`512 KB × 2` 轮转）、`fatal.log` / `fatal.log.1`（`512 KB` 轮转 + `faulthandler` + frozen stderr 重定向）。
- **脱敏诊断（`core/export.py::build_redacted_diagnostics`）**：「偏好 → 关于与诊断」提供版本号、打开数据/日志目录及「复制诊断摘要」，仅含版本/OS/Python/计数/端口与路径，严格零密钥；历史与日志仅存 AK SHA-256 前 12 位单向指纹。
- **跨视图快捷打通（`Contract Frozen / In-Flight（IA 收口 Batch A）`）**：按量概览中的模型拆解行（`ui_tk/popup_metered.py:274` 须轻量化抽 helper 守住 `<=700 LOC`、`macos/details_metered.py:249`）升级为可点击项（悬停底色 + 弱化右箭头 `›`），点击直接调用 `open_token_stats(model_filter=mrow.model)` 聚焦至该模型的 Token 统计视图。

---

## 6. 双端 UI/UX 交互与品牌视觉规范摘要

### 6.1 七大界面载体尺寸与交互硬约束

| 界面载体 | 精确尺寸与布局预算 | 关键交互与动效规则 |
| :--- | :--- | :--- |
| **桌面悬浮配额卡 + 悬停预览** | 默认 `384×133`（最小宽 `320`；Bar 最小高 Win `124` / macOS `133`；Ring `168`；Stacked 最多 4 行动态增高）；悬停预览固定宽 `304` | `350ms` 延迟弹出悬停预览；`Contract Frozen (Track 1)`：Agent 状态条取消 `max_visible=2` 硬限，按当前卡宽自适应展示 **`2–6` 芯片**再折 `+N`；Win 单击开主窗 / macOS 单击不开窗且支持「桌面组件」模式 |
| **主详情弹窗** | Win 统一 4-Tab 主窗 `600×500`；macOS 独立详情窗 `480×520`；`Contract Frozen (Track 1)`：取消圆环主窗 `RING_DETAIL_MAX_HEIGHT = 420` 硬锁，改按工作区高度动态上限（如 `min(780, work_h - 120)`） | 顶栏三态外观快切、状态胶囊、套餐/按量切换与多套餐切换器（`<=4` 分段条，`>4` 下拉）；全零成本有 Token 时模型条自动切 tokens 权重；`Contract Frozen (Track 1)`：底部「本地 AI Agent」默认 **`<=24` 组全展**（超 24 折叠），移除 `g.subagents[:6]` 死上限（`<=12` 默认全展，超 12 可点击展开并同步修 `_group_shape` 签名），移除 `_cap_title(22/28)` 固定字符硬切（按容器像素宽动态省略 + 窄宽双行防挤压） |
| **灵动岛 / 悬浮胶囊** | Win 胶囊高 `32dp`（自由拖拽 + 顶部居中磁吸）；macOS 纯黑 `#000000` 刘海双翼（`CAShapeLayer` 弹簧形变）；`Contract Frozen (Track 1)`：展开宽解耦紧凑宽，动态测量至 **`360–480dp`** | `180ms` 悬停展开、`260ms` 收起、单击固定；`Contract Frozen (Track 1)`：取消 `ISLAND_MAX_ROWS = 6`，按屏幕工作区高度动态计算 **`6–14` 行**，保留同组全部孤儿子代理（修仅取 `[0]` 缺陷），超限底部提供可点击「另有 N 个会话 · 查看全部 →」直跳主弹窗；Token 区含 `+Δ` `2.4s` 脉冲与 Top-3 模型直跳 |
| **Token 统计** | Win 内嵌 Tab 最小 `520×440`；macOS 独立窗 `580×600`（`⌘T`） | 4 KPI + 模型占比条 + 5 维构成条 + 堆叠趋势图 + 分模型卡片；5 档时间、来源/模型筛选、5 排序、复制摘要与 CSV 导出 |
| **用量历史** | Win 内嵌 Tab 最小 `480×420`；macOS 独立窗 `600×500` | 24h/7d/30d/90d；套餐折线重置处断开 + 阈值虚线；按量 3 指标（花费/Token/缓存命中）+ 官方实心/估算虚线柱 + `2s` 流式防抖 + CSV/JSON 导出 |
| **托盘 / 菜单栏与通知** | 图标含右下配额双编码角标（颜色+形状）与左上 Agent 点 | 3 通道 10 类事件（套餐 2 / 按量 6 / Agent 2）；Win Fluent `FloatingMenu` + 8 条去重气泡；macOS `NSMenu` + `timeSensitive` 8 条缓冲通知 |
| **设置中心 5 页签** | Win 最小 `600×260`（2×7 网格每列净宽 `245–260px`）；macOS 宽 `500pt`（每列 `216pt`，行内 `6+10+16+126+54=214pt <= 216pt`） | 首次无配置自动直达；外观实时预览，`Esc`/取消回滚；校验失败保草稿并聚焦出错字段；`Contract Frozen (Track 3 · Batch A 合入后收口)`：`ui_tk/settings_agents_page.py` 探测圆点改 `tk_icons.dot_image`、`cell` 改 3 列 `grid`/右置 `badge` 防挤裁、`badge` 字号改像素缩放 `role_font`、Hook 按钮行防 `600px` 溢裁 |

### 6.2 主题、排版、无障碍与语义色规范

- **三态主题**：双端支持 `light` / `dark` / `system`（`core/appearance.py`、`macos/theme.py`）。
  - **Windows 色板与 Win11 Fluent 中性灰升级（`Contract Frozen (Track 2)`）**：
    - 现网基线为 `surface` `#EEF1F6`/`#13151A`、`card` `#FFFFFF`/`#20232B`、`island` `#F9FAFC`/`#1B1E25`、`accent` `#007AFF`/`#409CFF`；
    - **Track 2 冻结色板**：Light 收敛至 `surface=#F3F4F6`、`card=#FFFFFF`、`border=#D8DCE3`、`border_subtle=#E5E7EB`；Dark 收敛至 `surface=#1C1E24`、`card=#252830`、`card_elevated=#2C303A`、`border=#313540`、`border_subtle=#2D313B`；深色 `RoundedPanel` 移除默认 `7–9px` 阴影留白，改为 `1px border_subtle` 描边统一主窗、浮卡与灵动岛灰阶。
    - `WINDOWS_TYPE_RAMP`（`26px → 11px`）+ FreeType 2D 灰度抗锯齿中/拉丁混排；`ValueAnimator` 60fps / `PulseDriver` 15fps，响应系统减弱动态。
  - **Windows 窗口合成、标题栏 Fluent 控制键与全量 AA（`Contract Frozen (Track 2)`）**：
    - **主窗与浮窗合成**：主窗移除 `DWMNCRP_DISABLED` 与 `DWMWA_COLOR_NONE`，恢复 Win11 原生 `8px DWMWCP_ROUND` + `DWMNCRP_ENABLED` + `DwmExtendFrameIntoClientArea(0, 0, 1, 0)` + `1px DWMWA_BORDER_COLOR`（浅 `#D8DCE3` / 深 `#313540`）与原生阴影，淡入动画结束后清除 `WS_EX_LAYERED`；全部 `overrideredirect` 浮窗与灵动岛统一纯原生 `8px DWMWCP_ROUND`（Tooltip/小下拉 `4px DWMWCP_ROUNDSMALL`）+ `1px DWMWA_BORDER_COLOR`，彻底移除 1-bit `CreateRoundRectRgn`、异色 `surface` 外角与 `16px UpdateLayeredWindow` 方案（Win10 回退直角或 `1px` 描边）；下线废弃 Acrylic 路径并将 `apply_window_effects` / `install_window_effects` 默认参数改为 `glass=False`。
    - **标题栏控制键**：`self.controls` 贴齐窗口右上角（`padx=0, pady=0`），彻底删除 `draw.ellipse` 正圆底盘；`ChromeButton` 改为纯矩形 `46×32*s`（窄窗 `<420dp` 收紧至 `38×30*s`），关闭键使用独立 Token `chrome_close_hover=#C42B1C` / `chrome_close_pressed=#B22417` / `chrome_close_fg=#FFFFFF`（彻底替换深色模式误用的浅粉 `#FF8791`）；左侧 `ThemeIconButton` 改为 `28×26*s`（`4px` 微圆角矩形）。
    - **DPI 与全量 AA**：补齐 `ui_tk/popup_dpi.py` 对 `RoundedPanel`、`ChromeButton`、`ThemeIconButton` 的缩放；12+ 剩余原生 Canvas 文本与图元全量接入 `aa_text.draw_canvas_text` 或 `4×+BOX` Pillow 超采样缓存。
  - **macOS 色板**：动态 `NSColor`（`TokenPlanMonitor.<name>`）手调 sRGB 满足 **WCAG `>= 4.5:1`**（最窄 `error` 为 `4.77:1`）；SF Rounded 等宽数字；零 `drawRect_`/`NSBezierPath`，纯 `CALayer`/`CAShapeLayer` + Model-Layer-First CoreAnimation，响应 reduce motion。
- **统一语义色体系与 `waiting` 静态规范（`Contract Frozen (Track 1)`）**：
  - 既有语义色：运行/主色蓝、子代理紫、待审批/偏低琥珀、完成/正常绿、耗尽/错误红 + 4 档余量渐变 + 按量 5 维色；**严禁按 Agent 新增独立品牌强调色**。
  - **新增 `waiting`（等待中）柔和蓝灰静态语义色**（严禁使用浅琥珀防混 `waiting_approval`）：
    - Windows Light：`status_waiting_tint=#ECF2F8` / `status_waiting_dot=#5B7FA6` / `status_waiting_text=#3E5C7A`（对比度 `6.14:1`）；
    - Windows Dark：`status_waiting_tint=#222C38` / `status_waiting_dot=#7BA3CC` / `status_waiting_text=#9EC0E2`（对比度 `8.06:1`）；
    - macOS `macos/theme.py`：sRGB 动态色对 `Aqua (0.24, 0.36, 0.48)` / `DarkAqua (0.62, 0.75, 0.89)`；
    - 图标与聚合文案：统一采用 `4×` 静态蓝灰空心环（零波形、零脉冲）；灵动岛折叠态 3 档聚合文案为 `<父名> · 子任务待审批`（琥珀提醒态）/ `<父名> · N 个子任务执行中`（蓝色活跃态）/ `<父名> · 等待中`（柔和蓝灰静态驻留）；主弹窗摘要胶囊纯等待态显「N 个等待中」；桌面悬浮卡显柔和蓝灰静态环 + 短名 +「等待」。

### 6.3 品牌命名铁律、对比度修复与 GDI 零泄漏约束

1. **命名铁律**：全端（Token 统计、灵动岛、悬浮卡、托盘菜单、设置页、官网与文档）统一使用 **`Hermes`** 与 **`OpenClaw`**（保留驼峰大小写），**严禁使用两字母缩写指代 OpenClaw**，避免与 `OpenCode` 混淆。
2. **图标暗底对比度硬标准（`Implemented (main)`）**：
   - `hermes` 单色自适应图标在 macOS 纯黑灵动岛强制传 `force_dark=True`；Windows 随主题重建。
   - `openclaw.png` 浅底对比度 `4.68:1` 达标，但深底实测低于 WCAG 非文本 `3:1` 基准（`#1B1E25` 为 `2.49:1`、`#20232B` 为 `2.37:1`、纯黑刘海 12–16px 为 `2.92:1`）。已在 `core/brand_icons.py` 的 Pillow 缩放缓存层为 `icon_id == "openclaw" and dark` 一次性合成 `rgba(255,255,255,0.14)` 轻量圆角微底托 + `1px rgba(255,255,255,0.18)` 柔边，使深底对比度 `>= 3:1` 且 **0 额外 GDI 句柄**。
3. **Windows Tk GDI 守卫**：所有新增图标与 AA 文本位必须经 `cached_brand_photo` / `set_checkbutton_brand_icon` / `aa_text`（每 Toplevel 上限 `256` 项 LRU + `<Destroy>` 自动释放）并接入 `set_theme` 重建，严禁在高频重绘路径直接创建 `ImageTk.PhotoImage`。`Contract Frozen (Track 1)`：主弹窗全量展开 Agent 列表（`<=24` 组 / `<=12` 子代理）须严格复用增量 widget 与 Toplevel 级 `256-LRU` 相位图缓存，`waiting` 静态空心环严禁挂载 `PulseDriver`，守住稳态 GDI 句柄净增速 `0.0 / 10min`。

### 6.4 窗口信息架构收口与标准分层折叠规范（`Contract Frozen / In-Flight（IA 收口 Batch A / Batch B）`）

> 本节整合 Owner Item 56 拍板与 Architect-Designer 终版冻结实施契约（见 `D-12` / `D-13`）：**严格按 Batch A → Batch B 分两批实施（每批合入前必经独立只读盲审）**；保留 5 个页签键名（`account` / `metered` / `preferences` / `agents` / `claude`，保 `SETTINGS_PAGES` 与 `segmentCount()==5`），双端统一显示名为 **`套餐` / `按量` / `偏好` / `Agent 监控` / `Agent 接入`**。

#### 6.4.1 双端统一折叠原语与 3 项架构硬护栏（Batch A）

- **独立新建模块**：Windows `src/token_plan_monitor/ui_tk/tk_collapsible.py`（`<= 130 LOC`）；macOS `src/token_plan_monitor/macos/collapsible.py`（`<= 160 LOC`，从 `claude_settings.py` 抽离并复用 `disclosure_image` + `animate_disclosure_reveal` + `relayout_sections(body, sections)`）。
- **硬性技术约束**：
  1. **预构建控件树 + 仅切可见性**：全部 L2 子控件在页面构建期一次性实例化并保持挂载至原 `entries` / `fields` / 属性字典，仅经 `grid_remove()`/`grid()`（Win）与 `setHidden_()`（macOS）切换显隐；**严禁折叠时懒创建或销毁**。
  2. **Windows 侧零抖动与 GDI 守卫**：包裹 `freeze_widget_redraw(dialog.body)`，`toggle()` / `expand()` **严禁**调用 `update_idletasks()` 或 `dialog._fit()`；展开时设 `ScrollableBody._wrap_dirty = True` 并触发 `_content_changed()` / `_schedule_bind_children()` 保障折行与滚轮，接入 `set_theme` 且零额外 GDI 句柄增长。
  3. **macOS 侧布局与焦点链**：纯 `FlippedView` 帧堆叠（无 `NSStackView` 混排，严守 `500pt` 宽）；折叠切换前必先调用 `clear_field_errors(page=...)`；同步修补 `macos/settings_validation.py:114-127` 使 `show_field_error` / `clear_field_errors` 高度变化时正确下移下游兄弟区块；泛化 `focus_settings_field` 按 `_field_sections` 自动展开并更新 `update_settings_key_order()`。
  4. **报错强穿透与记忆规则**：表单校验失败命中收起字段或存在活跃运行态报错（如 `MeteredViewState.proxy_error`）时，强制自动展开对应折叠区并滚动聚焦；同一设置窗会话内记忆展开态，关闭重开默认恢复收起（依靠动态摘要胶囊保障可发现性）。
  5. **3 项架构硬护栏**：
     - **护栏 ①（`metered` 必填 URL 可见性）**：当 `provider == "openai_compatible"` 时 `m_base_url` 必填，必须保持 L1 可见或自动展开，严禁隐藏在未展开的 L2 折叠区内；
     - **护栏 ②（`agents` 静态一次分区）**：`agents` 页 L1（已启用或本机已探测到）与 L2（其余未启用且未探测）在页面构建时一次性静态分区、不随勾选实时跳移；若全 14 项已在 L1，则不渲染多余子网格；
     - **护栏 ③（macOS `plan_label` / `ak` / `sk` / `region` 挂载层级）**：`account` 页 `plan_label` / `ak` / `sk` / `region` 控件**严禁**移入嵌套子 `FlippedView`，必须直挂 `ui.settings_body`，以守住 `tests/macos_preview/checks_settings.py:92,123` 与 `assertions.py:92-112`（`well.superview() == ui.settings_body`）。
- **头部与展开视觉规范**：
  - 整行 `32px/pt` 可点击热区（圆角 `8px/pt`、顶 `1px seam` 分割线，支持键盘 `Space`/`Enter` 与 macOS `nextKeyView` 焦点链），左至右三段排版：`[11px 披露箭头 ▸/▾]` + `[12.5px 半粗标题]` + `[弹性留白]` + `[右对齐动态摘要]`。
  - **动态摘要规则**：**仅收起态显示，展开后隐藏**。含非默认自定义值或运行态时用浅蓝/琥珀柔底胶囊（如 `运行中 :18765`、`2 项已配置 · 日 ¥50`、`已保存 3 条`、`Hook 已安装`）；纯默认/全关闭态用次要灰无底微字（`已关闭` / `默认`）。
  - **展开态层级**：内容左缩进 `12px/pt` 并配左侧 `2px` 引导竖线（`border_subtle`）。

#### 6.4.2 5 页签标准分层精确映射与首屏减负目标

| 页签 Key（双端统一显示名） | L1 高频核心（默认首屏直出） | L2「高级设置 ▸」折叠区（预构建仅隐藏） | 预期首屏高度压降 |
| :--- | :--- | :--- | :-: |
| `account`（**套餐**） | 已配置账号切换、新增/测试/删除、**「应用到 CLI ▾」**（Batch B，非新建且 `supports_claude_hookup=True`）、监控服务商、**账号别名（`plan_label`）**、启用开关、凭据输入与**全部服务商 `地域（region）`（火山/百炼/小米）**常驻可见（macOS 上 `plan_label` / `ak` / `sk` / `region` 直挂 `ui.settings_body`） | **仅折叠 `plan_scope`**（仅对支持该字段的服务商显示，置于 `region` 与既有凭据获取说明之间）；凭据获取说明维持原折叠逻辑 | 精简首屏且保持 `macos_preview` 零改动 |
| `metered`（**按量**） | 顶部 `MeteredViewState.proxy_error` 告警横幅（出错时自动展开 `L2-2`）；已配置按量账号切换、新增/测试/删除、服务商、启用开关、显示名、复用套餐 AK/SK、凭据、本机日志被动计量总开关；**硬护栏：`provider == "openai_compatible"` 时 `m_base_url` 必填，保持 L1 可见或自动展开** | **L2-1 预算与低余额告警**：**迁回原错放于汇率卡首行的 `prefs.alert_enabled`** + `daily_budget`、`monthly_budget`、`balance_alert_threshold`、`spike_10m_threshold`<br>**L2-2 本地代理与 7+1 本机日志明细**：代理开关/端口/`include_usage`/`HTTPS_PROXY`/Key 注入/免令牌透传/复制地址与令牌 + `account_id`/`base_url`（非 `openai_compatible`）/`currency` + 2×4 `LOG_SOURCES` 7 项 + 分割线下 `orca_enabled` + 去重提示<br>**L2-3 汇率与自定义单价**：`fx.enabled`、`m_fx_usd`、自定义模型单价列表 | **`-71%`**（`~2000px → ~580px`） |
| `preferences`（**偏好**） | 主题模式（跟随/浅/深）、额度图形（圆环/条形，macOS 含预览卡）、桌面卡多套餐/按量模式、**`refresh_minutes` 常驻**（保安全直观与 `checks_settings.py:103`） | **L2-1 低额度告警与重置提醒**：`alert.enabled`、`threshold_percent`、`notify_on_reset`、macOS 通知权限盒（权限被拒时自动展开高亮）<br>**L2-2 关于与诊断**：版本号、打开日志/数据目录、复制脱敏诊断摘要 | 首屏一屏呈现 |
| `agents`（**Agent 监控**） | 运行提示总开关、桌面卡状态条、悬浮胶囊/灵动岛开关、**构建期静态分区的已启用/已探测 Agent 列表**（不随勾选实时跳移）、Claude Code / Antigravity Hook 一键装卸 | **L2-1 任务通知与载体进阶**：完成/子代理/审批提醒、冷却 `5–600s`、待机显示、macOS 跨空间跟随/全屏自动隐藏<br>**L2-2 扩展 Agent、自定义进程与通用 Hook**：构建期未启用且未探测的其余 Agent（预构建保 14 项字典完整；全 14 项在 L1 时不渲染多余子网格）、`monitor_orca_sessions`、`custom_agents`、Codex/通用 Hook 片段 | **`-58%`**（`~1250px → ~520px`） |
| `claude`（**Agent 接入**） | 双行紧凑头部（目标 CLI + 状态胶囊 / Batch B 配置来源下拉）、服务商、套餐端点预设、主模型下拉/刷新、**`base_url` 常驻**（保端点安全核对与 `checks_claude.py:24`）、推理 API Key、写入/恢复操作按钮 | **高级选项 ▸**（**Win Claude 对齐 macOS 默认折叠**，统一覆盖全部 4-CLI）：Auto mode 分类模型/Subagent 模型/自定义模型 ID、地域覆盖、`wire_api`/`api_mode`、`reasoning_effort`、`auth_mode`/`env_key`、通过本地代理路由按钮、目标文件路径预览（严保 `checks_claude.py:21-48` 初始隐藏与 `nextKeyView` 焦点链） | **`-53%`**（`~1100px → ~520px`） |

---

## 7. 非功能性需求（实机 SLA）、架构分层边界与安全隐私红线

### 7.1 六层无环架构与自动化门禁

| 层 / 子包 | 核心职责 | 严格依赖边界 |
| :--- | :--- | :--- |
| `core/` | 领域模型、轮询、持久化、凭据库、展示规则、CLI 配置写入器 | **严禁导入 `agent/`**；`core -> metered` 仅 `core/storage.py` 唯一白名单；底层 `agent_log_common.py` / `agent_prefs.py` / `process_utils.py` 为 **100% 纯 stdlib** |
| `providers/` | 5 个套餐/配额来源客户端与注册表 | 仅下行依赖 `core/` |
| `metered/` | 本地日志只读计量、本地 HTTP 代理、对账、定价与 Token 统计 | **严禁与 `agent/` 互引** |
| `agent/` | 进程检测、Hook CLI/安装器、SQLite/JSONL/Orca 活跃监控 | **严禁与 `metered/` 互引** |
| `ui_tk/` | Windows Tkinter + Win32 + `pystray` 原生外壳 | 组合模式（零 `MonitorUI.__getattr__`）；26 个模块纳入 `mypy` 门禁 |
| `macos/` | macOS AppKit + CoreAnimation 原生外壳 | 源码零依赖 `__getattr__`（`macos/ui.py` 暂留垫片待真机清理）；5 个模块纳入 `mypy` 门禁 |

- **自动化架构与静态门禁**：
  - `tests/test_architecture.py` **12/12 硬守卫**：0 循环依赖（含 `TYPE_CHECKING`）、严格分层边界、`core -> metered` 唯一白名单、0 `core -> agent`、底层 `core` 纯 stdlib、**全仓单文件 `<= 700 LOC`**、禁止跨子包私有导入、symtable 无未定义全局、`MonitorUI` 组合而非 mixin、UI 控制器委托语义、内部导入解析、UI 源码零 `__getattr__` 依赖。
  - `mypy` 覆盖 **154 个源文件**（`core/` + `providers/` + `agent/` + `metered/` + `runtime.py` + `__main__.py` + **26 个 `ui_tk/`** + **5 个 `macos/`**，验证自 `pyproject.toml:61-106`）0 errors；`ruff` 与 `compileall` 0 errors（IA 收口 Batch A/B 落地时同步纳入 `ui_tk/tk_collapsible.py` 与 `ui_tk/hookup_source_bar.py`，`core/hookup_presets.py` 随 `core/` 自动覆盖；Track 1 新增 `core/orca_orchestration.py` 与 `agent/orca_fusion.py` 随 `core/`、`agent/` 自动覆盖）。

### 7.2 性能与资源实机 SLA（Windows 11 基准）

| 指标项 | 目标 SLA | 实测基线（`main @ 0f421be`，延续 `6ffca67` 实机压测） |
| :--- | :--- | :--- |
| 空载平均 CPU 占用 | `< 1.0%` 单核 | **`~0.52%`** 单核 |
| 3 活跃 Agent 场景 CPU | `< 15%` 单核 | **`~9%`**（早期 56% 优化后） |
| 灵动岛动画刷新节拍 | 轻载低功耗 | `PulseDriver` **`66ms`**（`~15 FPS`） |
| 空载稳态 GDI 句柄净增速 | `0.0 / 10min` | **`0.0 / 10min`**（`aa_text` 单一强引用 + 256 LRU + `<Destroy>` 清理） |
| `ReconcileCache` 稳态命中率 | `>= 85%` | **`92.7% – 100%`** |
| 游标落盘节流（`log_cursors.json`） | `>= 12s` 节流，退出 100% 刷盘 | **`>= 12s`** 节流 + 退出同步 flush |
| 悬浮卡缩放事件泵延迟 | `P95 < 10ms` | **`P95 < 7ms`**（3-slice 渐变快速路径 + Win11 原生 `DWMWCP_ROUND`） |
| 发布构建门禁 | 100% 自动化校验 | 依赖锁、CRT 检查、许可证/notices、Windows `--self-check` 9/9 + 12s 托盘探针、macOS `lipo`/`otool` + 冻结 `agent-hook` 探针 + `.sha256` |

### 7.3 安全与隐私不可逾越红线

1. **只读本地数据铁律**：所有外部 SQLite 强制 `open_sqlite_readonly`（URI `?mode=ro` + `PRAGMA query_only = ON`），只读白名单同步纳入 `%APPDATA%\orca\orchestration.db`（`Contract Frozen (Track 1)`：经 `core/orca_orchestration.py` 仅读 `dispatch_contexts`/`worker_dispatches`/`worker_presence`/`worker_dock_delegations`/`bot_requests` 结构化 ID 与状态列，**严禁读取 `body`/`progress_note`/`spec`/`prompt`/`message` 等任务正文**）；全部扫描路径前置 `is_unsafe_path()` 防符号链接与 Windows Junction 逃逸；严禁读取聊天正文与代码。
2. **网络访问白名单与防 SSRF**：仅访问固定官方 HTTPS 地址、用户显式配置的 HTTPS 兼容端点与本机 `127.0.0.1` / `codex app-server`；禁止重定向泄露 Key、禁止 `user:pass@host`、DNS pinning 阻断内网跳转。
3. **凭据与写入安全**：`CredentialVault` 双端优先原子写 `plan:<id>:credentials` JSON 对至 OS 凭据库（Win 旧键 `plan:<id>:ak/sk` 仅只读兼容）；所有外部配置写入必经路径安全校验 + 外部锁 + 时间戳备份 + `0600` 原子替换（Windows 依赖目录 NTFS ACL，文档明示勿放多人可写共享目录）。
4. **诊断与导出脱敏**：`build_redacted_diagnostics` 零密钥；CSV 导出统一防公式注入；零遥测上报。

---

## 8. 版本路线图、在研特性与既有文档漂移追踪

### 8.1 四态版本路线图

| 阶段 / 版本 | 状态 | 核心交付范围 | 验收门禁 / 退出条件 |
| :--- | :--- | :--- | :--- |
| **`v0.4.0` + Hermes / OpenClaw 批次 1+2（`main @ 0f421be`）** | `Implemented (main)` | 5 套餐/配额源、14 内置 Agent 活跃监控 + `agent_discovery_probe.py` 2×7 发现点与微标 + `openclaw` 暗底微底托、7 项本机只读 Token 日志（`log_sources.py` + Hermes `state.db` + OpenClaw 非 trajectory + `OPENCLAW_HOME` + 11 类来源过滤）、5 类按量 API + 本地代理、4-CLI 统一声明式切源（Claude/Codex/Hermes/OpenClaw + `hookup_prefs.json`）、官网 14 Agent 墙与 README `6 → 14` 纠偏 | `test_architecture` 12/12、`mypy` 154 源（26 `ui_tk/` + 5 `macos/`）0 errors、`ruff` / `compileall` / Win 全量 `pytest` 全绿 |
| **窗口 IA 收口 · Batch A（折叠原语、标准分层与跨视图直跳）** | `Contract Frozen / In-Flight（IA 收口 Batch A）` | 双端 5 页签统一显示名（`套餐`/`按量`/`偏好`/`Agent 监控`/`Agent 接入`）；新建 `ui_tk/tk_collapsible.py`（`<=130 LOC`）与 `macos/collapsible.py`（`<=160 LOC`）；5 页签标准分层（按量 `-71%` / Agent 监控 `-58%` / Agent 接入 `-53%`，`prefs.alert_enabled` 迁回预算告警区，按量页顶补齐 `proxy_error` 横幅，严守 3 项架构硬护栏）；按量概览模型拆解直跳 `open_token_stats(model_filter=...)` | `tests/test_architecture.py` 12/12（全仓 `<=700 LOC`、`core` 零逆向导入）、`checks_features.py:294`（`segmentCount()==5`）、`checks_settings.py:92,103,123,201`、`checks_claude.py:21-48`、`assertions.py:92-112`、`mypy`（新增 `ui_tk/tk_collapsible.py`）、零 `update_idletasks` 抖动与零额外 GDI 句柄增长、**独立只读盲审通过后方可合入 `main`** |
| **窗口 IA 收口 · Batch B（套餐直连 Agent 接入与 3 处缺陷修复）** | `Contract Frozen / In-Flight（IA 收口 Batch B）` | 新建 `core/hookup_presets.py`（`<=220 LOC`，抽干 14 处重复逻辑净减 ~180–240 LOC）+ 双端 `hookup_source_bar.py`（各 `<=130 LOC`）；正向「接入 Agent ▾ / 应用到 CLI ▾」+ 反向双行紧凑头部（聚焦 3 云端可接入套餐 + 已启用按量代理账号）；`plan_inference:{account_id}` 隔离与小米 MiMo 官方域名显式勾选复用（受限内存态/零明文回显/`clear_secrets()`）；修复 3 处现网接入缺陷（含 `macos/codex_settings.py:410,456-458` 笔误）；Codex 面板本轮不强行合并 | `tests/test_architecture.py` 12/12、Batch B 全覆盖单测、`mypy`（新增 `ui_tk/hookup_source_bar.py`，`core/hookup_presets.py` 自动覆盖）、Win 全量 `pytest` + GUI 烟测 + 隔离 `build_windows.py` 9/9 `--self-check` + 12s 托盘探针、**独立只读盲审通过后方可合入 `main`**，随后刷新 `docs/PRD.md` 状态 |
| **Track 1（先合入：Orca 跨引擎子代理树、`waiting` 5 阶段状态机与双端 Agent 空间自适应）** | `Contract Frozen` | 新建纯 stdlib `core/orca_orchestration.py`（`<=250 LOC`，双文件 `.db`/`-wal` 缓存，零正文列）与 `agent/orca_fusion.py`（`<=220 LOC`，覆盖 `has_explicit_user=True` 并支持跨 `agent_id` 父子树就地提升去重）；修复 `core/orca_discovery.py` 动态兼容缺失 `adopted_native_id`、`journal_items`/`journal_item_subagent_names`、`GEMINI_HOME`、`agy-sessions` mtime 与 `[:64]` 截断；5 阶段 `waiting` 状态机（`waiting_approval(0)>running(1)>completed(2)>waiting(3)>idle(4)`，严排除 `has_live_activity`/`PulseDriver`/`live_boost`/通知，4 项防僵尸边界含 `detector.py` 300s 兜底）；双端主弹窗/灵动岛/悬浮卡取消 `[:6]`/`max_visible=2`/`420dp` 硬截改为视口自适应（与在途 IA `Batch A / Batch B` 零文件冲突） | `tests/test_architecture.py` 12/12（全仓 `<=700 LOC`，保护 `orca_discovery.py` 691 / `activity.py` 695 / `agent_island.py` 697 / `quota_card.py` 686 / `hook_cli.py` 699）、Track 1 全覆盖单测、`mypy` / `ruff` / Win 全量 `pytest` 全绿、独立只读盲审通过后**先合入 `main`** |
| **Track 2（堆叠于 Track 1 合入后：Win11 原生 Fluent 视觉、统一 `8px` 圆角、矩形三键与全量 AA）** | `Contract Frozen` | **堆叠于 Track 1 合入后实施**（规避并发撞车 `686–697 LOC` 共享文件）：Win11 原生 `8px DWMWCP_ROUND` / `4px DWMWCP_ROUNDSMALL` + `DWMNCRP_ENABLED` + `MARGINS(0,0,1,0)` + `1px DWMWA_BORDER_COLOR`（移除 `CreateRoundRectRgn` 与 `16px UpdateLayeredWindow`、下线废弃 Acrylic、默认 `glass=False`、淡入后清 `WS_EX_LAYERED`）；中性灰配色（浅 `#F3F4F6/#FFFFFF/#D8DCE3/#E5E7EB`，深 `#1C1E24/#252830/#2C303A/#313540/#2D313B`，深色 `RoundedPanel` 改 `1px border_subtle` 去 `7–9px` 阴影留白）；贴右上角矩形 Fluent 三键（`46×32*s` / 窄窗 `38×30*s`，`chrome_close_hover=#C42B1C` / `pressed=#B22417` / `fg=#FFFFFF`，左侧 `ThemeIconButton` `28×26*s` `4px` 微圆角矩形）；`popup_dpi.py` 缩放与 12+ 剩余 Canvas AA / `4×+BOX` | `tests/test_architecture.py` 12/12、Windows 零 GDI 泄漏（`0.0 / 10min`）、零四角玻璃楔形角与圆角锯齿、深色关闭键对比度 `>=5:1`、Win 100%/125%/150% DPI 与双主题 GUI 实机验收及独立只读盲审通过后合入 `main` |
| **Track 3（IA `Batch A` 合入 `main` 后收口：Agent 设置页 AA 与网格微调）** | `Contract Frozen` | **严格排在 IA `Batch A` 合入 `main` 后收口**（仅改 `ui_tk/settings_agents_page.py`）：`:146` 探测圆点改复用 `tk_icons.dot_image`；Agent 网格单元格改 3 列 `grid`/右置 `badge` 防挤裁；`badge` 字号改像素缩放 `role_font`；Hook 按钮行防 `600px` 溢裁 | `tests/test_architecture.py` 12/12、`settings_agents_page.py` 双主题与 `600px` 窄窗无溢裁验证、Win `pytest` 全绿 |
| **macOS 真机收尾** | `Planned` | 迁移 Windows CI 跳过的约 24 项 macOS-only 测试（335 处调用）→ 删除 `macos/ui.py::__getattr__` 兼容垫片；真机跑全量 `pytest`、`python -m tests.macos_preview --smoke-test`、`verify_macos_notifications.py` 与 `scripts/build_macos.py` | macOS 14+ Apple Silicon 真机全绿，产出最新 DMG 并同步 `release.json` |
| **Windows 公开包追平与视觉刷新** | `Planned` | 已拍板（见 `D-10`）：待 IA 收口与 macOS 真机收尾后双端同步发版，刷新 `release.json` 与全量截图（补全 Token 统计、按量多余额、灵动岛、14 Agent 设置页、标准分层设置页双主题预览图），并同步更新官网 4-CLI 文案 | IA 收口 + macOS 真机收尾完成后双端同步发布并完成截图与官网 4-CLI 刷新 |
| **远期方向（多语言 / 开机自启 / 代码签名）** | `Planned` | 已拍板（见 `D-11`）：英文界面与开机自启列为远期候选规划；商业代码签名与 Apple 公证视社区规模与成本再定 | 独立立项前需评估维护成本与社区需求 |

### 8.2 既有文档与官网漂移纠偏清单（相对 `main @ 0f421be`）

| # | 漂移来源与精确位置 | 当前漂移内容 | `main @ 0f421be` 已核实代码事实 | 严重度 | 状态 / 计划消化批次 |
| :-: | :--- | :--- | :--- | :-: | :--- |
| 1 | `README.md:32,65,238,239` & `README.en.md` | 曾写「6 个内置 Agent」并仅列旧 6 项 | 已上线 **14 个**内置 Agent（`AGENT_CATALOG_VERSION = 2`），Batch 1 已于 `0f421be` 完成双语 README 纠偏 | 高 | **已消化（`0f421be`）** |
| 2 | `site/src/layouts/LandingPage.astro` & `content/{zh,en}.ts` | 曾折叠 14 Agent 于二级纯文本表、10 枚 Agent 图标 0 渲染 | 已上线 `AgentsWallSection.astro` 14 Agent 墙与 Hero 多通道浮岛脚本 | 中 | **已消化（`0f421be`）** |
| 3 | `README*.md`、`site/src/content/{zh,en}.ts` 隐私与按量节 | 曾仅列 Antigravity `brain` 与 `~/.codex/sessions/` | 已更新 7 项本机只读日志源（含 Hermes `state.db` 与 OpenClaw `sessions/*.jsonl`） | 中 | **已消化（`0f421be`）** |
| 4 | `README.md:381` / `README.en.md:384` | Windows 凭据表仅列 `plan:<account_id>:ak` / `sk` | `core/credential_vault.py:137-143` 已双端优先原子写 `plan:<id>:credentials` JSON 对，旧键仅 Win 只读兼容 | 中 | 下次 README 修订 |
| 5 | `README.md:354,387` & 英文对应行 | 彻底清除步骤漏提移除 `~/.claude/settings.json` 中的 **Claude Code Hook** | `agent/hook_install.py` 支持写入与移除 Claude Code Hook | 中 | 下次 README 修订 |
| 6 | `README*.md` & `site/` | 未提及历史/按量/Token 统计 CSV/JSON 导出与「偏好 → 复制诊断摘要」 | `core/export.py` 与双端窗口均已实装 | 中 | 下轮官网/文档迭代 |
| 7 | `docs/development.md:23-29` | 第 29 行仍误称 `ui_tk/`、`macos/` 未入 `mypy`；且漏列 Batch 2 新增文件（`hermes_cli.py`、`openclaw_cli.py`、`hookup_targets.py`、`hookup_state.py`、`agent_hookup_page.py`、`ui_hookup.py`、`hookup_settings.py`） | `pyproject.toml:61-106` 已纳入 **26 个 `ui_tk/` + 5 个 `macos/`**（全量 **154** 源文件）；Batch 2 模块均已合入 `0f421be` | 中 | 下次文档修订 |
| 8 | `README.md:196,238` vs `macos/details_plans.py:361` & `ui_tk/settings_view.py:242` | macOS 菜单文案写旧名「Agent 悬浮胶囊」；Win 环形卡片能力漏述 | macOS 代码为「Agent 灵动岛」+「灵动岛选项」；双端共享 `adaptive_ring_card_layout` | 低 | 随术语收敛统一更新 |
| 9 | `site/src/data/release.json` & `docs/images/*.png` | 公开 Windows zip 滞后于 macOS（`v0.3.0` vs `v0.4.0`）；5 张静态截图缺新功能画面 | 源码与 Win 清单已 `0.4.0`，待双端同步发版并重拍截图 | 提示 | 下次双端发版 |
| 10 | `README.md:238` & `site/src/content/{zh,en}.ts:14,141,167,200` | 仍写「Claude Code 与 Codex CLI」一键配置（2-CLI），未同步 Batch 2 已合入的 Hermes / OpenClaw 切源与写配置例外 | `main @ 0f421be` 已上线 **4-CLI**（Claude Code / Codex / Hermes / OpenClaw）统一声明式切源 | 中 | 下轮官网与 README 同步 |
| 11 | `macos/settings_window.py:249` vs `ui_tk/settings_view.py:242` | `D-10` 规划的设置页签空格统一未随 Batch 2 落地，macOS 仍为 `"Agent"` 与 `"Agent接入"`（无空格） | 顺延至 `Contract Frozen / In-Flight（IA 收口 Batch A）` 迭代一次性统一双端 5 页签显示名（`套餐`/`按量`/`偏好`/`Agent 监控`/`Agent 接入`） | 低 | `Contract Frozen / In-Flight（IA 收口 Batch A）` |

---

## 9. 产品官网与文档单一信息源（Website Single Source of Truth）

> 本章为 `site/`（Astro 静态官网）与双语 `README.md` / `README.en.md` 的唯一权威内容源。任何对外文案与数字更新必须先同步本章，再同步至 `site/src/content/{zh,en}.ts` 与 README。

### 9.1 `brand_positioning`（品牌定位与语气约束）

```yaml
brand_positioning:
  zh:
    eyebrow: "开源 · 本地优先"
    title_lines: ["套餐余量，", "一眼看清。"]
    subtitle: "在 Windows 托盘与 macOS 菜单栏随时查看火山方舟、阿里云百炼、小米 MiMo、Antigravity 2.0 与 Codex 配额，并集成按量多余额卡片、分模型 Token 统计与 Agent Island 实时活动。"
    disclaimer: "非火山引擎、阿里云、小米 MiMo、DeepSeek、OpenAI、Anthropic 或 Antigravity 官方产品。"
  en:
    eyebrow: "Open source · Local first"
    title_lines: ["Know what’s left,", "at a glance."]
    subtitle: "Monitor Volcengine Ark, Alibaba Cloud Model Studio, Xiaomi MiMo, Antigravity 2.0, and Codex quotas alongside stacked metered balances, per-model token stats, and Agent Island activity from your tray or menu bar."
    disclaimer: "Not affiliated with Volcengine, Alibaba Cloud, Xiaomi MiMo, DeepSeek, OpenAI, Anthropic, or Antigravity."
  tone_rules:
    style: "克制、事实导向、本地优先、主动披露限制（价格核实日、外部写配置例外、未签名/未公证说明）"
    forbidden_claims:
      - "绝不使用“实时精准云端同步”、“自动换算 Token 总量”、“全平台免授权”、“一键托管全部 AI 工具”等夸大措辞"
      - "绝不使用两字母缩写指代 OpenClaw，统一使用 Hermes 与 OpenClaw"
```

### 9.2 `authoritative_metrics`（权威统计数字双列口径）

> 核实日期：`2026-12-22` · `main @ 0f421be` 已合入 Hermes/OpenClaw 批次 1+2；`site/` 已同步 **14** 个内置 Agent 与 **7** 项本机日志源，**4-CLI** 切源文案待下轮官网更新同步。

| 指标键 | 指标名称 | 现网 `main @ 0f421be` 值 | 官网 `site/` 当前口径 | 代码依据 |
| :--- | :--- | :-: | :-: | :--- |
| `quota_sources` | 套餐 / 配额来源总数（云端 + 本机无密钥） | **5**（3 云端 + 2 本机） | **5**（3 云端 + 2 本机） | `providers/registry.py` |
| `metered_providers` | 按量计费 API 服务商类目 | **5** | **5** | `metered/providers.py` |
| `builtin_agents` | 内置本机监控 Agent 数 | **14**（+ 2×7 发现点与微标 + 自定义关键字） | **14**（`AgentsWallSection.astro`） | `core/agent_prefs.py` |
| `subagent_tracked_agents` | 支持子代理追踪的 Agent 数 | **5**（Claude/Codex/Antigravity/Hermes/Trae） | **5** | `agent/*watchers.py` |
| `local_token_log_sources` | 免代理本机只读 Token 日志源数 | **7**（+ Orca 宿主归属） | **7**（+ Orca） | `metered/log_sources.py` |
| `token_stats_source_filters` | Token 统计来源筛选选项数 | **11** | **11** | `metered/token_sources.py` |
| `cli_hookup_targets` | 支持一键切源的目标 CLI 数 | **4**（Claude Code / Codex / Hermes / OpenClaw） | **2**（待下轮官网同步至 4-CLI） | `core/hookup_targets.py` |
| `builtin_price_rules` | 内置模型参考单价条目 | **68**（+ 自定义覆盖） | **68**（+ 自定义覆盖） | `metered/pricing.py` |
| `telemetry_uploads` | 遥测与第三方用量上传 | **0** | **0** | 隐私架构红线 |

### 9.3 `capability_matrix`（官网消费版全量能力矩阵与图标资产）

- **5 个套餐/配额来源**：`volcengine`（云端）、`bailian`（云端）、`xiaomi_mimo`（云端）、`antigravity`（本机回环）、`codex`（本机 RPC/日志）。
- **5 类按量 API**：`volcengine_metered`、`bailian_metered`、`deepseek`、`xiaomi_mimo`、`openai_compatible`。
- **14 个内置 Agent 官网生态墙数据表**：

| # | 显示名 | `brandIcons.ts` Key | `monochrome` | 来源微标 | Token 统计 | 子代理 | 一键切源 |
| :-: | :--- | :--- | :-: | :--- | :--- | :-: | :--- |
| 1 | Claude Code | `claude_code` | `false` | `Hook` | `Implemented (main)` | ✅ | `Implemented (main)` |
| 2 | Codex | `codex` | `false` | `JSONL` | `Implemented (main)` | ✅ | `Implemented (main)` |
| 3 | Antigravity | `antigravity` | `false` | `Hook` | `Implemented (main)` | ✅ | ❌ |
| 4 | MiMo Code | `xiaomi_mimo` | `true` | `SQLite` | `Implemented (main)` | ❌ | ❌ |
| 5 | OpenCode | `opencode` | `true` | `SQLite` | `Implemented (main)` | ❌ | ❌ |
| 6 | Hermes | `hermes` | `true` | `SQLite` | `Implemented (main)` | ✅ | `Implemented (main)` |
| 7 | OpenClaw | `openclaw` | `false`（暗底需护底托） | `JSONL` | `Implemented (main)` | ❌ | `Implemented (main)` |
| 8 | Trae | `trae` | `false` | `SQLite` | 经代理 | ✅ | ❌ |
| 9 | Qoder | `qoder` | `false` | `JSONL` | 经代理 | ❌ | ❌ |
| 10 | Cursor | `cursor` | `true` | `进程` | 经代理 | ❌ | ❌ |
| 11 | Gemini CLI | `gemini_cli` | `false` | `进程` | 经代理 | ❌ | ❌ |
| 12 | Windsurf | `windsurf` | `true` | `进程` | 经代理 | ❌ | ❌ |
| 13 | Kiro | `kiro` | `false` | `进程` | 经代理 | ❌ | ❌ |
| 14 | Qwen Code | `qwen` | `false` | `进程` | 经代理 | ❌ | ❌ |

- **`site/src/data/brandIcons.ts` 资产盘点**（共 **24 枚** SVG，对比桌面端 `core/brand_icons.py` 25 枚少 1 枚桌面专用 `orca`）：
  - **现网已渲染（18 枚）**：基础 8 枚（`volcengine`、`bailian`、`antigravity`、`xiaomi_mimo`、`codex`、`deepseek`、`claude_code`、`claude`）+ `AgentsWallSection.astro` 点亮的 10 枚 Agent 图标（`cursor`、`opencode`、`gemini_cli`、`qwen`、`hermes`、`trae`、`qoder`、`openclaw`、`windsurf`、`kiro`，其中 `.agent-badge-icon` 加 `--surface-subtle` + `--border` 保障 `openclaw` 深色对比度）。
  - **现网未渲染（6 枚）**：模型品牌图标（`openai`、`gemini`、`doubao`、`kimi`、`glm`、`minimax`）。

### 9.4 `hero_showcase_scripts`（Hero 4-Tab 脱敏演示脚本）

> 所有演示数值均为离线脱敏示例数据，须标注「示例数据 / Sample data」。

```yaml
hero_showcase_scripts:
  bento: # 多套餐环形（6 项）
    status: { zh: "数据正常", en: "Data OK" }
    items:
      - { brand: "volcengine", window: "5h", remaining: 72, detail: "36,000 / 50,000 AFP", tone: "success" }
      - { brand: "volcengine", window: "monthly", remaining: 14, detail: "最低窗口", tone: "danger", lowest: true }
      - { brand: "bailian", window: "plan", remaining: 42, detail: "重置于 04:00", tone: "warning" }
      - { brand: "xiaomi_mimo", window: "credits", remaining: 68, detail: "cn · tp-…", tone: "accent" }
      - { brand: "codex", window: "5h", remaining: 91, detail: "周剩 74%", tone: "success" }
      - { brand: "antigravity", window: "local", remaining: 84, detail: "127.0.0.1", tone: "accent" }
  metered: # 按量多余额（4 账户）
    summary: { zh: "今日合计 ¥18.64 · 代理 127.0.0.1", en: "Today ¥18.64 · Proxy 127.0.0.1" }
    accounts:
      - { brand: "deepseek", balance: "¥142.80", today: "¥6.40", tone: "success" }
      - { brand: "xiaomi_mimo", balance: "¥64.20", today: "¥4.15", tone: "accent" }
      - { brand: "volcengine", balance: "¥318.00", today: "¥5.82", tone: "accent" }
      - { brand: "claude", balance: "$11.40", today: "$0.32", tone: "warning" }
  island: # Agent 浮岛（已随 0f421be 上线多通道 + Hermes 子代理 + OpenClaw）
    updated: "Hook · SQLite · JSONL"
    sessions:
      - { brand: "claude_code", state: "running", subagents: "Subagent ×2", tone: "accent" }
      - { brand: "hermes", state: "running", subagents: "子代理 ×2 / Subagent ×2", tone: "accent" }
      - { brand: "openclaw", state: "waiting_approval", tone: "warning" }
  tokens: # 分模型 Token 统计
    total: "1.84M"
    cache_hit_rate: 76.4
    dimensions: { cache_read: 52, input: 22, output: 18, reasoning: 8 }
    models:
      - { brand: "claude", name: "claude-sonnet-4", tokens: "920K", cache: "81.2%" }
      - { brand: "xiaomi_mimo", name: "mimo-v2.6-pro", tokens: "540K", cache: "74.0%" }
      - { brand: "deepseek", name: "deepseek-reasoner", tokens: "380K", cache: "68.5%" }
```

### 9.5 `privacy_and_write_boundaries`（隐私、只读扫描与主动写入白名单）

- **只读扫描路径（绝不写原库/原日志、绝不读对话正文）**：
  - `Implemented (main)`：`~/.claude/projects/**/*.jsonl`、`~/.codex/sessions/**/*.jsonl`、`~/.gemini/antigravity/brain`（仅 `PLANNER_RESPONSE` 计数）、`mimocode.db`（只读 SQLite）、`opencode.db`（只读 SQLite）、`~/.trae*/cli/state_5.sqlite`（只读 SQLite）、`~/.qoder*/logs/sessions/`（活动监控）、`~/.hermes/state.db`（活动监控 + 只读计量 `session_model_usage` / `sessions`，禁读 `messages` 表）、`~/.openclaw/agents/*/sessions/*.jsonl`（活动监控 + 只读计量，硬滤 `*.trajectory.jsonl`）。
- **凭据存储**：仅 macOS 登录钥匙串 / Windows 凭据管理器（service `TokenPlanMonitor`），拒绝时绝不降级明文。
- **主动写入外部配置白名单（全部需逐项确认 + 时间戳 `.bak.*` 备份 + `0600` 权限收紧）**：
  - `Implemented (main)`：`~/.claude/settings.json`（含明文推理 Key 或 Hook）、`~/.claude.json`（`hasCompletedOnboarding`）、`$CODEX_HOME/config.toml`（bearer 模式含明文 token，`env_key` 模式不写 token；**绝不触碰 `auth.json`**）、`~/.gemini/config/hooks.json`（Antigravity Hook）、Hermes 配置文件（仅具名 `providers.tpm-*` + `model`，**绝不碰 `.env`**）、OpenClaw `openclaw.json`（保持 `models.mode="merge"`）+ `auth-profiles.json`（**绝不碰 OAuth profile**）+ 既有 `models.json`（仅含托管 `<pid>` 时）。
- **代理去重与数据留存**：可选本地代理仅绑 `127.0.0.1`、零正文日志，自动按 `request_id` / `responseId` / 本机代理端口去重；套餐历史与按量事件均默认本地留存 **90 天**。

### 9.6 `release_and_install_meta`（发布元数据与安装指引）

> **机器真源**：具体下载地址、版本号与 SHA-256 摘要以 `site/src/data/release.json` 为唯一机器真源（构建期经 `npm run verify:manifest` 强校验）。

| 平台 | 当前公开包（`release.json`） | 系统要求 | 安装方式 | 首次打开诚实说明 |
| :--- | :--- | :--- | :--- | :--- |
| **macOS** | `v0.4.0`（2026-12-02，`TokenPlanMonitor-0.4.0-arm64.dmg` + `.sha256`） | macOS 14+ · Apple Silicon (`arm64`) | 拖入 Applications，内置 Python 运行时 | 本地 ad-hoc 签名、未公证；核对 SHA-256 后于「隐私与安全性 → 仍要打开」放行，**不要**关闭系统保护或清除 quarantine |
| **Windows** | `v0.3.0`（2026-11-17，`TokenPlanMonitor-0.3.0-win64.zip` + `.sha256`；源码已至 `0.4.0`） | Windows 10 / 11 · 64 位 | 校验 SHA-256 后解压至当前用户可写私有目录，运行 `TokenPlanMonitor.exe` | 无商业代码签名；核对 SHA-256 后于 SmartScreen 点「更多信息 → 仍要运行」；勿放多人可写共享目录 |

### 9.7 `faq_and_honesty_disclosures`（常见问题与诚实披露标准文案）

1. **为什么百炼 Token Plan / Codex 没有绝对数字？**：接口只返回百分比时绝不虚构绝对容量或把 AFP/Credits 换算成 Token。
2. **为什么历史折线在重置处断开？**：每个配额周期独立成段，重置处断线并标注「重置」，不用连线掩盖周期切换。
3. **为什么不显示预计耗尽时间？**：样本不足时明示「记录不足，持续使用后可预测」，近期无消耗明示「近期无消耗」，所有趋势均为本地记录估算。
4. **为什么首次打开弹出 Gatekeeper / SmartScreen？**：开源免费工具暂未购买商业签名与公证，请始终核对 GitHub Release 来源与 `.sha256` 校验和。
5. **同时开本地代理和本机日志会不会重复统计？**：不会；通过上游 `request_id` / `responseId`、时间模型窗口与本机代理端口识别自动去重，官方日账单同步后自动覆盖估算。
6. **为什么没有 Hermes / OpenClaw 的云端配额卡？**：二者是本地 Agent 客户端而非云端订阅套餐，统一在 Agent 活跃监控与本机只读 Token 统计两条线呈现。

### 9.8 `visual_and_screenshot_slots`（视觉资产与截图槽位清单）

| 槽位 ID | 现有文件 | 主题要求 | 现状与生成方式 |
| :--- | :--- | :--- | :--- |
| `card_light` / `card_dark` | `docs/images/card-ark.png`、`card-ark-dark.png` | 浅 / 深 | 已有（离线预览假数据，无外阴影/模糊） |
| `details_light` | `docs/images/details-ark.png` | 浅 | 已有（`tests.macos_preview --smoke-test`） |
| `history_light` / `history_dark` | `docs/images/history-ark.png`、`site/src/assets/screenshots/history{,-dark}.png` | 浅 / 深（`<picture>`） | 已有（官网输出 480/768/1200 WebP） |
| `settings_hookup` | `docs/images/settings-claude-code.png` | 浅 | 已有（旧版，缺 Codex / 4-CLI 画面） |
| `island_preview` | **待补** | 浅 / 深 + 纯黑刘海 | 待下轮双端发版同步补拍（含 Hermes 子代理 + OpenClaw 暗底微底托） |
| `token_stats_preview` | **待补** | 浅 / 深 | 待补拍（含缓存命中率圆环 + 7 日志源筛选） |
| `metered_stacked_preview` | **待补** | 浅 / 深 | 待补拍（多余额堆叠卡） |
| `agents_settings_preview` | **待补** | 浅 / 深 | 待 IA 收口合入后同步补拍（2×7 发现点与微标 + 标准分层折叠） |

### 9.9 官网三大自动化发布门禁

每次修改 `site/` 均须全部通过以下三项自动化门禁：
1. `npm run verify:manifest`：校验 `site/src/data/release.json` 格式、版本、资产名与 SHA-256 完整自洽（`npm run build` 自动前置调用）。
2. `npm run check`（`astro check`）：全量 Astro 组件与 TypeScript 严格类型校验 0 errors。
3. `npm test`（Playwright + `@axe-core/playwright`）：双语（`/`、`/en/`）元数据/JSON-LD、Hero 4-Tab 键盘循环、Provider 筛选、三态主题持久化、浅色 / 系统深色 / 强制深色重载 **WCAG 2.0 / 2.1 A/AA 零违例**（`moderate`/`serious`/`critical` 均为 0）、`320 / 390 / 768 / 1024px` 零水平溢出与锚点有效、OG/Favicon 200 及禁用 JS 完整可读。

---

## 10. 产品决策日志（Decision Log）与待确认假设清单（Open Assumptions）

### 10.1 已冻结关键决策日志（Decision Log）

| ID | 裁定日期 | 决策结论 | 理由与依据 | 来源 |
| :-: | :--- | :--- | :--- | :--- |
| **D-01** | `2026-12-21` | Hermes / OpenClaw 采用**两批交付**：Batch 1 做只读 Token 日志 + 图标修复 + 14 Agent 设置页 + 官网 14 Agent 墙与 README 纠偏；Batch 2 做 4-CLI 统一声明式切源。 | 隔离只读统计与外部配置写入风险，确保零文件冲突与可控验收。 | Owner 裁定 + Batch 1 契约 |
| **D-02** | `2026-12-21` | **绝不为 Hermes / OpenClaw 新增云端套餐配额卡**；全端统一命名 `Hermes` / `OpenClaw`，禁止两字母缩写指代 OpenClaw。 | 二者属本地 Agent 运行时，保持事实诚实且防止与 `OpenCode` 命名混淆。 | UI/官网冻结契约 |
| **D-03** | `2026-12-21` | `openclaw.png` 暗底对比度修复落于 `core/brand_icons.py` Pillow 缩放缓存层（`rgba(255,255,255,0.14)` 微底托 + `1px` 柔边）。 | 实测深底对比度 `2.37–2.92:1` 低于 `3:1` 基准；缓存层一次性合成可双端共享且 0 额外 GDI 句柄。 | UI/官网冻结契约 |
| **D-04** | `2026-12-21` | `core/agent_discovery_probe.py` 严格纯 `core`（禁导 `agent/`），且仅打开设置页探测 1 次，禁入后台轮询。 | 守住 `test_core_never_imports_agent` 与空载 `<1%` CPU SLA。 | Batch 1 架构纠偏 |
| **D-05** | `2026-12-21` | Hermes Token 日志主读 `session_model_usage` 复合 PK 游标，严禁读 `messages.token_count` 或正文；OpenClaw 硬过滤 `*.trajectory.jsonl`。 | 实测 `messages.token_count` 全 NULL 且严守隐私红线；trajectory 文件会导致 2× 重复计数。 | Batch 1 契约 |
| **D-06** | `2026-12-21` | Batch 2 采用 `HookupTargetSpec` 统一声明式架构 + 下拉选择器（`0=claude, 1=codex, 2=hermes, 3=openclaw`）；Hermes 零 PyYAML 写 Rung 3 具名 `providers.tpm-*` 禁改 `.env`；OpenClaw 三文件合并保持 `models.mode="merge"` 禁碰 OAuth profile。 | 避免复制 4 套 UI 代码、避免引入新三方依赖及规避目标 CLI 已知配置陷阱。 | Architect-Designer & UI 冻结契约 |
| **D-07** | `2026-12-21` | 全仓严守 `tests/test_architecture.py` 12 项硬守卫（含单文件 `<=700 LOC`、0 环、`core->metered` 仅 `storage.py` 唯一白名单）。 | 防止功能迭代回退至超长巨型文件与跨层耦合。 | `main @ 6ffca67` 架构基线 |
| **D-08** | `2026-12-21` | 本机代理端口冲突时不自动静默换口，改由 `MeteredViewState.proxy_error` 告警；未命中单价诚实返回 `None`。 | 静默换口会破坏已写入 CLI 的本地代理 URL，编造单价违背诚实数据原则。 | Coder 运行态基线 |
| **D-09** | `2026-12-22` | 确立 `docs/PRD.md` 直接合入 `main` 并纳入后续每次发版与官网更新的必检活文档。 | 将产品规格与官网单一信息源固化在主分支，消除跨分支与跨文档口径漂移。 | Owner 拍板（Item 45） |
| **D-10** | `2026-12-22` | 待 Batch 1 合入与 macOS 真机收尾后双端同步发版、刷新 `release.json` 与全量截图，并在 Batch 2 统一设置页签空格；文档保持「macOS 灵动岛 / Windows 悬浮胶囊」客观标注。 | 避免零散补发导致双端版本持续错位，兼顾双端原生载体差异与页签排版一致性。 | Owner 拍板（Item 45） |
| **D-11** | `2026-12-22` | 英文界面与开机自启定位为远期候选规划，商业代码签名与 Apple 公证视社区规模与成本再定。 | 明确当前版本聚焦本地核心能力与零成本开源可持续性，同时为后续演进留出清晰轨道。 | Owner 拍板（Item 45） |
| **D-12** | `2026-12-22` | 窗口 IA 收口采用**保留 5 页签（`account`/`metered`/`preferences`/`agents`/`claude`）+ 页内统一折叠 + 套餐直达 Agent 接入双入口 + 跨视图模型拆解直跳**（顺手统一双端页签命名空格）。 | 零破坏 `segmentCount()==5` 与既有路由/preview 测试，避免 5→4 合并击穿 `700 LOC` 门禁，同时彻底消除重复填表与首屏过长痛点。 | Owner 拍板（Item 56） |
| **D-13** | `2026-12-22` | 5 页签统一采用**标准分层**折叠粒度：默认折叠低预算/低额度告警、通知冷却、代理进阶、7+1 本机日志明细、汇率单价、自定义进程关键词与 4-CLI 高级项；保留 `refresh_minutes` 与 `base_url` 常驻展开；`prefs.alert_enabled` 迁回预算告警折叠区；小米 MiMo 仅官方域名显式勾选复用 `tp-` 监控 Key。 | 兼顾首屏大幅减负（`-53%` 至 `-71%`）、端点安全核对与既有 `checks_settings`/`checks_claude` 断言，同时守住 AK/SK 与 `tp-`/`sk-` 凭据安全边界。 | Owner 拍板（Item 56） |
| **D-14** | `2026-12-22` | Windows 配色收敛为 Win11 中性灰（浅 `#F3F4F6` / 深 `#1C1E24` 去深色卡片阴影留白），标题栏三键改贴右上角纯矩形 Fluent 控制键（关闭 `#C42B1C`）+ 左侧 `28×26*s` 微圆角主题键。 | 消除深色模式浅粉圆球关闭键（`#FF8791`）低对比度与正圆控制键违背 Win11 原生语义的视觉割裂，建立清晰和谐的窗口层级。 | Owner 拍板（Item 62）& 冻结契约 |
| **D-15** | `2026-12-22` | 主窗与全部浮窗/灵动岛统一为 Win11 原生 `8px` `DWMWCP_ROUND` 平滑圆角（Tooltip/小下拉 `4px` `DWMWCP_ROUNDSMALL`），彻底移除 1-bit `CreateRoundRectRgn`、异色 `surface` 外角与废弃 Acrylic 路径（不再引入 `16px UpdateLayeredWindow` 胶囊）。 | 根治圆角像素锯齿、四角玻璃楔形伪影与 `DWMNCRP_DISABLED` 合成冲突，同时避免引入高复杂度透明分层窗口回归风险。 | Owner 拍板（Item 62）& 冻结契约 |
| **D-16** | `2026-12-22` | 引入独立 `waiting` 阶段（`waiting_approval:0 > running:1 > completed:2 > waiting:3 > idle:4`，组聚合取 `min(parent, *children)`，柔和蓝灰静态语义色、严排除 `has_live_activity`/`PulseDriver`/`live_boost`/通知）+ 新建 `core/orca_orchestration.py` 与 `agent/orca_fusion.py` 只读接入 Orca `orchestration.db` 支持跨引擎父子树 + Agent 监控全端取消 `[:6]`/`max_visible=2` 硬截改为视口自适应展开，并锁定 **Track 1 → Track 2 → Track 3** 顺序实施。 | 解决主 Agent 等待消失、Orca 编排子 Worker 脱离主树及大窗口截断三大核心痛点，同时借独立模块与 3-Track 串行规避 `686–697 LOC` 共享文件撞车并守住隐私与 `<1%` 空载 CPU 红线。 | Owner 拍板（Item 62）& Architect-Designer / UI 终版冻结契约 |

### 10.2 待确认假设清单（Open Assumptions）

> `A-01`（主 PRD 路径与必检机制，已固化为 `D-09`）、`A-02`（双端术语与页签空格，已固化为 `D-10`/`D-12`）、`A-03`（Windows 追平发版与截图刷新，已固化为 `D-10`）、`A-04`（Batch 1+2 合入顺序与上线口径，二者均已合入 `main @ 0f421be`，**已收口**）与 `A-05`（英文界面 / 开机自启 / 商业签名定位，已固化为 `D-11`）均已收口。当前无未决 `[待确认]` 开放假设。

| ID | 状态 | 事项与收口说明 | 归档依据 |
| :-: | :--- | :--- | :--- |
| **A-04** | **已收口** | **Batch 1+2 启动时机与上线口径**：Hermes / OpenClaw Batch 1 与 Batch 2 均已验收合入 `main @ 0f421be`；官网第 9 章已同步 14 Agent 与 7 日志源，4-CLI 切源文案待下轮官网更新同步（见 §8.2 #10）。 | `main @ 0f421be` |
