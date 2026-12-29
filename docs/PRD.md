# Token Plan 用量监控（`token-plan-monitor`）产品需求文档与官网单一信息源

> 本文档为 `token-plan-monitor` 项目的**活文档主 PRD（Living Master PRD）**与**产品官网 / 双语 README 单一信息源（Single Source of Truth）**。文档内全部功能、数字、路径、性能基线与安全边界均以代码基线核验与团队冻结契约为唯一依据；未确认的商业或远期假设一律显式标注 `[待确认]`。

---

## 1. 文档元信息、状态图例与变更日志

### 1.1 文档元信息

| 字段 | 内容 |
| :--- | :--- |
| **产品名称** | Token Plan 用量监控（英文：Token Plan Quota Monitor；包名：`token-plan-monitor`） |
| **应用版本** | `0.4.0`（单一真源：`src/token_plan_monitor/__init__.py::__version__`；macOS `CFBundleVersion="8"`；Windows 清单 `0.4.0.0`） |
| **代码基线** | `main @ 48bea8b`（`48bea8bbd921c5b2ba02082e70c4aab41dbbf87d`；Windows 生产运行时与公开 `v0.4.0` 便携 ZIP 内置 `TokenPlanMonitor.exe` 均保持已签收 `b3206df` / **`PID 133584`** 逐字节一致，`release-win` **`5,008,896 B`** / **`4.777 MiB`**，零触碰现网进程；`rust/**` / `assets/design-tokens.json` / `.github/workflows/**` 相对 `b3206df` 严格 `0 diff`；官网现网升级至 `48bea8b`；`rust/` 工作区：`tpm-core` / `tpm-ffi` / `tpm-win` / `tpm-oracle` `0.4.0`，**`446`** `.rs` / **`174,032`** LOC / max **`600`** LOC [`schema/config.rs`] / `0` 文件 `>600 LOC` / **`184`** Golden Oracle fixtures / **`68`** 内置单价规则 / **`14`** 内置 Agent / **`9`** 开放配置 Hookup CLI / **`42`** 品牌 PNG / **`123`** `ui-snapshot` 场景 / **`161`** 冻结 Python `mypy` 源；项目级设计规范与同步文档实测：`docs/brand-guidelines.md` **`134`** 行 / **`14,936 B`** LF、`assets/design-tokens.json` `349` 行 / `10,305 B` LF、`THIRD_PARTY_NOTICES.md` **`375`** 行 / **`20,731 B`** LF、`README.md` **`442`** 行 / **`49,898 B`** LF、`README.en.md` **`499`** 行 / **`56,294 B`** LF、`site/src/data/brandIcons.ts` **`26`** 枚基础图标（含 `zcode`）；Python `v0.4.x` Golden Oracle 功能冻结于 `00af3ac`，MIT 许可，见 `D-19`） |
| **官网部署** | `https://zzcx2002.github.io/token-plan-monitor/`（`/` 中文，`/en/` 英文，Astro 静态站；现网 `main @ 48bea8b`，GitHub Pages `pages.yml` Run **`52451308733`** `success`，QA Stage 2 **`P2_DEPLOY_ACCEPTED`**，8/8 渲染 HTTP 200，0 控制台/外域错） |
| **文档路径** | `docs/PRD.md`（与 `docs/development.md` 平级；当前文档版本：**`v1.18`**，共 **`956`** 行 / **`272,150`** 字节 LF） |
| **维护与审校角色** | 5 角色治理：产品经理（`PM`）、架构师（`Architect-Designer`）、双端 UI/官网设计（`UI Designer`）、核心研发（`Coder`）、独立隔离验收（`Token-Monitor-QA`：隔离 Win32 + PNG 验收门禁）；最终裁定：项目主人（Owner） |
| **最后核验日期** | `2026-12-29` |

### 1.2 生命周期状态图例

文档内每一项功能、集成渠道、界面载体与官网口径均严格标注以下六类状态之一：

| 状态标签 | 精确定义 |
| :--- | :--- |
| `Implemented (main @ 48bea8b)` | 已合入当前代码基线 `main @ 48bea8b`（含 Windows 生产二进制 `b3206df` / `PID 133584` 逐字节复用、官网现网 `48bea8b` 或标注具体历史 SHA）并可运行验证的能力。 |
| `Frozen Oracle (Python v0.4.x)` | 自 `00af3ac` 起进入功能冻结维护期（仅修严重 Bug），作为 Rust 重写 6 组 Golden Oracle 的权威基准。 |
| `Contract Frozen (...)` | 架构与 UI/UX 契约已获拍板冻结（当前为 `P3 · Wave R11` `v1.1-frozen` / `D-55a/b + D-57`，排在 `P2.5 CI Hygiene` 之后），作为实施与回归验证依据。 |
| `In-Flight (...)` | 已合入代码但仍存在已知尾项，或在独立分支实施中，尚未完成最终全量验收。 |
| `Deferred (YAGNI)` | 经决策显式暂缓的优化或延后接线项（附理由）。 |
| `Planned` | 明确进入路线图的方向性能力，尚未冻结实施契约。 |

### 1.3 变更日志

| 版本 | 日期 | 变更摘要 | 基线 / 审校 |
| :--- | :--- | :--- | :--- |
| `v1.0` | `2026-12-21` | 首版主 PRD 与官网单一信息源落盘：完整整合全仓只读盘点、架构分层与 SLA、双端运行态基线、UI/UX 与官网 8 组信息源字段，以及 Hermes / OpenClaw 三态冻结契约；校准既有文档/代码漂移（含 `pyproject.toml` 实测 `ui_tk/` 24 模块 + `macos/` 5 模块、凭据键与卸载说明偏差）。 | `main @ 6ffca67` · 全角色输入对齐 |
| `v1.1` | `2026-12-22` | 写入主人三项拍板决策（`D-09` / `D-10` / `D-11`），收口 `A-01` / `A-02` / `A-03` / `A-05` 开放假设，并 fast-forward 合入本地 `main`。 | Owner 拍板（Item 45） |
| `v1.2` | `2026-12-22` | 基线同步至 `main @ 0f421be`（Hermes/OpenClaw 批次 1+2 全量转 `Implemented (main)`，校准 `mypy` 154 源、`7` 本机日志源、`11` 来源筛选、`4-CLI` 切源与 `HOOKUP_PROVIDERS` 现状，收口 `A-04`）；合并 Architect-Designer 终版冻结实施契约（`Batch A → Batch B` 严格分批 + 独立只读盲审 + 3 项架构护栏），补录窗口 IA 收口、套餐直连 Agent 接入与标准分层折叠规范（§4.1、§5.4.3、§5.5、§6.4、§8.1、`D-12`/`D-13`）；同步 `account` 页微调（`plan_label` 与全服务商 `region` 留 L1、L2 仅折叠 `plan_scope`）。 | `main @ 0f421be` · Owner 拍板（Item 56）& 终版实施契约 |
| `v1.3` | `2026-12-22` | 整合 Owner Item 62 拍板（`D-14` / `D-15` / `D-16`）与 Architect-Designer 终版冻结实施契约（3-Track 顺序 `Track 1 → Track 2 → Track 3`），补录 Track 1（新建 `core/orca_orchestration.py` 与 `agent/orca_fusion.py` 守住 `700 LOC` 红线、Orca `orchestration.db` 跨引擎子代理树、`waiting` 5 阶段状态机与防僵尸边界、双端 Agent 空间自适应展开）、Track 2（Win11 中性灰配色去深色卡片阴影留白、统一原生 `8px` `DWMWCP_ROUND` / `4px` `DWMWCP_ROUNDSMALL`、贴右上角 Fluent 矩形三键与全量 Canvas AA）与 Track 3（Batch A 合入后收口 `settings_agents_page.py`）。 | `main @ d7eb57d` · Owner 拍板（Item 62）& Architect-Designer / UI 终版冻结契约 |
| `v1.4` | `2026-12-22` | 基线同步至 `main @ c0a0eae`：`ad4c835`（Batch A+B 窗口 IA 收口与套餐直连）、`fdea529`（Track 1+2 Win11 原生渲染与 Orca 等待态）、`f7305a7`（Track 3 `settings_agents_page.py`）全量转为 `Implemented (main)`；按 `c0a0eae`（`1cc2e7e`）修正 `waiting` 5 阶段触发边界（移除 Orca `live+settled`、`detector` 300s 静默进程与 Hook 12s 自动降级三类误报路径，补齐 `sleptAt > reopenedAt` 与中性「等待中」兜底文案，新增 `D-18`）；校准 `mypy` 源文件数 `154 → 159`（`ui_tk/` 28 + `macos/` 5，纳入 `Perf Batch 2` 新模块后将升至 160）；新增 §6.1.1、扩充 §7.2 重载实机基线与拉伸交互 SLA，并冻结零重叠双批 `Perf Batch 1`（纯后端）+ `Perf Batch 2`（纯 UI）契约（`D-17`）。 | `main @ c0a0eae` · PM / Architect-Designer / UI Designer 三方冻结契约 |
| `v1.5` | `2026-12-22` | 基线同步至 `main @ 00af3ac`：`Perf Batch 1`（`ecf9031`）、`Perf Batch 2`（`57f294d`）与主线程自旋/GDI 热修（`00af3ac` / `61f0a85`）全量转为 `Implemented (main @ 00af3ac)`；回填 §7.2.1–§7.2.3 实测遥测（含 PID `50664` 稳态与 PID `40324` 多面板深剖双口径及微基准）并新增 §7.2.4 Rust 原生应用目标资源红线；校准 `mypy` 源文件数 `159 → 161`（修正 `v1.4` 分包笔误，纳入 `metered/token_stats_cache.py` 与 `ui_tk/resize_coordinator.py`）；标注 `Batch 2b`（`popup_agents` `session_key` 对象池化）为 `Deferred (YAGNI)`；写入项目主人 Item 92 终局拍板 `D-19`（跳过过渡直接全量重写为 Rust 原生应用，Python `v0.4.x` 主线功能冻结维护）与 `D-20`（Windows 先行切向 Rust 原生，macOS 延后经共享核心 `C ABI` / `UniFFI` 逐步接入，阶段性放宽 `D-10`）。 | `main @ 00af3ac` · Owner 拍板（Item 92）& 四方实测对齐 |
| `v1.6` | `2026-12-22` | 纳入 Architect-Designer Item 97 冻结契约《Rust 原生全量重写总体架构与分期交付契约（v1.0）》（`D-21`，细化并锁定 `D-19`/`D-20` 技术契约）：Windows 渲染引擎由 Direct2D 实证纠偏为 **`CreateDIBSection (32bpp 预乘 BGRA) + tiny-skia CPU AA + 纯 DirectWrite (dwrite.dll)`**（本机实测 3 窗 `2.31 MB PrivWS / 6 GDI / 0 GPU DLL`、全应用预估 `7.5–11.5 MB PrivWS`，显式否决硬件/软件 Direct2D + D3D11/DirectComposition）；锁定 `rust/` 4-crate 工作区（`tpm-core` 零 UI 依赖并下沉 `tpm-core::presentation`、`tpm-ffi` `cbindgen` 扁平 `extern "C"` ABI、`tpm-win` 第 1 行零 GUI 分发 `agent-hook`/`--self-check` 与 M3 混合 Win32 `EDIT`、`tpm-oracle` 黑盒基准 CLI）、自研 `WinVaultKeyring` 双目标兼容层（禁裸用 `keyring-rs`）、单实例 `scope_hash` 剥离 `\\?\`、百炼 `ACS3-HMAC-SHA256`、`agents.json` / `metered/log_cursors.json` 实际文件名、`ledger.sqlite3` WAL 只读不删幂等迁移 + `M4` `<5s` 原子回退 Python `v0.4.0`、6 组 Golden Oracle 门禁及 `M0–M4` 分期里程碑。 | `main @ 3243c34`（代码基线 `00af3ac`）· Architect-Designer Item 97 冻结契约 |
| `v1.7` | `2026-12-23` | 基线同步至 **`4179f70`**（合入 Batch 1–3 与 `9aba106` 热修；Rust 工作区当期 `228` `.rs` / `78,809` LOC）：新增 **`D-22`**（Windows 悬浮卡零三键），收口 `A-06`（修订 `D-11` 保留默认关闭的手动 opt-in 开机自启开关），披露当期复审遗留项（现已于 Wave R1–R4 全数清零）。 | `4179f70` · 历史里程碑 |
| `v1.8` | `2026-12-24` | 基线同步至 **`391b1f0`**（冻结 Python Golden Oracle `00af3ac`；Rust 工作区当期 `261` `.rs` / `99,617` LOC / `39` 快照）：Wave R1–R4（`8904f40..391b1f0`）清零 `v1.7` 遗留并修复主人 `#1–#9`（`REQ-01..REQ-18`，Gates `#1–#8`），在历史进程 `PID 56668` 达成 `PROD_UPGRADE_ACCEPTED`（当期 `5.8491 MiB`），新增 `D-23..D-26`。 | `391b1f0` · 历史里程碑 |
| `v1.9` | `2026-12-24` | 基线同步至 **`main @ 5c65a74`**（冻结 Python Golden Oracle `00af3ac`；Rust 工作区 **`283`** `.rs` / **`104,495`** LOC / max **`600`** LOC / `0` 文件 `>600 LOC` / `184` fixtures / `68` 单价 / `14` 内置 Agent / `33` PNG / **`44`** 快照 / `161` Python `mypy` 源）：① **Wave R5（`efa2f18..5c65a74`：R5-0 `86cc16b` / R5-1A `95c2400` / R5-1B `b93d45a` / R5-1C `0a98cc6` / R5-2 `6cceab1` / R5-3 `5c65a74`）闭环**：完成 Owner `#1–#7` 与 **Design System 2.0**（Orca 5 层静默 Bot 防御 `D-27`、Token Stats 3 类简化 `D-28`、Gate `#9` 全 44 场景零下划线与统一中文、Gate `G3` 全端品牌/模型图标与 `AR-M1` 去重、Dynamic Island 2.0 胶囊与 8 层 `layered_shadow.rs` `116 LOC`、主窗即时零惯性滚轮 + CJK 灰度修正 `D-29`）；② 三方全票 **`SIGN_OFF / APPROVE_FOR_PROD_UPGRADE`** 并于 **`PID 84628`**（`0.26s` 优雅替换 `PID 56668`）达成 **`PROD_UPGRADE_ACCEPTED`**（`5.8438 MiB` / `PrivWS 11.734–12.766 MiB` / `GDI 17 / USER 13` / CPU `0.02–0.41%` / `--scroll-bench` `100% P95 3.415–3.576 ms`）；③ 退役 Wave R4 已闭环 Backlog，登记 **Wave R6 非阻塞 Follow-up Backlog**（`AR-R6-*` / `UI-R6-*` / `QA-R6-*`）并刷新 §9 官网 SSOT 漂移清单 `M1–M4`。 | `main @ 5c65a74` · 5 角色联合治理（`PM` / `Architect-Designer` / `UI Designer` / `Coder` / `Token-Monitor-QA`） |
| `v1.10` | `2026-12-25` | 历史里程碑：基线同步至 `main @ c6f3acb`（当期 Rust 工作区 `287` `.rs` / `107,515` LOC / `56` 快照），Wave R6（`D-30..D-33`）于前代 `PID 101724` 达成 `PROD_UPGRADE_ACCEPTED`（`5.8486 MiB` / `6,132,736 B`）。 | `main @ c6f3acb` · 历史里程碑 |
| `v1.11` | `2026-12-26` | 历史里程碑：基线同步至 `main @ ec7f69c`（当期 Rust 工作区 `307` `.rs` / `121,620` LOC / `67` 快照），Wave R7（`D-34..D-37`）于前代 `PID 102692` 达成 `PROD_UPGRADE_ACCEPTED`（`5.8496 MiB` / `6,133,760 B`），并冻结 `P1.5 / P2 / P3` 后续队列（`D-38..D-41`）及收口 PRD §9 `N9`。 | `main @ ec7f69c` · 历史里程碑 |
| `v1.12` | `2026-12-26` | 基线同步至 **`main @ 6c2e6c5`**（含 `v1.11` `6f7b2bc` 与 `P1.5 Wave R7-Icon` `f8ee636`；冻结 Python Golden Oracle `00af3ac`；Rust 工作区实测 **`309`** `.rs` / **`122,167`** LOC / max **`600`** LOC / `0` 文件 `>600 LOC`：`tpm-core` `121/43,855`、`tpm-ffi` `2/531`、`tpm-oracle` `9/3,694`、`tpm-win` `177/74,087`；`render/app_icon.rs` `204 LOC`、`layered_shadow.rs` `116 LOC` `0 diff`；`assets/app.ico` `26,641 B` `9/9` RGBA32 PNG `ct=6`、`assets/app.png` `512×512`、`assets/brand/app_icon_1024.png` `1024×1024`、`33` 品牌 PNG / `184` fixtures / `68` 单价 / `14` 内置 Agent / `67` 快照 / `161` Python `mypy` 源）：① **`P1.5 Wave R7-Icon`（`D-41`）闭环转为 `Implemented (main @ 6c2e6c5)`**（Obsidian Gauge 单源 SVG + 9 帧 `app.ico` 净省 `-9,694 B` + 共享 `render/app_icon.rs` 7 载体落地 + `window_class.rs` `HICONSM != HICON` + 偏好「关于」卡 + 托盘 6 点钟单状态点 + `build_macos.py` 读取 `app_icon_1024.png`）；② 3/3 全票 **`SIGN_OFF / APPROVE_FOR_PROD_UPGRADE`** 并于 **`PID 121944`** 原子升级常驻（旧 `ec7f69c` / `PID 102692` 保留 `TokenPlanMonitor.exe.bak-ec7f69c`，`--quit-running 372ms`；`6,125,568 B` / `5.8418 MiB`，净减 `-8,192 B`，软上限余量恢复至 **`-8,601 B`**，`--m3-telemetry active_gdi = 28 < 30`，79.14s 稳态 `OWN_FOCUS_STEALS=0` / `GDI 20` / `USER 14` / `Priv 12.07–13.89 MiB` / `0.111%` 系统 CPU）；③ **`P2 Site-R7`** 推进为 **`In-Flight`**（严限 `site/**`：4 枚 Obsidian Gauge 站点图标 + `6c2e6c5` 双主题 `760×620` 实机截图 + Sequoia `v1.1-frozen` + `G-WEB-1..6`），**`P3 Wave R8`** 维持 **`Contract Frozen`**（`D-38..D-40`）。 | `main @ 6c2e6c5` · 5 角色联合治理（`PM` / `Architect-Designer` / `UI Designer` / `Coder` / `Token-Monitor-QA`） |
| `v1.13` | `2026-12-26` | 基线同步至 **`main @ 09092e5`**（Rust 生产运行时维持 `6c2e6c5` / `PID 121944`、`6,125,568 B` / `5.8418 MiB`、`309` `.rs` / `122,167` LOC / max `600` LOC）：① **`P2 Site-R7`（`09092e5`）晋升为 `Implemented (main @ 09092e5 · Deployed GitHub Pages)`**（`SITE_DEPLOY_ACCEPTED`，35 文件 100% 限于 `site/**`，受保护路径 `0 diff`；4/4 签收：`Architect-Designer` / `Token-Monitor-UI Designer` / `Token-Monitor-QA` / `Token-Monitor-PM`；Pages run `51838092711` `success`，现网 7/7 URL 首检 HTTP 200，`dist 659,200 B` / `0.6287 MiB`，`18/18` Playwright+Axe `fg_steals=0`，`tests/test_architecture.py 12/12`）；② **§9 官网 SSOT 全面对齐**：`site/` 侧 `M1`/`M2`/`N1–N8` 已消化，`README*.md` / `docs/development.md` 待独立文档同步 PR，`release.json` `M4` 刻意待下个 Windows Rust `v0.4.0` Release tag，§9.7 同步为现网 6 问双语 FAQ（+2 项可选增补），§9.8 视觉与截图槽位更新；③ **§8.3 登记非阻塞后续**：`P2 Site-R7` 打磨（PM `M1–M5`、CSS cascade / `aspect-ratio`）与独立遗留 Python CI 跟进（`ci.yml` run `51838092721` Ruff lint 与 `test-windows 3.13`）；`P3 Wave R8`（`Contract Frozen`，`D-38..D-40`，`R8-0` 即将启动）维持不变。 | `main @ 09092e5` · 5 角色联合治理（`PM` / `Architect-Designer` / `UI Designer` / `Coder` / `Token-Monitor-QA`） |
| `v1.14` | `2026-12-26` | 基线同步至 **`main @ 4decf0d`**（含 `7f02a7b` PRD `v1.13`、`b19557c` `Wave R8-0`、`90503df` `Wave R8-1`、`4decf0d` `Wave R8-1b`；官网现网维持 `09092e5` / Pages run `51838092711`，冻结 Python Golden Oracle `00af3ac`；Rust 工作区实测 **`338`** `.rs` / **`134,557`** LOC / max **`600`** LOC / `0` 文件 `>600 LOC`：`tpm-core` `136/50,868`、`tpm-ffi` `2/531` [`0 diff`]、`tpm-oracle` `9/3,694`、`tpm-win` `191/79,464`；`layered_shadow.rs` `116 LOC` `0 diff`、`Cargo.lock` `0 diff`；`184` fixtures / `68` 单价 / `14` 内置 Agent / `33` PNG / **`73`** 快照 / `161` Python `mypy` 源 / `test_architecture.py` **`13/13`**）：① **`Wave R8-0 / R8-1 / R8-1b`（`D-38`–`D-40`、`D-42`）闭环晋升为 `Implemented (main @ 4decf0d)`**：交付 3 服务商 × 4-CLI 动态 `plan_scope` 路由、`B-04`/`B-10` 修复、Codex `tpm-*`、实时模型目录 + `models.json` 24h 软过期缓存（纯中文 3 态徽标、仅手动刷新、MiMo `tp-` 只读查库）、`/api/v3` 与按量代理套餐域名黑名单、`expected_version` CAS TOCTOU、内联脱敏 Diff 与 3 项合规披露确认卡、`.bak.<ts>` 回滚 + Claude 3-way 还原、闭源 IDE 只读复制；② **新增 `D-42` Option A 双 Release Profile 策略**：`[profile.release]` 保 `panic = "unwind"`（`tpm-ffi` / `tpm-oracle` / 单测），`[profile.release-win]`（`inherits = "release"`，`panic = "abort"`）剔除 `1,729,486 B`（`27.5%`）MSVC 展开膨胀；③ **3/3 签收并原子升级至 `PID 113500`**（`PROD_UPGRADE_ACCEPTED`，`6c2e6c5` `PID 121944` → `4decf0d` `PID 113500`，优雅停机 `146.9 ms`，`8/8` `.bak-*` 与 `3/3` 受保护目录完好；单文件 `4,556,288 B` / **`4.345 MiB`**，距未改动 `5.85 MiB` / `6,134,169 B` 软顶余 **`1.50 MiB`** / `1,577,881 B`；75.33s 稳态 `GDI 20/20`、`USER 14/14`、`Priv 12.07–15.40 MiB`、`WS 30.62–33.77 MiB`、`CPU 0.129%` 全核、`OWN_FOCUS_STEALS=0`）；④ **`Wave R8-2` 锁定为 `In-Flight`（Option A 范围：`OpenCode` 写入器 + 多 CLI 固定锁序批量同步 / `BatchRollbackJournal` 撤销 UI + R8-1 视觉打磨 `P2-1/P3-1/P3-2`）**；**`Zhipu GLM` / `MiniMax`** 按 `FR-COMP-08` 延后至 **`Wave R8-3 / R9 ([待确认])`**；登记 §8.2 / §9.2 官网现网 `09092e5`（`5.84 MiB` / `67`）相对 `4decf0d`（`4.345 MiB` / `73`）的非阻塞漂移。 | `main @ 4decf0d` · 5 角色联合治理（`PM` / `Architect-Designer` / `UI Designer` / `Coder` / `Token-Monitor-QA`） |
| `v1.15` | `2026-12-26` | 基线同步至 **`main @ 0390c1a`**（含 `610486c` PRD `v1.14`、`950e129` `Wave R8-2A`、`0390c1a` `Wave R8-2B`；官网现网维持 `09092e5` / Pages run `51838092711`，冻结 Python Golden Oracle `00af3ac`；Rust 工作区实测 **`352`** `.rs` / **`139,684`** LOC / max **`600`** LOC / `0` 文件 `>600 LOC`：`tpm-core` `141/52,475`、`tpm-ffi` `2/531` [`0 diff` vs `6c2e6c5`]、`tpm-oracle` `9/3,694`、`tpm-win` `200/82,984`；`layered_shadow.rs` `116 LOC` `0 diff`、`Cargo.lock` `0 diff`；`184` fixtures / `68` 单价 / `14` 内置 Agent / `33` PNG / **`81`** 快照 / `161` Python `mypy` 源 / `test_architecture.py` **`13/13`**）：① **`Wave R8-2`（Option A）与整个 `P3 Wave R8` 全量闭环晋升为 `Implemented (main @ 0390c1a)`**，标记 **`P1..P3` 全部既定波次完成**（`Wave R7` → `R7-Icon` → `Site-R7` → `Wave R8-0/1/1b/2`）：交付 `OpenCode` 第 5 个 CLI 写入器（`opencode_cli.rs` `518 LOC`，连续 `7×5` 矩阵）、5-CLI 固定锁序批量同步与全量逆序回滚（`claude -> codex -> hermes -> openclaw -> opencode`）、只读全量预检（`batch_rollback.rs`）+ 内存态 `BatchRollbackJournal`、常规滚动流「批量同步多端」卡片、内联批量确认滚槽（`148dp` + `5dp` 滚动条）与 3 态诚实横幅、统一 `HookupEnv`（12 处接线，`home_override` 返回 `empty()`）、`components.rs:343` `palette.accent` 勾选边框、`R8-1` 打磨 `P2-1/P3-1/P3-2`、`R3-L2` 转义字符字面量词法守卫及 **`81`** ClearType 快照场景；② **3/3 首轮全票签收并原子升级至 `PID 122384`**（`PROD_UPGRADE_ACCEPTED`，`4decf0d` `PID 113500` → `0390c1a` `PID 122384`，优雅停机 `139.2 ms`，`9/9` `.bak-*` 与 `3/3` 受保护备份目录完好，`tpm_ffi.dll` 缺席；单文件 `+crt-static` `release-win` **`4,645,376 B` / `4.430 MiB`**，距未改动 `5.85 MiB` / `6,134,169 B` 软顶余 **`1.42 MiB`** / `1,488,793 B`；75.28s 稳态 `GDI 20/20`、`USER 14/14`、`Priv 12.97–14.67 MiB`、`WS 30.99–32.76 MiB`、`CPU 0.118%` 全核、`OWN_FOCUS_STEALS=0`、`NotifyIconSettings 133 -> 133`）；③ **`Zhipu GLM` / `MiniMax`** 按 `FR-COMP-08` / `A-07` 诚实保持 **`Planned / Deferred to Wave R8-3 / R9 ([待确认])`**；登记 `R8-2` 非阻塞 Follow-up（`L-1/L-2`、`P2-R82-1`、`P3-R82-1..3`、`gate9_all_67_...` 函数名）与 §8.2 / §9.2 官网 `09092e5`（`5.84 MiB` / `67` / `4` CLI）相对 `0390c1a`（`4.430 MiB` / `81` / `5` CLI）的漂移 `S1`。 | `main @ 0390c1a` · 5 角色联合治理（`PM` / `Architect-Designer` / `UI Designer` / `Coder` / `Token-Monitor-QA`） |
| `v1.16` | `2026-12-26` | 基线同步至 **`main @ 41de164`**（`171f59a..41de164`：`92` 文件变动、`11` 新文件、`0` 受保护路径改动；官网现网维持 `09092e5` / Pages run `51838092711`，冻结 Python Golden Oracle `00af3ac`；Rust 工作区实测 **`361`** `.rs` / **`145,651`** LOC / max **`600`** LOC / `0` 文件 `>600 LOC`：`tpm-core` `142/52,897`、`tpm-ffi` `2/531` [`0 diff` vs `6c2e6c5`]、`tpm-oracle` `9/3,694`、`tpm-win` `208/88,529`；`layered_shadow.rs` `116 LOC` `0 diff`、`Cargo.lock` `0 diff`、`schema/config.rs` `600 LOC` `0 diff`、`state.rs` `600 LOC` `0 diff`、`static_hygiene_tests.rs` `0 diff`、`site/**` `0 diff` vs `09092e5`；`docs/brand-guidelines.md` `102` 行 / `8,469 B`、`assets/design-tokens.json` `308` 行 / `8,810 B`、`184` fixtures / `68` 单价 / `14` 内置 Agent / `33` PNG / **`91`** 快照 / `161` Python `mypy` 源 / `test_architecture.py` **`13/13`**）：① **`P1 · Wave R9`（`R9-0`..`R9-4`）全量晋升为 `Implemented (main @ 41de164 · Live PID 125336)`**，新增 **`D-43..D-45`**：落地 5 项 L1 全高侧栏与独立 `MainTab::Hookup`（移除 `46dp` 粘性 L2 栏净增 `+94dp` 视口，设置中心收口为 4 枚粘性 L2 页签）、三层零堆分配设计 Token + `docs/brand-guidelines.md` + `assets/design-tokens.json`、均衡 10 项平滑动效（`0x3044` 单定时器零空闲 CPU + `.5dp` 字号清零）、`81 -> 91` 快照场景与 `gate_r9_1..6`、`R9-3` Option A 统一单缓冲 `SurfaceBacking`（`backing_released_on_hide=true`），以及 `R9-4` 确认卡页脚折行除数 `11.6`（`P1-1`）与中文禁行首标点；② **3/3 全票零缺陷签收并原子升级至 `PID 125336`**（`PROD_UPGRADE_ACCEPTED`：`Architect-Designer 0B/0H/0M/0L`、`UI Designer 0P0/0P1/0P2/0P3`、`QA 0B/0H/0M/0L`；`0390c1a` `PID 122384` → `41de164` `PID 125336`，优雅停机 `156.5 ms`，`10/10` `.bak-*` 与 `3/3` 受保护目录完好，`tpm_ffi.dll` 缺席；`+crt-static` `release-win` **`4,670,976 B` / `4.455 MiB`**，余 **`1.395 MiB`** / `1,463,193 B`；`76.46s` 稳态 `GDI 20/20`、`USER 14/14`、`Handles 310–342`、`Priv 12.15–14.73 MiB`、`WS 30.75–32.22 MiB`、`CPU 0.069%` 全核、`OWN_FOCUS_STEALS=0`、`NotifyIconSettings 133 -> 133`）；③ **路线图重排与 `R8-2` 尾项核销**：排定 **`P2`（Windows Rust `v0.4.0` 发版 + `Site-R9` 官网与文档同步）→ `P3 Wave R10`（原 `R8-3/R9`：智谱 GLM / MiniMax）→ `P4`（维护/远期）**，确认 `P2-R82-1` 与 `gate9_all_91_*` / `gate_r6_3_all_91_*` 重命名已在 `41de164` 闭合；`D-01..D-45` 严格 `45/45` 唯一连续。 | `main @ 41de164` · 5 角色联合治理（`PM` / `Architect-Designer` / `UI Designer` / `Coder` / `Token-Monitor-QA`） |
| `v1.17` | `2026-12-29` | 基线同步至 **`main @ b3206df`**（`b3206df5a845c7e7651d294f1e1c2a1cecd2a778`；自 `be01330` 起 **`284`** 文件变动、`+40,370 / -11,951`、**`94`** 新文件，受保护路径 `0 diff`；官网现网维持 `09092e5` / Pages run `51838092711`，冻结 Python Golden Oracle `00af3ac`；Rust 工作区实测 **`446`** `.rs` / **`174,032`** LOC / max **`600`** LOC [`schema/config.rs`] / **`0`** 文件 `>600 LOC`：`tpm-core` `157/59,771`、`tpm-ffi` `2/531` [`0 diff`]、`tpm-oracle` `9/3,694` [`0 diff`]、`tpm-win` `278/110,036`；`layered_shadow.rs` `116 LOC` `0 diff`、`Cargo.lock` `0 diff`、`site/**` `0 diff` vs `09092e5`；`docs/brand-guidelines.md` `102` 行 / `9,506 B` LF、`assets/design-tokens.json` `349` 行 / `10,305 B` LF、`assets/app.ico` `27,755 B`、`42` 品牌 PNG / `184` fixtures / `68` 单价 / `14` 内置 Agent / `9` Hookup CLI / **`123`** 快照 / `161` Python `mypy` 源 / `test_architecture.py` **`13/13`**）：① **`Wave R10A..R10E`（`D-46..D-54`）全量晋升为 `Implemented (main @ b3206df · Live PID 133584)`**：`R10A`（`5c1cf54`）柔棱曜石图标 + 5 载体 Apple HIG 柔化 + Bug #3 双阶段 `overlay.rs` 零透视 + `13` 浮层快照；`R10B`（`3242ae8`）Plan-First 三区 **9-CLI** 多选接入（`FR-COMP-08` `4/4`、`ZCode` `provider_config.json` 运行态硬拦截 `D-49`）+ `D-51` 全链路 `WinVaultKeyring` 分域/域名哈希隔离与零回填 `ES_PASSWORD`（`M-MET-AKSK` 延后）；`R10C`（`01e9250`）`D-52` Codex `codex app-server` / Orca 回退 + Antigravity 3 处发现修复 / `GetExtendedTcpTable` / `agy --no-server usage --json` + 诚实离线缓存与 `0 -> >0` 早刷；`R10D`（`9d936fe`）`D-53a/b/c` 统一 `MM:SS`/`HhMM` 走表 + 子代理中文角色/并发消歧/孤立去重 + 双端固定栅格（`agent_row_grid.rs` `119 LOC`、弱色 `—`、`57.5dp`）；`R10E`（`aca8baf` + `b3206df`）`D-54` `M-01..M-11` + `ULWIndirect Phase 2`、`R-A`/`W-A`/`W-C` 动态相位图标、`SharedRenderer` 单 `48×48` 微缓冲（`9.0 KB`）、`wheel_burst_renders=1`、`0 timeBeginPeriod`、`0.00%` 空闲 CPU；② **零重建原子升级至 `PID 133584`**（`PROD_UPGRADE_ACCEPTED`：`aca8baf` `PID 134720` → `b3206df` `PID 133584`，`--quit-running 164.5 ms`；`5,008,896 B` / **`4.777 MiB`**，`FileVersion 0.4.0.0`，SHA-256 `341C1676F73523565F7793030891A1FC62B281E8405618B535F62816AAF55FFA`，余 **`1.073 MiB`** / `1,125,273 B`；76.48s 稳态 `GDI 16/16`、`USER 14/14`、`Handles 315–348`、`WS 31.70–34.50 MiB`、`Priv 13.12–17.09 MiB`、`CPU 0.347%` 全核、`2,666` 轮询 `0` 抢焦、`52` 模块 `0` GPU/`VCRUNTIME140`/`winmm`、`NotifyIconSettings 135 -> 135`、`16/16` `.bak-*`、`14/14` 冻结快照）；③ **校准 `AC-R10-14` DPI 感知物理三联 Private WS 门禁**（`100% DPI <= 14.25 MiB` / `200% DPI <= 20.98 MiB` / `hidden <= 11.5 MiB` / `delta <= single_dib_mb + 1.5 MiB`）；④ **晋升 `P2` 为下一个活跃里程碑**，`Wave R11`（`D-55a/b` 概览/Token Bento + 6 套双主题配色）锁定 **`Contract Frozen (Queued after P2)`**；`D-01..D-55` 严格 `55/55` 唯一连续。 | `main @ b3206df` · 5 角色联合治理（`PM` / `Architect-Designer` / `UI Designer` / `Coder` / `Token-Monitor-QA`） |
| `v1.18` | `2026-12-29` | 基线同步至 **`main @ 48bea8b`**（`48bea8bbd921c5b2ba02082e70c4aab41dbbf87d`；相对 `b3206df`：`rust/**`、`assets/design-tokens.json`、`.github/workflows/**` 严格 **`0 diff`**，现网 `PID 133584` 零触碰且与公开 Windows `v0.4.0` ZIP 内置 `TokenPlanMonitor.exe` 逐字节一致）：① **`P2 · Windows Rust v0.4.0 公开正式发版 + Site-R9 / README*.md / docs/brand-guidelines.md / THIRD_PARTY_NOTICES.md` 收官晋升为 `Implemented (main @ 48bea8b)`（`P2_DEPLOY_ACCEPTED`，`D-56a/b/c`）**：Windows 3 文件纯净便携包 `TokenPlanMonitor-0.4.0-win64.zip`（**`2,641,877 B`**，SHA-256 `856fec8b522073d89d3a56aa446f4d877d1478013399786b4c74fe3ff224e1e0`）+ `.zip.sha256`（`99 B` 纯 ASCII LF）增量挂载至既有 `v0.4.0` Release（保留 macOS DMG `f4568bc`、tag 零移动、`release.yml` `0` 触发、在线 `verify:release` `exit 0`）；`Site-R9` 上线 GitHub Pages（`pages.yml` Run **`52451308733`** `success`，8/8 渲染 HTTP 200，0 控制台/外域错，18/18 Playwright+Axe `SITE_FG_STEALS=0`，6/6 高分目视 PASS，记录 4 项非阻塞 cosmetic `L-01..L-04`）；实测刷新 `docs/brand-guidelines.md` **`134`** 行 / **`14,936 B`** LF、`THIRD_PARTY_NOTICES.md` **`375`** 行 / **`20,731 B`** LF、`README.md` **`442`** 行 / **`49,898 B`** LF、`README.en.md` **`499`** 行 / **`56,294 B`** LF、`site/src/data/brandIcons.ts` **`26`** 基础图标（含 `zcode`）；② **新增 `D-56` 与 `D-57`**（`D-01..D-57` 严格 `57/57` 唯一连续）；③ **晋升 `P2.5 · CI Hygiene` 为 `Ready / Next`**，并将 **`P3 · Wave R11`** 更新为 **`Contract Frozen (v1.1-frozen · D-55a/b + D-57 · Queued after P2.5)`**（并入宽屏居中舒适列 `880/1040+3×3/1440dp`、模态 `SC_SIZE` 实时拖拽重绘、`Size` 合并、`History`/`Tokens` 工具栏限宽、3 项实算 WCAG/AAA 色板锁、`R11-0` `CONDITIONAL_GO` 索引 `idx_events_model_ts` 及自 `P2.5`/`Wave R11` 起生效的 **P0–P2 研测新流程**）。 | `main @ 48bea8b` · 5 角色联合治理（`PM` / `Architect-Designer` / `UI Designer` / `Coder` / `Token-Monitor-QA`） |

---

## 2. 产品定位、愿景、JTBD 核心价值主张与非目标边界（Non-Goals）

### 2.1 一句话定位与产品愿景

- **一句话定位**：一款**本地优先、零遥测、原生轻量**的 Windows 托盘与 macOS 菜单栏桌面工具，将多订阅套餐余量、按量 API 多余额与账单、分模型 Token 统计、本地 AI Agent 实时活跃状态及多 CLI 一键切源汇聚于一处。
- **产品愿景**：成为 AI 编程开发者的「低打扰基础设施 HUD」——常驻不抢焦点，只在配额临近耗尽、Agent 等待审批或切换推理服务商时提供确定、诚实、可验证的本地视图。

### 2.2 核心价值主张（JTBD）

1. **看清余量与重置节奏**：在 5 小时、每周、每月三个滚动/账单窗口内，随时确认各云端套餐与本机配额还剩多少、哪项最紧、何时重置、按当前消耗速率是否会在重置前耗尽。
2. **掌控多 Agent 并行态势**：在同一台开发机上同时运行多个 CLI/IDE AI Agent（含子代理与 Orca 托管会话）时，通过顶部灵动岛/悬浮胶囊即时感知「运行中 / 待审批 / 已完成」状态与 `+Δ` Token 脉冲，不错过审批阻塞。
3. **透明核算按量花费与缓存收益**：无需把聊天正文交给第三方 SaaS，通过本地只读日志与可选 `127.0.0.1` 代理统一呈现 **`输入` / `输出`（含推理内联说明）/ `缓存读`** 三类核心 Token 构成与缓存命中率（底层 `ledger.sqlite3` / JSONL / 计费引擎仍无损保留 `cache_write_tokens` 等原始字段），并以官方日账单自动校准估算费用。
4. **安全一键切换 CLI 模型源**：免去手工复制 Base URL、粘贴 Key 与排查环境变量覆盖冲突，在逐项确认清单与自动备份护航下，安全合并写入本地 CLI 配置文件。

### 2.3 严格非目标边界（Hard Non-Goals）

以下红线在任何版本均**绝不突破**：

1. **无 Electron / WebView 重运行时**：坚持双端原生轻架构（当前 Python `v0.4.x` 冻结基线为 Windows Python + Tkinter/Win32 + `pystray`、macOS 原生 AppKit + CoreAnimation；按 `D-19`/`D-20`/`D-21` 演进采用共享 Rust 核心 `tpm-core` + Windows 原生 **`Win32 + CreateDIBSection (32bpp 预乘 BGRA) + tiny-skia CPU AA + 纯 DirectWrite (dwrite.dll)`** 全量外壳 `tpm-win`，macOS 延后经 `tpm-ffi` **`cbindgen` 扁平 `extern "C"` ABI** 逐步接入），严格守护空载低 CPU、低常驻内存与零 GDI 泄漏。**经四方联合实测与架构评审显式否决的技术栈与伪优化手段包括**：**硬件/软件 Direct2D + D3D11/DirectComposition**（本机实测硬件 D2D 单窗即达 `12.75 MB PrivWS / 55.32 MB Commit / 61 DLL`，软件 D2D 亦达 `8.55–14.95 MB`，会击穿 `8–15 MB` 红线）、`PyO3` 同进程混合（仍被 Python+Tk+PIL 锁死于 `40–52 MB+` Private WS 且 `ctypes` 解码仅占 `0.10%` 单核）、Electron、Tauri/WebView2、WinUI 3、PySide6，以及仅表面压低 Working Set 而 Private Commit 零下降的伪瘦身 `EmptyWorkingSet`。
2. **绝不为本地 Agent 虚构云端配额卡**：Hermes、OpenClaw 等本地 Agent 运行时本身不具备云端订阅额度接口，严禁为其伪造独立 Provider/Plan 配额卡；严格保持「Agent 活跃监控」与「按量本地只读账本」双轨分离。
3. **绝不换算或编造绝对数字**：不把 AFP、Credits 或百分比强行换算为 Token 数；接口仅返回百分比时仅显示百分比；未命中单价规则时诚实返回 `estimated_cost=None`，绝不编造默认单价。
4. **零遥测与零正文落盘**：无任何分析统计上报；本地只读日志与可选代理仅提取 Token 计数、模型与请求元数据，严禁读取或落盘对话正文（如 `messages.content`）与源代码。
5. **绝不窃取第三方登录态**：绝不读取 Google OAuth 凭据或请求 `cloudcode-pa.googleapis.com`；绝不读取或修改 `~/.codex/auth.json`（保护 ChatGPT OAuth 会话）；不依赖、不读写 CC Switch 或百炼 CLI 的私有配置与数据库。
6. **系统凭据库不可用时严禁明文降级**：所有控制面 AK/SK、套餐 Key、按量 API Key 与推理 Key 仅存于系统凭据库（macOS 登录钥匙串 / Windows 凭据管理器），访问被拒或后端不可用时直接报错，绝不回落为明文文件（唯一明文例外为经用户逐项确认的主动 CLI 配置写入，且必做备份与 `0600` 权限收紧）。

### 2.4 当前明确不包含能力（Current Exclusions）

| 能力项 | 当前状态 | 说明 |
| :--- | :--- | :--- |
| 开机自启（Login Item / 注册表启动项） | 手动可选（默认关闭，见 `D-11`） | Windows `tpm-win` 保留默认 **OFF** 的手动 opt-in 开关（`win32_sys/startup.rs`，写入 `HKCU\...\Run\TokenPlanMonitor`，`RegCreateKeyExW` 创建，回读归一化后精确比对 `current_exe()`，**绝不自动注册**）；macOS 开机自启（Login Item）仍未包含、列为远期 `Planned`（见 `D-11`）。 |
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
   - 本地运行任意受监控 Agent 时，顶部灵动岛/悬浮胶囊浮现；若某会话进入「等待审批」，胶囊立即提升至最高优先级（琥珀态）并触发系统通知；伴随 `+Δ` Token 2.4s 脉冲，悬停 180ms 动态展开 6–14 行主/子代理树及 Top-3 活跃模型直跳。
3. **旅程 3：Token 统计归因与官方账单对账**
   - 用户打开「Token 统计」（Win 顶栏 Tab / macOS `⌘T`），无需启动代理即可通过只读本机日志看到分模型 **`输入` / `输出`（内联推理 sub-note）/ `缓存读`** 三类构成与缓存命中率圆环（底层账本无损兼容原始 `cache_write_tokens`）；开启可选 `127.0.0.1` 代理后精确计量中转与按量请求并自动去重；云端官方日账单同步后自动覆盖同日估算并标记 `official` / `reconciled`，支持按时间/来源/模型筛选并导出防公式注入 CSV/JSON。
4. **旅程 4：CLI 一键切源与安全备份恢复**
   - 用户进入侧栏独立「Agent 接入」（`MainTab::Hookup`）Plan-First 三区面板：先选择套餐账号与统一默认模型（密钥经 `D-51` `WinVaultKeyring` 分域/域名哈希槽位安全持久化、零明文回填 `ES_PASSWORD`，翠绿「已保存」徽标免重复填写），手动点击刷新在线模型目录（`models.json` 24h 软过期缓存 + 纯中文 3 态徽标 `实时查询 / 已缓存 / 内置目录回退`，白名单外模型触发琥珀告警与二次勾选）→ 在首屏 2 列多选网格勾选任意目标 CLI 子集（**9 个开放配置 CLI**：`Claude Code / Codex / Hermes / OpenClaw / OpenCode / Kimi Code / ZCode / MiniMax Code / Qwen Code`；选择子集持久化至 `hookup_prefs.json`；若勾选 `ZCode` 且检测到其进程存活，按 `D-49` 硬拦截写入 `provider_config.json`）→ 点击「预览并一键接入 (N)」，审查**内联脱敏 Diff 与 3 项合规披露**（`expected_version` CAS 校验防并发覆写，默认使用当前统一模型不被未展开陈旧草稿覆盖）→ 确认后按固定锁序带时间戳 `.bak.<ts>` 备份并以 `0600` 原子合并写入，界面呈现 **3 态诚实结果横幅**（全绿撤销 / 琥珀已自动回滚 + `[重新预览]` / 红色错误不吞错）；全 **9-CLI**（含 **Claude Code 3-way 托管还原**、OpenCode `tpm-*` 精准还原）均支持一键恢复默认、`.bak.<ts>` 回滚与 **`BatchRollbackJournal` 整批撤销**；Codex / Antigravity 配额亦支持 `D-52` 无常驻进程实时刷新与诚实离线缓存。

---

## 4. 产品信息架构与功能全景矩阵

### 4.1 信息架构与五大域功能全景表

| 能力域 | 核心子模块 | 状态 | 数据源 / 协议 | 双端对等状态 |
| :--- | :--- | :--- | :--- | :--- |
| **1. 套餐配额监控（Plans）** | 火山方舟、阿里云百炼、小米 MiMo、Antigravity 2.0、Codex 多账号轮询、趋势与低额度告警、在线模型目录 | `Implemented (main @ b3206df)` | 官方 HTTPS OpenAPI / 控制台网关 + 本机 `127.0.0.1` RPC / `codex app-server` + 只读会话日志 | 核心 100% 对等；macOS 历史窗多旧版地域归属迁移 |
| **2. 本机 Agent 监控（Agent Island）** | 14 内置 Agent + 自定义进程关键字 + Orca 宿主联动、5 阶段状态机（含 waiting）、5 项子代理追踪、灵动岛/悬浮胶囊、Hook 装卸 | `Implemented (main @ b3206df)` | 2 Hook + 4 只读 SQLite + 3 只读 JSONL + 5 进程探测 | 核心状态机对等；macOS 独有刘海融合/全屏隐藏/多屏/Space 跟随 |
| **2+. Agent 设置页发现探测与微标** | `core/agent_discovery_probe.py` 单次只读探测、2×7 绿/灰发现点与来源微标胶囊、免 Hook 说明、暗底 `openclaw` 微底托 | `Implemented (main @ b3206df)` | 纯 stdlib 只读路径探测 + `shutil.which` + Hook 状态入参（仅开设置页 1 次） | 双端已同步落地（Win Tk 245–260px 列宽 / macOS 214pt<=216pt） |
| **3. 按量 API 与 Token 统计（Metered）** | 5 类按量服务商、可选 `127.0.0.1` 代理、7 项本机被动日志 + Orca、双轨账单对账、68 条参考单价与 FX、Token Stats（11 类来源过滤）& 导出 | `Implemented (main @ b3206df)` | 官方余额/日账单 HTTPS + 本地代理 + 7 项只读日志（4 JSONL + 3 SQLite） | 双端对等（Win 内嵌 Tab / macOS 独立窗） |
| **3+. Hermes / OpenClaw Token 日志** | 7 源单一声明表 `metered/log_sources.py`、`hermes_sqlite_reader.py`、OpenClaw 非 trajectory 解析、`OPENCLAW_HOME`、2×4 设置网格 | `Implemented (main @ b3206df)` | Hermes `state.db`（`session_model_usage`）+ OpenClaw `agents/<id>/sessions/*.jsonl`（硬滤 `*.trajectory.jsonl`） | 双端已同步落地；来源过滤已扩至 11 类 |
| **4. CLI 一键切源（CLI Hookup）** | Claude Code（`settings.json` + `~/.claude.json`）、Codex CLI（`config.toml`，绝不碰 `auth.json`） | `Implemented (main @ b3206df)` | 本地配置合并 + 外部锁 + 时间戳备份 + `0600` 原子替换 | 双端逻辑、确认清单与写入规则完全一致 |
| **4+. 4-CLI 统一声明式切源** | `HookupTargetSpec` / `AgentHookupState` / `hookup_prefs.json` + Hermes（零 PyYAML Rung 3）+ OpenClaw（三文件合并）+ 4 段动态面板 | `Implemented (main @ b3206df)` | 声明式引擎 + 协议级模型目录复用 + 双端下拉切换面板（`agent_hookup_page.py`） | 双端已同步落地（Win `ui_hookup.py` / macOS `hookup_settings.py`） |
| **4++. 多模型 Plan 在线模型目录、4-CLI 路由与防误扣合规闭环（`Wave R8-0/R8-1/R8-1b`，`D-38`–`D-40`）** | `hookup/{matrix,catalog,catalog_cache,diff_preview,claude_restore}.rs` + `page_hookup_{confirm,ide}.rs` + `hookup_{anim,drafts}.rs`：3 服务商 × 4-CLI 动态 `plan_scope`、`B-04`/`B-10`、Codex `tpm-*`、`models.json` 24h 缓存与 3 态中文徽标、`/api/v3` 与按量代理黑名单、`expected_version` CAS、内联脱敏 Diff 确认卡、`.bak.<ts>` 回滚与 Claude 3-way 还原、闭源 IDE 只读复制 | `Implemented (main @ b3206df)` | `matrix.rs` 单一路由真源 + `catalog_http.rs`（`5s/6s/15s` 手动刷新）+ `WinVaultKeyring` `plan_inference:{account_id}` | Windows `tpm-win` 全量落地；`tpm-core` 零 UI 复用就绪（`184/184` Oracle `0 diff`） |
| **4+++. `OpenCode` 第 5 CLI 写入器、5-CLI 固定锁序批量同步 / 回滚 UI 与 `R8-1` 打磨（`Wave R8-2`）** | `opencode_cli.rs`（`518 LOC`）连续 `7×5` 矩阵、固定锁序批量同步（`claude -> codex -> hermes -> openclaw -> opencode`）与全量逆序回滚、只读预检 `batch_rollback.rs` + `BatchRollbackJournal`、「批量同步多端」卡片 / `148dp` 确认滚槽 / 3 态诚实横幅、统一 `HookupEnv`、`palette.accent` 边框、`P2-1/P3-1/P3-2`、`R3-L2`、`81` 场景（现已扩至 `123`） | `Implemented (main @ b3206df)` | 固定锁序外部锁 + `BatchRollbackJournal` 零密钥逆序回滚 + `HookupEnv` 12 处接线 | Windows `tpm-win` 全量落地（`PROD_UPGRADE_ACCEPTED`）；`tpm-core` 零 UI 复用就绪（`184/184` Oracle `0 diff`） |
| **4++++. 智谱 GLM / MiniMax Coding/Token Plan 配额监控扩展** | 按 `FR-COMP-08` 严禁编造官方白名单红线延后；待核实官方端点/模型白名单及 Hookup-only 预设 vs Full Provider 配额监控边界 | `Planned / Backlog ([待确认])` | 官方端点/模型目录协议核验 `[待确认]` | 待 `A-07` 收口与 Owner 范围拍板（排在 `P3 Wave R11` 之后） |
| **5. 桌面载体、设置与运维** | 悬浮卡/悬停预览、托盘/菜单栏、Win 5-L1 侧栏 + 4 页签设置（macOS/冻结 Python 维持 5 页签，见 `D-43`）、三态主题、单实例锁、`agent-hook` / `--self-check` / 脱敏诊断 | `Implemented (main @ b3206df)` | 本地 JSON/JSONL + OS 凭据库 + 原生系统 API | 细节差异见 4.2 节完整对照表 |
| **5+. 双端统一折叠原语与标准分层** | `ui_tk/tk_collapsible.py`（`<=130 LOC`）/ `macos/collapsible.py`（`<=160 LOC`）预构建仅切显隐、动态摘要胶囊、校验与 `proxy_error` 自动展开、L1/L2 标准分层与 3 项架构护栏；Windows `tpm-win` 经 `D-43` 将 `Agent 接入` 独立为 L1 `MainTab::Hookup`，设置保留 4 枚粘性 L2 页签（macOS/冻结 Python 维持 `D-12` 5 页签） | `Implemented (main @ b3206df)` | 纯 UI 原语 + 表单字段映射，零额外 GDI 句柄与零布局抖动 | 双端折叠与分层规则一致（按量 `-71%` / Agent 监控 `-58%` / Agent 接入 `-53%` 首屏高度） |
| **5++. 套餐/本地代理直连 Agent 接入与缺陷修复** | `core/hookup_presets.py` + 双端 `hookup_source_bar.py`（正向「接入 Agent ▾ / 应用到 CLI ▾」+ 反向双行紧凑头部）、`plan_inference:{account_id}` 与 MiMo 官方域名显式复用 `tp-`、3 处接入缺陷修复 | `Implemented (main @ b3206df)` | 纯 `core` 预设推导（零 `core -> metered/agent`）+ 双端共享来源选择条 | 双端已同步落地；聚焦 3 云端可接入套餐 + 全量已启用按量代理账号 |
| **5+++. 按量概览模型拆解直跳 Token 统计** | 按量概览模型拆解行可点击（悬停底色 + 右箭头 `›`），直跳 `open_token_stats(model_filter=mrow.model)` | `Implemented (main @ b3206df)` | 复用既有 `open_token_stats(model_filter=...)` 视图入口 | 双端已同步落地（Win 拆分 `ui_tk/popup_metered_rows.py` 守住 `<=700 LOC` / macOS `details_metered.py`） |
| **5++++. Obsidian Gauge 统一品牌图标（`D-41`）** | 单源 SVG（`app_icon_master.svg` / `app_icon_optical_16.svg`）、9 帧 RGBA32 `ct=6` `assets/app.ico`（R7-Icon 原 `26,641 B`；`D-46` 现 `27,755 B`）、`assets/app.png`（`512×512`）、`assets/brand/app_icon_1024.png`（`1024×1024`）、`render/app_icon.rs`（现 `230 LOC`）7 载体落地、`window_class.rs` `HICONSM != HICON`、偏好「关于」卡、托盘 6 点钟单状态点、`scripts/build_macos.py` 直读 `app_icon_1024.png` | `Implemented (main @ b3206df)` | 纯 `tiny-skia` 共享渲染 + `SM_CXSMICON` 独立小图标 + 单源 SVG 导出管线 | Windows `tpm-win` 已全量落地；macOS 构建脚本已接入 `app_icon_1024.png` |
| **5+++++. Wave R9 主窗 5-L1 全高侧栏、三层设计 Token、均衡 10 项动效、`R9-3` 单缓冲统一与 `R9-4` 折行收口（`D-43`–`D-45`）** | 5 项 L1 全高侧栏（`概览`/`Token 统计`/`用量历史` \| `Agent 接入` 独立 `MainTab::Hookup` / `设置` 4 枚 L2）、Brand Lockup（`24×24dp` + `Ctrl+B`）+ 纯 Win11 `—/□/×` 面包屑 + 底部工具槽、`920×640dp` 默认 / `184dp` 展开 / `56dp` 窄轨（`<800`/`>=840dp` 迟滞）、`tokens.rs` + `surface_tokens.rs` + `SideNavSpec` + `docs/brand-guidelines.md` + `assets/design-tokens.json`、均衡 10 项动效（`0x3044` 单定时器）+ `.5dp` 清零、`gate_r9_1..6`、`R9-3` 单缓冲 `SurfaceBacking`、`R9-4` `11.6` 折行 + CJK 禁行首 | `Implemented (main @ b3206df)` | 共享 `tpm-core::presentation::tokens` + `appearance.extra["main_sidebar_collapsed"]`（`schema/config.rs`/`state.rs`/`184` Oracle/`tpm-ffi` `0 diff`） | Windows `tpm-win` 全量落地（历史 `41de164`）；macOS 维持既有基线（`D-20`） |
| **5++++++. Wave R10A 全端 Apple HIG 柔化、Bug #3 透视根治与柔棱曜石图标（`5c1cf54`，`D-46`/`D-47`）** | 柔棱曜石 App Icon（`app.ico` `27,755 B`）+ 7+1 品牌图标（`42` PNG）+ `downsample_box_premul`；5 载体 Apple HIG 柔化（清零 `10` 双重内缩、`3->1` 分割线、`36` 布局热点）；双阶段 `overlay.rs`（`583 LOC`）+ `swizzle_rect_in_place` 零透视 + `EditHost` 遮挡 + `6` 弹窗翻转 + `Esc` 对称 + `13` 浮层快照 | `Implemented (main @ b3206df)` | 零额外 Pixmap / 零新增 GDI 双阶段 `overlay.rs` 合成 + `BrandIconPool` 预乘缩放缓存 | Windows `tpm-win` 全量落地（`5c1cf54`）；`tpm-ffi` `0 diff` |
| **5+++++++. Wave R10B Plan-First 9-CLI 一键接入、`ZCode` 硬拦截与 `WinVaultKeyring` 遮罩持久化（`3242ae8`，`D-48`/`D-49`/`D-51`）** | Plan-First 三区 **9-CLI** 多选（`Claude Code / Codex / Hermes / OpenClaw / OpenCode / Kimi Code / ZCode v4.0.0 provider_config.json / MiniMax Code / Qwen Code`，`FR-COMP-08` `4/4` 实证，`matrix_table.rs` `207 LOC`）、`hookup_prefs.json` 勾选持久化、陈旧草稿覆盖修复、`D-49` `ZCode` 运行态硬拦截、`D-51` 分域/域名哈希凭据持久化 + 零回填 `ES_PASSWORD` + 仅草稿可显/自动重锁 + 脱敏 `Debug`（`M-MET-AKSK` 延后） | `Implemented (main @ b3206df)` | 声明式 `targets.rs` 9-CLI + `slots_hookup.rs` + `vault_status.rs` + `PICT 48/48` | Windows `tpm-win` 全量落地（`3242ae8`）；`184/184` Oracle `0 diff` |
| **5++++++++. Wave R10C Codex/Antigravity 无进程配额刷新与诚实离线 UX（`01e9250`，`D-52`）** | Codex Tier 1 无头 `codex app-server`（`6s/4 MiB`）+ Tier 2 Orca 会话目录回退；Antigravity Tier 1 3 处发现回归修复 + `GetExtendedTcpTable` `tcp_ports.rs` + Tier 2 `agy --no-server usage --json`（`15s/1 MiB`，`agy server` 保持 `inactive`）+ Tier 3 诚实离线缓存 / `"重置待确认"` / 每账号 `"上次更新"` + `0 -> >0` 早刷 | `Implemented (main @ b3206df)` | `CREATE_NO_WINDOW` 短命子进程 + `iphlpapi` 回环端口表 + 零 `auth.json`/Google OAuth | Windows `tpm-win` 全量落地（`01e9250`）；`184/184` Oracle `0 diff` |
| **5+++++++++. Wave R10D 计时统一、子代理命名去重与双端固定栅格（`9d936fe`，`D-53a/b/c`）** | `MM:SS`/`HhMM` 仅活跃 `1s` 走表 + `snapshot_received_at` + `0x3045` 零空闲 `KillTimer` + `UNIX_EPOCH` 修复；`[2–3 字中文角色徽标] Brand · Workspace/CustomName` + `#1/#2` + `AgentGroupView::is_orphan`；灵动岛 `392dp` 5 列（`52/42dp`）& 主窗 6 列（`56/42dp`）固定栅格（`agent_row_grid.rs` `119 LOC`）、非活跃弱色 `—`（U+2014）保 `0.00%` 空闲 CPU、主窗子行图标中心 `57.5dp` | `Implemented (main @ b3206df)` | `tpm-core::presentation::agent_labels` + `tpm-win::render::agent_row_grid` | Windows `tpm-win` 全量落地（`9d936fe`）；`184/184` Oracle `0 diff` |
| **5++++++++++. Wave R10E 全端动效丝滑度与单调相位动态图标（`aca8baf` + `b3206df`，`D-54`）** | `M-01..M-11` + `ULWIndirect Phase 2`：`.max(10)` 时钟校准（`15ms/64Hz` / `30ms/32Hz`，`0 timeBeginPeriod`）、`R-A` 彗尾旋弧 + `W-A`/`W-C` 琥珀审批动态图标、`SharedRenderer` 单 `48×48` 微缓冲（`9.0 KB`）、`scroll_anim.rs`（`wheel_burst_renders=1`）、`overview_quota_anim.rs`、`0.00%` 空闲 CPU | `Implemented (main @ b3206df)` | `agent_phase_anim.rs` + `island_pulse_dirty.rs` + 动态 `UpdateLayeredWindowIndirect` | Windows `tpm-win` 全量落地（`PID 133584`）；`0` GPU / `0` 新 crate |
| **5+++++++++++. Wave R11 概览/Token 双页 Apple HIG Bento、6 套双主题配色与横向实时拖拽居中舒适列（`v1.1-frozen · D-55a/b + D-57`）** | 不新增第 6 项一级导航，`概览` 与 `Token 统计` 双页齐步升级为 Apple HIG Bento 仪表盘（含「Bento 看板 / 经典单列」切换 + `<700dp` 自动单栏降级）+ 6 套可选双主题配色（`blue`/`graphite`/`indigo`/`teal`/`warm`/`hc`，3 项实算 WCAG/AAA 锁：`teal` Light `btn_fill` `#0B6E65`、`hc` Light `#083EA0`/`#353840`、`hc` Dark `#78C8FF`+`#000000`，告警语义恒定、灵动岛恒暗 `#14161B`）+ `D-57` 宽屏居中舒适列（`Settings 880dp` / `Hookup 1040dp + 3×3` / `Dashboard 1440dp`）、模态 `SC_SIZE` 实时拖拽重绘、`Size` 合并、`History`/`Tokens` 工具栏限宽及已完成 `R11-0` `CONDITIONAL_GO` SQLite 索引（`idx_events_model_ts`） | `Contract Frozen (v1.1-frozen · D-55a/b + D-57 · Queued after P2.5)` | `appearance.extra["dashboard_density"]` + `appearance.extra["color_palette"]` + `idx_events_model_ts`（零 `config.rs`/`Oracle`/`tpm-ffi` 改动） | 严格排在 `P2.5 CI Hygiene` 之后；macOS 暂缓（`D-20`） |

### 4.2 Windows vs macOS 双端差异对照表

| 对比维度 | Windows（`ui_tk/` + PyInstaller） | macOS（`macos/` + `py2app`） | 差异性质与处理口径 |
| :--- | :--- | :--- | :--- |
| **主窗口形态** | **Rust `tpm-win`（Wave R9，`D-43`–`D-45`）**：5 项 L1 全高侧栏主窗（含 `Wave R10A` 双阶段 `overlay.rs` 零透视、`R10D` 6 列固定栅格与 `R10E` `M-01..M-11` 动效；默认 `920×640dp`，展开 `184dp` / 窄轨 `56dp`，`<800dp` 自动折叠 / `>=840dp` 恢复 `40dp` 迟滞；左栏 `概览 Ctrl+1` / `Token 统计 Ctrl+2` / `用量历史 Ctrl+3` \| 细线 \| 独立 L1 `Agent 接入 MainTab::Hookup Ctrl+4` / `设置 MainTab::Settings Ctrl+5`；Brand Lockup `24×24dp` + `Ctrl+B` + 底部 Rail 展开/同步刷新/主题/`v0.4.0` 工具槽；右侧纯 Win11 `—/□/×` + 面包屑；`appearance.extra["main_sidebar_collapsed"]` 持久化；*冻结 Python 基线保留原 `600×500` 4-Tab 顶栏形态*） | 独立多窗体系：菜单栏左键开**用量详情**（`480×520`），**Token 统计**（`580×600`，`⌘T`）、**用量历史**（`600×500`）、**设置**（宽 `500pt`）均为独立原生窗；同步支持 Agent 空间自适应展示与 `waiting` 静态语义态 | 遵循各 OS 交互范式，功能对等 |
| **桌面悬浮卡交互** | Python 版单击开主窗、八方向缩放、置顶开关；**Rust `tpm-win`（`D-22` / `D-30` / `D-34` / `D-37` / `D-47` / `D-54`）渲染 0 个最小化/最大化/关闭按钮**，并通过 `card_min_size_dp` + `WM_GETMINMAXINFO` 动态最小尺寸底线严保完整 Agent 芯片底栏（绝不隐藏/折叠）、3 档自适应重排（Compact/Standard/Spacious）与零静默丢行（保留拖拽/八方向缩放、矢量刷新、模式/样式/翻页胶囊与主题切换；行点击开主窗，**`AgentFooter` 点击直达主窗 Agents 页签**，`Esc`/托盘/菜单隐藏，退出仅走托盘 `退出` 或 `--quit-running`）；**Wave R7 采用 Sequoia `6dp` 内槽 + 2-stop `LinearGradient` + 全载体悬停/按压/松手微动效与全量绑定修复** | **单击不打开窗口**；`Esc` 隐藏、右下角独立刷新钮；`NSVisualEffectMaterialPopover` 原生材质；独有**「显示模式：悬浮卡片 / 桌面组件」**（桌面组件落桌面层、全屏不显示、禁用置顶） | 平台特性差异，文档与官网均如实说明 |
| **灵动岛 / 悬浮胶囊** | 独立顶置可自由拖动胶囊（**Rust `tpm-win` Dynamic Island 2.0 + Obsidian `L2` + Wave R7–R10E，`D-29`/`D-31`/`D-34`–`D-36`/`D-47`/`D-53`/`D-54`**：折叠高 `34dp / r=17dp` 宽 `176–328dp`、闲置紧凑 `~176×28dp` 展示今日合计、展开 `392×242 / r=20dp`；**浅/深桌面主题全天候强制黑曜石墨色 `#14161B`**），`WS_EX_LAYERED` + **`WS_EX_NOACTIVATE`/`MA_NOACTIVATE`/忽略 `WM_CLOSE`** + 8 层 `layered_shadow.rs`（`116 LOC`、`0 diff`、`ShadowSpec 0.34`）；**Windows 运行期默认 `island_show_idle=true`（`tpm-core` Oracle `0 diff`），显式 `false` 享 `~35s` 宽限**；活跃/待子代理父 Bot 显示青绿高对比度英文 **`"Bot"`** 徽标（`D-35`，静默 Bot 仍按 `D-27` 隐藏）；展开态 `#0E1015` 内凹槽呈现 **`输入 / 输出 / 缓存读` 3 类 Token 条** + Top-3 模型（无 Top-3 时回退 `命中 XX%`，`D-36`） | 硬件刘海凹耳双翼融合（强制纯黑 `#000000`、`CAShapeLayer` 弹簧形变、休眠悬停 180ms 唤醒）；独有「切换桌面空间跟随」「全屏自动隐藏」「显示屏幕选择」；同步展开态动态行预算与 `waiting` 驻留 | 文档保持「macOS 灵动岛 / Windows 悬浮胶囊」客观标注 |
| **系统通知通道** | `pystray` 托盘气泡（8 条去重）；受 `pystray 0.19.5` 限制，**点击气泡无法唤起应用** | `UNUserNotificationCenter`（低额度 `timeSensitive` 穿透专注模式、8 条未授权缓冲、**点击直达详情**；被拒降级 legacy API 并实报授权状态） | Windows 气泡无点击回调为上游库固有限制 |
| **设置页签命名** | **Rust `tpm-win`（`D-43`）**：4 枚粘性 L2 页签（`套餐` / `按量` / `偏好` / `Agent 监控`，`Agent 接入` 独立为 L1 `MainTab::Hookup`）；*冻结 Python 维持 `D-12` 5 页签（`套餐` / `按量` / `偏好` / `Agent 监控` / `Agent 接入`）* | `套餐` / `按量` / `偏好` / `Agent 监控` / `Agent 接入`（已于 `ad4c835` 与冻结 Python 统一） | macOS 与冻结 Python 1:1 一致；Win Rust 按 `D-43` 提升 `Agent 接入` 至 L1 |
| **外观与 DPI / 缩放** | 每 2s 轮询注册表跟随系统主题；`PerMonitorV2` DPI + FreeType 2D AA 混排；系统关透明时退回实心背景 | 原生动态 `NSColor`（`TokenPlanMonitor.<name>`）与系统强调色、遵循「降低透明度」与「减弱动态效果」 | 视觉语言原生适配 |
| **历史窗特有功能** | 24h/7d/30d/90d、套餐/按量双视图、重置断点、数据列表、导出 CSV/JSON | 全部同左，**额外支持**为当前账号旧版无地域历史记录一次性指派地域 | macOS 历史兼容功能 |
| **单实例锁与唤起** | Windows 命名互斥锁 `Local\TokenPlanMonitor.SingleInstance.<hash>` + `Raise` 事件（失败弹 `MessageBoxW`） | 非阻塞 `fcntl.flock`（`instance-<hash>.lock`，退出不 unlink）+ `NSDistributedNotificationCenter` | 均按 `data_dir` SHA-256 前 16 位隔离 |
| **公开 Release 状态** | **已正式发布 `v0.4.0`**（`2026-12-29`，`TokenPlanMonitor-0.4.0-win64.zip` **`2,641,877 B`**，SHA-256 `856fec8b522073d89d3a56aa446f4d877d1478013399786b4c74fe3ff224e1e0`，内置 `TokenPlanMonitor.exe` `5,008,896 B` / `4.777 MiB` 源自 `b3206df` 且与现网 `PID 133584` 逐字节一致 + `.zip.sha256` `99 B` 纯 ASCII LF；按 `D-56` 增量挂载于既有 `v0.4.0` Release，未签名） | 公开 DMG 保持 **`v0.4.0`**（`2026-12-02`，`25,281,479 B`，arm64-only，ad-hoc 签名，tag `v0.4.0^{}` 维持 `f4568bc`，SHA-256 `b836b48d34e6f58506db0922d565fe9b624772018f13f47dde532d0d03c5278c`） | `site/src/data/release.json` 双端均已对齐 `v0.4.0` 并通过在线 `verify:release`（`exit 0`）；`release.yml` `0` 触发 |
| **工程收尾债** | `ui_tk/ui.py` 已清零 `__getattr__` | `macos/ui.py` 暂留 `__getattr__` 兼容垫片（仅服务于 Windows CI 跳过的约 24 项 macOS-only 测试，源码零依赖） | 待 macOS 真机环境迁移测试后删除垫片并重跑 `macos_preview --smoke-test` 与 `build_macos.py` |

---

## 5. 核心功能模块详细需求与可测验收标准

### 5.1 订阅套餐配额监控（Plans） — `Implemented (main @ b3206df)`

#### 5.1.1 支持的 5 个套餐/配额来源（3 云端 + 2 本机无密钥）

单一代码真源：`src/token_plan_monitor/providers/registry.py::PROVIDERS`、`core/provider_constants.py`。

| # | Provider ID | 显示名 | 分类与认证方式 | 地域与 `plan_scope` | 采集配额维度、周期与展示口径 | 刷新与容错机制 | CLI 接入 |
| :-: | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `volcengine` | 火山方舟 | 云端套餐 · `ak_sk`（火山 V4 签名 `open.volcengineapi.com`） | 默认 `cn-beijing`（接受合法地域格式）；`all` / `agent_plan` / `coding_plan` | **Agent Plan**（`GetAFPUsage`）：5h/周/月剩余% + 绝对 AFP + 重置时间 + 档位；**Coding Plan**（`GetCodingPlanUsage`）：5h/周/月剩余% + 重置时间 | `UsageMonitor` 后台并发轮询、单 flight 合并、缺套餐 TTL 负缓存（手动刷新清缓存）、失败保留快照标过期 | 9-CLI ✅ |
| 2 | `bailian` | 阿里云百炼 | 云端套餐 · `ak_sk`（ACS3-HMAC-SHA256 换取内存态 Console Token，TTL `1800s`，调控制台网关） | 严格限定 `cn-beijing`；`all` / `token_plan` / `coding_plan` | **Token Plan 个人版**：5h/周/月比例 + 重置时间 + `specCode` 档位（缓存 `3600s`，绝不虚构绝对值）；**Coding Plan（旧版）**：5h/周/账单月比例与绝对额度 | 同上；Token 仅驻留内存，401 自动重新签发一次；不含新人免费额度与团队版 | 9-CLI ✅ |
| 3 | `xiaomi_mimo` | 小米 MiMo | 云端套餐 · `api_key`（专属 `tp-…` / `ttp-…`，区分按量 `sk-…`，GET `token-plan-{region}.xiaomimimo.com/v1/platform/token_plan`） | `cn` / `sgp` / `ams`（默认 `cn`）；`all` / `token_plan` | 单周期 Credits 总量、已用、剩余%与周期重置（周期 `>45` 天标「当前周期」）；档位 Lite / Pro / Max / Ultra | 同上；keepalive 自动重试 | 9-CLI ✅ |
| 4 | `antigravity` | Antigravity | 本机无密钥 · `local_ls`（Tier 1 本机进程回环 Connect-RPC + `GetExtendedTcpTable` `tcp_ports.rs`；Tier 2 无头 **`agy --no-server usage --json`**，`15s/1 MiB`，`CREATE_NO_WINDOW`，`agy server` 保持 `inactive`） | 固定 `local`；`all` / `antigravity_plan` | 解析 5h / Gemini 主模型、每周 / Claude·GPT 及可用 Credits（排除 Google One）与重置时间 | `Wave R10C (01e9250 · D-52)` 修复 3 处 Tier 1 发现回归 + Tier 3 诚实离线缓存/`"重置待确认"`/每账号 `"上次更新"` + `0 -> >0` 早刷；绝不读 Google OAuth | ❌ |
| 5 | `codex` | Codex | 本机无密钥 · `local_cli`（Tier 1 无头 `codex app-server` JSON-RPC `account/rateLimits/read`，`6s/4 MiB`，`CREATE_NO_WINDOW`；Tier 2 回退 `~/.codex/sessions/` + Orca 会话目录） | 固定 `local`；`all` / `codex_plan` | Primary（5 小时）与 Secondary（每周）订阅剩余%与重置时间；不编造绝对额度 | `Wave R10C (01e9250 · D-52)` 恢复无头实时刷新 + Tier 3 诚实离线缓存/`"重置待确认"`/每账号 `"上次更新"`；绝不读 `~/.codex/auth.json` | ❌ |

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

| # | `agent_id` | 规范显示名 | 简称 | V2 默认启用 | 活跃探测主通道（`main`） | 子代理追踪（`main`） | 本机 Token 统计状态 | 设置页单次只读探测规则（`Implemented (main @ b3206df)`） |
| :-: | :--- | :--- | :--- | :-: | :--- | :--- | :--- | :--- |
| 1 | `claude_code` | Claude Code | Claude | ✅ | **Hook** + 只读 JSONL + 进程 | ✅ Hook + JSONL | `Implemented (main @ b3206df)` | `~/.claude/projects` 存在或 `inspect_claude_hooks()` |
| 2 | `codex` | Codex | Codex | ✅ | **只读 JSONL** + 进程 | ✅ JSONL + 通用 Hook | `Implemented (main @ b3206df)` | `~/.codex/sessions` 存在 |
| 3 | `antigravity` | Antigravity | Antigravity | ✅ | **Hook** + 只读 brain + 进程 | ✅ Hook + lineage | `Implemented (main @ b3206df)` | `~/.gemini/antigravity/brain` 存在或 `inspect_antigravity_hooks()` |
| 4 | `mimo_code` | MiMo Code | MiMo | ✅ | **只读 SQLite**（`mimocode.db`）+ 进程 | 仅进程兜底 | `Implemented (main @ b3206df)` | `mimocode.db` 存在 |
| 5 | `cursor` | Cursor | Cursor | ❌ | **进程探测**（IDE 宿主，CPU 12%） | ❌ | 经本地代理 | 活跃快照或 `shutil.which("cursor")` |
| 6 | `opencode` | OpenCode | OpenCode | ❌ | **只读 SQLite**（`opencode.db`）+ 进程 | 仅进程兜底 | `Implemented (main @ b3206df)` | `opencode.db` 存在 |
| 7 | `gemini_cli` | Gemini CLI | Gemini | ❌ | **进程探测** | 仅通用 Hook/进程 | 经本地代理 | 活跃快照、`shutil.which("gemini")` 或 `~/.gemini` |
| 8 | `hermes` | Hermes | Hermes | ✅ (V2) | **只读 SQLite**（`state.db`）+ 进程 | ✅ `parent_session_id` + `async_delegations` | `Implemented (main @ b3206df)` | `default_hermes_db_paths()` 任一文件存在 |
| 9 | `trae` | Trae | Trae | ✅ (V2) | **只读 SQLite**（`state_5.sqlite`）+ 进程 | ✅ `threads.parent_thread_id` | 经本地代理 | `default_trae_db_paths()` 任一文件存在 |
| 10 | `qoder` | Qoder | Qoder | ✅ (V2) | **只读 JSONL**（`logs/sessions`）+ 进程 | ❌ | 经本地代理 | `default_qoder_log_roots()` 任一目录存在 |
| 11 | `openclaw` | OpenClaw | OpenClaw | ✅ (V2) | **只读 JSONL**（`agents/*/sessions/*.jsonl`）+ 进程 | ❌ | `Implemented (main @ b3206df)` | `default_openclaw_roots()` 任一目录存在 |
| 12 | `windsurf` | Windsurf | Windsurf | ❌ | **进程探测**（IDE 宿主，CPU 12%） | ❌ | 经本地代理 | 活跃快照或 `shutil.which("windsurf")` |
| 13 | `kiro` | Kiro | Kiro | ❌ | **进程探测**（IDE 宿主，CPU 12%） | ❌ | 经本地代理 | 活跃快照或 `shutil.which("kiro-cli"/"kiro")` |
| 14 | `qwen_code` | Qwen Code | Qwen | ❌ | **进程探测** | ❌ | 经本地代理 | 活跃快照或 `shutil.which("qwen")` |

- **汇总口径**：2 个 Hook（支持设置页一键装卸）+ 4 个免 Hook 只读 SQLite + 3 个免 Hook 只读 JSONL + 5 个进程探测 = **14 个内置 Agent**；外加支持逗号/换行分隔的**自定义进程关键字**（`CustomAgentSpec`，单条 `<=40` 字符）与 **Orca 宿主会话识别**（工作区标签与托管目录自动发现，含 `HERMES_HOME` 与 `OPENCLAW_HOME`）。

#### 5.2.2 状态机、通知、Orca 跨引擎子代理树与设置页发现探测

- **5 阶段优先级状态机与 `waiting` 语义（`Implemented (main @ b3206df)`，经 `c0a0eae` 收紧防误报）**：
  - `agent/models.py` 维护独立 `waiting` 阶段，纳入 `ACTIVE_PHASES` 与 `visible_hud_sessions(include_idle=False)`；统一优先级锁定为 **`waiting_approval`(0) > `running`(1) > `completed`(2) > `waiting`(3) > `idle`(4)**，组聚合取 `min(parent, *children)`（父等待 + 子运行显示 `running`，父等待 + 子待审批显示 `waiting_approval`，瞬态 `completed` 高于独立静置 `waiting`）；托盘角标简化为 `waiting_approval` > `running` > `none`；**`waiting`（等待中）严禁与 `waiting_approval`（等待审批）混淆**。
  - **严格排除与静默红线**：`waiting` 严格排除出 `has_live_activity`、`PulseDriver`、`MeteredMonitor.live_boost`、托盘活跃角标及系统通知，且 `completed -> waiting` 单调转移（防回跳重复通知），守住空载低 CPU 与零额外打扰。
  - **`waiting` 合法触发源、休眠判定与防误报边界（`main @ c0a0eae`）**：
    1. **协同等待子代理（无 180s 截断）**：父会话存在活跃或宽限期子代理（`waiting_approval` / `running` / `waiting`）时随子代理生命周期无限保活（不受 `MAX_LOOKBACK_SECONDS = 180s` 限制），全部子代理结束后宽限 `30s` 自动退出；`agent/orca_watcher.py` 中即使 `orch is None`，只要存在 `active_child_creators` 仍保活父协调器为 `waiting("等待子任务")`，且 `updated_at` 优先取 `last_turn_at_ms or updated_at_ms`。
    2. **显式 Hook `waiting` 驻留**：仅当 Hook 显式上报 `phase == "waiting"` 时才受 `HOOK_STANDBY_WAITING_TTL_SECONDS`（`300s`）滑动窗口与 PID 存活约束；一旦 PID 死亡或收到 `SessionEnd` 即时删盘退出。
    3. **已彻底移除的三类误报「等待输入」路径（`1cc2e7e` / `D-18`）**：① 移除 `core/orca_discovery.py` 中 Orca 热租约 `live + settled → waiting("等待输入")` 推断；② 移除 `agent/detector.py` 中静默进程 `300s` 兜底 `waiting("等待输入")`；③ 移除 `agent/hooks.py` 与 `agent/monitor.py` 中存活 PID 的 `completed` 会话满 `12s` 自动降级为 `waiting("等待输入")`。
    4. **Orca 休眠判定与中性兜底文案**：`core/orca_sqlite.py::extract_lease_meta` 优先读取顶层 `rec["sleptAt"]`（兼容回退 `lease["sleptAt"]`），按 `sleptAt > reopenedAt` 精确判定休眠；`agent/grouping.py::session_status_text` 对通用 `waiting`（空详情或泛化空闲详情）回退中性文案 **「`等待中`」**，仅当上游显式传入 `detail == "等待输入"` 时才显示「`等待输入`」。
- **Orca `orchestration.db` 与跨引擎父子树（`Implemented (main @ b3206df)` · 守住 `700 LOC` 红线）**：
  - **纯 stdlib 只读模块 `core/orca_orchestration.py`**（守住 `core/orca_discovery.py` `<= 700 LOC` 红线）：强制 `?mode=ro` + `PRAGMA query_only=ON` + `is_unsafe_path()` 与双文件（`.db` + `-wal`）`mtime/size` 缓存，只读接入 `%APPDATA%\orca\orchestration.db` 的 `dispatch_contexts` / `worker_dispatches` / `worker_presence` / `worker_dock_delegations` / `bot_requests`；**严禁读取 `body`/`progress_note`/`spec`/`prompt`/`message` 等任何正文列**。
  - **`core/orca_discovery.py` 兼容性与发现增强**：动态探测表列兼容缺失的 `adopted_native_id`、读取 `journal_items`（`subagent_row` / `subagent_group_key` / `producer_parent_ref`）与 `journal_item_subagent_names` 元数据、补 `GEMINI_HOME`、修复 `agy-sessions` 顶层目录 `mtime` 缓存漏更及候选 `[:64]` 截断、升级双文件 WAL `mtime/size` 缓存。
  - **`agent/orca_fusion.py`**：赋予 `orchestration.db` 最高归属优先级（**覆盖 `has_explicit_user=True` 切断逻辑**），支持跨 `agent_id` 按 `parent_orca_session_id` 挂载父子树（例如 Antigravity 主协调器下挂载 Codex / Claude Code / Hermes 子 Worker）并对 `session_log` 就地提升去重合一。
- **6 类信号源融合**：`hook`、`state_file`、`session_log`、`orca_session`、`process_active`、`process`，支持 Hook 子代理提升与日志去重；进程扫描严格按 `enabled_agents` 裁剪。
- **任务通知与冷却**：独立开关「Agent 完成任务（默认开）」「子代理完成（默认关）」「等待审批（默认开）」，同类通知冷却 `5–600s`（默认 `30s`）。
- **设置页发现探测与来源微标（`Implemented (main @ b3206df)`）**：
  - 纯只读单次探测模块 `core/agent_discovery_probe.py`（严禁导入 `agent/`，Hook 检测结果由设置页经 `extra_detected_ids` 传入，全部路径走 `is_unsafe_path()`）；**仅在打开/构建设置页时执行，严禁接入后台主循环**（已随 `Perf Batch 2` 移至后台线程异步回填并加 `60s` 会话缓存）。
  - 双端「监控的 Agent」2×7 网格呈现 `[6px 绿/灰发现状态点] + [16px 品牌图标 + Checkbox] + [右对齐来源微标胶囊 Hook/SQLite/JSONL/进程]`，并在 Hook 区下方附免 Hook 说明文案。

#### 5.2.3 可测验收标准

- [ ] `waiting_approval` 会话始终排在灵动岛首行并触发审批提醒；关闭某 Agent 后进程探测不再匹配其进程。
- [ ] Hermes（`state.db`）与 Trae（`state_5.sqlite`）均能以纯只读方式识别主/子代理树且不锁写数据库。
- [ ] `core/agent_discovery_probe.py` 零导入 `agent/`、通过 `test_core_never_imports_agent`，双端 2×7 网格无截断（macOS 列宽严格 `<= 216pt`）。
- [ ] Orca 派发的 `structworker_*` 与跨引擎子代理（如 Antigravity 派发 Codex/Claude/Hermes）均正确挂载于父主树下并展示各自引擎品牌图标，界面不直接暴露 `structworker_*` 等原始内部句柄，且与 `session_log` 无双重重复条。
- [ ] 主 Agent 进入合法 `waiting`（等待子任务或显式 Hook `waiting`）后在灵动岛、悬浮卡与主弹窗稳态可见不消失，视觉与文案均与 `waiting_approval` 严格区隔（零通知、零托盘告警角标、零脉动），通用等待回退中性「等待中」。
- [ ] 防误报与防僵尸退出闭环生效：Orca 热租约 `live + settled`、静默 CLI 进程及存活 PID 的 `completed` Hook（超 12s）均**严禁**伪造「等待输入」；顶层 `sleptAt > reopenedAt` 立即判休眠；子代理全部结束后宽限 `30s` 退出；显式 Hook `waiting` 在 PID 退出即时删盘或超 `300s` 自动退出。
- [ ] 窗口空间充足时主弹窗、灵动岛与悬浮卡均按视口自适应展示全部活跃与等待 Agent，不再出现无视窗口尺寸的 `[:6]` 或 `max_visible=2` 硬截断。

---

### 5.3 按量 API、本机代理与 Token/费用统计（Metered & Token Stats）

#### 5.3.1 5 类按量服务商（`Implemented (main @ b3206df)`）

| Provider ID | 显示名 | 认证与凭据复用 | 官方余额 | 官方日账单 | 积分/赠金 | 默认上游地址 |
| :--- | :--- | :--- | :-: | :-: | :-: | :--- |
| `volcengine_metered` | 火山方舟 · 按量 | AK/SK（可复用套餐凭据） | ✅ | ✅（T+1） | ✅ | `https://ark.cn-beijing.volces.com/api/v3`（Anthropic：`/api/compatible`） |
| `bailian_metered` | 阿里云百炼 · 按量 | AK/SK（`AliyunBSSReadOnlyAccess`，可复用套餐凭据） | ✅ | ✅ | ✅ | `https://dashscope.aliyuncs.com/compatible-mode/v1`（Anthropic：`/apps/anthropic`） |
| `deepseek` | DeepSeek 官方 | API Key（`sk-…`） | ✅ | ❌ | ✅ | `https://api.deepseek.com`（Anthropic：`/anthropic`） |
| `xiaomi_mimo` | 小米 MiMo 官方 | 按量 API Key（`sk-…`，非 `tp-…`） | ✅ | ✅ | ✅ | `https://api.xiaomimimo.com/v1`（Anthropic：`/anthropic`） |
| `openai_compatible` | 通用 OpenAI / Anthropic 兼容 | 可选 API Key + 自定义 HTTPS Base URL | ❌ | ❌ | ✅ | 用户配置（默认 USD） |

- **SSRF 防护**：所有上游地址经 `validate_upstream_url` + `validate_resolved_host` 校验——强制 `https://`、拒绝 userinfo/query/fragment、阻断 loopback/私网/链路本地/保留 IP 与 DNS rebinding（显式企业代理 `HTTPS_PROXY`/`ALL_PROXY` 环境变量可按设置透传）。

#### 5.3.2 本机被动只读日志源（`Implemented (main @ b3206df)`，7 源）

| # | 账号标识（`LOCAL_LOG_ACCOUNT_IDS`） | 日志源名称 | 扫描路径与读取方式 | 状态 | 去重与防双算要点 |
| :-: | :--- | :--- | :--- | :--- | :--- |
| 1 | `local_claude_log` | Claude Code | `$CLAUDE_CONFIG_DIR/projects/**/*.jsonl`（JSONL 增量尾读） | `Implemented (main @ b3206df)` | 按 `request_id` 与时间/模型窗口与代理去重 |
| 2 | `local_codex_log` | Codex | `$CODEX_HOME/sessions/**/*.jsonl`（JSONL 增量尾读） | `Implemented (main @ b3206df)` | 同上 |
| 3 | `local_antigravity_log` | Antigravity | `~/.gemini/antigravity/brain`（仅解析 `PLANNER_RESPONSE` 计数） | `Implemented (main @ b3206df)` | 同上；零正文读取 |
| 4 | `local_mimocode_log` | MiMo Code | `mimocode.db`（只读 SQLite） | `Implemented (main @ b3206df)` | mtime/`-wal` 签名跳过 + 游标节流 |
| 5 | `local_opencode_log` | OpenCode | `opencode.db`（只读 SQLite） | `Implemented (main @ b3206df)` | 同上 |
| 6 | `local_hermes_log` | Hermes（副标 `state.db`） | `metered/hermes_sqlite_reader.py`（`217 LOC`），主源 `session_model_usage`（复合 PK `(session_id, model, billing_provider, billing_base_url, billing_mode, task)` 高水位 delta 游标，回退重置基线防负，冷启动按留存天数过滤，缺表回退 `sessions`） | `Implemented (main @ b3206df)` | **严禁读 `messages.token_count`（实测全 NULL）或消息正文**；设 `reasoning_included_in_output=True`；`urlparse(billing_base_url)` 命中本机代理端口时跳过该行防双算；`open_sqlite_readonly` + `is_unsafe_path()` |
| 7 | `local_openclaw_log` | OpenClaw（副标 `sessions/*.jsonl`） | `default_openclaw_roots()` + Orca 发现的 `OPENCLAW_HOME` 下 `agents/<id>/sessions/*.jsonl` | `Implemented (main @ b3206df)` | **硬过滤跳过 `*.trajectory.jsonl`**（防 2× 重复计数）；仅解析 `type=="message"` 且 `role=="assistant"` 的 `usage`；映射 `message.responseId -> request_id` 走 1:1 代理去重；费用统一走 `estimate_cost()`（不直接信任日志 `usage.cost`） |

- **7 源单一声明表（`Implemented (main @ b3206df)`）**：`metered/log_sources.py`（`108 LOC`）统一驱动 `token_sources.py`、`state_builder.py` 及双端设置页 2×4 平铺网格（分割线下方放独立 Orca 开关，底部放单条代理去重提示）。

#### 5.3.3 本地计量代理、双轨对账、定价、告警与留存

- **本地 HTTP 代理（`metered/proxy.py`）**：默认**关闭**，严格绑定 `127.0.0.1`，默认端口 `18765`（可配 `1024–65535`）；路由 `/p/<account_id>/v1` 与 `/p/<account_id>/anthropic`；支持 `inject_stream_usage=True` 自动注入流式 usage、`X-TPM-Proxy-Token` 鉴权、可选密钥注入或透传；最大请求体 `32MB`、客户端超时 `60s`、事件队列 `4096`（溢出写入 `events.log` `10MB` 轮转并在下次启动回放）；**端口冲突时不崩溃、不自动换端口**，写 `MeteredViewState.proxy_error` 并在概览/历史页与按量设置页顶部横幅告警（出错时自动展开代理参数区，`Implemented (main @ b3206df)`）；**套餐域名黑名单（`Wave R8-0`）**：`metered/proxy/router.rs:251,293,305` 调用 `hookup::matrix::is_plan_endpoint_for_proxy_blacklist` 硬拒将 Coding / Agent / Token Plan 官方域名/路径作为按量代理上游路由或转发。
- **双轨对账（`metered/reconciler.py`）**：Track A（官方余额与日账单）与 Track B（本地代理 + 本机只读日志）按 `request_id` 与时间窗口去重；同日存在官方日账单时自动以官方实付覆盖估算（桶状态：`official` / `reconciled` / `estimated`）；国内厂商统一按 `UTC+8` 账单日切分；`LOCAL_LOG_ACCOUNT_IDS` 与真实付费账本严格分离。
- **费用估算与 FX（`metered/pricing.py`）**：内置 **68 条**模型参考单价（DeepSeek 4、MiMo 3、火山 8、百炼 11、通用国产/开源 11、Claude 12、OpenAI 12、Gemini 7），支持 `metered_pricing.json` 用户自定义覆盖；内置 DeepSeek UTC 峰谷 5 折与缓存节省额计算；未命中规则返回 `estimated_cost=None`；可选手动参考汇率（`FxConversionConfig`）跨币种汇总，强制前置 `≈` 标记。
- **按量告警与留存**：支持 6 类告警（余额低于阈值、日预算 80%/100%、月预算 80%/100%、10 分钟消费突增带 30 分钟冷却）；明细留存 `METERED_RETENTION_DAYS = 90` 天，单月事件文件上限 `50,000` 条；套餐历史 `HISTORY_MAX_AGE_DAYS = 90` 天，单文件上限 `10,000` 行，数值无变化 `15` 分钟去重。
- **Token Stats 与导出（`D-28`，`Implemented (main @ b3206df)`）**：UI 统一收敛为 **3 类核心构成（`输入` / `输出` / `缓存读`）**，推理 Token 以**输出行内 sub-note** 呈现；采用 `draw_three_segment_bar`、3 等宽分栏与 `fold_three_dims` 总量守恒（对齐 `history_metered.rs:195-232` 与冻结 Python `metered/chart.py:243`），合并重复图例，UI **严格仅展示三类维度，绝不渲染旧版第四维 `cache_write_tokens` 字段**。经只读实测：现网 `ledger.sqlite3`（`0 / 44,634` 行）与本地 JSONL（`0 / 28,733` 行）中 `cache_write_tokens > 0` 均为 **0**；底层 DB、JSONL、计费引擎与 `184/184` Oracle `0 diff` **100% 无损保留** `cache_write_tokens`。支持 5 档时间（`本次会话` 可重置 / `今日` / `7 天` / `30 天` / `90 天`，按事件级时间戳真实过滤并扣减 `session_baseline`）、来源筛选（**11 类**，`TOKEN_SOURCES` 精确映射 `ledger.sqlite3` 原始 `source` 字段）、按模型筛选与 5 种排序；折线趋势 `buckets` 与 `delta_tokens` 由真实账本汇总填充；`req_cost` 严格按当前筛选时间窗与来源范围计算；FX 汇率换算统一走 `usd_to_cny_rate` 并强制前置 `≈` 标记；导出 CSV（UTF-8-SIG + `sanitize_csv_cell` 防公式注入）、导出 JSON 与复制摘要均给出**可见成功/失败 Toast 反馈**（剪贴板失败绝不静默伪报成功，`重置会话` 与 `返回全部` 相互独立）。
- **品牌图标、命名、零下划线与全端图标覆盖（`Gate #9` & `Gate G3`，`Implemented (main @ b3206df)`）**：
  - **单一真源与 `AR-M1` 收口**：`tpm-core::presentation::brand` 为 Rust 侧唯一品牌与模型展示真源（`AR-M1` `format_model_display_name` 已经 `pub use` 去重合并）；`tpm-core::presentation::labels.rs` 为零下划线文案单一真源（统一清理 7 处 Settings `_` 泄漏、`apply_hookup.rs` / `settings/apply.rs`、中文子代理角色 `探索`/`执行`/`调研`/`规划`/`子代理` 与地域名 `本机`/`北京`/`新加坡`/`阿姆斯特丹`）；统一规范名称（`阿里云百炼`、`小米 MiMo`、`OpenAI 兼容`、`Antigravity`、`Codex`、`Hermes`、`OpenClaw`）；`openai_compatible` / `openai_compat` 映射为 `None`（保留通用地球图标，严禁误标 `openai`）。
  - **Gate `#9` 展示文本硬门禁**：`gate9_display_text_tests.rs` 锁定闭白名单（含 `ALLOWED_EDIT_PLACEHOLDERS = &["[EDIT]"]` 与活跃/待子代理父 Orca Bot 英文 **`"Bot"`** 徽标，见 `D-35`），对全 **`123`** 个 `ui-snapshot` 场景（`12` 个 `ui_snapshot_scenes*.rs` 文件：R9 `91` → R10A `104` [+13] → R10B `112` [+8] → R10C `115` [+3] → R10D `118` [+3] → R10E-1 `123` [+5] → R10E-2 `123` [`0 diff`]；经 `gate9_display_text_tests.rs`、`gate_r6_hierarchy_tests.rs`、`gate_r9_sidebar_tests.rs` 与 `gate_r10*_tests.rs` 覆盖）强制断言 **`0 _` / `0 OpenAI Compatible` / `0 cn-beijing` / `0 k tok` / `0 Tokens`** 全绿。
  - **Gate `G3` 全端品牌/模型图标覆盖**：补齐 8 个日志/Orca 复选框、Model Share 与 Sparkline 图例、Token/History/Settings 选择器与行、桌面卡 Bar 顶栏（`14dp`）、HoverPreview Agent 行（`12dp`）与展开态灵动岛 Top-3 模型图标；移除 `page_agents_widgets.rs` 冗余圆点；`openclaw` 暗底微底托提至 **`35%`**（`brand_icons_scale.rs:298,308`，填充 `alpha=89` / 描边 `alpha=72`，对比度 **`3.106:1 >= 3.0:1`**）；全量 **`42`** 枚 PNG 资产（新增 7 枚暗色变体与 `zcode`/`zcode_dark`，不含已不存在的 `cline.png`），统一经 `BrandIconPool` + `downsample_box_premul` 预乘缩放缓存与单一暗底衬底逻辑渲染。
  - **历史过滤与配置往返**：History 支持 `"5h"` / `"7d"` 窗口过滤与 `parse_timestamp_sort_key` 时间戳排序；全部核心 JSON 配置（含 Wave R4-C3 后已纳入 `QA-L1` 的 `hookup_prefs.json`）通过无损往返验证。

#### 5.3.4 可测验收标准

- [ ] 同一请求既经本机代理又落本机日志时，按 `request_id` / `responseId` / `billing_base_url` 严格去重，Token 与费用不双算。
- [ ] 同日官方账单到达后自动覆盖本地估算，且未匹配单价的模型诚实显示无估算价而非 `0` 或编造价。
- [ ] 本地代理端口被占用时界面出现明确告警且主进程保持稳定，绝不静默漂移端口。
- [ ] Hermes 复合 PK 游标回退不产负数、不触碰 `messages` 表；OpenClaw `*.trajectory.jsonl` 被 100% 跳过。

---

### 5.4 多 CLI 套餐/模型一键切源配置（CLI Hookup）

#### 5.4.1 Claude Code 与 Codex CLI 切源实现（`Implemented (main @ b3206df)`）

| 维度 | Claude Code（`core/claude_code.py`） | Codex CLI（`core/codex_cli.py`） |
| :--- | :--- | :--- |
| **支持预设源** | 火山方舟（Agent/Coding Plan）、阿里云百炼（Token Plan）、小米 MiMo（Token Plan）、本地代理 `/p/<id>/anthropic` | 火山方舟（Agent/Coding Plan）、阿里云百炼（Token/Coding Plan）、小米 MiMo（Token Plan）、本地代理 `/p/<id>/v1` |
| **目标文件** | `$CLAUDE_CONFIG_DIR/settings.json`（默认 `~/.claude/settings.json`）+ `~/.claude.json`（`hasCompletedOnboarding: true`） | `$CODEX_HOME/config.toml`（默认 `~/.codex/config.toml`）；非密选择落 `codex.json` |
| **核心写键** | `env.ANTHROPIC_BASE_URL`/`ANTHROPIC_AUTH_TOKEN`/`ANTHROPIC_MODEL`、顶层 `model`、删 `ANTHROPIC_API_KEY`、别名档位更新/其余空填、可选 `CLAUDE_CODE_SUBAGENT_MODEL` 与 `CLAUDE_CODE_AUTO_MODE_MODEL` | `model_provider`、`model`、可选 `model_reasoning_effort`（`low`/`medium`/`high`）、`[model_providers.<id>]`（`name`/`base_url`/`wire_api`: `responses`\|`chat`、`requires_openai_auth`、`experimental_bearer_token` 或 `env_key`） |
| **备份与安全** | 逐项确认弹窗、外部文件锁、防符号链接、时间戳 `.bak.*`（最多留 **5 份**，`BACKUP_KEEP_COUNT = 5`）并收紧 `0600`（含历史备份）；JSONC 解析，坏文件直接中止 | 同左，写入前经 `tomllib.loads` 校验；保留用户注释及 `notify` / `[mcp_servers.*]` 无关段落；**绝不读取或修改 `~/.codex/auth.json`** |
| **一键恢复默认** | **支持（`claude_restore.rs` 3-way 托管还原 + `.bak.<ts>` 回滚，严格保留 `hooks` / `permissions` / `mcpServers` 与无关 `env` 键）** | **支持**（一键恢复 OpenAI 默认，不碰 `auth.json`） |

#### 5.4.2 统一声明式 4-CLI 切源实现（Hermes / OpenClaw，已合入 `Implemented (main @ b3206df)`）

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

#### 5.4.3 双向套餐 / 本地代理直连 Agent 接入与现网断点修复（`Implemented (main @ b3206df)`）

- **纯逻辑桥接与双端来源条**：已落地纯推导模块 `core/hookup_presets.py`（零循环依赖、零 `core -> metered/agent` 逆向导入，抽干 14 处重复逻辑——4 处 `_PLAN_PRESETS`、4 处火山 `plan_type` 推导与 6 处本地代理回填）及双端共享组件 `ui_tk/hookup_source_bar.py`、`macos/hookup_source_bar.py`。
- **范围边界锁定**：来源列表严格锁定为「**3 云端可接入套餐**（火山方舟 / 阿里云百炼 / 小米 MiMo，单账号多套餐展开为独立预设；**严格排除 `antigravity` / `codex`**）+ **全量已启用按量代理账号**」；不扩展 `HOOKUP_PROVIDERS` 做 DeepSeek / MiMo `sk-` 无代理直连，Codex 面板复用 `core/hookup_presets.py` 去重并保持独立不强行合并进 `GenericHookupPanel`。
- **入口 A（正向推送）**：在多套餐概览卡片（`ui_tk/popup_plans_overview.py`、`macos/details_plans.py`）、单卡详情与账号设置页（非新建且 `supports_claude_hookup=True`）展示轻量下拉按钮「接入 Agent ▾」（账号页标「应用到 CLI ▾」），Antigravity / Codex 严格隐藏；点击弹出带 `14px` 品牌图标的 4-CLI 选择菜单（`Claude Code` / `Codex` / `Hermes` / `OpenClaw`），选中后一步直达 `claude` 页签锁定目标 CLI 并带入服务商、地域、套餐端点与协议模式。
- **入口 B（反向拉取 · 双行紧凑头部）**：适配 Win `600px` / macOS `500pt`，顶部收口为两行等宽对齐结构：
  1. 第 1 行（目标行）：左对齐标签「目标 CLI」（Win `~108px` / macOS `~104pt`）+ 带 `16px` 品牌图标 4-CLI 下拉（保持 `0=claude, 1=codex, 2=hermes, 3=openclaw` 索引兼容）+ 右侧状态胶囊（`已切源` / `原生默认` / `未检测到`）。
  2. 第 2 行（来源行，`hookup_source_bar.py`）：等宽标签「配置来源」+ 统一下拉（`手动配置` / 已记录套餐列表 / 本地计量代理）；既无可用套餐且代理未启用时自动隐藏第 2 行。
- **凭据安全红线与多账号隔离**：
  - **多账号推理 Key 独立槽位**：`core/credential_vault.py` 与 `core/storage.py` 扩展 `load_inference_key` / `save_inference_key` 支持 `plan_inference:{account_id}` 独立槽位，读取兼容只读回退旧 `{provider}_inference_api_key` 单槽，防同厂多账号串号且 100% 向后兼容。
  - **火山方舟 / 阿里云百炼**：控制面 AK/SK 与推理 API Key 严格独立绝不可自动转换复用；选中套餐来源后在来源行下显示内联提示「监控 AK/SK 与推理 Key 独立，请确认下方 API Key」并聚焦输入框。
  - **小米 MiMo**：监控凭据本身即 `tp-…` / `ttp-…` Token Plan Key，仅当 `base_url` 严格匹配官方域名（`https://token-plan-{region}.xiaomimimo.com/...`）时提供显式复选框「复用已保存的 Token Plan 监控 Key（`tp-…`，仅限官方域名）」——**受限内存态候选、关窗 `clear_secrets()` 清零、零明文回显至输入框或落盘草稿、改自定义域名自动取消勾选、严禁混用按量 `sk-` Key**，写入前逐项确认弹窗显式标明复用来源账号别名与官方域名。
  - **本地计量代理**：推导本机代理 URL 与运行时临时 `proxy_token`（保持内存临时态，绝不入钥匙串或覆盖服务商密钥）。
- **已修补的 3 处现网接入缺陷（`ad4c835`）**：
  1. 双端 Codex `fill_codex_metered_proxy` 补齐 `HOOKUP_TO_METERED_PROVIDER` 映射，并修复 `macos/codex_settings.py` 误读 `proxy.allow_unauthenticated_passthrough` 与 `_stored_codex_key` 笔误；
  2. 火山方舟 `Hermes`/`OpenClaw` 补传 `plan_type` 及阿里云百炼全 4-CLI 读取 `plan_type`（Coding Plan 自动填 Coding 端点并切 Codex `wire_api="chat"`）；
  3. 全 4-CLI 统一从 `settings.effective_accounts()` 读取多账号 `PlanAccountConfig.region`（不再仅读遗留 `settings.region`）。

#### 5.4.4 Wave R8-0 / R8-1 / R8-1b / R8-2：多模型 Plan 在线模型目录、合规防误扣、5-CLI 批量同步与回滚闭环（`Implemented (main @ b3206df)`）

- **3 服务商 × 4-CLI 路由闭环**：`tpm-core::hookup::{matrix,matrix_table}.rs` 单一路由真源覆盖火山方舟 / 阿里云百炼 / 小米 MiMo × `Claude Code` / `Codex` / `Hermes` / `OpenClaw`（`184/184` Oracle `0 diff`）；动态 `plan_scope` 推导与端点联动、**`B-04`** OpenClaw `agent_id` 全链路透传、**`B-10`** Windows Hermes 统一解析 `%LOCALAPPDATA%\hermes\config.yaml`、Codex `tpm-*` 托管 ID 与 `wire_api` 对齐、探测徽章 `"TPM 已接管"` 修复、Vault 独立槽位 `plan_inference:{account_id}` 接线，以及 `SettingsEffect` 脱敏 `Debug` 实现。
- **在线模型目录与 24h 软过期缓存（`hookup/catalog*.rs`）**：仅支持**用户手动刷新**（零隐式后台出站请求）；复用 `models.json`（`catalog_cache.rs`）24h 软过期缓存；纯中文 **3 态来源徽标**（`实时查询` / `已缓存` / `内置目录回退`）；默认折叠混合全量目录并附风险横幅；倍率仅展示云端真实返回值（绝不编造）；MiMo 3 官网主机只读查询 Vault `tp-`（不自动复用写回配置）；HTTP 超时钳制 `connect 5s / read 6s / 总 15s`（`catalog.rs:38-39`）；复用主窗 `0x3044` 定时器实现下拉 `160ms`/`120ms` 与 `220ms` 翠绿脉冲及 9 点请求失效守卫（`hookup_anim.rs`）。
- **防误扣与合规硬阻断（`D-38`–`D-40`）**：① `metered/proxy/router.rs:251,293,305` 黑名单硬拒代理转发 Plan 域名；② `validate_plan_base_url` + `/api/v3` 按量端点硬拦截；③ 外部文件写入强制 `expected_version` SHA-256 CAS TOCTOU 校验；④ Claude Hook 装卸补齐外部锁、备份、防符号链接、JSONC 与空 `api_key` 检查；⑤ 超套餐白名单自定义模型显示琥珀告警并要求二次勾选；⑥ 内联脱敏 Diff 确认卡（`page_hookup_confirm.rs`，零原生 `EDIT` 穿孔）强制展示 **3 项合规披露**；⑦ `.bak.<ts>` 回滚与 Claude Code **3-way 托管还原**（`claude_restore.rs`）；⑧ 闭源 IDE 只读复制引导（`page_hookup_ide.rs`：Cursor / Windsurf / Trae / Qoder，绝不修改私有配置或自建代理）。
- **`Wave R8-2` Option A 交付项（`Implemented (main @ b3206df)`）**：
  - **`OpenCode` 第 5 CLI 写入器**：`tpm-core/src/hookup/opencode_cli.rs`（`518 LOC`，零 `std::env::var`）按 `OPENCODE_CONFIG > XDG_CONFIG_HOME > %USERPROFILE%\.config\opencode` 优先级解析 `.json`/`.jsonc` 配置，JSONC 非破坏性合并保留未托管 `provider.*` 与顶层键，绝不触碰 `auth.json`/`opencode.db`，5 份备份轮转，仅清理 `tpm-*` 托管项精准还原；`targets.rs`（`162 LOC`）声明 `HOOKUP_TARGET_ORDER = &["claude", "codex", "hermes", "openclaw", "opencode"]` 与连续 **`7×5` 矩阵**。
  - **5-CLI 固定锁序批量同步与零密钥撤销**：`batch.rs`（`287 LOC`）与 `batch_exec.rs`（`333 LOC`）严格按 `claude -> codex -> hermes -> openclaw -> opencode` 固定锁序加锁、强制 `expected_version` TOCTOU 校验并支持严格全量逆序回滚；`batch_rollback.rs`（`214 LOC`）执行只读全量预检摘要核对（统一 `err.to_user_zh()`）并维护无密钥内存态 `BatchRollbackJournal`（写前快照采集、失败逆序回滚、含 Claude Code 在内的整批撤销）。
  - **批量同步 UI 与 3 态诚实横幅**：常规滚动流「**批量同步多端**」卡片（`page_hookup_batch.rs`）、内联批量确认滚槽（`page_hookup_confirm_batch.rs`：`148dp` 高 + `5dp` 滚动条 + Slot 2 零截断）、3 态诚实结果横幅（`page_hookup_batch_banner.rs` `273 LOC`：全部成功翡翠绿带撤销按钮 / 琥珀色已自动回滚带 `[重新预览]` 且**不**提供撤销按钮 / 红色错误不吞错反馈）。
  - **统一 `HookupEnv`、视觉打磨与门禁**：`hookup_paths.rs`（`174 LOC`）统一 5-CLI 环境变量覆盖解析（12 处接线，`home_override.is_some()` 严格返回 `HookupEnv::empty()`）；`components.rs:343` 复选框选中边框采用 `16.0dp palette.accent`（Dark `4.99:1` / Light `4.02:1`）；消化 `R8-1` 非阻塞打磨 **`P2-1`**（默认代理/主代理文案）、**`P3-1` Option A**（纯中文「改为」/「指向」，`static_hygiene_tests.rs 0 diff`）、**`P3-2`**（`set_reduce_motion` 镜像 + `0x3044` 定时器复用）；落地 **`R3-L2`** 转义字符字面量词法守卫测试（`tests/test_architecture.py:995`）；R8-2 当期新增 8 个 ClearType 快照场景（`ui_snapshot_scenes_r8_2.rs`，当期总计 `81` 场景，现已随 Wave R9–R10E 扩至 **`123`** 场景）。
- **`Wave R10B`（`3242ae8` · `D-48`/`D-49`/`D-51`）交付项（`Implemented (main @ b3206df)`）**：
  - **Plan-First 三区 9-CLI 多选扩容（`D-48`）**：废除水平 N-CLI `SegmentedBar`，重构 `MainTab::Hookup` 为「源套餐/统一默认模型 → 2 列多选 Agent 网格（默认折叠单端微调）→ 统一 `预览并一键接入 (N)`」；**`FR-COMP-08` `4/4` 官方实证核实**新增 **`Kimi Code`**（`%USERPROFILE%\.kimi-code\config.toml`）、**`ZCode`**（`v4.0.0` `%USERPROFILE%\.zcode\v2\provider_config.json`，严格 JSON `schemaVersion 1`）、**`MiniMax Code`**（`%USERPROFILE%\.minimax\config.yaml`）、**`Qwen Code`**（`%USERPROFILE%\.qwen\settings.json`），开放配置目标达 **`9` CLI**；`hookup/matrix_table.rs` 声明式压缩至 **`207 LOC`**；`hookup_prefs.json` 持久化勾选子集；修复 `apply_hookup_batch_undo` 陈旧草稿静默覆盖统一模型缺陷（`PICT 48/48` 全绿）。
  - **`ZCode` 运行态进程硬拦截（`D-49`）**：复用 `tpm-core/src/agent/` 进程探测识别 `ZCode.exe` / `ZCode Preview.exe` / `zcode.exe` 及 `node`/`bun` ZCode CLI，存活时写前硬拦截 `provider_config.json`（`0` 字节写盘，规避 `1s` 轮询与 `.lock` 覆写），显示纯中文内联警示与「重新检测」。
  - **全链路 `WinVaultKeyring` 持久化与零回填密码遮罩（`D-51`）**：新增 `vault/slots_hookup.rs`（`599 LOC`，`plan_inference:{safe_id}:{scope_slug}` / `hookup_manual:{provider}` / `hookup_manual:custom:{origin_sha256_16}` 隔离与级联清理，严守 `D-HM-3` 与 `D-38`）与 `settings/vault_status.rs`（`464 LOC`）；`hookup_save_inference_key` 默认翻转 `true`；4 敏感 `EDIT` 保持 `ES_PASSWORD` 零回填已保存明文，翠绿「已保存」徽标 +「留空保持不变」+ 二次确认「清除密钥」，`"显示"/"隐藏"` 仅非空草稿可用并在提交/切换/隐藏窗口时强制重锁，`EditFieldSpec` / `Credentials` 脱敏 `Debug`（按量 AK/SK 补框 `M-MET-AKSK` 显式延后）。
- **仍保留延后边界**：智谱 GLM 与 MiniMax Coding/Token Plan 配额监控按 `FR-COMP-08` / `A-07`（严禁编造官方白名单）诚实标为 **`Planned / Backlog ([待确认])`**（排在 `P3 Wave R11` 之后）。

#### 5.4.5 可测验收标准

- [ ] 任何外部配置写入前必先弹出逐条变更清单（显示解析后绝对路径与明文风险），取消则零磁盘写入。
- [ ] Codex 写入与恢复全过程对 `~/.codex/auth.json` 的读取/修改次数均为 0。
- [ ] Hermes 写入不依赖 PyYAML 且零修改 `.env`；OpenClaw 写入保持 `models.mode="merge"` 且 OAuth profile 字节级无损。
- [ ] 火山/百炼套餐直连不将 AK/SK 填入推理 Key；小米 MiMo 切换非官方域名后自动取消监控 Key 复用勾选；Antigravity / Codex 套餐卡不出现「接入 Agent ▾」按钮；4-CLI 正确带入多账号 `region` 与活跃 `plan_type`。
- [ ] Plan 路由硬拒 `/api/v3` 按量端点，`metered/proxy/router.rs` 硬拒 Plan 域名黑名单；目录刷新零隐式请求且正确呈现 `实时查询 / 已缓存 / 内置目录回退` 3 态徽标；白名单外自定义模型触发琥珀告警与二次勾选；Claude Code 3-way 还原严格保留 `hooks` / `permissions` / `mcpServers`。
- [ ] `Wave R8-2` 5-CLI 批量同步严格按 `claude -> codex -> hermes -> openclaw -> opencode` 固定锁序加锁、部分失败执行全量逆序回滚并呈现琥珀色自动回滚 + `[重新预览]`（无撤销按钮）横幅；`OpenCode` 仅清理 `tpm-*` 托管项且绝不碰 `auth.json`/`opencode.db`；`BatchRollbackJournal` 撤销前置只读全量摘要预检；`HookupEnv` 在 `home_override` 时返回 `empty()`。

---

### 5.5 桌面常驻载体、设置中心与运维诊断（`Implemented (main @ b3206df)`）

- **托盘 / 菜单栏与偏好联动（`REQ-01`、`REQ-07`、`REQ-10`、`REQ-15`，Gate #1）**：
  - **托盘所有者与回调（`REQ-01`）**：Rust `tpm-win`（`tray_ctrl.rs` / `win32_sys/tray_sys.rs` / `win32_sys/tray_extra.rs`）使用独立隐藏顶层 `0×0` `WS_POPUP` 所有者 HWND（非 `HWND_MESSAGE`），`TRAY_UID = 0`、禁用 `NIF_GUID`、`NIM_SETVERSION(NOTIFYICON_VERSION_4)`、精确 `size×size` `CreateDIBSection` + 成对 `DeleteObject`、`[1, 2, 5, 15]s` 最多 4 次重试与限频日志（清零 `let _ =` 吞错），提供 `--no-tray` / `TPM_NO_TRAY=1` 开关，绝不篡改注册表 `IsPromoted`；图标由共享 `render/app_icon.rs`（`230 LOC`，`D-46` 柔棱曜石升级）+ `small_icon_size_px_for_tray`（按所在屏 DPI 查询 `SM_CXSMICON`，零静态 `shcore`）绘制 **Obsidian Gauge 单枚 6 点钟状态点**（`Error > Warning/WaitingApproval > Active > Ok > Muted`），且 `win32_sys/window_class.rs` 分别加载独立 `HICONSM != HICON`。
  - **悬停预览（`REQ-10` / `LOW-3`）**：严格限定仅由托盘悬停 `350ms` 触发（悬浮卡本体悬停不触发）。
  - **悬浮卡显隐与多屏钳位（`REQ-07`、`REQ-15`）**：单一 `widget.visible` 字段（标签 `显示桌面悬浮卡`）与托盘菜单双向同步；启动、显示、`WM_DISPLAYCHANGE` 与唤醒时自动按目标显示器工作区钳位，设 `WS_EX_TOPMOST`，先显示再绘制避免隐藏窗口 `BitBlt` 丢帧；`MainWindow` 启动同步执行工作区钳位。
  - **聚合规则**：严重度优先级 `error > warning > ok > unconfigured`（忽略未配置项，除非全未配置）；悬停摘要多套餐最多展示前 4 个最低窗口，超出折叠为「…另 N 个套餐」。
- **Wave R5–R7 Agent/Orca 5 层静默 Bot 防御、灵动岛存活与活跃 Bot 标识（`D-24`、`D-27`、`D-34`–`D-36`，`Implemented (main @ b3206df)`）**：
  - 完整对齐 Frozen Oracle `00af3ac`/`c0a0eae`：只读读取 `agent-state/*.json` Hooks、`ProcessActivityTracker`/`activity_fsm`（`8.0s / 2.5s / 3.0s`）、持久化 `prev_snapshot`、`OrcaSessionIndex`（`folder:` + `embedded_subagent_parents`）、`load_profile_workspace_maps` 与 `enabled_agents` 裁剪。
  - **5 层 Orca 静默 Bot 防御（`D-27`）**：① `orca_profile.rs` 识别 `bot_folder_ws_ids`；② `OrcaSessionInfo` 增补 `is_bot` / `is_background` / `lease_last_renewed_at_ms`（`tpm-ffi` ABI **`0 diff`**）；③ `effective_activity_ms(info)` 将真实活跃时间锚定至 `lastTurn.at`，与心跳 `updatedAt` / `lease.lastRenewedAt` 彻底解耦；④ `orca_discovery.rs:357` 增设 `!s.is_bot` 幽灵 open 守卫（`live_work == 0` 绝不伪造 `running("思考中")`）；⑤ 清理废弃 `ACTIVE_PRESENCE` 与 `ORCA_DISPATCH_STALE_SECS = 3600`。静默 Orca Bot 从 `Overview` / `Dynamic Island` / `Desktop Card` **100% 隐藏**（`Agent 会话 (0)` / `空闲`，设置页探测计数保留）；**`tpm-core` Schema / Oracle 保持 `island_show_idle=false` 默认（`0 diff`），Windows `tpm-win` 运行期默认升级为 `island_show_idle=true`（`D-34`）**。
  - **Wave R7 灵动岛存活、活跃 Bot 徽标与 `L2` Token 条（`D-34`–`D-36`）**：① **`D-34` 存活契约（`DI-01..09`）**：Windows 运行期默认 `island_show_idle=true`，显式关闭为 `false` 时保留 `~35s` 宽限；强制 `WS_EX_NOACTIVATE`/`MA_NOACTIVATE`/忽略 `WM_CLOSE`，点击桌面卡 `AgentFooter` 直达主窗 Agents 页签；② **`D-35` 活跃 Bot 标识**：活跃或等待子代理的父 Orca Bot 展示高对比度青绿英文 **`"Bot"`** 徽标（`gate9` 精确白名单，窄宽 `10dp` 整数纯图标；静默 Bot 仍按 `D-27` 隐藏）；③ **`D-36` Token 条**：展开态黑曜石墨色 `L2` `#0E1015` 展示 **`输入 / 输出 / 缓存读` 3 类 Token 条** + Top-3 模型（无 Top-3 时回退 `命中 XX%`），折叠闲置态（`~176×28dp`）显示今日合计。
  - 精确 TTL：Orca `180s / 15s / 30s`（**零 `lease_live -> running` 伪造**，`is_info_slept`/`is_info_released` 精确剔除）；Hook `120s / 12s / 300s / 600s / 7200s`。
  - 严格 5 阶段：`Running` / `WaitingApproval` / `Waiting` / `Completed` / `Idle`（已移除 `AgentPhase::Error`）；单行 `idle` 文案统一为 **`"等待中"`**（行内零 `"空闲"`），仅顶部 `agent_summary_pill` 在 `0` 活跃且 `0` 等待时显示 **`"空闲"`**（`D-24`）。
  - 界面完整性：`agent_summary_pill`、`"主"` 徽标纵列对齐（`delta_x == 0`）、`"N 子"` / 琥珀 `"N 子·审"` 徽标、`10dp` `Orca` 胶囊、6 项 `SOURCE_LABELS`、`subagent_kind`（中文化 `探索`/`执行`/`调研`/`规划`/`子代理`）、`elapsed_label` 及折叠态 `display_phase(true)`。
- **CLI 参数与内建探针（`src/token_plan_monitor/__main__.py`）**：
  1. 无参数：启动桌面 GUI（单实例锁保护）。
  2. `agent-hook [--agent <id>] [--event <name>] [--phase <phase>] [--detail <text>] [--data-dir <dir>] [--marker <str>]`：快速通道（早于 UI/keyring/storage 导入，失败静默退出 0；`antigravity` 恒输出 `{}`）。
  3. `--self-check`：
     - Python frozen exe（输出 `self-check-result.txt`，共 **9 项探针**）：① frozen/`win32` 环境；② 核心模块与 `sqlite3` `SELECT 1`；③ `WinVaultKeyring` 后端；④ 便携 `data/` 与 `logs/` 邻接 exe；⑤ 打包图标与 CA 证书包；⑥ `logs/app.log` 创建；⑦ 临时目录 `config.json` 与 `history/*.jsonl` 往返；⑧ Windows 凭据管理器真实读写删往返（`TokenPlanMonitor.SelfCheck`）；⑨ 子进程实跑 frozen `agent-hook`。
     - **Rust `tpm-win`（`rust/crates/tpm-win/src/main.rs:80-124`，零 GUI 初始化）**：支持 `--self-check [--skip-vault]`（JSON stdout + 写 `self-check-result.txt`）、`--migrate-only`（只读不删执行 JSONL→`ledger.sqlite3` 幂等迁移并退出）、`--quit-running`（向运行实例发命名 `Quit` 事件实现切流/回滚前优雅退出）。
  4. `--notify-probe`（仅 macOS 调试）：经 LaunchServices 校验通知授权与点击回环。
- **数据与日志目录（`core/paths.py`）**：支持 `TOKEN_PLAN_MONITOR_DATA_DIR` 覆盖。Windows 便携版写 `<exe>/data/` 与 `<exe>/logs/`（不可写回退 `%LOCALAPPDATA%\TokenPlanMonitor`）；macOS 固定 `~/Library/Application Support/TokenPlanMonitor/` 与 `~/Library/Logs/TokenPlanMonitor/`。
  - 核心 JSON：`config.json`、`claude.json`、`codex.json`、`hookup_prefs.json`、`models.json`、`agents.json`、`metered.json`、`metered_pricing.json`、`widget.json`、`window_geometry.json`、`appearance.json`。
  - 子目录：`snapshots/<provider>/<region>/<account>.json`、`history/<provider>.<region>.jsonl`、`metered/bills/*.json`、`metered/events/*.jsonl`、`agent-state/*.json`、`locks/`（macOS 含 `instance-<hash>.lock`）。
  - 日志：`app.log`（`512 KB × 2` 轮转）、`fatal.log` / `fatal.log.1`（`512 KB` 轮转 + `faulthandler` + frozen stderr 重定向）。
- **脱敏诊断（`core/export.py::build_redacted_diagnostics`）**：「偏好 → 关于与诊断」提供版本号、打开数据/日志目录及「复制诊断摘要」（Rust `tpm-win` `settings/page_prefs.rs` 底部含 `56dp` Inset Grouped「关于」卡：`36dp` Obsidian Gauge 图标 + `"Token Plan Monitor"` + `v0.4.0` + `"开源 · 本地优先 · 零遥测"`，侧栏底部 `v0.4.0` 入口直跳该卡），仅含版本/OS/Python/计数/端口与路径，严格零密钥；历史与日志仅存 AK SHA-256 前 12 位单向指纹。
- **Wave R10D 计时统一、子代理命名去重与固定栅格（`9d936fe` · `D-53a/b/c`，`Implemented (main @ b3206df)`）**：统一 `MM:SS`/`HhMM` 仅 `running`/`waiting_approval` 每 `1s` 实时走表（`snapshot_received_at` 重置消除双倍加速，`MAIN_AGENT_CLOCK_TIMER_ID 0x3045` 零活跃即 `KillTimer`，修复 `UNIX_EPOCH` 1970 异常）；`tpm-core/src/presentation/agent_labels.rs`（`483 LOC`）映射 2–3 字纯中文角色徽标 + `Brand · Workspace/CustomName` + 并发 `#1/#2` + `AgentGroupView::is_orphan` 消除孤立假父行；`render/agent_row_grid.rs`（`119 LOC`）实现灵动岛 `392dp` 5 列（`52dp`/`42dp`）与主窗 6 列（`56dp`/`42dp`）定宽对齐，非活跃行时间列绘弱色 `—`（U+2014）防右跳并保 `0.00%` 空闲 CPU，主窗子行图标中心锁定 `57.5dp`。
- **Wave R10E 全端动效丝滑度与动态相位图标（`aca8baf` + `b3206df` · `D-54`，`Implemented (main @ b3206df)`）**：`window_ops.rs` / `sidebar_anim.rs` 时钟下限 `.max(10)`（瞬态 `15ms/64Hz`、循环 `30ms/32Hz`、`0 timeBeginPeriod`）；`render/agent_phase_anim.rs`（`385 LOC`）上线 `R-A`（270° 彗尾旋弧）与 `W-A`/`W-C`（琥珀声呐/盒内双弧）；`SharedRenderer` 单一 `48×48` RGBA 微缓冲（`9.0 KB`）+ `island_pulse_dirty.rs`（`396 LOC`）+ `scroll_anim.rs`（`140 LOC`，`wheel_burst_renders=1`）+ `overview_quota_anim.rs`（`201 LOC`）+ 动态 `UpdateLayeredWindowIndirect` Phase 2；零活跃 `0.00%` 空闲 CPU。
- **跨视图快捷打通（`Implemented (main @ b3206df)`）**：按量概览中的模型拆解行（Win 已拆分 `ui_tk/popup_metered_rows.py` 守住 `<=700 LOC`，macOS 位于 `macos/details_metered.py`）支持点击（悬停底色 + 弱化右箭头 `›`），点击直接调用 `open_token_stats(model_filter=mrow.model)` 聚焦至该模型的 Token 统计视图。

---

## 6. 双端 UI/UX 交互与品牌视觉规范摘要

### 6.1 七大界面载体尺寸与交互硬约束（`Implemented (main @ b3206df)`）

| 界面载体 | 精确尺寸与布局预算 | 关键交互与动效规则 |
| :--- | :--- | :--- |
| **桌面悬浮配额卡 + 悬停预览** | 默认 `384×133`（最小宽 `320`；`config.rs:469` 校验下限 `133 -> 124`；**`D-30`**：`card_min_size_dp` 动态下限 Bar `124` / Ring `168` / Stacked 最多 4 行动态增高，带 Agent 底栏严守完整底栏高度）；悬停预览固定宽 `304`（`12dp` 右内边距，随桌面主题切换） | 仅托盘悬停 `350ms` 触发预览（`REQ-10` / `LOW-3`，悬浮卡本体悬停不触发）；**`D-30`** 单一真源 `tpm-core::presentation::layout::card_min_size_dp` + `WM_GETMINMAXINFO` `ceil` 缩放、`min_track_cache` 全维度失效、单一共享 `widget.height` + 切模式自动扩高（钳至 `rcWork`）与 `_single_card_height` 恢复；`has_any_risk` 排除 `"ok"` 恢复 `66dp` 圆环；3 档宽度重排（`Compact 320–347dp` / `Standard 348–439dp` / `Spacious >=440dp`）且 Stacked Plans/Metered 零静默丢行；`<360dp` Ring 显 2 环 + `+N 窗口`、`>=360dp` 显 3 环；**`D-22` 渲染 0 个最小化/最大化/关闭按钮**（保留拖拽/缩放、矢量刷新、模式/样式/`‹ 1/N ›` 翻页与主题切换，`Esc`/托盘/菜单隐藏）；Win 行点击开主窗、**`AgentFooter` 打开主窗 Agents 页签（`D-34`）**、`6dp` 内槽配 Sequoia 2-stop 渐变与悬停/按压/松手微动效（`D-37`） / macOS 单击不开窗且支持「桌面组件」模式 |
| **主窗口（5-L1 全高侧栏主窗）** | **Win Rust `tpm-win`（`D-43`）**：默认 `920×640dp`（展开侧栏 `184dp` / 窄轨 `56dp`，`<800dp` 自动折叠 / `>=840dp` 恢复 `40dp` 迟滞，`x >= 8dp` 避 `7dp` `HTLEFT`；`min_size_dp`：概览 `420×340` / Token `540×440` / 历史 `540×420` / Agent 接入 `640×340` / 设置 `640×340`）；*冻结 Python 保留 `600×500` 4-Tab*；macOS 独立详情窗 `480×520`；圆环主窗按工作区高度动态上限（`min(780, work_h - 120)`） | 5 项 L1 全高侧栏（`概览 Ctrl+1` / `Token 统计 Ctrl+2` / `用量历史 Ctrl+3` \| 细线 \| 独立 L1 `Agent 接入 MainTab::Hookup Ctrl+4` / `设置 MainTab::Settings Ctrl+5`）、Brand Lockup（`D-41` `24×24dp` + `Ctrl+B`）、纯 Win11 右侧标题栏（`—/□/×` + 面包屑）、底部工具槽（Rail 展开 / 同步点 + 刷新 / 主题切换 / `v0.4.0` 关于直跳）；`clip_top=32dp`（非设置 4 页）与 `78dp`（设置页）；`appearance.extra["main_sidebar_collapsed"]` 持久化；Overview Ring `cols = floor(inner_w / 112).clamp(1, 3)` 且 `grid_top_y += banner_h`；复合 `" / "` KPI `16->14.5->13dp`（`main_window/` `.5dp` 已于 R9 清零）且 `<420dp` 自动折行；底部「本地 AI Agent」默认 **`<=24` 组全展**（超 24 折叠）、子代理 `<=12` 默认全展 |
| **灵动岛 / 悬浮胶囊** | **Dynamic Island 2.0 + Obsidian `L2` + Wave R7 存活契约（`D-29` / `D-31` / `D-34`–`D-36`）**：折叠高 `34dp / r=17dp` 动态宽 `176–328dp`（闲置紧凑 `~176×28dp` 显示今日合计），展开 `392×242 / r=20dp` + `12dp` 内边距 + `8dp` 子代理行；macOS 纯黑 `#000000` 刘海双翼（`CAShapeLayer` 弹簧形变） | `180ms` 悬停展开、`260ms` 收起、单击固定；**Rust `tpm-win`（`D-29`/`D-31`/`D-34`–`D-36`）** 遵循 `DI-01..09`（Windows 运行期默认 `island_show_idle=true`、`tpm-core` Oracle `0 diff`、显式 `false` `~35s` 宽限、`WS_EX_NOACTIVATE`/`MA_NOACTIVATE`/忽略 `WM_CLOSE`），浅/深桌面主题**全天候强制 `DARK_PALETTE` `#14161B` 黑曜石墨色**，L1 父行 `#21252F` / 子代理 `#1E192B` / 待审批 `#2A2015` + `#463118` 胶囊（`3dp` 左强调条），活跃/待子代理父 Orca Bot 标青绿高对比度 **`"Bot"`** 徽标（`D-35`）；L2 模型页脚内凹槽 `#0E1015` 展示 **`输入 / 输出 / 缓存读` 3 类 Token 条**与按内容比例分配的 Top-3 模型（无 Top-3 时回退 `命中 XX%`，`D-36`）；`+Δ` 用 `status_info_tint/text`、固定 `elapsed_col_w = 38dp`、`openclaw` `89/72`（`3.106:1 >= 3.0:1`）；`surfaces/layered_shadow.rs`（**`116 LOC`**、`0 diff`、`#![forbid(unsafe_code)]`）渲染 **8 层**平滑柔影（`ShadowSpec 0.34` 灵动岛 / `0.28` 深色 `HoverPreview`，最外 `1px alpha == 0`、`HTTRANSPARENT`）；`dwrite_grayscale.rs:149` 修复 CJK 灰度字形重叠；坐标持久化至 `agents.json` 兼容 Python `v0.4.0` 往返 |
| **Token 统计** | Win 内嵌 Tab 最小 `540×440dp`（Wave R9 含窄轨侧栏；*冻结 Python `520×440`*）；macOS 独立窗 `580×600`（`⌘T`） | **3 类核心构成（`D-28`）**：`输入` / `输出`（推理内联 sub-note）/ `缓存读` + `draw_three_segment_bar` + 3 等宽分栏 + `fold_three_dims` 守恒（零旧版第四维展示）；模型占比条/Sparkline 图例/筛选下拉补齐品牌图标；`select_non_overlapping_x_ticks`（`2..=7` 标签、`min_edge_gap_dp >= 12.0`、`YYYY-MM-DD -> MM-DD -> M/D`）；`trailing_text_x` DWrite 右对齐；5 档时间、11 类来源/模型筛选、5 排序、复制摘要与 CSV 导出 |
| **用量历史** | Win 内嵌 Tab 最小 `540×420dp`（Wave R9 含窄轨侧栏；*冻结 Python `480×420`*）；macOS 独立窗 `600×500` | 24h/7d/30d/90d；共享 `select_non_overlapping_x_ticks`；套餐折线重置处断开 + `"重置"` 胶囊 `8dp` 顶部净空（`tab_history.rs:324`，零蓝线入侵、`5.27:1`）+ 阈值虚线 + `"5h"`/`"7d"` 窗口筛选与 `parse_timestamp_sort_key` 排序；`history_filters.rs` 缓存过滤；按量 3 指标（花费/Token/缓存命中，对齐 `fold_three_dims`）+ 官方实心/估算虚线柱 + `2s` 流式防抖 + CSV/JSON 导出 |
| **托盘 / 菜单栏与通知** | Rust `tpm-win` 采用 Obsidian Gauge 单枚 6 点钟状态点（`Error > Warning/WaitingApproval > Active > Ok > Muted`，DPI 感知 `small_icon_size_px_for_tray`）；冻结 Python/macOS 保留右下双编码角标与左上 Agent 点 | 3 通道 10 类事件（套餐 2 / 按量 6 / Agent 2）；Win Fluent `FloatingMenu`（阴影环点击收起、`Shell_NotifyIconGetRect` + 返回值校验 `GetCursorPos` 回退、`WM_CONTEXTMENU`、目标屏 DPI + `WM_DPICHANGED` 重钳、`set_topmost(true)`、先渲染再显示、失焦/`Esc` 收起）+ 8 条去重气泡；macOS `NSMenu` + `timeSensitive` 8 条缓冲通知 |
| **设置中心（Win 4 页签 / macOS·Python 5 页签）** | **Win Rust `tpm-win`（`D-43`）**：4 枚粘性 L2 页签（`套餐` / `按量` / `偏好` / `Agent 监控`，最小 `640×340dp`，`SETTINGS_SUBTAB_BAR_H_DP = 46.0`，含 `proxy_error` 红点；`Agent 接入` 独立为 L1 `MainTab::Hookup`，净增 `+94dp` 垂直视口）；*macOS（宽 `500pt`）与冻结 Python（最小 `600×260`）维持 `D-12` 5 页签* | 首次无配置自动直达；外观实时预览，`Esc`/取消回滚；校验失败保草稿并聚焦出错字段；Win `tpm-win` `Settings` 沿用共享 `SETTINGS_SUBTAB_BAR_H_DP = 46.0`（`clip_top=78dp`），`MainTab::Hookup` 移除粘性 L2 栏（`clip_top=32dp`） |

#### 6.1.2 Rust `tpm-win` Design System 2.0、Wave R9–R10E 视觉/柔化/动效/栅格、Wave R11 冻结契约与无干扰测试规约（`D-25`、`D-29`–`D-37`、`D-41`、`D-43`–`D-47`、`D-53`–`D-55`、`D-57`，`Implemented (main @ b3206df)`）

- **`Wave R10A` 五载体 Apple HIG 柔化、Bug #3 双阶段 `overlay.rs` 零透视与柔棱曜石图标（`5c1cf54` · `D-46`/`D-47`，`Implemented (main @ b3206df)`）**：新增 `main_window/overlay.rs`（`583 LOC`）与 `dib.rs::swizzle_rect_in_place` 双阶段零额外 Pixmap / 零新增 GDI 合成，彻底根治全部 `6` 处浮动 `FluentSelect`、`rail_tooltip`、`hover_tooltip`、`export_toast` 文字透视；补齐整框 `HitAction::None` 遮罩、`4` 处视口底边翻转、`EditHost` `occlusion_rects_px` 隐藏防穿洞、`body_clip` 防半行裁切、`Esc` 全量对称与 `13` 张新增浮层快照；同步柔化主窗、桌面悬浮卡、灵动岛、悬停预览、托盘菜单 5 大载体（`field_outline` Light `#757D8F` / Dark `#6F7788`、tonal 徽标、清零 `10` 处双重内缩、`3->1` 分割线、`36` 布局热点）；`D-46` 移除 `#7E8799` 硬钢框与烤入阴影晕，更新 `assets/app.ico` **`27,755 B`**（`9/9` RGBA32 `ct=6`）、`assets/app.png` **`22,798 B`**（`512×512`）、`assets/brand/app_icon_1024.png` **`49,230 B`**（`1024×1024`）、`render/app_icon.rs` **`230 LOC`**，全量 **`42`** 枚品牌 PNG（+7 暗色变体 + `zcode`/`zcode_dark`）统一接入 `downsample_box_premul`。
- **`Wave R10D` 双端全列定宽固定栅格（`9d936fe` · `D-53c`，`Implemented (main @ b3206df)`）**：共享 `render/agent_row_grid.rs`（`119 LOC`），灵动岛 `392dp` 5 列（`52dp` 状态 / `42dp` 时间）与主窗 6 列（`56dp` 状态 / `42dp` 时间，常规 `704dp` 与窄宽 `380dp` 折行）；非活跃行时间列绘制弱色 `—`（U+2014）防状态胶囊右跳并保持 `0.00%` 空闲 CPU；主窗子行图标中心锁定 `57.5dp` 避让 `52.75dp` 导轨。
- **`Wave R10E` 全端动效丝滑度、`R-A`/`W-A`/`W-C` 动态相位图标与 `ULWIndirect Phase 2`（`aca8baf` + `b3206df` · `D-54`，`Implemented (main @ b3206df)`）**：`.max(10)` 时钟校准（瞬态 `15ms/64Hz`、循环 `30ms/32Hz`、`0 timeBeginPeriod`）；`render/agent_phase_anim.rs`（`385 LOC`）纯矢量单调相位图标（零 `RadialGradient`，黑白灰度 4 态轮廓可辨）；`SharedRenderer` 单 `48×48` RGBA 微缓冲（`9.0 KB`）+ `island_pulse_dirty.rs`（`396 LOC`）+ `scroll_anim.rs`（`140 LOC`，临界阻尼滚轮惯性 `wheel_burst_renders=1`）+ `overview_quota_anim.rs`（`201 LOC`）+ 可打断速度承接弹簧与阻尼正弦抖动 + Pass-2 浮层严守 `alpha == 255`（clip-reveal / Y 微滑移）；动态加载 `UpdateLayeredWindowIndirect` Phase 2；`0.00%` 空闲 CPU。
- **`Wave R11` 概览/Token 双页 Apple HIG Bento 仪表盘、6 套双主题配色与横向实时拖拽居中舒适列（`v1.1-frozen · D-55a/b + D-57` · `Contract Frozen`，排在 `P2.5 CI Hygiene` 之后）**：维持 5 项 L1 导航不变，`概览`（Hero 双卡 + 2 列套餐 + Agent 树）与 `Token 统计`（4 格微折线 KPI + `62/38` 趋势占比交叉筛选 + 默认折叠 12 周热力矩阵）双页齐步支持「Bento 看板 / 经典单列」切换（`appearance.extra["dashboard_density"]`，`<700dp` 自动单栏降级）及 6 套双主题配色（`appearance.extra["color_palette"]`：`blue`/`graphite`/`indigo`/`teal`/`warm`/`hc`，3 项实算 WCAG/AAA 色板锁：`teal` Light 实心按钮 `#0B6E65`、`hc` Light `#083EA0`/`#353840`、`hc` Dark `#78C8FF`+`#000000`，告警语义恒定、灵动岛恒暗 `#14161B`）；并入 `D-57` 宽屏居中舒适列（`Settings 880dp` / `Hookup 1040dp + 3×3` / `Dashboard 1440dp`、`920×640` 默认 `0 px diff`）、Win32 模态 `SC_SIZE` 实时拖拽重绘、`Size` 事件合并、`History`/`Tokens` 工具栏限宽收口及已完成 `R11-0` `CONDITIONAL_GO` SQLite 索引（`idx_events_model_ts`）。

- **`P1 Wave R9` 主窗 5 项 L1 全高侧栏、三层设计 Token、均衡 10 项动效、`R9-3` 单缓冲统一与 `R9-4` 折行收口（`D-43`–`D-45`，`Implemented (main @ b3206df)`）**：
  - **5-L1 全高侧栏与独立 `MainTab::Hookup`（`D-43`）**：`main_window/{sidebar,sidebar_layout,sidebar_anim,input}.rs` 将原顶栏水平分段条升级为全高左侧栏——主组 **`概览 (Ctrl+1)` / `Token 统计 (Ctrl+2)` / `用量历史 (Ctrl+3)`** | 细线 | 配置组 **`Agent 接入 (MainTab::Hookup, Ctrl+4)`**（移出 Settings 移除 `46dp` 粘性 L2 栏，净增 `+94dp` 垂直视口，`clip_top=32dp`）与 **`设置 (MainTab::Settings, Ctrl+5)`**（收口为 4 枚粘性 L2：`套餐`/`按量`/`偏好`/`Agent 监控`，`clip_top=78dp`，含 `proxy_error` 红点）；顶部 Brand Lockup（`D-41` Obsidian Gauge `24×24dp` optical-16/master + 双行字标 + `Ctrl+B` 折叠切换），右侧标题栏仅留纯 Win11 `—/□/×` 与面包屑，底部工具槽容纳 Rail 展开、同步状态点+刷新、迁入的主题切换与 `v0.4.0` 关于页直跳。
  - **几何迟滞与零 Oracle 偏移持久化（`D-43`）**：默认 `920×640dp`，展开 `184dp` / 窄轨 Rail `56dp`（`x >= 8dp` 避 `7dp` `HTLEFT` 缩放唇边），`<800dp` 自动折叠 / `>=840dp` 自动恢复（`40dp` 迟滞且不覆盖 `user_collapsed`），`min_size_dp` 为 `(420/540/540/640/640)`；折叠状态写入 `appearance.extra["main_sidebar_collapsed"]`，严守 `schema/config.rs`（`600 LOC`）、`state.rs`（`600 LOC`）、`184/184` Oracle 与 `tpm-ffi` **`0 diff`**。
  - **三层零堆分配设计 Token 与项目级 SSOT（`D-44`）**：`tpm-core/src/presentation/tokens.rs`（L1 原始常量）+ `tpm-win/src/render/surface_tokens.rs`（L2 语义/组件映射）+ `SideNavSpec`（L3 几何规格）；Gate `#7` 不透明侧栏底色 Dark `#18191D` / Light `#ECEEF2`（选中态 `#FFFFFF` 抬升卡 + `#007AFF` `3×16dp` 指示条；**严禁将 Light `#007AFF` 用于任何正文文字**）；清零 `main_window/` 中 `.5dp` 字号与硬编码 hex/`from_rgba8`；新增 **`docs/brand-guidelines.md`**（`Implemented (main @ 48bea8b)`：**`134`** 行 / **`14,936 B`** LF，已同步 `D-46` 与 `Wave R9–R10E` 增量规范）与 **`assets/design-tokens.json`**（`349` 行 / `10,305 B` LF，`0 diff`）仅作设计对照与 `gate_r9_3` 静态对齐（零 `include_str!`/`build.rs` 入包）；`ui-snapshot` 在 R9 扩至 91 场景并新增 **`gate_r9_1..6`** 守卫（现 `b3206df` 已扩至 **`123`** 场景）。
  - **均衡 10 项平滑动效与零空闲 CPU（`D-45`）**：复用单一 `0x3044` 定时器（结算/隐藏即 `KillTimer` 达成 `0%` 空闲 CPU），系统减弱动效（`SPI_GETCLIENTAREAANIMATION`）/ `ui-snapshot` / `no_activate_test_mode` 统一 `0ms` 短路；覆盖侧栏宽度、指示条、悬停/按压、`ToggleSwitch`、刷新旋转脉冲、主题微弹、折叠展开、Rail Tooltip（`350ms` + `400ms` 预热）与 Motion `#10`；完整键盘导航 + `2px` 焦点环；`EditHost` 零闪烁隐藏 + 静态预览 + 单次 `DeferWindowPos` + 左侧水平裁剪护栏 + IME 即刻 snap；显式禁止 6 项反模式（首屏入场动画、图标常驻呼吸/摇摆、全局主题交叉淡入、快捷键过渡延迟、容器+子项 stagger、滚轮惯性及 `RadialGradient`/双 `Pixmap` 交叉淡入）。
  - **`R9-3` 单缓冲统一与 `R9-4` 折行收口（`D-44`）**：`R9-3` Option A 将 `surfaces/backing.rs` 统一为单缓冲 `DibSurface` 直视 `PixmapMut`（消除双份位图，`backing_released_on_hide=true`，`--m3-telemetry 10.766–11.141 MiB`）；`R9-4` 将确认卡页脚折行除数校准为 `11.6`（关闭 `P1-1`）并在 `wrap_zh_lines` 落地 CJK 标点禁行首（`is_cjk_no_line_start`）。

- **`P1.5 Wave R7-Icon` Obsidian Gauge 统一品牌图标与 7 载体落地（`D-41`，`Implemented (main @ b3206df)`）**：
  - **单源 SVG 与精简资产**：以 `assets/brand/app_icon_master.svg`（`1024×1024`，`37 LOC`）与 `assets/brand/app_icon_optical_16.svg`（`16×16`，`7 LOC`）为唯一设计源；历史 R7-Icon 导出 `assets/app.ico`（现经 `D-46` 柔棱曜石升级为 **`27,755 B`**，**`9/9`** 帧 `16/20/24/32/40/48/64/128/256` 纯 RGBA32 PNG `ct=6`，无 `#7E8799` 硬框与烤入阴影晕）、`assets/app.png`（**`512×512`**，现 **`22,798 B`**）、`assets/brand/app_icon_1024.png`（**`1024×1024`**，现 **`49,230 B`**，`scripts/build_macos.py` 直读生成 `app.icns`）。
  - **共享纯 `tiny-skia` 渲染器**：`rust/crates/tpm-win/src/render/app_icon.rs`（现 **`230 LOC`**，`#![forbid(unsafe_code)]`，零 `RadialGradient` 与零中间 `Pixmap` 分配；`<= 26px` 自动切换 optical-16 轮廓，配 `app_icon_tests.rs` `206 LOC`）。
  - **7 个桌面载体全覆盖**：① 系统托盘（`surfaces/tray.rs` 单枚 **6 点钟状态点** + `small_icon_size_px_for_tray`）；② 主窗标题栏（`main_window/chrome.rs` `16/18dp`）；③ 偏好设置「关于」卡（`settings/page_prefs.rs` `56dp` Inset Grouped 卡 + `36dp` 图标）；④ 桌面悬浮卡顶栏（`surfaces/card_chrome.rs` `16dp`）；⑤ 托盘悬停预览卡（`surfaces/hover_render.rs` `14dp`）；⑥ 灵动岛闲置紧凑态（`surfaces/island_render.rs` `14dp`）；⑦ 托盘右键菜单顶栏（`surfaces/menu_render.rs` `16dp`）。
  - **Win32 窗口类双图标句柄**：`win32_sys/window_class.rs` 分别加载大图标 `HICON`（`LR_DEFAULTSIZE | LR_SHARED`）与小图标 `h_icon_sm`（`SM_CXSMICON × SM_CYSMICON`，无 `LR_DEFAULTSIZE`），实机 `TokenPlanMonitorMainWindow` 核验 **`HICONSM=0x7395019F != HICON=0x35961227`**。
- **Wave R7 macOS Sequoia 视觉与触感语言及全载体绑定闭环（`D-34`–`D-37`，`Implemented (main @ b3206df)`）**：
  - **Sequoia 双层渐变色板与圆角**：Dark `L0 #1C1C1E→#161618` / `L1 #2A2B30→#24252A`；Light `L0 #F2F2F5→#ECEEF2` / `L1 #FFFFFF→#F9FAFB`；`ISLAND_DARK #14161B` 全天候恒定；全端采用 **2-stop `LinearGradient`（零 `RadialGradient`）**；主窗采用 `12dp` Inset Grouped 分组容器，桌面卡采用 `6dp` 内槽；标题栏保留 Win11 原生右侧 `—/□/×` 控制键。
  - **全载体微动效与零空闲 CPU**：统一接入悬停 / 按压 / 松手微过渡动画（`Copy` 小槽结构体，动画收敛即 `KillTimer` 达成零空载 CPU）。
  - **全局浅灰清理与高对比度门禁**：彻底清除深色浅灰残余，深色 `EDIT` `PrintWindow` 实测对比度 **`8.172:1`**（`gdi_delta = 0`），深色 OFF `ToggleSwitch` 实测对比度 **`3.966:1 / 4.236:1`**。
  - **全载体绑定与安全修复**：闭环 Track A 审计暴露的全端绑定缺陷与安全修正项——含 **`B-04`**（OpenClaw `agent_id` 全链路透传）、**`B-05`**（按量 CRUD 与 `allow_unauthenticated_passthrough` 删除重置）、**`B-21`**（Claude Code 移除 Hook 强制确认弹窗）、**`L1-P0-1..3`** 以及单一真源 `validate_plan_base_url`。
- **Wave R6 3 层模块视觉层级与全天候黑曜石墨色灵动岛 `L2`（`D-31`，历史于 `c6f3acb` 合入，现由 `main @ b3206df / 48bea8b` 延续）**：
  - **桌面悬浮卡**：浅/深 3 层色阶 + `1px` 细描边（严格遵守 `D-14` 深色 `0` 阴影；Card `L0 = pal.surface` 保持 Gate `#7` 边界一致；内部槽圆角 `r = 6dp`；浅色槽 `#FFFFFF` 浮于 `#F3F4F6`）。
  - **全天候黑曜石墨色灵动岛 `L2`**：浅/深桌面主题下均强制采用 `DARK_PALETTE` **`#14161B`** 壳体；L1 父行 `#21252F` / 子代理 `#1E192B` / 待审批 `#2A2015`（配 `#463118` 强调胶囊）；L2 模型页脚内凹槽 `#0E1015`（Wave R7 起增补 `输入 / 输出 / 缓存读` 3 类 Token 条与 `命中 XX%` 回退，见 `D-36`）；`+Δ` 改用 `status_info_tint/text`；固定 `elapsed_col_w = 38dp`；`idle_compact` 光学居中；`HoverPreview` 随桌面主题切换（`12dp` 右内边距）。
  - **`layered_shadow.rs` 零改动**：保持 **`116 LOC`、`0 diff`**，由调用方传入 `ShadowSpec`（`0.34` 灵动岛 / `0.28` 深色 `HoverPreview`）。
- **Wave R6 纯整数 4 档排版阶梯与 DirectWrite 校准（`D-32`，`Implemented (main @ b3206df)`）**：
  - 字体族保持 `Segoe UI` + `Microsoft YaHei UI`（拉丁 `< 0x2100` 开启 `tnum`）；纯整数尺寸阶梯 **`18 / 15(14) / 14 · 12 · 11 · 10dp`**（零 `.5dp` 小数）；CJK 次级胶囊回落 `400 Regular` 避免全粗压平层级；`TextRole::SubheadLatin` 修正为规范名 **`"Segoe UI" 600`**；`IDWriteTextFormat` 缓存复用；原生 `centered = true` 居中；按字号动态计算 `max_h` 防裁剪；GDI 回退路径补齐 `NumericBold`。
- **Design System 2.0 统一排版与对齐（`Implemented (main @ b3206df)`）**：
  - 共享 `render/layout_kit.rs` + `Space::CONTENT_PAD_X_DP = 16.0`（`render_sync.rs:86,98,113,129,145`，消除 `w-32` vs `w-36` 偏差）；
  - `13/13` 动作按钮水平居中误差 **`<= 0.5px`**；`4×1` / `2×2` 环图对称（`471/472dp`、`477/478dp` 边界已核验）；
  - WCAG 2.1 AA 浅色关态开关轨道对比度 **`3.62:1`**（修复前 `1.24:1`）；`tab_history.rs:324` `"重置"` 胶囊 `8dp` 顶部净空（零蓝线入侵、`5.27:1`）；`overview_agents_rows.rs` `"主"` 徽标纵列对齐（`delta_x == 0`）。
- **常驻无干扰测试窗规约（`D-33`）**：单源 `no_activate_test_mode()`（`WS_EX_NOACTIVATE`、`SW_SHOWNOACTIVATE`、`WM_MOUSEACTIVATE -> MA_NOACTIVATE`、不抢焦点 `IsZoomed` `maximize()`/`restore()` 与无条件 `MockFocusGuard` REQ-03 回归），零生产行为变更，强制全量测试/基准/快照/隔离探针 **`fg_steals == 0`**。
- **主窗即时零惯性滚轮（`D-29`）**：合批 `WM_MOUSEWHEEL`/拖拽（`burst = 1`）、全 5 Tab（Wave R9 由 4 Tab 演进，见 `D-43`）`[body_y, viewport_bottom]` 视口剔除、`body_clip.rs` 保留原始 `max_h` + `GdiClipGuard::intersect`、`dwrite_cache.rs` 零分配 O(1) LRU **`512`**（`dwrite.rs:35`）、消除双重重绘、`history_filters.rs` 缓存过滤、批量 `DeferWindowPos`。
- **缓存 DIB `WM_PAINT` 与 `EDIT` 控件零伪影**：
  - 全量不透明窗口实现缓存 DIB `WM_PAINT`；滚动时先执行 `DeferWindowPos`/隐藏再 `present_opaque` 防止 `WS_CLIPCHILDREN` 遗留空洞；
  - `WM_CTLCOLOREDIT` / `WM_CTLCOLORSTATIC` 设 `BKMODE_OPAQUE`，主题切换同步执行 `RedrawWindow`；子 `EDIT` 设 `WS_CLIPSIBLINGS`，隐藏前交还单 `EDIT` 焦点；
  - 注册标准 `IDC_ARROW` 类光标并实现 `WM_SETCURSOR`（`EDIT -> IDC_IBEAM`）；`VK_TAB` 拦截严格限定 `is_edit_host_hwnd`；窗口图标由 `win32_sys/window_class.rs` 分别以 `LR_SHARED` 加载大图标 `HICON` 与 `SM_CXSMICON` 独立小图标 `h_icon_sm`（实机 `HICONSM != HICON`）。
- **无边框 Win11 NC 与标题栏颜色（`D-25`）**：
  - `WM_NCCALCSIZE`（非最大化返回 `0`；最大化 `IsZoomed` 经 `GetSystemMetricsForDpi` 按 DPI 对齐 `rcWork`）、`WM_NCPAINT -> 0`、`WM_NCACTIVATE`（含 `IsIconic` 回退）；
  - 仅**只写** `DWMWA_CAPTION_COLOR (35)` BGR 色值（浅 `#F3F4F6 -> 0x00F6F4F3`、深 `#1C1E24 -> 0x00241E1C`，Win10 `E_INVALIDARG` 静默忽略，**严禁调用 `DwmGetWindowAttribute(35)`**）。
- **四边原生阴影、8 层分层软阴影与 CJK 灰度修正（`D-29`）**：
  - 不透明窗 `DwmExtendFrameIntoClientArea` 使用 **`MARGINS {0, 0, 0, 1}`** 保留 Win11 四边原生外阴影（`y=0` 与 `y=height-1` 像素保持 `alpha == 0xFF` 不透明）；
  - 分层浮窗（DynamicIsland 2.0 / HoverPreview / FluentMenu）统一使用 `surfaces/layered_shadow.rs`（**`116 LOC`**，`#![forbid(unsafe_code)]`，**8 层**平滑同心 `tiny-skia` 圆角矩形，0 模糊 crate，最外 `1px alpha == 0`；Island/HoverPreview 阴影区 `HTTRANSPARENT` 穿透由 `island_geom.rs` 统一管理，FluentMenu 阴影环点击收起）；
  - `win32_sys/dwrite_grayscale.rs:149` 修复 ClearType 3×1 分层灰度文字渲染导致的相邻 CJK 笔画重叠；
  - 窗内卡片遵循 `D-14`：浅色 `1px Y rgba(20,23,31,11)` 微阴影，深色 `0` 阴影。

#### 6.1.1 窗口拉伸流畅度与交互响应体验约束（`Implemented (main @ 00af3ac)`）

- **双端 Live-Resize 对齐架构与 `00af3ac` 热修收口**：Windows 已落地 `ui_tk/resize_coordinator.py`（`<= 220 LOC`，已纳入 `pyproject.toml` `mypy` 门禁）提供 per-Toplevel `LiveResizeCoordinator` 与全局唯一 `66ms`（`15Hz`）`SharedPulseClock`（无订阅者、全隐藏或处于拉伸期自动停表）；在 `ui_tk/window_chrome_win32.py` 拦截 `WM_ENTERSIZEMOVE (0x0231)` / `WM_EXITSIZEMOVE (0x0232)`（外加 `<ButtonRelease-1>` 与 `90ms` 停顿 fallback），并与 macOS `macos/actions.py` 的 `windowWillStartLiveResize_` / `windowDidEndLiveResize_` 达成体验对等；同时设置 `WS_CLIPCHILDREN (0x02000000)` 防止 `WM_ERASEBKGND` 擦除子控件产生闪烁。热修 `00af3ac`（`61f0a85`）进一步根治了两项 Batch 2 回归：① `ensure_wake_sink` 早于 `tk.Tk()` 映射或句柄尚未就绪时引发的 `WM_APP_WAKE` 主线程自激空转；② `aa_text` 秒级重绘 `PhotoImage` 导致的 GDI 句柄泄漏。
- **`Batch 2b` 暂缓声明（YAGNI）**：原备选优化 `Batch 2b`（`popup_agents.py` 按 `session_key` 行对象池化）已正式标注为 **`Deferred (YAGNI)`**——当前组键未变跳过全量 `pack_forget` 与 `HairlineSeam` 重建已达成稳态 GDI `501–502` 与 200 次拉伸 `+0` 增量，且 Python `v0.4.x` 已按 `D-19` 进入功能冻结维护期。
- **Stage-A（拖动期）硬禁令与已冻结折中策略（`T-01`–`T-06`，见 `D-17`）**：拖动期间严格执行 **`0` 次 `update_idletasks()`** 与 **`0` 次新建 `tkfont.Font`**，按组件分级执行轻量快路径并在 `WM_EXITSIZEMOVE` 后单次高清收口（`settle P95 <= 80ms`）：
  - **`T-01`（重型图表冻结）**：`LiveTokenSparkline`、`HistoryChart`、`MeteredChartCanvas` 拖动期冻结图表画面并保持 `c["card"]` 底色不闪白；修复 `token_stats_sparkline.py:152` 每次 `_draw()` 重复分配 `tkfont.Font` 的问题；松手 `<= 80ms` 内单次高清重绘。
  - **`T-02`（面板/胶囊/折行两阶段收口）**：拖动期 `RoundedPanel` 保持底色 + 原生 `1px border_subtle` 矩形同步伸缩（消除 50ms 边框脱节）；`FourSegmentTokenBar` / `ModelShareBar` / `RoundedProgress` / `StackedBreakdownBar` 改轻量 Canvas 分段矩形 `33ms` 合批（`SegmentedBar` / `FluentSelect` / `FluentScrollbar` `33–60ms` 合批）；暂停全树 `ScrollableBody._apply_wrap` 与 `popup_agents_rows` 子标签换行及 4× 分支轨重建；`aa_text.py` Stage-A 跳过将临时省略串写入 `_AA_PHOTO_CACHE` 防冲刷 LRU；松手后在单次 `freeze_widget_redraw` 下按「批量 `wraplength` + 标题省略 → 单次 `update_idletasks` → 高清 9-slice / 3×–4× PIL 精绘 → 恢复 `scrollregion` 与滚动像素锚点 `anchor_y`」一次性收口，确保零闪白、零滚动跳顶、零松手跳变。
  - **`T-03`（悬浮卡 8 方向拉伸）**：`DesktopWidget` 保留 `overrideredirect(True)` + `WS_EX_TOOLWINDOW` + Win11 原生 `8px DWMWCP_ROUND`；`<B1-Motion>` 改 `16ms` 几何与绘制同拍合批（纯移动直调 `SetWindowPos`）+ Stage-A `1×` 快绘；修复 `quota_card.py:478` Bento slot 传入 `background=c["card"]` 恢复 9-slice 快路径。
  - **`T-04`（灵动岛 morph 动画）**：`AgentIslandWindow` 保留 `180ms` morph；启动前单次 `measure_expanded_size`，行卡改预缓存/纯色矩形禁每帧无缓存 `rounded_photo`；修复 `agent_island_renderer.py:130-137` 吸附边框动画误调含 `update_idletasks()` 的 `apply_window_effects()` 问题，改为直调 `DwmSetWindowAttribute(DWMWA_BORDER_COLOR)`（单帧 `P95 <= 12ms`）。
  - **`T-05`（Agent 设置页异步探测）**：`settings_agents_page` 异步执行 `probe_local_agents`——切页瞬时渲染 14 项网格，状态点以中性浅灰 `muted` 4× AA 零脉冲圆点占位（避免与 `running`/`waiting` 混淆），顶部轻标「正在检测本机环境…」；后台线程完成后带代次守卫就地无闪回填绿/灰点与 Hook 徽标（不重排网格）；加 `60s` 会话缓存，安装/卸载 Hook 或刷新主动失效。
  - **`T-06`（主窗尺寸锁定与切页防闪）**：保留 `MAIN_VIEW_MINIMUMS`（概览 `360×340` 兼容窄挂）；仅当前宽低于目标页签最小宽时扩宽，一旦用户手动拉宽即跨页锁定用户宽度不再自动回弹；切页包在单次 `freeze_widget_redraw` 中，隐藏 Tab 切主题改标 `_theme_dirty` 懒刷。
- **主线程去阻塞联动约束**：
  - `ui_tray.py:412-480`：`Shell_NotifyIconW` 移至单守护线程 + 最新状态合并队列（主线程零同步 Shell RPC，消除 Explorer 繁忙/锁屏解锁时的 0.5–5s 冻结），并通过 `PostMessageW(hwnd, WM_APP+1, 0, 0)` 即时唤醒主线程 `_process_events`（**严禁跨线程调用 `root.event_generate`**）；
  - `window_geometry.py:26` 与 `desktop_widget.py`：移除拉伸中途 `350ms` 同步 `fsync` 落盘，延至 `WM_EXITSIZEMOVE` / `<ButtonRelease-1>` / `<Unmap>` 异步写盘；
  - `ui_events.py` 单 tick 施以 `8–10ms` 帧预算（拉伸期暂缓非紧急后台快照重绘）；`ui_theme.py` 改由 `WM_SETTINGCHANGE`（`"ImmersiveColorSet"`）事件驱动（注册表兜底放宽至 `30s`）；`CredentialVault` 冷读异步化；`popup_agents.py` 组键未变时跳过全量 `pack_forget` 与 `HairlineSeam` 重建。

### 6.2 主题、排版、无障碍与语义色规范（`Implemented (main @ b3206df)`）

- **三态主题**：双端支持 `light` / `dark` / `system`（`core/appearance.py`、`macos/theme.py`）。
  - **Windows Win11 Fluent 中性灰色板**：Light 为 `surface=#F3F4F6`、`card=#FFFFFF`、`border=#D8DCE3`、`border_subtle=#E5E7EB`；Dark 为 `surface=#1C1E24`、`card=#252830`、`card_elevated=#2C303A`、`border=#313540`、`border_subtle=#2D313B`；深色 `RoundedPanel` 移除默认 `7–9px` 阴影留白，采用 `1px border_subtle` 描边统一主窗、浮卡与灵动岛灰阶；`WINDOWS_TYPE_RAMP`（`26px → 11px`）+ FreeType 2D 灰度抗锯齿中/拉丁混排；`ValueAnimator` 60fps / `PulseDriver` 15fps，响应系统减弱动态。
  - **Windows 窗口合成、标题栏 Fluent 控制键与全量 AA**：
    - **主窗与浮窗合成**：主窗采用 Win11 原生 `8px DWMWCP_ROUND` + `DWMNCRP_ENABLED` + `DwmExtendFrameIntoClientArea(0, 0, 1, 0)` + `1px DWMWA_BORDER_COLOR`（浅 `#D8DCE3` / 深 `#313540`）与原生阴影，淡入动画结束后清除 `WS_EX_LAYERED`；Python 冻结基线浮窗/灵动岛采用原生 `8px DWMWCP_ROUND`（Tooltip/小下拉 `4px DWMWCP_ROUNDSMALL`）+ `1px DWMWA_BORDER_COLOR`（Win10 回退直角或 `1px` 描边；*Rust `tpm-win` Dynamic Island 2.0 已按 `D-29` / `D-31` 升级为 `UpdateLayeredWindow` `r=17dp / 20dp` 全天候黑曜石墨色 `#14161B` 真胶囊*）；已下线废弃 Acrylic 路径并将 `apply_window_effects` / `install_window_effects` 默认参数置为 `glass=False`。
    - **标题栏控制键**：`self.controls` 贴齐窗口右上角（`padx=0, pady=0`），`ChromeButton` 采用纯矩形 `46×32*s`（窄窗 `<420dp` 收紧至 `38×30*s`），关闭键使用独立 Token `chrome_close_hover=#C42B1C` / `chrome_close_pressed=#B22417` / `chrome_close_fg=#FFFFFF`；左侧 `ThemeIconButton` 为 `28×26*s`（`4px` 微圆角矩形）。
    - **DPI 与全量 AA**：`ui_tk/popup_dpi.py` 完整覆盖 `RoundedPanel`、`ChromeButton`、`ThemeIconButton` 缩放；Canvas 文本与图元全量接入 `aa_text.draw_canvas_text` 或 `4×+BOX` Pillow 超采样缓存。
  - **macOS 色板**：动态 `NSColor`（`TokenPlanMonitor.<name>`）手调 sRGB 满足 **WCAG `>= 4.5:1`**（最窄 `error` 为 `4.77:1`）；SF Rounded 等宽数字；零 `drawRect_`/`NSBezierPath`，纯 `CALayer`/`CAShapeLayer` + Model-Layer-First CoreAnimation，响应 reduce motion。
- **统一语义色体系与 `waiting` 静态规范**：
  - 既有语义色：运行/主色蓝、子代理紫、待审批/偏低琥珀、完成/正常绿、耗尽/错误红 + 4 档余量渐变 + 按量 **3 类核心 Token 色（`输入` / `输出` / `缓存读`）**；**严禁按 Agent 新增独立品牌强调色**。
  - **`waiting`（等待中）柔和蓝灰静态语义色**（严禁使用浅琥珀防混 `waiting_approval`）：
    - Windows Light：`status_waiting_tint=#ECF2F8` / `status_waiting_dot=#5B7FA6` / `status_waiting_text=#3E5C7A`（对比度 `6.14:1`）；
    - Windows Dark：`status_waiting_tint=#222C38` / `status_waiting_dot=#7BA3CC` / `status_waiting_text=#9EC0E2`（对比度 `8.06:1`）；
    - macOS `macos/theme.py`：sRGB 动态色对 `Aqua (0.24, 0.36, 0.48)` / `DarkAqua (0.62, 0.75, 0.89)`；
    - 图标与聚合文案：统一采用 `4×` 静态蓝灰空心环（零波形、零脉冲）；灵动岛折叠态 3 档聚合文案为 `<父名> · 子任务待审批`（琥珀提醒态）/ `<父名> · N 个子任务执行中`（蓝色活跃态）/ `<父名> · 等待中`（柔和蓝灰静态驻留）；主弹窗摘要胶囊纯等待态显「N 个等待中」；桌面悬浮卡显柔和蓝灰静态环 + 短名 +「等待」。

### 6.3 品牌命名铁律、对比度修复与 GDI 零泄漏约束

1. **命名铁律**：全端（Token 统计、灵动岛、悬浮卡、托盘菜单、设置页、官网与文档）统一使用 **`Hermes`** 与 **`OpenClaw`**（保留驼峰大小写），**严禁使用两字母缩写指代 OpenClaw**，避免与 `OpenCode` 混淆。
2. **图标暗底对比度硬标准（`Implemented (main @ b3206df)`）**：
   - `hermes` 单色自适应图标在 macOS 纯黑灵动岛强制传 `force_dark=True`；Windows 随主题重建。
   - `openclaw.png` 浅底对比度 `4.68:1` 达标，但深底实测低于 WCAG 非文本 `3:1` 基准（`#1B1E25` 为 `2.49:1`、`#20232B` 为 `2.37:1`、纯黑刘海 12–16px 为 `2.92:1`）。已在 `core/brand_icons.py` 的 Pillow 缩放缓存层为 `icon_id == "openclaw" and dark` 一次性合成 `rgba(255,255,255,0.14)` 轻量圆角微底托 + `1px rgba(255,255,255,0.18)` 柔边，使深底对比度 `>= 3:1` 且 **0 额外 GDI 句柄**。
3. **Windows Tk GDI 守卫**：所有新增图标与 AA 文本位必须经 `cached_brand_photo` / `set_checkbutton_brand_icon` / `aa_text`（每 Toplevel 上限 `256` 项 LRU + `<Destroy>` 自动释放）并接入 `set_theme` 重建，严禁在高频重绘路径直接创建 `ImageTk.PhotoImage`。主弹窗全量展开 Agent 列表（`<=24` 组 / `<=12` 子代理）严格复用增量 widget 与 Toplevel 级 `256-LRU` 相位图缓存，`waiting` 静态空心环严禁挂载 `PulseDriver`，守住稳态 GDI 句柄净增速 `0.0 / 10min`。

### 6.4 窗口信息架构收口与标准分层折叠规范（`Implemented (main @ b3206df)`）

> 本节原为 Owner Item 56 拍板与 Architect-Designer 冻结实施契约（`D-12` / `D-13`），已按 `Batch A → Batch B` 分批实施并经独立只读盲审验收合入 `main @ ad4c835`。**Wave R9 演进注（`D-43`，`main @ 41de164`）**：Windows Rust `tpm-win` 已将 **`Agent 接入`** 提升为独立 L1 侧栏项 `MainTab::Hookup`（移除 `46dp` 粘性 L2 栏净增 `+94dp` 视口），`设置` 中心收口为 **4 枚粘性 L2 页签**（`套餐` / `按量` / `偏好` / `Agent 监控`）；macOS 与冻结 Python 仍保留 5 个页签键名（`account` / `metered` / `preferences` / `agents` / `claude`，保 `SETTINGS_PAGES` 与 `segmentCount()==5`），以下各页 L1/L2 折叠粒度规则双端继续完全生效。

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
  - 整行 `32px/pt` 可点击热区（圆角 `8px/pt`、顶 `1px seam` 分割线，支持键盘 `Space`/`Enter` 与 macOS `nextKeyView` 焦点链），左至右三段排版：`[11px 矢量披露箭头]` + `[12.5px 半粗标题]` + `[弹性留白]` + `[右对齐动态摘要]`。
  - **矢量图形铁律（Rust `tpm-win`）**：UI 装饰与状态符号一律采用 `tiny-skia` 矢量原语绘制，**严禁在 UI 文本中裸用 `U+25B8` / `U+25BE` / `U+25B4` / `U+2713` / `U+2192` 等字体字符**。
  - **动态摘要规则**：**仅收起态显示，展开后隐藏**。含非默认自定义值或运行态时用浅蓝/琥珀柔底胶囊（如 `运行中 :18765`、`2 项已配置 · 日 ¥50`、`已保存 3 条`、`Hook 已安装`）；纯默认/全关闭态用次要灰无底微字（`已关闭` / `默认`）。
  - **展开态层级**：内容左缩进 `12px/pt` 并配左侧 `2px` 引导竖线（`border_subtle`）。

#### 6.4.2 5 页签标准分层精确映射与首屏减负目标

| 页签 Key（双端统一显示名） | L1 高频核心（默认首屏直出） | L2「高级设置 ▸」折叠区（预构建仅隐藏） | 预期首屏高度压降 |
| :--- | :--- | :--- | :-: |
| `account`（**套餐**） | 已配置账号切换、新增/测试/删除、**「应用到 CLI ▾」**（非新建且 `supports_claude_hookup=True`）、监控服务商、**账号别名（`plan_label`）**、启用开关、凭据输入与**全部服务商 `地域（region）`（火山/百炼/小米）**常驻可见（macOS 上 `plan_label` / `ak` / `sk` / `region` 直挂 `ui.settings_body`） | **仅折叠 `plan_scope`**（仅对支持该字段的服务商显示，置于 `region` 与既有凭据获取说明之间）；凭据获取说明维持原折叠逻辑 | 精简首屏且保持 `macos_preview` 零改动 |
| `metered`（**按量**） | 顶部 `MeteredViewState.proxy_error` 告警横幅（出错时自动展开 `L2-2`）；已配置按量账号切换、新增/测试/删除、服务商、启用开关、显示名、复用套餐 AK/SK、凭据、本机日志被动计量总开关；**硬护栏：`provider == "openai_compatible"` 时 `m_base_url` 必填，保持 L1 可见或自动展开** | **L2-1 预算与低余额告警**：**迁回原错放于汇率卡首行的 `prefs.alert_enabled`** + `daily_budget`、`monthly_budget`、`balance_alert_threshold`、`spike_10m_threshold`<br>**L2-2 本地代理与 7+1 本机日志明细**：代理开关/端口/`include_usage`/`HTTPS_PROXY`/Key 注入/免令牌透传/复制地址与令牌 + `account_id`/`base_url`（非 `openai_compatible`）/`currency` + 2×4 `LOG_SOURCES` 7 项 + 分割线下 `orca_enabled` + 去重提示<br>**L2-3 汇率与自定义单价**：`fx.enabled`、`m_fx_usd`、自定义模型单价列表 | **`-71%`**（`~2000px → ~580px`） |
| `preferences`（**偏好**） | 主题模式（跟随/浅/深）、额度图形（圆环/条形，macOS 含预览卡）、桌面卡多套餐/按量模式、**`refresh_minutes` 常驻**（保安全直观与 `checks_settings.py:103`） | **L2-1 低额度告警与重置提醒**：`alert.enabled`、`threshold_percent`、`notify_on_reset`、macOS 通知权限盒（权限被拒时自动展开高亮）<br>**L2-2 关于与诊断**：版本号、打开日志/数据目录、复制脱敏诊断摘要 | 首屏一屏呈现 |
| `agents`（**Agent 监控**） | 运行提示总开关、桌面卡状态条、悬浮胶囊/灵动岛开关、**构建期静态分区的已启用/已探测 Agent 列表**（不随勾选实时跳移）、Claude Code / Antigravity Hook 一键装卸 | **L2-1 任务通知与载体进阶**：完成/子代理/审批提醒、冷却 `5–600s`、待机显示、macOS 跨空间跟随/全屏自动隐藏<br>**L2-2 扩展 Agent、自定义进程与通用 Hook**：构建期未启用且未探测的其余 Agent（预构建保 14 项字典完整；全 14 项在 L1 时不渲染多余子网格）、`monitor_orca_sessions`、`custom_agents`、Codex/通用 Hook 片段 | **`-58%`**（`~1250px → ~520px`） |
| `claude`（**Agent 接入**） | **Win Rust `tpm-win`（`D-48`/`D-49`/`D-51`）**：Plan-First 三区多选面板（源套餐/统一默认模型/零回填 `ES_PASSWORD` + 翠绿「已保存」徽标 → 2 列 **9-CLI** 多选网格含 `ZCode` 运行态警示 → 统一「预览并一键接入 (N)」）；*macOS / 冻结 Python 保持双行紧凑头部 + `base_url` 常驻* | **Win Rust**：每端行内默认折叠「微调/还原」抽屉（模型/协议/认证/推理强度/打开配置目录/单端恢复）+ 折叠闭源 IDE 只读复制区；*macOS / 冻结 Python* 维持「高级选项 ▸」默认折叠 | **`-53%`**（`~1100px → ~520px`） |

---

## 7. 非功能性需求（实机 SLA）、架构分层边界与安全隐私红线

### 7.1 六层无环架构与自动化门禁

| 层 / 子包 | 核心职责 | 严格依赖边界 |
| :--- | :--- | :--- |
| `core/` | 领域模型、轮询、持久化、凭据库、展示规则、CLI 配置写入器 | **严禁导入 `agent/`**；`core -> metered` 仅 `core/storage.py` 唯一白名单；底层 `agent_log_common.py` / `agent_prefs.py` / `process_utils.py` 为 **100% 纯 stdlib** |
| `providers/` | 5 个套餐/配额来源客户端与注册表 | 仅下行依赖 `core/` |
| `metered/` | 本地日志只读计量、本地 HTTP 代理、对账、定价与 Token 统计 | **严禁与 `agent/` 互引** |
| `agent/` | 进程检测、Hook CLI/安装器、SQLite/JSONL/Orca 活跃监控 | **严禁与 `metered/` 互引** |
| `ui_tk/` | Windows Tkinter + Win32 + `pystray` 原生外壳 | 组合模式（零 `MonitorUI.__getattr__`）；**29 个**模块纳入 `mypy` 门禁（含 `Perf Batch 2` 新增的 `ui_tk/resize_coordinator.py`） |
| `macos/` | macOS AppKit + CoreAnimation 原生外壳 | 源码零依赖 `__getattr__`（`macos/ui.py` 暂留垫片待真机清理）；5 个模块纳入 `mypy` 门禁 |

- **自动化架构与静态门禁**：
  - `tests/test_architecture.py` **13/13 硬守卫**：0 循环依赖（含 `TYPE_CHECKING`）、严格分层边界、`core -> metered` 唯一白名单、0 `core -> agent`、底层 `core` 纯 stdlib、**全仓单文件 `<= 700 LOC`**、禁止跨子包私有导入、symtable 无未定义全局、`MonitorUI` 组合而非 mixin、UI 控制器委托语义、内部导入解析、UI 源码零 `__getattr__` 依赖，以及 **`test_rust_release_win_panic_abort_guardrails`（`L944`：锁定 `[profile.release]` `panic = "unwind"`、`[profile.release-win]` `panic = "abort"` 及 `tpm-win` / `tpm-core` 生产代码 `0` `catch_unwind`，含条目级 `#[cfg(test)]` 剥离器 `_find_rust_prod_catch_unwind`）** 与 **`R3-L2` 转义字符字面量词法测试（`L995`，覆盖 `'\''`/`'\\'` 边界）**。
  - `mypy` 覆盖 **161 个源文件**（`core/` **53** + `providers/` **14** + `agent/` **20** + `metered/` **38** [含 `Perf Batch 1` 新增 `metered/token_stats_cache.py`] + 顶层 `runtime.py`/`__main__.py` **2** + **`ui_tk/` 29** [含 `Perf Batch 2` 新增 `ui_tk/resize_coordinator.py`] + **`macos/` 5**，验证自 `pyproject.toml:61-109`，并修正 `v1.4` 对 `agent/` 与 `metered/` 分包计数的笔误）0 errors；`ruff` 与 `compileall` 0 errors。

### 7.2 性能与资源实机 SLA（Windows 11 基准）

#### 7.2.1 既有核心稳态与资源 SLA

| 指标项 | 目标 SLA | 实测基线（`main @ 00af3ac`） |
| :--- | :--- | :--- |
| 零活跃常规空载平均 CPU 占用 | `< 1.0%` 单核 | **`~0.52%`** 单核（常规空载） |
| 3 活跃 Agent 场景 CPU | `< 15%` 单核 | **`~9%`**（常规负载） |
| 灵动岛动画刷新节拍 | 轻载低功耗（全局唯一共享时钟） | `SharedPulseClock` **`66ms`**（`~15 FPS`，无订阅/全隐藏/拉伸期自动停表） |
| 空载稳态 GDI 句柄净增速 | `0.0 / 10min` | **`0.0 / 10min`**（`aa_text` 单一强引用 + 256 LRU + `<Destroy>` 清理；PID `50664` 稳态 **`501–502`**，较 `c0a0eae` `983–991` 减半且零泄漏） |
| `ReconcileCache` 稳态命中率 | `>= 85%` | **`92.7% – 100%`** |
| 游标落盘节流（`log_cursors.json`） | `>= 12s` 节流，退出 100% 刷盘 | **`>= 12s`** 节流 + 退出同步 flush |
| 悬浮卡缩放事件泵延迟 | `P95 < 10ms` | **`P95 < 7ms`**（3-slice 渐变快速路径 + Win11 原生 `DWMWCP_ROUND`） |
| 发布构建门禁 | 100% 自动化校验 | 依赖锁、CRT 检查、许可证/notices、Windows `--self-check` 9/9 + 12s 托盘探针、macOS `lipo`/`otool` + 冻结 `agent-hook` 探针 + `.sha256` |

#### 7.2.2 重载实机基线与后台防卡顿 SLA（`main @ 00af3ac`：`180` 个 `agy` 目录 + `211.5MB` Orca DB）

> **双口径运行态实测说明（`main @ 00af3ac`）**：
> - **口径 A — PID `50664`（62.2s 稳态，2 running + 1 waiting）**：整进程单核 CPU 从 `20.4%–40.9%` 降至 **`6.63%`**（R1 `7.88%` / R2 `6.33%`），Tk 主线程从 `5.1%–7.2%` 降至 **`1.93%`**，GDI 从 `983–991` 降至 **`501–502`**（减半且零泄漏），USER 稳定 `108 → 108`，WS 从 `166–170 MB` 降至 **`146.5–149.3 MB`**，`false_waiting_input = 0`。
> - **口径 B — PID `40324`（多面板展开深剖口径）**：`Total WS 179.66 MB` / `PrivateUsage 147.52 MB` / **`Private WS 140.92 MB`** / `GDI 1,001` / `USER 442`；10s 单核 CPU **`9.003%`**（`metered-monitor` `3.570%`、`agent-activity-monitor` `3.570%`、`TK_MAIN` `1.863%`，其余 10 线程为 `0%`）。该实证揭示 Python+Tk+全量堆常驻的物理瓶颈，直接促成 Owner 拍板 `D-19` 全量重写 Rust 原生应用。

| 指标项 | `c0a0eae` 优化前实测基线 | 原定目标 SLA（`Perf Batch 1`） | `main @ 00af3ac` 优化后实测 |
| :--- | :--- | :--- | :--- |
| 重载实机整进程单核 CPU（180 `agy` + 211.5MB Orca DB） | **`20.4%–40.9%`**（空载基线 `19.7%–21.1%`；Tk 主线程 `5.1%–7.2%`） | **`<= 4.0%`** 单核（常规空载 `< 1.0%`） | **PID `50664` 稳态 `6.63%`**（R1 `7.88%`/R2 `6.33%`，Tk 主线程 **`1.93%`**，降幅 `67%–84%`）；**PID `40324` 多面板深剖 `9.003%`**（`metered` `3.570%` + `agent` `3.570%` + `TK_MAIN` `1.863%`）；残余轮询开销随 `D-19` 转由 Rust 原生彻底根除 |
| 进程内存与句柄（WS / Private / GDI / USER） | WS `166–170 MB`；GDI `983–991` | GDI 零泄漏（`0.0 / 10min`） | **PID `50664`**：WS **`146.5–149.3 MB`**、GDI **`501–502`**（零泄漏）、USER **`108→108`**、`false_waiting_input=0`；**PID `40324`**：Total WS `179.66 MB` / PrivateUsage `147.52 MB` / **Private WS `140.92 MB`** / GDI `1,001` / USER `442` |
| `build_view_state` / `+1 event` 增量重建（28,733 事件） | `build_view_state 66.6ms`；`+1 event 225ms`（`run_incremental_rebuild p50=111.2ms`） | **`<= 10ms`**（`max <= 20ms`） | **`build_view_state 0.21ms`**（加速 `317×`）；**`+1 event 1.18ms`**（加速 `191×`），超额达标 |
| `build_token_stats("30d")` | `p50 = 178.6ms` / `max = 199.7ms`（`7d = 67.7ms`） | **`<= 8ms`** | **冷算 `0.90ms`**（加速 `198×`）/ **缓存命中 `0.02ms`**（加速 `8,930×`），超额达标 |
| 热日志轮询（`MeteredLogReader` / `AgentLogWatcher`） | `22.9ms`（`max 58.6ms`）/ `8.0ms` | 均 **`<= 2.5ms`** | 热冷分级与 `os.path.normcase` 已合入 `ecf9031`；PID `40324` 10s 深剖揭示高频 `stat` 轮询仍占 `agent-activity-monitor` `3.570%`，随 `D-19` 改 Rust 事件驱动彻底消除 |
| Orca 211.5MB DB 稳态命中 / WAL 变更 | 稳态 `17.4ms`（1s 硬过期）/ WAL `16.6+17.4ms` | 稳态命中 **`<= 0.5ms`** / WAL 变更 **`<= 4–5ms`** | **稳态命中 `0.55ms`**（下降 `96.8%`），`EXPLAIN QUERY PLAN` 命中 `hidden=0` 部分索引回归全绿 |
| 进程检测单轮（`sample` + `evaluate`） | `14.6ms + 17.7ms = 32.3ms`（`Toolhelp32` `13.36ms`） | 合计 **`<= 8.0ms`**（`evaluate <= 2.0ms`） | **`detector.evaluate 1.46ms`**（加速 `12.1×` 达标）；对照微基准实测 `NtQuerySystemInformation(5)` 为 `13.36 → 6.27ms`（其中 `ctypes` 解码仅 `1.53ms` / `0.10%` 单核，直接证伪 `PyO3` 同进程收益） |

#### 7.2.3 窗口拉伸流畅度与主线程交互响应 SLA（`Implemented (main @ 00af3ac)`）

| 指标项 | `c0a0eae` 优化前现状 | 原定目标 SLA（`Perf Batch 2`） | `main @ 00af3ac` 优化后实测 |
| :--- | :--- | :--- | :--- |
| 窗口边界跟随 / 内容重绘合批 | 掉帧、无 `WM_ENTERSIZEMOVE` 门控 | 窗口边界 **`>= 60 FPS`**；重绘合批 **`<= 30 FPS`（`16–33ms`）** | 自动化回归门禁已绿（`test_perf_batch2_ui_resize.py` 60 次连续 `<Configure>` 0 `update_idletasks` / 0 新建字体），Python 版已功能冻结 |
| 拖动期同步 `update_idletasks()` / 新建 `tkfont.Font` | `_apply_wrap` `max 33.9ms` / 趋势图逐像素新建字体 | **严格 `0` 次**（仅 Stage-B `settle` 允许必要收口） | **严格 `0` 次**（`test_perf_batch2_ui_resize.py` 60 次连续 `<Configure>` 硬断言全绿） |
| 松手高清定帧收口（`WM_EXITSIZEMOVE` `settle`） | 50ms 延迟面板爆发 `30–45ms`、松手跳变 | **`P95 <= 80ms`**（硬上限 `<= 120ms`）；0 白闪/0 黑边/0 跳变 | 自动化回归门禁已绿（`test_perf_batch2_ui_resize.py` 60 次连续 `<Configure>` 0 `update_idletasks` / 0 新建字体），Python 版已功能冻结 |
| 灵动岛展开/收起 morph 单帧耗时 | `6.4ms`（`max 24.1ms`） | **`P95 <= 12ms`** | 自动化回归门禁已绿（直调 `DwmSetWindowAttribute` 去除 `update_idletasks`），Python 版已功能冻结 |
| `DesktopWidget` 8 方向缩放单帧（`QuotaCard`） | `5.88ms`（`4.7–7.3ms`，16ms 饥饿） | 60Hz 零饥饿、**`p50 <= 4.0ms`** | **`QuotaCard` Stage-A `1.71ms`**（加速 `3.4×`，超额达标） |
| UI 主线程单帧阻塞（Hiccup）上限 | 切 30d `179–200ms`、开 Agent 设置 `42–51ms` | **`P95 < 16ms`** / **`P99 <= 50ms`** / **`>100ms = 0 次`** | 30d 统计已压至 **`0.90ms`（缓存命中 `0.02ms`）**、Agent 探测异步化、Tk 主线程稳态 **`1.93%`**；其余分位随自动化回归门禁已绿（`test_perf_batch2_ui_resize.py` 60 次连续 `<Configure>` 0 `update_idletasks` / 0 新建字体），Python 版已功能冻结 |
| 高频交互首帧响应（托盘 / 折叠 / 切 Tab / 首开设置） | 托盘 `0–100ms` 轮询盲区、`Shell_NotifyIconW` 同步 RPC | 托盘 **`<= 50ms`**、折叠 toggle **`<= 30ms`**、切 Tab **`<= 40ms`**、首开设置 **`<= 120ms`** | `Shell_NotifyIconW` 异步解耦、`PostMessageW` 唤醒与几何延迟落盘已合入 `57f294d` + `00af3ac`；自动化回归门禁已绿，Python 版已功能冻结 |
| 连续 `200` 次拉伸 GDI 句柄净增量 | 未覆盖拉伸回归 | **`0`**（维持稳态 `0.0 / 10min`） | **`+0`**（200 次连续拉伸零泄漏回归全绿，稳态 GDI `501–502`） |

#### 7.2.4 Rust 原生应用目标资源红线（Owner 拍板 `D-19` & 架构冻结契约 `D-21`）

> 依据项目主人 Item 92 拍板（`D-19` / `D-20`）与 Architect-Designer Item 97 冻结契约（`D-21`），跳过 Python 瘦身过渡，直接启动共享核心 `tpm-core` + Windows 原生 **`Win32 + CreateDIBSection (32bpp 预乘 BGRA) + tiny-skia CPU AA + 纯 DirectWrite (dwrite.dll)`** 外壳 `tpm-win` 全量重写（本机原型实测 3 窗并发仅 **`2.31 MB PrivWS / 6 GDI / 0 GPU DLL`**，稳态 `0.686 ms` / 实时拉伸 `2.383 ms`，全应用预估 **`7.5–11.5 MB PrivWS`**）；以 `main @ 00af3ac`（含 `1,680+` 既有测试用例）作为功能与数据契约 **Golden Oracle** 基准。

| 指标维度 | Python 基线（`main @ 00af3ac`：PID `50664` / PID `40324`） | Rust 原生全量目标红线（`D-19` / `D-21`） | 验证与验收口径 |
| :--- | :--- | :--- | :--- |
| **任务管理器 Private WS** | `~115 MB`（PID `50664`）/ `140.92 MB`（PID `40324`） | **`AC-R10-14` v1.2 DPI 感知物理三联硬门禁**：`active_private_ws_mb <= 12.0 + single_dib_mb`（**`100% DPI` 收紧至 `14.25 MiB`**，`200% DPI` 为 **`20.98 MiB`**）、`hidden_private_ws_mb <= 11.5 MiB`、`(active_private_ws_mb - hidden_private_ws_mb) <= single_dib_mb + 1.5 MiB` | `--m3-telemetry` + 任务管理器「内存（专用工作集）」实测（`b3206df` `200% DPI` 实测 `17.836/20.984 MiB`、`hidden 8.793 MiB`、`delta 9.043 MiB` PASS），严禁 `EmptyWorkingSet` 伪瘦身 |
| **进程 Total WS** | `146.5–149.3 MB`（PID `50664`）/ `179.66 MB`（PID `40324`） | **`18–28 MB`** | `QueryWorkingSetEx` / Process Explorer 逐页核验（3 窗原型实测 `9.84 MB`） |
| **稳态单核 CPU（空闲 / 活跃）** | 空闲重载 `6.63%`（PID `50664`）/ 多面板 `9.003%`（PID `40324`） | 空闲 **`< 0.05%`**（`M2`/`M4` 空载门禁 `< 0.2%`）/ 活跃 **`0.2%–0.5%`** | 60s 稳态与 2–3 活跃 Agent + 本地代理压测实测；`SharedPulseClock` 固定 `125 ms (8 Hz)` 且空闲/拉伸期自动停表 |
| **GDI 句柄占用** | `501–502`（PID `50664`）/ `1,001`（PID `40324`） | **`< 30 GDI`**（`M2` 4 微载体目标 **`< 20 GDI`**，200 次拉伸净增 `0`） | **`CreateDIBSection (32bpp 预乘 BGRA) + tiny-skia CPU AA + 纯 DirectWrite (dwrite.dll)`** 管线（3 窗原型实测 **`6 GDI / 0 GPU DLL`**），42 枚品牌 PNG 统一解码至进程级 `tiny_skia::Pixmap` 池（`0` GDI 对象），零 `PhotoImage`/GDI 位图囤积 |
| **便携发行包体** | 解压 ~75–90 MB / ZIP ~28–35 MB | **`4–8 MB`** 单二进制/极简包体（`D-21` Release 目标 **`4–6 MB`**，`M3` 门禁 `<= 6 MB`） | MSVC Release + `opt-level="z"` + LTO + strip 静态构建，零 Python/Tk/Pillow 运行时 |
| **冷启动至首屏耗时** | `~1.5–2.8 s` | **`< 250 ms`**（`M3` 首帧门禁 **`< 150 ms`**；`agent-hook` 零 GUI 极速分发 **`< 10 ms`**） | 冷启进程至托盘+悬浮卡首帧绘制完成；`tpm-win` `main()` 第 1 行拦截 `agent-hook`/`--self-check` 零 GUI 初始化 |
| **窗口拉伸与交互丝滑度** | 两阶段冻结收口 | 全程 **`>= 60 FPS`**（实时拉伸 **`P95 < 5 ms`** / 120 FPS） | **`CreateDIBSection (32bpp 预乘 BGRA) + tiny-skia CPU AA + 纯 DirectWrite (dwrite.dll)`** 管线（本机原型稳态 **`0.686 ms`** / 实时拉伸 **`2.383 ms`**）：不透明窗配 `DWMWCP_ROUND 8dp + ClearType + BitBlt`，透明灵动岛/浮层配 `CreateAlphaTexture + UpdateLayeredWindow(ULW_ALPHA)` 零黑边、零 `d3d11`/`dcomp` 驱动膨胀 |
| **全功能对等与数据兼容** | 5 大能力域、`1,680+` 自动化测试 | **5 大能力域 100% 功能对等** | 6 组 Golden Oracle 黑盒 `0 diff` + 自研 `WinVaultKeyring` 双目标兼容层（禁裸用 `keyring-rs`）+ `ledger.sqlite3` WAL 只读不删幂等迁移与 `M4` 双写 `<5s` 原子回退 Python `v0.4.0` |

**Rust `tpm-win` 生产实机验收基线（`main @ b3206df`，`PROD_UPGRADE_ACCEPTED` — 现网 `PID 133584` 零触碰且与 `48bea8b` P2 公开 Windows `v0.4.0` ZIP 内置 `TokenPlanMonitor.exe` 逐字节一致；由旧 `aca8baf` / `PID 134720` 零重建原子替换，优雅停机 `164.5 ms`，`forced_kill=False`；P2 `48bea8b` 对 `rust/**`、`assets/design-tokens.json`、`.github/workflows/**` 严格 `0 diff`，涵盖 `Wave R10A..R10E` 全量落地 `D-46..D-54`）**：

| 采样项 | `main @ b3206df` 实测值 | 对比目标红线 / 状态 |
| :--- | :--- | :--- |
| 单文件 `+crt-static` `release-win` 独立产物 / 校验 | **`4.777 MiB`**（`5,008,896 B`，`FileVersion 0.4.0.0`，PE Subsystem `2`；距 `5.85 MiB` / `6,134,169 B` 软顶余量 **`1.073 MiB`** / `1,125,273 B`；SHA-256 `341C1676F73523565F7793030891A1FC62B281E8405618B535F62816AAF55FFA`；`11` PE 静态导入描述符，`0` 禁用 DLL、`0` GPU / `VCRUNTIME140` / `winmm`；`hook_warm_ms=7.87`、`cold_quit=31.52 ms`） | `<= 5.85 MiB` 软红线 / `<= 6.00 MiB` 硬红线（`verify_release_gates ok=true`，PASS） |
| 代码规模与冻结边界审计（`48bea8b` 复核 `b3206df`） | **`446`** `.rs` / **`174,032`** LOC / max **`600`** LOC（唯一触顶：`rust/crates/tpm-core/src/schema/config.rs`）/ **`0`** 文件 `>600 LOC`（`tpm-core` `157/59,771`、`tpm-ffi` `2/531` [`0 diff`]、`tpm-oracle` `9/3,694` [`0 diff`]、`tpm-win` `278/110,036`）；`layered_shadow.rs` **`116 LOC` (`0 diff`)**、`rust/Cargo.lock` **`0 diff`**（`0` 新 crate）、`rust/**` / `assets/design-tokens.json` / `.github/workflows/**` `0 diff` vs `b3206df`、`docs/development.md` `0 diff`；`docs/brand-guidelines.md` **`134` 行 / `14,936 B` LF**、`assets/design-tokens.json` **`349` 行 / `10,305 B` LF**、`THIRD_PARTY_NOTICES.md` **`375` 行 / `20,731 B` LF**、`README.md` **`442` 行 / `49,898 B` LF**、`README.en.md` **`499` 行 / `56,294 B` LF**、`assets/app.ico` **`27,755 B`**、**`42`** 品牌 PNG、`site/` 已于 `48bea8b` 同步上线（`26` 基础图标含 `zcode`） | `<= 600 LOC` 红线全绿 |
| 测试与安静微基准套件（`b3206df`） | 工作区 **`608/0`**、`tpm-win --all-features` **`412/0`**、`tpm-ffi` **`3/0`**（`8/8` 导出）、`oracle` **`184/0`**、`pytest`（`test_architecture.py` + `test_brand_icons.py`）**`20 passed, 2 skipped`**（`test_architecture.py` 单独 **`13/13`**）、**`123/123`** 双目录 ClearType PNG（`30` 分层 + `93` 不透明，vs `aca8baf` `0 diff`，`10,889` 次 FG 轮询 `0` 抢焦）；`--m2-telemetry` **`7.246 MiB` / `0.0% idle` / `resize_p95=2.594ms`**；`--m3-telemetry`（`200% DPI`）`active_private_ws_mb=17.836/20.984 MiB`、`hidden=8.793 MiB`、`delta=9.043 MiB`、`active_gdi=28`、`resize_p95=2.76ms`、`backing_released_on_hide=true`；`--render-bench` **`10.555 MiB` / `42` icons / `resize_p95=2.678ms`**；`--scroll-bench` **`4.46/5.567ms` / `wheel_burst_renders=1`** | `4/4` 基准 `all_pass=true` & 全门禁 PASS |
| 76.48s 稳态遥测（`PID 133584`） | 单实例（`alive_failures=0`）；avg CPU **`6.947%`** 单核 / **`0.347%`** 全核（`20` 逻辑核）；Total WS **`31.70–34.50 MiB`**；Private **`13.12–17.09 MiB`**；**`GDI` `16/16`（`delta 0`）** / **`USER` `14/14`（`delta 0`）**；`Handles 315–348`（`delta -33`） | 稳态零泄漏 / `< 30 GDI`（达标） |
| 载体、依赖、焦点、日志、DB 与备份完整性 | 灵动岛可见且含 `WS_EX_NOACTIVATE`、桌面卡按 `widget.json` 隐藏态启动、主窗独立类图标（`HICONSM=0x64BF13F3`、`HICON=0x6EAE126B`）；**`52`** 运行时模块（**`0`** GPU / `VCRUNTIME140` / `winmm`）、`tpm_ffi.dll` 缺席；**`OWN_FOCUS_STEALS = 0`**（`2,666` 次轮询）；`NotifyIconSettings 135 -> 135`（`delta 0`）；`app.log` **`3 INFO / 0 WARN / 0 ERROR / 0 FATAL / 0 PANIC`**（`fatal.log` 不存在）；`ledger.sqlite3` 只读 `PRAGMA integrity_check ok`；`0` 孤儿进程；**`16/16`** `.bak-*`、`3/3` 受保护目录、`3/3` `.pre-*`、`14/14` 冻结快照完好 | 零禁依赖 / 零抢焦 / 零错误（达标） |
| 架构、Oracle 与快照清点（`b3206df`） | `184` Golden Oracle fixtures（`suite1`: 30 / `suite2`: 28 / `suite3`: 30 / `suite4`: 38 / `suite5`: 28 / `suite6`: 30）、`68` 内置单价规则、`14` 内置 Agent、**`9`** 开放配置 Hookup CLI、**`123`** `ui-snapshot` 场景、`161` 冻结 Python `mypy` 源、`pytest tests/test_architecture.py` **`13/13`** 全绿 | 全量 PASS |

**Option A 双 Release Profile 策略（`D-42`，`Implemented (Wave R8-1/R8-1b @ 4decf0d；b3206df 最新验证 4.777 MiB)`）**：

- **`[profile.release]`（`rust/Cargo.toml:52-57`）**：维持 `opt-level = "z"`、`lto = "fat"`、`codegen-units = 1`、`strip = true` 与默认 **`panic = "unwind"`**，严格保障 `tpm-ffi`（`extern "C"` `catch_unwind` 跨边界防展开 + `stress_ffi` + `cl /W4 /WX`）、`tpm-oracle`（`184/184`）与工作区测试正常运行。
- **`[profile.release-win]`（`rust/Cargo.toml:68-70`）**：`inherits = "release"` + **`panic = "abort"`**，专用于构建独立 `target/release-win/tpm-win.exe`（最新 `b3206df` **`5,008,896 B` / `4.777 MiB`**，余 **`1.073 MiB`** / `1,125,273 B`；历史前代 `41de164` 为 `4.455 MiB`、`0390c1a` 为 `4.430 MiB`、`4decf0d` 为 `4.345 MiB`），一次性剔除 **`1,729,486 B`（`27.5%`）** MSVC 展开表膨胀并根除跨 C 栈 `WndProc` panic unwind UB；完整保留 `fatal.log` panic hook、子包 `opt-level` 继承（`tiny-skia=3`、`tiny-skia-path="s"`、`tpm-win="z"`）、`atomic_io.rs::with_external_config_lock_dyn`、`Cargo.lock 0 diff`、静态门禁 `tests/test_architecture.py::test_rust_release_win_panic_abort_guardrails` 及 `rust/scripts/{build_release,verify_release_gates}.ps1`（软顶维持 **`5.85 MiB` / `6,134,169 B`** 不变，硬顶 `6.00 MiB`）。

### 7.3 安全与隐私不可逾越红线

1. **只读本地数据铁律**：所有外部 SQLite 强制 `open_sqlite_readonly`（URI `?mode=ro` + `PRAGMA query_only = ON`），只读白名单包含 `%APPDATA%\orca\orchestration.db`（经 `core/orca_orchestration.py` 仅读 `dispatch_contexts`/`worker_dispatches`/`worker_presence`/`worker_dock_delegations`/`bot_requests` 结构化 ID 与状态列，**严禁读取 `body`/`progress_note`/`spec`/`prompt`/`message` 等任务正文**）；全部扫描路径前置 `is_unsafe_path()` 防符号链接与 Windows Junction 逃逸；严禁读取聊天正文与代码。
2. **网络访问白名单与防 SSRF**：仅访问固定官方 HTTPS 地址、用户显式配置的 HTTPS 兼容端点与本机 `127.0.0.1` / `codex app-server`；禁止重定向泄露 Key、禁止 `user:pass@host`、DNS pinning 阻断内网跳转。
3. **凭据与写入安全**：`CredentialVault` 双端优先原子写 `plan:<id>:credentials` JSON 对至 OS 凭据库（Win 旧键 `plan:<id>:ak/sk` 仅只读兼容）；`D-51` 扩展 `slots_hookup.rs` 按范围/域名哈希隔离存储并实现零回填 `ES_PASSWORD`、仅草稿可显/自动重锁与 `EditFieldSpec`/`Credentials` 脱敏 `Debug`；`D-49` 检测到 `ZCode` 存活时硬拦截写入 `provider_config.json`；`D-52` 无头 `codex app-server`/`agy --no-server usage --json` 强制 `CREATE_NO_WINDOW`、超时与进程树回收且零读 `~/.codex/auth.json` 与 Google OAuth；所有外部配置写入必经路径安全校验 + 外部锁 + 时间戳备份 + `0600` 原子替换（Windows 依赖目录 NTFS ACL，文档明示勿放多人可写共享目录）。
4. **诊断与导出脱敏**：`build_redacted_diagnostics` 零密钥；CSV 导出统一防公式注入；零遥测上报。
5. **非阻塞安全卫生备注**：Owner 可选按需手工清理 Windows 凭据管理器中 Wave R1 之前遗留的调试凭据键（命名模式 `metered_<8hex>:api_key`；本文档与日志零实际值记录）。

---

## 8. 版本路线图、在研特性与既有文档漂移追踪

### 8.1 四态版本路线图

| 阶段 / 版本 | 状态 | 核心交付范围 | 验收门禁 / 退出条件 |
| :--- | :--- | :--- | :--- |
| **`v0.4.x` Python 全量基线 + IA 收口 + Track 1–3 + 误报修复（`main @ c0a0eae` → `00af3ac`）** | `Frozen Oracle (Python v0.4.x)` | ① 5 套餐/配额源、14 内置 Agent + `agent_discovery_probe.py`、7 项本机只读 Token 日志（11 类来源过滤）、5 类按量 API + 本地代理、4-CLI 声明式切源与官网 14 Agent 墙（`0f421be`）；<br>② **IA 收口 Batch A+B（`ad4c835`）**：双端统一 5 页签命名、统一折叠原语（`ui_tk/tk_collapsible.py` / `macos/collapsible.py`）与 L1/L2 标准分层、按量页顶 `proxy_error` 横幅、按量模型拆解直跳（Win 拆分 `popup_metered_rows.py`）、`core/hookup_presets.py` + 双端 `hookup_source_bar.py` 双向套餐直连与 3 处接入缺陷修复；<br>③ **Track 1+2（`fdea529`）与 Track 3（`f7305a7`）**：`core/orca_orchestration.py` + `agent/orca_fusion.py` 跨引擎父子树、5 阶段 `waiting` 状态机、双端 Agent 空间自适应、Win11 中性灰 + 原生 `8px`/`4px` DWM 圆角 + 矩形 Fluent 三键 + 全量 AA、`settings_agents_page.py` 3 列网格与 AA 探测点；<br>④ **误报修复（`c0a0eae`）**：移除 Orca `live+settled`、`detector` 300s、Hook 12s 三类误报 `waiting("等待输入")` 路径，修顶层 `sleptAt > reopenedAt` 与中性「等待中」兜底文案；自 `00af3ac` 起按 `D-19` 进入功能冻结维护期，仅修严重 Bug 并保留全量 `1,680+` 测试作为 Rust 重写的 Golden Oracle 基准 | `test_architecture` 12/12、`mypy` **161** 源（29 `ui_tk/` + 5 `macos/`）0 errors、`ruff` / `compileall` / Win 全量 `pytest` 全绿、独立只读盲审全通过 |
| **Perf Batch 1（`ecf9031`）+ Perf Batch 2（`57f294d`）+ Batch 2 主线程自旋/GDI 热修（`00af3ac` / `61f0a85`）** | `Implemented (main @ 00af3ac)` | ① **Perf Batch 1（纯后端，`ecf9031`）**：新增 `metered/token_stats_cache.py` 承接历史日桶预聚合与 `TokenStatsSnapshot` 缓存，`reconciler.py` / `state_builder.py` 复用汇总消除逐秒重扫；180 个 `agy` 目录热冷分级与 `os.path.normcase` 替换 `Path.resolve()`；Orca SQL 显式 `hidden=0` 命中部分索引并增量跳过未变行 `json.loads`；`agent/detector.py` / `core/process_utils.py` O(1) 短路与单次预分词；<br>② **Perf Batch 2（纯 UI，`57f294d`）**：新增 `ui_tk/resize_coordinator.py`（per-Toplevel `LiveResizeCoordinator` + 全局唯一 `66ms SharedPulseClock`，纳入 `pyproject.toml` 使 `mypy` 达 **161 源**）；拦截 `WM_ENTERSIZEMOVE`/`WM_EXITSIZEMOVE`/`WM_SETTINGCHANGE`/`WM_APP+1` 并设 `WS_CLIPCHILDREN`；落地 `T-01`–`T-06` 两阶段拉伸、`Shell_NotifyIconW` 异步解耦、`ui_events.py` 帧预算、几何延迟落盘、Agent 异步探测与 `60s` 缓存；<br>③ **主线程自旋与 GDI 热修（`00af3ac` / `61f0a85`）**：修复 `ensure_wake_sink` 早于 `tk.Tk()` 时的 `WM_APP_WAKE` 自激空转与 `aa_text` 秒级 `PhotoImage` GDI 泄漏 | `tests/test_architecture.py` 12/12、`mypy` **161** 源 0 errors、`test_perf_batch1_backend.py` 与 `test_perf_batch2_ui_resize.py`（含 60 次 `<Configure>` 0 `update_idletasks` / 0 新建字体与 200 次拉伸 GDI `+0`）全绿，§7.2.2–§7.2.3 实测已回填，独立只读盲审通过并已合入 `main @ 00af3ac` |
| **Batch 2b（`popup_agents` `session_key` 对象池化）** | `Deferred (YAGNI)` | 原计划在 `popup_agents.py` 为活跃 Agent 行引入按 `session_key` 复用的行对象池；当前通过组键不变跳过重建已达成稳态 GDI `501–502` 与 200 次拉伸 `+0`，且 Python `v0.4.x` 已按 `D-19` 功能冻结，暂缓实施 | 如无严重 Python 维护回归不再重启 |
| **Rust 原生重写 `M0–M4` & Wave R5（历史里程碑）** | `Implemented (main @ b3206df)` / `PROD_UPGRADE_ACCEPTED` | Wave R1–R5（`8904f40..5c65a74`）完成 4-crate 工作区重写、Orca 5 层静默 Bot 防御（`D-27`）、Token Stats 3 类简化（`D-28`）、Gate `#9` 零下划线、Gate `G3` 全端图标、Design System 2.0、Dynamic Island 2.0 与 8 层 `layered_shadow.rs`（`116 LOC`）、主窗即时零惯性滚轮 + CJK 灰度修正（`D-29`） | 已于前代生产基线通过验收并由 Wave R6 承接升级 |
| **Wave R6 悬浮卡自适应、Obsidian `L2` 灵动岛与排版阶梯（历史里程碑：`c6f3acb`）** | `Implemented (main @ b3206df)`（历史合入 `c6f3acb`） | 落地悬浮卡动态 `WM_GETMINMAXINFO` 下限与 3 档自适应重排（`D-30`）、3 层色阶容器与全天候黑曜石墨色灵动岛 `L2` `#14161B` + `openclaw 89/72`（`3.106:1`）（`D-31`）、纯整数 4 档排版阶梯与 DirectWrite 校准（`D-32`）、常驻无干扰测试窗规约（`D-33`）；前代于 `c6f3acb` 验收并已由 Wave R7 升级替代 | 已由 Wave R7 承接升级 |
| **`P1 Wave R7` — Sequoia 视觉/触感语言、灵动岛存活与全载体绑定闭环（历史里程碑：`ec7f69c`）** | `Implemented (main @ b3206df)`（历史合入 `ec7f69c`） | 落地 `DI-01..09` 灵动岛存活契约（`D-34`）、活跃/待子代理父 Orca Bot 青绿英文 `"Bot"` 徽标（`D-35`）、展开态 `#0E1015` 3 类 Token 条与闲置今日合计（`D-36`）、macOS Sequoia 2-stop 渐变 / 微动效 / 全局浅灰清理 / 全载体绑定与安全修复（`B-04`/`B-05`/`B-21`/`L1-P0-1..3`/`validate_plan_base_url`，`D-37`）；前代于 `2026-12-26` 历史合入 `ec7f69c` 并已由 `P1.5 Wave R7-Icon`（`6c2e6c5`）承接升级 | 已由 `P1.5 Wave R7-Icon`（`6c2e6c5`）承接升级 |
| **`P1.5 Wave R7-Icon` — Obsidian Gauge 统一品牌图标（历史里程碑：`6c2e6c5`）** | `Implemented (main @ b3206df)`（历史合入 `6c2e6c5`） | `f8ee636` / `6c2e6c5`（3/3 全票签收）：`rust/` 4-crate 工作区 **`309`** `.rs` / **`122,167`** LOC / max **`600`** LOC / `0` 文件 `>600 LOC`；落地 **`D-41`**（单源 SVG、`assets/app.ico` `36,335 -> 26,641 B` `-9,694 B` `9/9` RGBA32 `ct=6`、`assets/app.png` `512×512`、`assets/brand/app_icon_1024.png` `1024×1024`、`scripts/build_macos.py`、`render/app_icon.rs` `204 LOC` 7 载体、`window_class.rs` `HICONSM != HICON`、偏好「关于」卡、托盘 6 点钟单状态点）；于 **`PID 121944`** 原子升级常驻（`6,125,568 B` / `5.8418 MiB`，净减 `-8,192 B`，软上限余量 `-8,601 B`） | `verify_release_gates ok=true`、`banned_dlls=[]`、`--m3-telemetry active_gdi = 28 < 30`（`cycle_gdi/user_delta = 0`、`resize_p95 = 3.588 / 3.708 ms`）、79.14s `OWN_FOCUS_STEALS=0`、`GDI 20 / USER 14`、`Priv 12.07–13.89 MiB`、`0.111%` 系统 CPU |
| **`P2 Site-R7` — Astro 7.4 Sequoia 官网重构（历史前代：`09092e5`）** | `Implemented (main @ 09092e5 · 历史前代)` | 历史前代站点部署（`SITE_DEPLOY_ACCEPTED`，`09092e5`，35 文件限于 `site/**`：4 枚旧 Obsidian Gauge 站点图标、`6c2e6c5` 双主题 `760×620` 截图、Astro `7.4` Sequoia `v1.1-frozen` 重构、`pages.yml` run `51838092711` `success`）；已由 `P2 Site-R9`（`main @ 48bea8b`）升级替代 | 已由 `P2 Site-R9`（`48bea8b` / Run `52451308733`）升级替代 |
| **`P3 Wave R8-0 / R8-1 / R8-1b` — 多模型 Plan 在线模型目录、合规防误扣、4-CLI 闭环与双 Release Profile（历史前代：`4decf0d`）** | `Implemented (main @ b3206df)`（历史合入 `4decf0d` / 前代 `PID 113500`） | `b19557c`（`R8-0`）、`90503df`（`R8-1`）、`4decf0d`（`R8-1b`）：落地 **`D-38`–`D-40`、`D-42`**；前代 `338` `.rs` / `134,557` LOC / `73` 快照 / `4,556,288 B`（`4.345 MiB`）；已由 `Wave R8-2`（`0390c1a`）承接升级 | 已由 `Wave R8-2`（`0390c1a`）承接升级 |
| **`P3 Wave R8-2`（Option A）& 整体 `P3 Wave R8` 收官（历史前代：`0390c1a` / `PID 122384`）** | `Implemented (main @ b3206df)`（历史合入 `0390c1a` / 前代 `PID 122384`） | `950e129`（`R8-2A`）+ `0390c1a`（`R8-2B`，含 `21cf722` 盲审修复）：`OpenCode` 第 5 CLI 写入器（`518 LOC`、`7×5` 矩阵）、5-CLI 固定锁序批量同步与全量逆序回滚、`batch_rollback.rs` 预检 + `BatchRollbackJournal`、「批量同步多端」卡片 / `148dp` 确认滚槽 / 3 态诚实横幅、统一 `HookupEnv`、`palette.accent` 边框、`R8-1` `P2-1/P3-1/P3-2`、`R3-L2`、`81` 快照；前代 `352` `.rs` / `139,684` LOC / `4,645,376 B`（`4.430 MiB`）；已由 `P1 · Wave R9`（`41de164` / `PID 125336`）承接升级 | 已由 `Wave R9`（`41de164` / `PID 125336`）承接升级 |
| **`P1 · Wave R9`（`R9-0`..`R9-4`，历史前代：`41de164` / `PID 125336`）— 5-L1 全高侧栏、三层 Token、10 项动效、单缓冲统一与中文折行收口** | `Implemented (main @ b3206df)`（历史合入 `41de164`） | 落地 **`D-43..D-45`**：5 项 L1 全高侧栏 + 独立 `MainTab::Hookup`、三层 Token、10 项动效、`R9-3` 单缓冲统一、`R9-4` 中文折行；前代 `361` `.rs` / `145,651` LOC / `4,670,976 B`（`4.455 MiB`），已由 `Wave R10A..R10E` 承接升级 | 已由 `Wave R10A..R10E`（`b3206df` / `PID 133584`）承接升级 |
| **`Wave R10A`（`5c1cf54`）— 柔棱曜石图标、五载体 Apple HIG 柔化与 Bug #3 透视根治** | `Implemented (main @ b3206df)` | 落地 **`D-46`/`D-47`**：`app.ico` `27,755 B` + 7+1 品牌图标（`42` PNG）+ `downsample_box_premul`；双阶段 `overlay.rs` 零透视 + `EditHost` 遮挡 + `6` 弹窗翻转 + `Esc` 对称；5 载体柔化、`10` 双重内缩清零、`3->1` 分割线、`36` 热点、`104` 快照 | 已合入 `5c1cf54` 并由后续子波次承接升级 |
| **`Wave R10B`（`3242ae8`）— Plan-First 9-CLI 一键接入、`ZCode` 硬拦截与 `WinVaultKeyring` 遮罩持久化** | `Implemented (main @ b3206df)` | 落地 **`D-48`/`D-49`/`D-51`**：`FR-COMP-08` `4/4` 实证新增 `Kimi Code` / `ZCode v4.0.0 provider_config.json` / `MiniMax Code` / `Qwen Code`（共 **9 CLI**），`matrix_table.rs` `207 LOC`、`hookup_prefs.json` 持久化、陈旧草稿覆盖修复、`ZCode` 运行态硬拦截、分域/域名哈希凭据持久化 + 零回填 `ES_PASSWORD` + 自动重锁（`M-MET-AKSK` 延后）；`PICT 48/48`、`112` 快照 | 已合入 `3242ae8` 并由后续子波次承接升级 |
| **`Wave R10C`（`01e9250`）— Codex / Antigravity 无常驻进程刷新与诚实离线 UX** | `Implemented (main @ b3206df)` | 落地 **`D-52`**：Codex Tier 1 `codex app-server`（`6s/4 MiB`）+ Tier 2 Orca 回退；Antigravity Tier 1 3 处发现修复 + `GetExtendedTcpTable` `tcp_ports.rs` + Tier 2 `agy --no-server usage --json`（`15s/1 MiB`，`agy server` 保持 `inactive`）+ Tier 3 诚实离线缓存/`"重置待确认"`/每账号 `"上次更新"` + `0 -> >0` 早刷；`115` 快照 | 已合入 `01e9250` 并由后续子波次承接升级 |
| **`Wave R10D`（`9d936fe`）— 计时统一、子代理命名去重与双端固定栅格** | `Implemented (main @ b3206df)` | 落地 **`D-53a/b/c`**：统一 `MM:SS`/`HhMM` 活跃 `1s` 走表 + `snapshot_received_at` + `0x3045` 零空闲 `KillTimer` + `UNIX_EPOCH` 修复；2–3 字中文角色徽标 + `Brand · Workspace/CustomName` + `#1/#2` + `is_orphan`；`agent_row_grid.rs`（`119 LOC`）灵动岛 5 列（`52/42dp`）与主窗 6 列（`56/42dp`）定宽对齐、弱色 `—`（U+2014）、`57.5dp` 子行图标中心；`118` 快照 | 已合入 `9d936fe` 并由 `Wave R10E` 承接升级 |
| **`Wave R10E`（`aca8baf` R10E-1 + `b3206df` R10E-2 · Live `PID 133584`）— 动效丝滑度与动态相位图标** | `Implemented (main @ b3206df)` / `PROD_UPGRADE_ACCEPTED` | 落地 **`D-54`**：`M-01..M-11` + `ULWIndirect Phase 2`、`.max(10)`（`15ms/64Hz` / `30ms/32Hz`，`0 timeBeginPeriod`）、`R-A`/`W-A`/`W-C` 单调相位图标、`SharedRenderer` 单 `48×48` 微缓冲（`9.0 KB`）、`scroll_anim.rs`（`wheel_burst_renders=1`）、`overview_quota_anim.rs`、`0.00%` 空闲 CPU；**`446`** `.rs` / **`174,032`** LOC / **`123`** 快照；`PID 133584` 零重建替换 `PID 134720`（`164.5 ms`，**`4.777 MiB`** / `5,008,896 B`） | `608/0` 工作区 / `412/0` `tpm-win` / `4/4` 基准 `all_pass` / `184/0` Oracle / `tpm-ffi 3/3` / `pytest 20 passed, 2 skipped` / `123/123` PNG / 76.48s `OWN_FOCUS_STEALS=0`、`GDI 16/16`、`USER 14/14`、`CPU 0.347%` 全核 |
| **`P2 · Windows Rust v0.4.0 公开正式发版 + Site-R9 / README*.md / docs/brand-guidelines.md / THIRD_PARTY_NOTICES.md`** | **`Implemented (main @ 48bea8b)` / `P2_DEPLOY_ACCEPTED`** | 按 `D-56a/b/c` 两阶段无竞态发版（`rust/**` / `assets/design-tokens.json` / `.github/workflows/**` 相对 `b3206df` 严格 `0 diff`，现网 `PID 133584` 零触碰）：① 增量上传 Windows 3 文件纯净便携 ZIP `TokenPlanMonitor-0.4.0-win64.zip`（**`2,641,877 B`**，SHA-256 `856fec8b522073d89d3a56aa446f4d877d1478013399786b4c74fe3ff224e1e0`，内置 `TokenPlanMonitor.exe` `5,008,896 B` / `4.777 MiB` 源自 `b3206df` 与现网逐字节一致）+ `.zip.sha256`（`99 B` 纯 ASCII LF）至既有 `v0.4.0` Release（保留 macOS DMG `f4568bc`，tag 零移动，`release.yml` `0` 触发）；② **`Site-R9`** 刷新上线（`4.777 MiB` / `9` Hookup CLI / `D-46` 柔棱曜石图标 / `D-51`–`D-54` / `123` 快照 / `26` 基础图标含 `zcode` / 洁净 `920×640` 截图 / `og-zh.png` 已汉化「灵动岛」，严格排除未发布 `Wave R11`）；③ 实测刷新 `docs/brand-guidelines.md`（**`134`** 行 / **`14,936 B`** LF）、`THIRD_PARTY_NOTICES.md`（**`375`** 行 / **`20,731 B`** LF）、`README.md`（**`442`** 行 / **`49,898 B`** LF）、`README.en.md`（**`499`** 行 / **`56,294 B`** LF） | `pages.yml` Run **`52451308733`** `completed / success`（`build 1m11s` / `deploy 11s`）、在线 `verify:manifest` & `verify:release` `exit 0`、4 资产 HTTP 200/206、8/8 实网渲染 HTTP 200（`0` 控制台/外域错）、5/5 品牌/Sprite 资产 HTTP 200、`dist 714,223 B`（7/7 性能预算 PASS）、`18/18` Playwright+Axe `SITE_FG_STEALS=0`、6/6 高分目视 PASS（`0B/0H/0M/4L/5I`） |
| **`P2.5 · CI Hygiene`** | **`Ready / Next`** | 清理遗留 Python Ruff `9` 处告警、`AppKit` `importorskip` 与 `w6_build` 过期文案断言；引入 `paths-filter` 隔离（**保留 `tests/test_architecture.py` 跨栈常驻必跑**）；补齐 `rust-windows` CI 作业；**自 `P2.5` 起启用 P0–P2 研测新流程**（PM 整轮需求收口、调研与契约类 Item 冻结即结单 `Done`、单波次共享验收单含 OpenSpec 风格 Delta 与冻结前机检硬指标、隔离分支 UI 快速复核 + QA 门禁签收后再合入 `main`） | `ci.yml` 全矩阵绿灯（跨栈 `test_architecture.py` 常驻 + `rust-windows` 门禁通过） |
| **`P3 · Wave R11`（`v1.1-frozen · D-55a/b + D-57`）— 概览/Token Bento、6 套双主题配色与横向实时拖拽居中舒适列** | `Contract Frozen (v1.1-frozen · D-55a/b + D-57 · Queued after P2.5)` | 严格排在 `P2.5 CI Hygiene` 之后并执行 **P0–P2 研测新流程**：不新增第 6 项一级导航，`概览` 与 `Token 统计` 双页齐步升级为 Apple HIG Bento 仪表盘（「Bento 看板 / 经典单列」切换 + `<700dp` 自动单栏）+ 6 套可选双主题配色（3 项 WCAG/AAA 色板锁：`teal` Light `btn_fill` `#0B6E65`、`hc` Light `#083EA0`/`#353840`、`hc` Dark `#78C8FF`+`#000000`，告警恒定、灵动岛恒 `#14161B`）+ `D-57` 宽屏居中舒适列（`Settings 880dp` / `Hookup 1040dp + 3×3` / `Dashboard 1440dp`、`920×640` 默认 `0 px diff`）、模态 `SC_SIZE` 实时拖拽重绘、`Size` 合并、`History`/`Tokens` 工具栏限宽 + 已完成 `R11-0` `CONDITIONAL_GO` SQLite 索引（`idx_events_model_ts`）；含 `R11-pre-split` Commit #1 | `AC-R11-01..12` 与 18 行真值表全绿、`resize_p95_ms < 5.0 ms`、`+0 GDI`、`release-win <= 5.85 MiB`、`184/184` Oracle `0 diff`、`fg_steals == 0` |
| **`P4 · Maintenance / Backlog` — GLM/MiniMax 配额、`M-MET-AKSK`、`docs/development.md` `M3`、Site-R9 `L-01..L-04`、macOS `tpm-ffi` 与远期规划** | `Planned` / `Deferred (YAGNI)` | 智谱 GLM / MiniMax 配额监控（`A-07`/`A-08`，`FR-COMP-08`）；按量 AK/SK 补框 `M-MET-AKSK`（按 `D-51` 延后）；`docs/development.md:23-29` `M3`（P2 未改动）；可选官网视觉打磨 **`L-01..L-04`**；按 `D-20` 将 `tpm-ffi`（`8` 导出）领域接线延后至 macOS 14+ M4 真机收尾；按修订后 `D-11` 保留 `英文界面`、`macOS 开机自启（Login Item）` 与 `商业代码签名 / Apple 公证` | 独立立项前核实官方端点/真机环境与维护成本 |

### 8.2 既有文档与官网漂移纠偏清单（相对 `main @ 48bea8b`，官网现网 `48bea8b`）

| # | 漂移来源与精确位置 | 当前漂移内容 | `main @ 48bea8b` 已核实代码事实 | 严重度 | 状态 / 计划消化批次 |
| :-: | :--- | :--- | :--- | :-: | :--- |
| 1 | `README.md` & `README.en.md` 14 Agent / 7 日志源 / 4-CLI | 曾仅列 6 Agent 与 2-CLI | Wave R3-C 已更新为 14 Agent、7 只读日志源与 4-CLI（现已扩至 9-CLI） | 高 | **已消化（`d721615` / `48bea8b`）** |
| 2 | `site/src/styles/global.css:20` | `.eyebrow` 曾强制 `text-transform: uppercase;` | Wave R4 已移除 `text-transform: uppercase;` | 低 | **已消化（Wave R4）** |
| 3 | `README.md`、`README.en.md`、`site/src/content/{zh,en}.ts` | **`M1`**：曾展示旧指标 `5.74 MiB` / `6,021,120 B` | 已统一同步至 `4.777 MiB`（`5,008,896 B`）/ `Priv 13.12–17.09 MiB` / `GDI 16 / USER 14` | 中 | **已消化（`48bea8b` · `P2_DEPLOY_ACCEPTED`）** |
| 4 | `README.md`、`README.en.md`、`site/src/content/{zh,en}.ts` | **`M2`**：曾写旧 Hermes `model.{base_url,api_key/key_env,api_mode}` | 双端文档与官网均已更新为 Rung 3 具名 `providers.tpm-*` + `model.{provider,default}`（零修改 `.env`） | 低 | **已消化（`48bea8b` · `P2_DEPLOY_ACCEPTED`）** |
| 5 | `README.md` / `README.en.md` 凭据表 & 彻底清除步骤 | 曾保留旧 Windows 凭据键描述及漏提 Claude Code Hook 卸载说明 | 已同步 `WinVaultKeyring` `plan:<id>:credentials` 与 Hook 卸载说明（`README.md` `442` 行 / `README.en.md` `499` 行） | 中 | **已消化（`48bea8b` · `P2_DEPLOY_ACCEPTED`）** |
| 6 | `docs/development.md:23-29` | **`M3`**：第 29 行仍误称 `ui_tk/`、`macos/` 未入 `mypy`；且**未收录 `rust/` 4-crate 工作区**构建/测试/`oracle_diff.py` 指南 | `pyproject.toml:61-109` 已纳入 **29 个 `ui_tk/` + 5 个 `macos/`**（全量 **161** 源文件）；`rust/` 工作区已达 **`446`** `.rs` / **`174,032`** LOC（P2 期间 `docs/development.md` 严格 `0 diff`） | 中 | **待独立文档同步 / `P4` 维护** |
| 7 | `site/src/data/release.json` & `docs/images/*.png` | **`M4`**：曾滞后于 macOS（`v0.3.0` vs `v0.4.0`）且静态图过期 | Windows `v0.4.0` ZIP（`2,641,877 B`）+ `.zip.sha256` 已增量挂载至 `v0.4.0` Release，在线 `verify:release` `exit 0`；`docs/images/*.png` 已刷新（含新 `hookup-9cli.png`、`island-expanded.png`，移除 `settings-claude-code.png`） | 提示 | **已消化（`48bea8b` · `P2_DEPLOY_ACCEPTED`）** |
| 8 | `site/**` 与 `README.md` / `README.en.md` | **`N1–N8`**：`README*.md` 侧曾遗留旧版 4 维 Token 与旧指标术语 | `site/**` 与 `README*.md` 均已全量同步 `D-28` 3 类 Token 口径、`D-46` 图标、`4.777 MiB`、`9` Hookup CLI 与洁净实拍图 | 中 | **已消化（`48bea8b` · `P2_DEPLOY_ACCEPTED`）** |
| 9 | `docs/PRD.md` §9.3 / §9.4 / §9.8 | **`N9`**：PRD 内部 `qoder` `monochrome` 误写 `false`、§9.4 残留旧 4 维/`1.84M`、§9.8 截图清单过期 | `brandIcons.ts:58` 实为 `monochrome: true`；§9.4 已严格对齐 `D-28` 3 类 `输入 / 输出 / 缓存读` | 低 | **已消化（PRD `v1.11`）** |
| 10 | `site/src/content/{zh,en}.ts` | **`S1`**：官网曾展示 `P1.5` 顶栏截图、`5.84 MiB`、`67` 场景、`4` CLI | **`Site-R9` 已于 `48bea8b` 上线**（`4.777 MiB` / `123` 场景 / `9` Hookup CLI / `26` 基础图标含 `zcode` / `D-46` 图标 / `D-51`–`D-54` / `og-zh.png` 已汉化「灵动岛」；**Gate 0 诚实保持零宣称未发布的 `Wave R11`**） | 低 | **已消化（`48bea8b` · `P2_DEPLOY_ACCEPTED`）** |

### 8.3 P2 收官状态、P2.5 / P3 队列与热文件监控（`main @ 48bea8b`）

> **`P2`（`D-56a/b/c`）已验收上线 `main @ 48bea8b`（`P2_DEPLOY_ACCEPTED`，`pages.yml` Run `52451308733`），`PID 133584` 零触碰且与公开 Windows `v0.4.0` ZIP 内置 `TokenPlanMonitor.exe` 逐字节一致**。以下按当前排期归档后续项：

- **`P2` 已完成 + 可选后续视觉打磨（非阻塞）**：
  - `S1` / `M1` / `M2` / `M4` / `N1–N8` 已于 `48bea8b` 全量消化；
  - QA Stage 2 接受的 **4 项 cosmetic `LOW` 观察项**记为可选未来 `site/` 打磨：**`L-01`**（双列下载卡 Windows 描述多 1 行致按钮垂直偏移 ~24–30px）、**`L-02`**（ZH Hero `uiNote` 句式可更明确区分 macOS AppKit 与 Windows 原生 Rust 单文件）、**`L-03`**（macOS 下载卡底部无「从源码运行」留白略高）、**`L-04`**（EN 下载副标题孤词 `Windows.` 换行）；
  - 可选 PM `M1`（`#faq` 增补代理去重与无云端配额卡说明）与 `M4`（`D-33` 常驻不抢焦点 UX 说明）保留为未来官网微调候选。
- **`P2.5 · Ready / Next` — `CI Hygiene`（自本波起执行 P0–P2 研测新流程）**：
  - 清理旧 Python Ruff `9` 处告警、`AppKit` `importorskip` 与 `w6_build` 过期文案断言；
  - 配置 `paths-filter` 路径隔离（**强制保留 `tests/test_architecture.py` 跨栈常驻必跑**）；
  - 新增 `rust-windows` CI 作业。
- **`P3 · Wave R11`（`Contract Frozen · v1.1-frozen · D-55a/b + D-57`，排在 `P2.5 CI Hygiene` 之后）**：
  - 概览/Token 双页 Apple HIG Bento 仪表盘 + 经典单列切换 + 6 套双主题高对比配色（3 项实算 WCAG/AAA 色板锁：`teal` Light `#0B6E65`、`hc` Light `#083EA0`/`#353840`、`hc` Dark `#78C8FF`+`#000000`）；
  - `D-57` 横向实时拖拽重绘（`SC_SIZE` + RAII 防重入）、`Size` 事件合并、`responsive_column` 宽屏居中舒适列（`Settings 880dp` / `Hookup 1040dp + 3×3` / `Dashboard 1440dp`、`920×640` 默认 `0 px diff`）与 `History`/`Tokens` 工具栏限宽收口；
  - 已完成 `R11-0` `CONDITIONAL_GO`（`ddl.rs` 仅追加 `idx_events_model_ts`）并锁定 `R11-pre-split` Commit #1 与 `AC-R11-01..12` / 18 行真值表；
  - **P0–P2 研测新流程**（自 `P2.5` / `Wave R11` 起生效）：PM 整轮需求收口 → 调研/契约类 Item 冻结即结单 `Done` → 单波次共享验收单（含 OpenSpec 风格 Delta 与冻结前机检硬指标）→ 隔离分支 UI 快速复核 + QA 门禁签收后再合入 `main`。
- **`P4 · Subsequent Backlog`（排在 `P3 Wave R11` 之后）**：
  - **`Zhipu GLM` & `MiniMax` Coding/Token Plan 配额监控**（`FR-COMP-08` / `A-07`）与 `A-08` 火山方舟 Agent Plan 端点收敛；
  - **`M-MET-AKSK`**（按量 `volcengine`/`bailian` 双 AK/SK 输入框补全，按 `D-51` 延后）；
  - **`docs/development.md:23-29` `M3`**（P2 未改动，待独立文档同步）；
  - 其余低优先级遗留打磨（`page_agents.rs` 动态路径文案、UTF-8 BOM 回退覆盖、`gate9_all_112_*` 测试名同步更新至 `123` 等）。
- **持续容量与 `<= 600 LOC` 热文件监控（`48bea8b` 复核，相对 `b3206df` `rust/** 0 diff`）**：
  - `I-D1`（**`D-42` 双 Profile 裕量充足**）：`b3206df` 独立 `release-win` 为 **`5,008,896 B`（`4.777 MiB`）**，距未改动 `6,134,169 B`（`5.85 MiB`）软上限余量 **`1.073 MiB`（`1,125,273 B`）**。
  - **触顶/近顶热文件（`b3206df` 实测前 10）**：`schema/config.rs` **`600`** / `hookup/catalog.rs` **`599`** / `tests/proxy_integration.rs` **`599`** / `vault/slots_hookup.rs` **`599`** / `render/icons.rs` **`598`** / `surfaces/island_geom.rs` **`598`** / `gate_r9_sidebar_tests.rs` **`598`** / `gate_r10_tests.rs` **`598`** / `hookup/tests_r8_regression.rs` **`598`** / `surfaces/menu.rs` **`597`**；**重点跟踪与 `R11-pre-split` 预定拆分文件**：`history_filters.rs` `596` / `tokens_share.rs` `592` / `page_hookup.rs` `591` / `card.rs` `585` / `app.rs` `584` / `overlay.rs` `583` / `island_morph.rs` `576` / `tab_overview.rs` `572` / `motion.rs` `572` / `agent_row_grid.rs` `119` / `layered_shadow.rs` `116`（`0 diff`）。

---

## 9. 产品官网与文档单一信息源（Website Single Source of Truth）

> 本章为 `site/`（Astro 静态官网）与双语 `README.md` / `README.en.md` 的唯一权威内容源。任何对外文案与数字更新必须先同步本章，再同步至 `site/src/content/{zh,en}.ts` 与 README。

### 9.1 `brand_positioning`（品牌定位与语气约束）

```yaml
brand_positioning:
  zh:
    eyebrow: "开源 · 本地优先 · 零遥测"
    title_lines: ["套餐余量，", "一眼看清。"]
    subtitle: "本地优先查看火山方舟、百炼等套餐余量与重置倒计时，并在 macOS 灵动岛（菜单内「Agent 悬浮胶囊」浮窗）或 Windows 悬浮胶囊掌握本机 Agent 动态。"
    ui_note: "应用界面目前为中文（页脚提供中英术语对照）；两端均已发布 v0.4.0，功能范围差异见下载区说明。"
    preview_caption: "界面预览 · 示例数据（展示 Windows v0.4.0 视图形态；可切换四类标签，胶囊支持待机与展开切换）"
    disclaimer: "独立开源项目，非火山引擎、阿里云、小米、DeepSeek、OpenAI、Anthropic 或 Google 官方产品。"
  en:
    eyebrow: "Open source · Local first · Zero telemetry"
    title_lines: ["Know what’s left,", "at a glance."]
    subtitle: "Local-first tracking for Ark, Model Studio, and more plan quotas and reset timers, with live agent status in the macOS Dynamic Island (the menu’s floating capsule panel) and the Windows Floating Pill."
    ui_note: "The app UI is currently Chinese-only (see the glossary in the footer). Both platforms ship v0.4.0 with different feature scopes."
    preview_caption: "UI preview · Sample data (shows Windows v0.4.0 views; switch tabs or toggle capsule states)"
    disclaimer: "Independent open-source project. Not affiliated with Volcengine, Alibaba Cloud, Xiaomi, DeepSeek, OpenAI, Anthropic, or Google."
  tone_rules:
    style: "克制、事实导向、本地优先、按平台如实区分支持范围、主动披露限制（价格核实日、外部写配置例外、未签名/未公证说明、macOS 14+ 实机未重测）"
    canonical_terms:
      zh: { macos_island: "macOS 灵动岛", windows_pill: "Windows 悬浮胶囊" }
      en: { macos_island: "macOS Dynamic Island", windows_pill: "Windows Floating Pill" }
    forbidden_claims:
      - "绝不使用「实时精准云端同步」、「自动换算 Token 总量」、「全平台免授权」、「一键托管全部 AI 工具」等夸大措辞"
      - "绝不使用两字母缩写指代 OpenClaw，统一使用 Hermes 与 OpenClaw"
      - "严禁将 Windows 称为灵动岛或使用「Windows 灵动岛」「双端灵动岛」；Windows 一律称「Windows 悬浮胶囊」（EN: Windows Floating Pill）"
      - "严禁笼统宣称 macOS v0.4.0 与 Windows v0.4.0 功能对齐（macOS v0.4.0 仅 2 云端单账号、6 Agent/3 子代理、2 计量日志源且无独立 Token 统计窗口、仅 Claude Code 1-CLI、菜单内浮窗胶囊非硬件刘海、单账号 3 列按量卡）"
      - "公开 README、官网可见文案与 OG 图中严禁出现提交号/完整或短 SHA 摘要/二进制字节数或 MiB/PrivWS/GDI 句柄数/内存/CPU 基准/Golden Oracle/快照场景数/5-L1/内部代号与 Wave R11 未发布能力宣称"
      - "严禁出现 U+2192 箭头、代码外裸下划线、「不是 X，而是 Y」或「无 X、无 Y、无 Z」三段式 AI 腔口号，以及 JSON-LD 键名误写到页面可见文本"
```

### 9.2 `authoritative_metrics`（权威统计数字双端分平台口径）

> **核实日期：`2026-12-30`**。本节严格区分「现网已上线状态」与「分支目标态」，禁止把未合入分支写成已上线：
> - **现网 `main` 已上线状态（本分支未改变）**：仓库 `main` 基线为 **`a53b2786d4602a04839fda0d51b6f03f416ced86`**；`48bea8b..a53b2786` 对 `site/**`、`README.md`、`README.en.md`、`.github/workflows/pages.yml` 均为 **`0 diff`**，因此线上 GitHub Pages 仍为 `Site-R9` 部署（`pages.yml` Run **`52451308733`**，`main @ 48bea8b`，10 屏 / 7 项顶栏 / 旧 6 FAQ，线上 `og-zh.png` `172,734 B`、`og-en.png` `174,919 B`）。Windows 公开 `v0.4.0` Release `TokenPlanMonitor-0.4.0-win64.zip`（`2,641,877 B`，SHA-256 `856fec8b522073d89d3a56aa446f4d877d1478013399786b4c74fe3ff224e1e0`，内含 `TokenPlanMonitor.exe` `5,008,896 B` 与现网 `PID 133584` 逐字节一致）与 macOS `v0.4.0` DMG（`25,281,479 B`）均保持 `0` 变动；`v0.4.0` tag 未移动，`release.yml` 未触发。
> - **分支 `docs/readme-site-user-reorg` 目标状态（本地已实现并验证，尚未合入/未上线）**：基于 `a53b2786` 的独立分支已落地 9 节精简双语 README、5 份外移用户文档、`development.md` 与 `THIRD_PARTY_NOTICES.md` 承接、官网 **6 屏 / 5 项顶栏**重构、`G0-01..G0-12` **12/12** 清零与重绘 OG 图，并通过本地确定性门禁（见 §9.9）。**本分支尚未合入 `main`、未推送 `origin/main`、未触发 `pages.yml`、未更新公网**。上线门禁顺序固定为：**UI Designer Diff-Only 快速视觉初筛 → QA Stage 1 独立签收（`APPROVE_FOR_MERGE`）→ 主人一句话二次确认 → `--ff-only` 合入 `main` 并 `git push origin main`（零 tag）触发 `pages.yml` → QA Stage 2 公网只读冒烟**。
> - **`M24` / `Phase M0` 闭环规则**：`Site-R10` 完整吸收并闭环 `Phase M0` 的 **`M24`**；签收合入后，`Phase M0` 必须对 `site/**`、`README*.md` 与全部 `docs/*.md` 保持严格 **`0 diff`**，下一次更新官网与 README 的 macOS 能力仅在 macOS 原生 Swift+Rust 正式打包发版（`Phase M2` / 独立发版波次）时触发。`docs/development.md`（原 `M3` 项）已在本分支同步更新 Windows 源码运行与快捷方式、截图再生成表与打包口径。
> - **`[待确认]` 实机边界**：`macOS v0.4.0` 范围依据发布 tag `v0.4.0`（`f4568bc`）源码核对，**macOS 14+ 实机运行表现未重测**（README 与文档已如实标注）。

| 指标键 | 指标名称 | Windows `v0.4.0` 真值 | macOS `v0.4.0` DMG 真值（`f4568bc`） | 分支 README / 官网目标口径 | 代码依据 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `quota_sources` | 套餐 / 配额来源 | **5**（火山方舟、百炼、小米 MiMo 3 云端 + Antigravity、Codex 2 本机免密钥探测），支持多账号 | **2** 云端（火山方舟、百炼），**各单账号**切换；无小米 MiMo、Antigravity、Codex 配额卡 | 全部按平台分列，禁用单一「5 个来源」笼统覆盖双端 | `providers/registry.py`；`f4568bc:providers.py` / `models.py` |
| `metered_providers` | 按量计费 API 监控 | **5** 类（火山方舟、百炼、DeepSeek、小米 MiMo、自定义 OpenAI/Anthropic 兼容端点）与 4 种卡片布局 | **2** 类（火山方舟、百炼按量），**单账号 3 列按量卡**（非多余额堆叠卡） | 卡片与差异条明示 `5 类` vs `2 类单账号 3 列卡` | `metered/providers.py`；`f4568bc:macos/card_window.py` |
| `builtin_agents` | 内置监控 Agent | **14** 个内置 Agent + 自定义关键字 | **6** 个（Claude Code、Codex、Antigravity、Cursor、OpenCode、Gemini CLI） | 14-Agent 图标墙保留 `#agents` 子锚点，副标题与脚注明示标签为 Windows 范围并列出 macOS 6 项名单 | `core/agent_prefs.py`；`f4568bc:agent_activity.py` |
| `subagent_tracked_agents` | 子代理/活动追踪器 | **5**（Claude、Codex、Antigravity、Hermes、Trae） | **3**（`claude`、`codex`、`antigravity`） | 下载差异条与 `#agents` 副标题明示 `5` vs `3` | `agent/*watchers.py`；`f4568bc:agent_log_parsers.py` |
| `local_token_log_sources` | 免代理只读 Token 计量日志源 | **7** 项（+ 本地代理计数与 Orca 归属） | **2** 项（Claude Code + Codex），**无独立 `Token 统计` 窗口或 `⌘T`** | 平台表、特性卡与 JSON-LD 均写明「独立 Token 统计窗口与 3 分类为 Windows `v0.4.0` 能力」 | `metered/log_sources.py`；`f4568bc:metered_log_reader.py` |
| `token_stats_source_filters` | Token 构成 UI 口径 | **3 类**分段（`输入`/`输出`/`缓存读`，推理内联于输出附注；来源筛选 **11** 项） | `按量监控`内嵌 **4 层**构成（输入、缓存读、输出、推理），非 3 分类独立页 | 3 分类仅描述 Windows 与已标明的 Windows 视图演示；不为 macOS 宣称 3 分类窗口 | `metered/token_sources.py`；`f4568bc:macos/metered_views.py` |
| `cli_hookup_targets` | 一键切源目标 CLI | **9** 款（Claude Code、Codex、Hermes、OpenClaw、OpenCode、Kimi Code、ZCode、MiniMax Code、Qwen Code） | **1** 款（仅 Claude Code；第 5 设置页签为 `Claude Code` 而非 `Agent 接入`；`Agent` 页仅只读复制部分 IDE 片段） | 全站统一「Windows 9 款 / macOS 仅 Claude Code」 | `hookup/targets.rs`；`f4568bc:macos/settings_window.py` |
| `agent_capsule_surface` | 灵动岛 / 悬浮胶囊载体 | `Windows 悬浮胶囊`：桌面置顶浮窗胶囊（全天候 `#14161B`），非硬件刘海 | `macOS 灵动岛`：菜单项「Agent 悬浮胶囊」开关的置顶 `NSPanel` 浮窗胶囊（按 `visibleFrame()` 定位，**非硬件刘海形态**，且**不含** `#0E1015` 3 分类 Token 凹槽与青色 `Bot` 徽标） | 统一术语 `macOS 灵动岛` / `Windows 悬浮胶囊`（EN `macOS Dynamic Island` / `Windows Floating Pill`）；Hero 4 页签演示图注标明展示 Windows `v0.4.0` 视图形态 | `rust/` island；`f4568bc:macos/agent_island.py` / `ui.py` |
| `builtin_price_rules` | 内置模型参考单价条目 | **68**（+ 自定义覆盖；内部真源，官网不在首页铺大表） | 同基线内置目录（官网不单独宣称 macOS 单价表） | 厂商档位刊例价外移至 `docs/providers-and-pricing.md`，官网仅保留链接 | `metered/pricing_catalog.rs` |
| `windows_release_binary` | Windows 包体与运行指标 | 内部实测：`5,008,896 B` / `4.777 MiB`，`FileVersion 0.4.0.0` | 不适用（macOS 为 DMG `25,281,479 B`） | **公开 README/官网/OG 一律不展示**字节数、MiB、`PrivWS`/`GDI`/`FileVersion`/CPU/内存指标，仅保留版本号、系统要求与 `.sha256` 校验下载链接 | `release.json`（`0 diff`） |
| `ui_snapshot_scenes` | 离线 ClearType 快照场景数 | 内部 `123` 场景、Oracle `184/184` 比对 | 不适用 | **公开 README/官网/OG 不展示**场景数或 Oracle 指标；`docs/development.md` 仅如实列出仓库现存预览图再生成方式 | `ui_snapshot_scenes*.rs` |
| `brand_icon_pngs` | 品牌图标与社交图资产 | 桌面端 `42` 枚品牌 PNG 不变 | 同左（`0 diff`） | 官网 `brandIcons.ts` **`26`** 枚基础 SVG `0 diff`；`app.png` `22,798 B`、`favicon-32.png` `1,327 B`、`apple-touch-icon.png` `5,288 B` SHA-256 全不变；`og-zh.png` **`177,418 B`** / `og-en.png` **`176,454 B`** 重绘 | `site/src/data/brandIcons.ts`、`site/public/` |
| `telemetry_uploads` | 遥测与第三方用量上传 | **0** | **0** | 双端一致标注零遥测、密钥仅存系统保险库 | 隐私架构红线 |

### 9.3 `capability_matrix`（能力矩阵、文档外移清单与官网 6 屏结构）

- **5 个套餐/配额来源（平台范围拆清）**：`volcengine`（云端，双端，Windows 多账号 / macOS 单账号）、`bailian`（云端，双端，Windows 多账号 / macOS 单账号；配额监控限北京地域）、`xiaomi_mimo`（云端 `tp-…`/`ttp-…` Key，**仅 Windows `v0.4.0`**）、`antigravity`（本机 `127.0.0.1` 回环免密钥探测，**仅 Windows `v0.4.0`**）、`codex`（本机 `codex app-server` 优先 + 只读会话日志回退免密钥探测，**仅 Windows `v0.4.0`**）。
- **按量计费 API**：Windows `v0.4.0` 覆盖 **5 类**（`volcengine_metered`、`bailian_metered`、`deepseek`、`xiaomi_mimo`、`openai_compatible`）与 4 种卡片布局；macOS `v0.4.0` 仅覆盖火山方舟与百炼按量的**单账号 3 列卡**。
- **CLI 切源平台范围**：Windows `v0.4.0` 为 **9-CLI**（下表 6 个可切源项 + 额外 3 个仅 Hookup 目标 `Kimi Code`、`ZCode`（含运行态硬拦截）、`MiniMax Code`）；macOS `v0.4.0` DMG **仅 Claude Code**（写 `~/.claude/settings.json` 与 `~/.claude.json`），无 Codex/Hermes/OpenClaw/OpenCode/Antigravity Hook 等写入器。
- **本机 Agent 平台范围**：下表 `Windows v0.4.0` 列对应 14 内置 Agent / 5 子代理 / 7 计量日志源 / 9-CLI 切源；`macOS v0.4.0` 列严格对应 `f4568bc` 真值（6 识别 Agent、3 子代理/活动追踪、2 计量日志源、1 CLI 写入）。

| # | 显示名 | `brandIcons.ts` Key | `monochrome` | Windows 来源微标 | Windows Token 统计 | Windows 子代理 | Windows 一键切源 | macOS `v0.4.0` 范围（识别 / 子代理 / 计量日志 / 切源） |
| :-: | :--- | :--- | :-: | :--- | :--- | :-: | :--- | :--- |
| 1 | Claude Code | `claude_code` | `false` | `Hook` | ✅ | ✅ | ✅ | 识别 ✅ · 子代理 ✅ · 计量日志 ✅ · 切源 ✅ |
| 2 | Codex | `codex` | `false` | `JSONL` | ✅ | ✅ | ✅ | 识别 ✅ · 子代理 ✅ · 计量日志 ✅ · 切源 ❌ |
| 3 | Antigravity | `antigravity` | `false` | `Hook` | ✅ | ✅ | ❌ | 识别 ✅ · 子代理/活动追踪 ✅ · 计量日志 ❌ · 切源 ❌ |
| 4 | MiMo Code | `xiaomi_mimo` | `true` | `SQLite` | ✅ | ❌ | ❌ | ❌ |
| 5 | OpenCode | `opencode` | `true` | `SQLite` | ✅ | ❌ | ✅ | 仅识别 ✅（其余 ❌） |
| 6 | Hermes | `hermes` | `true` | `SQLite` | ✅ | ✅ | ✅ | ❌ |
| 7 | OpenClaw | `openclaw` | `false`（暗底需护底托） | `JSONL` | ✅ | ❌ | ✅ | ❌ |
| 8 | Trae | `trae` | `false` | `SQLite` | 经代理 | ✅ | ❌ | ❌ |
| 9 | Qoder | `qoder` | `true` | `JSONL` | 经代理 | ❌ | ❌ | ❌ |
| 10 | Cursor | `cursor` | `true` | `进程` | 经代理 | ❌ | ❌ | 仅识别 ✅（其余 ❌） |
| 11 | Gemini CLI | `gemini_cli` | `false` | `进程` | 经代理 | ❌ | ❌ | 仅识别 ✅（其余 ❌） |
| 12 | Windsurf | `windsurf` | `true` | `进程` | 经代理 | ❌ | ❌ | ❌ |
| 13 | Kiro | `kiro` | `false` | `进程` | 经代理 | ❌ | ❌ | ❌ |
| 14 | Qwen Code | `qwen` | `false` | `进程` | 经代理 | ❌ | ✅ | ❌ |

- **`site/src/data/brandIcons.ts` 资产盘点**（共 **26 枚**基础 SVG，本分支 **`0 diff`**）：
  - 官网渲染沿用 `BrandIconSprite.astro` 内联 `<defs>` 与 `/brand-sprite.svg`；深色与浅色模式下 OpenClaw 圆形护底托均保留 `--openclaw-backing: rgba(255,255,255,0.35)`（`border-radius: 50%`），对比度 `>= 3.0:1` 门禁实测通过；灵动岛与官网 `Bot` 徽标保持无边框 tonal 样式（`--bot-border: none`）。
  - 其余模型品牌图标 `openai`、`gemini`、`doubao`、`kimi`、`glm`、`minimax`、`zcode` 等保持 `0 diff`；**已删除 `orcaHighlight` 自指网页 CSS/SVG 实现文案**。

**README 9 节 1:1 结构与瘦身红线（`D-59a`）**：

| 序号 | `README.md` H2（锚点） | `README.en.md` H2（锚点） | 内容要点与锚点兼容性 |
| :-: | :--- | :--- | :--- |
| 1 | `快速下载`（`#快速下载`） | `Quick Download`（`#quick-download`） | 双端包形态、SHA-256 校验链接与一句平台范围提醒；不内嵌 SHA 十六进制或字节数 |
| 2 | `界面预览`（`#界面预览`） | `Visual Preview`（`#visual-preview`） | 沿用既有 `docs/images/card-ark*.png`（字节 `0 diff`）并图注明示为 macOS 离线预览示例数据，链接官网 `#interface` |
| 3 | `核心能力与非目标`（`#核心能力与非目标`） | `Key Capabilities and Non-Goals`（`#key-capabilities-and-non-goals`） | 用户收益要点 + 3 条诚实非目标（不托管 Key 上云、不换算 AFP/Credits 为 Token、不宣称双端同范围） |
| 4 | `平台与支持范围`（`#平台与支持范围`） | `Platform and Support Scope`（`#platform-and-support-scope`） | 双端 `v0.4.0` 逐项对照表（`G0-01..G0-06` 全对齐）+ 百炼地域拆清链接 |
| 5 | `首次配置`（`#首次配置`） | `First Setup`（`#first-setup`） | 套餐/按量 Key 录入、首次接入预览确认与源码运行指引（链至 `docs/development.md#windows从源码运行与快捷方式`） |
| 6 | `数据位置与卸载`（`#数据位置与卸载`） | `Data Locations and Uninstall`（`#data-locations-and-uninstall`） | 目录优先级摘要、**完整 4 类新增凭据槽位 + 既有槽位**、快速卸载命令并链接 `docs/data-and-uninstall.md` |
| 7 | `隐私与安全边界`（`#隐私与安全边界`） | `Privacy and Security Boundaries`（`#privacy-and-security-boundaries`） | **固定第 7 个 H2 标题不变**，`site/src/data/site.ts` 的 `privacyZh` / `privacyEn` 书签锚点 100% 兼容；含 Codex 不碰 `auth.json` 完整承诺 |
| 8 | `常见问题`（`#常见问题`） | `FAQ`（`#faq`） | 精选安装提示、双端差异、界面中文/术语表与卸载问答 |
| 9 | `文档、开发与许可`（`#文档、开发与许可`） | `Docs, Development and License`（`#docs-development-and-license`） | 5 份外移文档 + `docs/development.md` + `THIRD_PARTY_NOTICES.md` 与 `LICENSE` 链接汇总 |

- **实测体量与禁词红线**：`README.md` **`135` 行 / `14,649 B` LF（CRLF 折算 `14,784 B`）**（上限 `<= 190` 行 / `<= 16,384 B`）；`README.en.md` **`137` 行 / `15,340 B` LF（CRLF 折算 `15,477 B`）**（上限 `<= 195` 行 / `<= 16,384 B`）。`README.en.md` 顶部提供 `docs/glossary-zh-en.md` 中英界面术语表链接。两份 README 与 `zh.ts`、`en.ts`、`make-icons-and-og.mjs` 对提交号、`PrivWS`、`GDI 16`、`Golden Oracle`、`5-L1`、`pystray`、`PLANNER_RESPONSE`、`Windows 灵动岛`、`双端灵动岛`、`\bOC\b`、`cache_write`、`缓存写`、`U+2192`、`D-`/`G0-`/`M24` 内部代号及 AI 腔口号 **0 命中**。

**外移与承接文档清单（零用户信息丢失）**：

| 文件 | 状态与体量（LF） | 承接内容与关键锚点 |
| :--- | :--- | :--- |
| `docs/user-guide.md` | 新增，`132` 行 / `16,359 B` | 首次启动、macOS 菜单栏/桌面卡/灵动岛浮窗（`NSPanel` 非硬件刘海）、Windows 主窗/托盘/桌面卡、用量与 3 分类 Token 口径、14 vs 6 Agent、历史曲线、告警通知与外观细节 |
| `docs/cli-hookup.md` | 新增，`124` 行 / `18,616 B` | 逐项预览/`.bak.*` 备份/逆序回滚/权限保护总则；9 CLI 逐工具路径与合并键（Codex `~/.codex/config.toml` 绝不碰 `auth.json`；Hermes Windows `%LOCALAPPDATA%\hermes\config.yaml` / macOS·Linux `~/.hermes/config.yaml` 不改 `.env`）；Antigravity Hook、Base URL 与端点白名单（含 `coding-intl.dashscope.aliyuncs.com`）、订阅合规提醒 |
| `docs/data-and-uninstall.md` | 新增，`146` 行 / `15,604 B` | 数据/日志目录与优先级（`TOKEN_PLAN_MONITOR_DATA_DIR` 等）、Windows 凭据管理器全槽位表（锚点 `#21-windows-凭据管理器槽位明细`）、macOS 钥匙串、外部工具写入文件清单、Windows/macOS 逐步彻底卸载命令 |
| `docs/providers-and-pricing.md` | 新增，`93` 行 / `11,525 B` | 平台支持总览、百炼北京配额监控 vs Coding Plan CLI 国际站接入拆清、火山方舟/百炼/小米 MiMo 档位刊例价（核对日 `2026-11-19` 与优惠/停售说明）、本机配额探测、按量计费与免责说明 |
| `docs/glossary-zh-en.md` | 新增，`88` 行 / `5,757 B` | 屏上中文标签与英文对照（通用标签、分平台入口如「Agent 悬浮胶囊」/「Claude Code」页签、常见菜单短语），供英文用户对照仅中文的 App UI |
| `docs/development.md` | 更新（既有文件复用，`268` 行 / `30,121 B`） | 新增 `## Windows：从源码运行与快捷方式`（锚点 `#windows从源码运行与快捷方式`：Python 源码运行 bat、原生 `cargo build --profile release-win` 与 `build_release.ps1` 暂存产物、`powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\New-AppShortcuts.ps1` 及 `-VenvPath`/`-TargetExe` 说明）；保留全部 **5 处** pytest 锚点与 `## CI 发布（打 tag 触发）`；修正 `README 截图的再生成` 为现存 6 张 PNG 的真实来源表（清除仓库本不存在的 `settings-claude-code.png`）；区分 Python PyInstaller 便携目录与公开 Rust 3 文件 ZIP |
| `THIRD_PARTY_NOTICES.md` | 更新（`386` 行 / `22,224 B`） | 顶部新增 `## Upstream Reference Index`：CC Switch 固定提交 `ef7b77dee255e2c3b9a594de454eae21476ca687`（`src-tauri/src/services/coding_plan.rs`）与阿里云百炼 CLI 固定提交 `fa8330c27862635f7d769c5488c33a06a47063d5`（含 `packages/core/src/client/acs.ts`、`packages/core/src/console/gateway.ts`、`packages/core/src/console/models.ts`、`packages/commands/src/commands/usage/`、`packages/commands/src/commands/config/agent/writers/`），注明仅作接口格式参考、非运行时依赖且不读取/修改其配置与数据库 |

**官网 6 屏与导航 / 页脚 / 交互裁定（`D-59c`）**：

- **`<main id="main">` 严格 6 个直属 `<section>`（`SiteHeader` + `<main>` 6 屏 + `SiteFooter`）**：
  1. **Band 1 — Hero（`.hero` 直属 `<section>`，页面锚点 `#top` 位于 `<body>`）**：眉标、H1、§9.1 一句话价值主张、下载/GitHub 双 CTA、无字节/DLL 细节的精简系统要求行、交互式 `HeroQuotaCard`（4 页签 `bento` / `metered` / `island` / `tokens` 全保留，键盘 `Arrow`/`Home`/`End` 循环，`[data-token-segment] === 3`，胶囊恒暗 `#14161B`，无边框 `Bot` 徽标，`.island-mode-btn >= 44px`，`.island-idle-capsule` 含 `2.16M`，图注标明示例数据与 Windows `v0.4.0` 视图形态）。
  2. **Band 2 — 3 核心用户收益（`#features`）**：3 张等宽结果卡（余量与重置一眼看清 / 按量花费与 Token 构成分开算 / 改动先预览密钥留在系统库；`>=900px` `repeat(3, minmax(0, 1fr))`，`<900px` 单列，圆角 `16px`，内边距 `22px`，正文 `<= 72ch`，无装饰编号）；**删除 `facts` 数字条与旧 4 工程卡**；JSON-LD `featureList` 解耦为 `meta.jsonLdFeatureList`（保留 **4** 条平台范围准确的能力项，`types.ts` + `BaseLayout.astro` 同步，`site.spec.ts` 的 `schema.featureList.length >= 4` 断言不降阈值）。
  3. **Band 3 — 支持生态（`#providers` + 内嵌 `#agents` 子锚点）**：`ProvidersSection` 保留 **6 张能力卡**与 **4 枚筛选胶囊**（`all / cloud / local / metered`），卡内仅图标、名称、套餐名、指标口径、双端范围与外链 `docs/providers-and-pricing.md`（**首页厂商价目表全删**），并提供 `#agents` 跳转链接；`AgentsWallSection` 保留 **14 枚**紧凑 Agent 卡并保留 `id="agents"` 子锚点、OpenClaw 圆形底托与数据钩子，删除 `orcaHighlight` 字段与 DOM 引用。
  4. **Band 4 — 真实桌面界面与本地隐私（`#interface` + `#privacy`）**：原 `id="history"` 分区正式更名为 **`id="interface"`**（H2 `真实桌面界面` / `Real Desktop Interface`），DOM 中不再有 `id="history"`；图注明确 `Windows 主窗概览预览（示例数据）` / `Windows Main Window Overview preview (sample data)`，图片沿用字节 `0 diff` 的 `history.png` / `history-dark.png` 并保留 `<source id="history-dark-source">` 与 `.history-figure` 原 DOM 钩子（`theme.ts` 与 `site.spec.ts` 选择器因此保持 `0 diff`）；同屏带下方 `#privacy` 保留 3 张隐私卡 + 外写披露（Codex 不碰 `auth.json` 原文保留）并链接 `links.cliHookup` 与 `README` 隐私锚点。
  5. **Band 5 — 双平台下载与 5 条问答（`#download` + `#faq`）**：见下方等高与差异条规则；`#faq` 收束为 **5 条** `<details class="faq-item">`（保持 `.faq-answer` 展开与键盘原生行为）。
  6. **Band 6 — 底部收口 CTA（`.closing-band`）**：单条直给下载行动横幅（清除 AI 腔口号）+ GitHub 源码次链接。
- **5 项顶栏与 3 列页脚**：桌面 `.nav-links` 与移动 `.mobile-nav-menu` 均为 `特性 #features`、`支持范围 #providers`、`隐私 #privacy`、`下载 #download`、`常见问题 #faq`（EN：`Features` / `Providers` / `Privacy` / `Download` / `FAQ`）5 项 + 主题切换 + 语言切换 + GitHub；移动端保留 `375×812` 菜单下沿不遮挡 `h1` 中心、`Escape` 焦点回落 `<summary>`、外点关闭、点 `#faq` 链接收起。页脚 `.footer-grid` 为 3 个子块（品牌简介 + 与 5 项顶栏一致的产品锚点列 + 6 项资源链接列：用户指南、中英术语对照、版本发布、源代码、隐私说明、MIT 许可证）及版权/非官方从属声明。
- **下载等高双卡与固定 `v0.4.0` 差异条（闭环 `G0-10` 与旧版视觉打磨项）**：
  - **移除 `versionLag` / `windows.tag !== mac.tag` 分支**；在双卡上方 `.download-grid` 内通栏（`grid-column: 1 / -1`）**无条件固定渲染** `.download-diff-banner[data-download-diff-banner]`（圆角 `12px`、内边距 `12px 16px`、`border: 0`、`box-shadow: none`，Light `rgba(0, 88, 184, 0.08)` 配 `#1D2433`/`#424B5C`/`#0050A8`，Dark 同时支持系统深色 `:root:not([data-theme="light"])` 与强制深色 `:root[data-theme="dark"]` 的 `rgba(112, 190, 255, 0.12)` 配 `#EEF2F7`/`#B8C2D1`/`#7CC4FF`），文案客观说明双端范围与发布时间差并链接 `docs/providers-and-pricing.md`，零提交号/字节数。
  - `>= 768px` 双列 `.download-grid` 设 `align-items: stretch`，`.platform-card` 为 `display: flex; flex-direction: column`，`.platform-middle` 为 `flex: 1 1 auto`，底部 `.platform-actions`（CTA 按钮 + 44px SHA-256 链接 + 关闭态 44px 单行 `<details class="launch-details">`）设 `margin-top: auto` 与相同 `padding-top: 20px`；两张卡子项结构序列一致，保证 `768 / 1280 / 1440 / 1920` 双卡主按钮顶边偏差 **`0px`**（375px 单列自然堆叠，不要求同排按钮同顶边）。

### 9.4 `hero_showcase_scripts`（Hero 4-Tab 脱敏演示脚本）

> 所有演示数值均为离线脱敏示例数据，须标注「示例数据 / Sample data」。`HeroQuotaCard.astro` 保留全部 4 个页签（`bento` / `metered` / `island` / `tokens`）与全部键盘、3 段 Token、恒暗 `#14161B` 与无障碍契约（本波次 `HeroQuotaCard.astro` **`0 diff`**）；**4 个页签的演示图注统一标明展示的是 Windows `v0.4.0` 视图形态**，不得被读作 macOS `v0.4.0` DMG 实机界面（macOS `v0.4.0` 无独立 Token 统计窗口，浮窗胶囊也不含 3 分类 Token 凹槽或 `Bot` 徽标）。以下文案与 `site/src/content/{zh,en}.ts` 对齐：

```yaml
hero_showcase_scripts:
  scope_note:
    zh: "界面预览 · 示例数据（展示 Windows v0.4.0 视图形态；可切换四类标签，胶囊支持待机与展开切换）"
    en: "UI preview · Sample data (shows Windows v0.4.0 views; switch tabs or toggle capsule states)"
  bento: # 页签 tab_label: zh "多套餐环形" / en "Plan Rings"
    title: { zh: "多套餐环形概览", en: "Multi-Plan Ring Overview" }
    status: { zh: "数据正常", en: "Data OK" }
    items:
      - { brand: "volcengine", window: "5 小时", remaining: 72, detail: "36K/50K AFP", tone: "success" }
      - { brand: "volcengine", window: "每月", remaining: 14, detail: "最低窗口", tone: "danger", lowest: true }
      - { brand: "bailian", window: "订阅", remaining: 42, detail: "04:00 重置", tone: "warning" }
      - { brand: "xiaomi_mimo", window: "额度", remaining: 68, detail: "cn · tp-…", tone: "accent" }
      - { brand: "codex", window: "5 小时", remaining: 91, detail: "周剩 74%", tone: "success" }
      - { brand: "antigravity", window: "本地配额", remaining: 84, detail: "127.0.0.1", tone: "accent" }
  metered: # 页签 tab_label: zh "按量多余额" / en "Metered Card"
    title: { zh: "按量多余额桌面卡片", en: "Metered Multi-Balance Card" }
    summary: { zh: "今日合计 ¥18.64 · 代理 127.0.0.1", en: "Today ¥18.64 · Proxy 127.0.0.1" }
    accounts:
      - { brand: "deepseek", balance: "¥142.80", today: "¥6.40", tone: "success" }
      - { brand: "xiaomi_mimo", balance: "¥64.20", today: "¥4.15", tone: "accent" }
      - { brand: "volcengine", balance: "¥318.00", today: "¥5.82", tone: "accent" }
      - { brand: "claude", balance: "$11.40", today: "$0.32", tone: "warning" }
  island: # 页签 tab_label: zh "悬浮胶囊" / en "Floating Pill"；Windows 悬浮胶囊演示（全天候 #14161B，支持展开与待机切换）
    tab_label: { zh: "悬浮胶囊", en: "Floating Pill" }
    title: { zh: "曜石黑悬浮胶囊（全天候深底）", en: "Obsidian Floating Pill (Always Dark)" }
    expanded_header: { zh: "Windows 悬浮胶囊预览", en: "Windows Floating Pill preview" }
    updated: "Hook · SQLite · JSONL · 进程"
    idle_capsule_text: { zh: "等待中 · 今日 2.16M" }
    sessions:
      - { brand: "orca", state: "running", subagents: "子代理 ×2", elapsed: "01:42", is_bot: true, bot_label: "Bot", tone: "accent" }
      - { brand: "codex", state: "waiting_approval", elapsed: "00:18", tone: "warning" }
      - { brand: "openclaw", state: "completed", elapsed: "00:04", tone: "success" }
      - { brand: "hermes", state: "running", subagents: "子代理 ×1", elapsed: "00:54", tone: "accent" }
  tokens: # 页签 tab_label: zh "Token 统计" / en "Token Stats"；严格 3 类构成：输入 / 输出 / 缓存读
    total: "2.16M"
    cache_hit_rate: 77.2
    dimensions: { input: 21, output: 26, cache_read: 53 } # 输出含推理 8%（内联 sub-note，零第四维、零 cache_write 文案）
    models:
      - { brand: "claude", name: "claude-sonnet-4", tokens: "980K", cache: "81.6%" }
      - { brand: "xiaomi_mimo", name: "mimo-v2.6-pro", tokens: "640K", cache: "74.8%" }
      - { brand: "deepseek", name: "deepseek-reasoner", tokens: "540K", cache: "70.1%" }
```

### 9.5 `privacy_and_write_boundaries`（隐私、只读扫描与主动写入白名单）

- **只读扫描路径（绝不写原库/原日志、绝不读对话正文）**：
  - Windows `v0.4.0`：`~/.claude/projects/**/*.jsonl`、`~/.codex/sessions/**/*.jsonl`（绝不读 `auth.json`）、Antigravity 本机回环与日志目录（只读本地规划响应 Token 计数；公开文案统一写「本地规划响应 Token 计数」，内部字段名 `PLANNER_RESPONSE` 仅允许保留在本 PRD 工程附录式说明中、不进 README/官网/OG）、`mimocode.db`（只读 SQLite）、`opencode.db`（只读 SQLite）、`~/.trae*/cli/state_5.sqlite`（只读 SQLite）、`~/.qoder*/logs/sessions/`（活动监控）、`~/.hermes/state.db`（活动监控 + 只读计量 `session_model_usage` / `sessions`，禁读 `messages` 表）、`~/.openclaw/agents/*/sessions/*.jsonl`（活动监控 + 只读计量，硬滤 `*.trajectory.jsonl`）。
  - macOS `v0.4.0` DMG：免代理计量日志仅 **2 个来源**（Claude Code 与 Codex）+ `按量监控` 4 层构成；不扫描 Windows 专属的其余日志源。
  - 网络边界：只访问用户配置的官方 HTTPS 端点（火山方舟、阿里云百炼、DeepSeek、小米 MiMo 与自定义 OpenAI/Anthropic 兼容 HTTPS 端点）及本机 `127.0.0.1` / `codex app-server` / CLI 通道；不请求 `cloudcode-pa.googleapis.com`，不读取 Google OAuth 或 `~/.codex/auth.json`，零遥测上传。
- **凭据存储与槽位**：仅 macOS 登录钥匙串 / Windows 凭据管理器（拒绝时绝不降级明文）。Windows `WinVaultKeyring` 条目 `UserName` 为槽位名，`TargetName` 为 `TokenPlanMonitor` 或 `<槽位名>@TokenPlanMonitor`；卸载手册与 README 必须完整列出套餐凭据 **`plan:{safe_id}:credentials`**（及 `plan:{safe_id}:ak` / `sk`）、推理凭据 **`plan_inference:{safe_id}:{scope_slug}`**、小米套餐 Key `xiaomi_mimo_token_plan_api_key`、按量 `metered:` 前缀 Key、接入手动凭据 **`hookup_manual:{provider}`** 与 **`hookup_manual:custom:{origin_sha256_16}`**。
- **主动写入外部配置白名单（全部需逐项预览确认 + 时间戳 `.bak.*` 备份 + POSIX `0600` / Windows NTFS 权限保护 + 失败逆序回滚）**：
  - **macOS `v0.4.0` DMG（仅 1-CLI）**：只写 `~/.claude/settings.json` 与 `~/.claude.json`（Claude Code 接入）；Antigravity Hook（`~/.gemini/config/hooks.json`）、Codex、Hermes、OpenClaw、OpenCode 等写入器均不在 macOS `v0.4.0` DMG 中。
  - **Windows `v0.4.0`（9-CLI）**：`~/.claude/settings.json`（含 `claude_restore.rs` 3-way 还原）与 `~/.claude.json`、`$CODEX_HOME/config.toml`（默认 `~/.codex/config.toml`，可选环境变量引用模式；**绝不触碰 `~/.codex/auth.json`**）、`~/.gemini/config/hooks.json`（Antigravity Hook）、**Hermes**（未设 `HERMES_HOME` 时 Windows 默认 **`%LOCALAPPDATA%\hermes\config.yaml`**、macOS/Linux 为 `~/.hermes/config.yaml`；设 `HERMES_HOME` 时写 `<HERMES_HOME>/config.yaml`；仅具名合并 `providers.tpm-*` 与 `model` 字段，**绝不碰 `.env`**）、OpenClaw 三文件合并（保持 `models.mode="merge"`、不碰 OAuth profile）、OpenCode `opencode.json` / `opencode.jsonc`（路径优先级 `OPENCODE_CONFIG` > `XDG_CONFIG_HOME/opencode/` > `~/.config/opencode/`，非破坏性合并，只清理 `tpm-*` 托管项，不碰 `auth.json` / `opencode.db`）、Kimi Code `config.toml`（`KIMI_CODE_HOME`）、ZCode `provider_config.json`（严格 JSON 校验 + **运行态进程硬拦截**）、MiniMax Code `config.yaml`、Qwen Code `settings.json`（`QWEN_HOME`）；全部受 9-CLI 固定锁序批量同步、逆序回滚、`expected_version` CAS 与 Plan 域名黑名单保护。
  - **第三方工具边界与百炼地域拆清**：从不读取或修改 CC Switch、百炼 CLI 的配置文件与数据库（上游源码仅作协议参考，固定提交见 `THIRD_PARTY_NOTICES.md`）。**百炼配额监控限定北京地域（`cn-beijing`）**；**百炼 Coding Plan 的 CLI 接入另支持国际站端点 `coding-intl.dashscope.aliyuncs.com`**——两者在 README、`zh.ts`/`en.ts`、`docs/providers-and-pricing.md` 与 `docs/cli-hookup.md` 中分开表述，不再混为一谈（闭环 `G0-12`）。
- **代理去重与数据留存**：可选本地代理仅绑 `127.0.0.1`、零正文日志，自动按 `request_id` / `responseId` / 本机代理端口去重；套餐历史与按量事件均默认本地留存 **90 天**，趋势与耗尽预测标注为本地估算。

### 9.6 `release_and_install_meta`（发布元数据与安装指引）

> **机器真源**：具体下载地址、版本号与 SHA-256 摘要以 `site/src/data/release.json` 为唯一机器真源（本波次 **`0 diff`**；构建期经 `npm run verify:manifest` 强校验）。公开页面与 README 不内嵌十六进制摘要文本或包体字节数，只提供指向 `.sha256` / `.zip.sha256` 文件的校验链接与下载按钮；PRD 下表保留内部核验哈希供发布审计对照。

| 平台 | 当前公开包（`release.json`，本波次 `0 diff`） | 系统要求（页面 requirements 行） | 安装方式 | 首次打开诚实说明（`<details>` 默认收起） |
| :--- | :--- | :--- | :--- | :--- |
| **macOS** | **`v0.4.0`**（`2026-12-02`，`TokenPlanMonitor-0.4.0-arm64.dmg` `25,281,479 B`，SHA-256 `b836b48d34e6f58506db0922d565fe9b624772018f13f47dde532d0d03c5278c` + `.dmg.sha256` `99 B`；tag `v0.4.0^{}` 维持 `f4568bc`） | `macOS 14+ · Apple Silicon · v0.4.0` | 拖入「应用程序」（DMG 内置运行时），菜单栏工具 + 桌面卡片 + 菜单内「Agent 悬浮胶囊」浮窗 | `ad-hoc` 签名、未经 Apple 公证；核对 SHA-256 后在「系统设置 > 隐私与安全性」点「仍要打开」（Open Anyway），不关闭系统安全保护 |
| **Windows** | **`v0.4.0` · SHIPPED & VERIFIED**（`2026-12-29`，`TokenPlanMonitor-0.4.0-win64.zip` **`2,641,877 B`**，SHA-256 `856fec8b522073d89d3a56aa446f4d877d1478013399786b4c74fe3ff224e1e0` + `.zip.sha256` `99 B`；严格 3 文件含 `TokenPlanMonitor.exe`、`LICENSE`、`THIRD_PARTY_NOTICES.md`；`release.yml` `0` 新触发） | `Windows 10/11 · 64 位 · v0.4.0` | 原生 Rust 单文件便携 ZIP，解压到当前用户可写私有目录后运行 `TokenPlanMonitor.exe`（无需 Python）；提供「从源码运行与快捷方式」链接至 `docs/development.md#windows从源码运行与快捷方式` | 未购买商业代码签名；确认来自本仓库 Release 且 SHA-256 一致后点「更多信息 > 仍要运行」（More info > Run anyway），不关闭系统安全保护 |

### 9.7 `faq_and_honesty_disclosures`（常见问题与诚实披露标准文案）

> 分支目标态 `#faq` 收束为 **以下 5 问**（与 `site/src/content/zh.ts` / `en.ts` 的 `faq.items` 一一对应，默认全部收起 `<details class="faq-item">`）：

1. **为什么首次打开 macOS 或 Windows 安装包会有安全提示？**（EN: `Why do macOS or Windows show a security prompt on first launch?`）：未购买商业代码签名证书（macOS DMG 为本地 ad-hoc 签名、Windows 可执行文件未签名）；只从本仓库 GitHub Releases 下载并核对同页 SHA-256 校验文件，再选「仍要打开」或「更多信息 > 仍要运行」，不要关闭系统安全保护。
2. **应用会上传我的对话内容、密钥或用量记录吗？**（EN: `Does the app upload prompts, API keys, or usage history?`）：不会。零遥测、不建云端账号，只访问配置的官方 HTTPS 接口和本机 `127.0.0.1` 回环；密钥存系统钥匙串或凭据管理器；日志扫描严格只读计数，不读对话正文、Google OAuth 或 `auth.json`。
3. **Windows 与 macOS 都叫 v0.4.0，为什么功能范围不一样？**（EN: `Both platforms say v0.4.0 — why do their features differ?`）：发布日期与代码基线不同。Windows `v0.4.0`（`2026-12-29`）为原生 Rust 版（多类套餐与本机配额、5 类按量、14 Agent、独立 Token 统计与 9 款 CLI 接入）；macOS `v0.4.0` DMG（`2026-12-02`）为较早基线（火山方舟与百炼各 1 账号、6 内置 Agent、Claude Code 单 CLI、无独立 Token 统计窗口，菜单内「Agent 悬浮胶囊」浮窗为 `macOS 灵动岛` 入口而非硬件刘海界面）。**公开答案中零提交号、字节数或内部工程指标**。
4. **CLI 接入会覆盖我原有的 Hermes 或 Codex 配置吗？**（EN: `Will CLI hookup overwrite my Hermes or Codex config? Can I roll back?`）：所有写入先逐项预览确认，先生成时间戳 `.bak.*` 备份（POSIX `0600` 或 Windows ACL 保护），失败逆序回滚；Hermes 按具名 `providers` 合并且不改 `.env`（Windows 默认 `%LOCALAPPDATA%\hermes\config.yaml`）；Codex 仅写 `~/.codex/config.toml` 且不碰 `auth.json`；ZCode 运行中拒绝写入。
5. **应用有英文界面吗？开源协议是什么？**（EN: `Is there an English in-app UI, and what license does it use?`）：应用界面目前仅中文；英文官网与英文 README 提供说明，页脚链接 `docs/glossary-zh-en.md` 中英界面术语对照表；全部源码 MIT 开源，免费使用且无需注册。

> **下轮可选增补主题（非阻塞）**：① 同时开启本地代理与本机日志的去重机制与官方日账单校准；② 为何不为 Hermes / OpenClaw 提供云端套餐配额卡（无绝对上限不虚构、重置处断线、样本不足明示「记录不足」）。

### 9.8 `visual_and_screenshot_slots`（视觉资产与截图槽位清单）

> 本轮 `Site-R10`（分支 `docs/readme-site-user-reorg`）所有非 OG PNG 严格 `0 diff`；下表仅更新槽位语义归属与说明，不改任何截图字节，也不新增 App Icon 重绘范围。

| 槽位 ID | 现有文件 | 主题要求 | 现状与生成方式 |
| :--- | :--- | :--- | :--- |
| `card_light` / `card_dark` | `docs/images/card-ark.png`（`33,229 B`）、`card-ark-dark.png`（`32,140 B`） | 浅 / 深 | **`0 diff`**：macOS 离线预览套件示例图，在 README 中明确标注为 macOS 示例预览 |
| `details_light` | `docs/images/details-ark.png`（`134,441 B`） | 深色内容 | **`0 diff`**：与 `history-dark.png` 同字节，实为 **Windows Rust 主窗概览深色预览**（示例数据），文档按真实归属标注 |
| `history_light` / `history_dark`（官网 `#interface` 槽位） | `site/src/assets/screenshots/history.png`（`135,583 B`）、`history-dark.png`（`134,441 B`）（另 `docs/images/history-ark.png` `108,714 B`） | 浅 / 深（`<picture>`，保留 `#history-dark-source`） | **`0 diff`**：用于官网 `#interface`（`真实桌面界面` / `Real Desktop Interface`）区块，图注明确写明 Windows 主窗概览预览（示例数据）；旧 `id="history"` 槽位锚点已移除，`theme.ts` 与 `.history-figure` 样式钩子 `0 diff` |
| `settings_hookup` | `docs/images/hookup-9cli.png`（`148,427 B`） | 浅 / 深 | **`0 diff`**：Windows 9-CLI 切源界面截图；仓库本无 `settings-claude-code.png`，已从 `docs/development.md` 清除失效引用 |
| `app_icon_assets` | `assets/app.ico`（`27,755 B`）、`assets/app.png`（`22,798 B`）、`assets/brand/app_icon_1024.png`（`49,230 B`）、`assets/brand/app_icon_{master,optical_16}.svg` | Obsidian Gauge（`D-46` 柔棱曜石） | **`0 diff`**：App Icon 重塑不在本波次范围，留下一波次单独评审 |
| `island_preview` | `docs/images/island-expanded.png`（`81,128 B`）+ 官网 Hero 第 3 页签胶囊交互演示 | `#14161B` 黑曜石墨色 | `island-expanded.png` **`0 diff`**；Hero 演示组件 `HeroQuotaCard.astro` **`0 diff`**，文案标明 Windows 悬浮胶囊 `#14161B` 预览（macOS 灵动岛为 `NSPanel` 浮窗、非硬件刘海、无 3 分类凹槽与 `Bot` 徽标） |
| `token_stats_preview` | 官网 Hero Token 统计演示页签 | 浅 / 深 | 保留 3 段 Token（输入 / 输出 / 缓存读）与键盘导航；文案区分 Windows 独立 Token 统计窗与 macOS 按量内 4 层展开（无独立 Token 统计窗） |
| `metered_stacked_preview` | 官网 Hero 按量余额演示页签 | 浅 / 深 | 保留按量演示；文案说明 macOS 按量为单账号 3 列卡片，Windows 为多账号按量视图 |
| `agents_settings_preview` | `site/src/assets/screenshots/history{,-dark}.png` + `#agents` / `#providers` 区块 | 浅 / 深 | 截图 `0 diff`；`#agents` 子锚点保留在 Band 3 提供方区块，6 张提供方卡与 4 个筛选（`all` / `cloud` / `local` / `metered`）保留 |
| `site_brand_icons` | `site/src/assets/brand/app.png`（`22,798 B`）、`site/public/favicon-32.png`（`1,327 B`）、`site/public/apple-touch-icon.png`（`5,288 B`）、`site/src/data/brandIcons.ts`（26 枚图标） | Obsidian Gauge（`D-46` 柔棱曜石） | **全部 `0 diff`**：`favicon-32.png` SHA-256 `e54f9ce2...5463b`、`apple-touch-icon.png` SHA-256 `249cbc68...9adf`、`app.png` SHA-256 `10874ea1...7bc8e` 重绘前后逐字节一致；OpenClaw 深色圆底托 `--openclaw-backing: rgba(255,255,255,0.35)` 与无边框 `Bot` 徽标保留 |
| `site_og_images` | `site/public/og/og-zh.png`（`177,418 B`）、`site/public/og/og-en.png`（`176,454 B`） | Sequoia + `D-46` 柔棱曜石 | **本分支重绘（未上线）**：由 `site/scripts/make-icons-and-og.mjs` 生成，`1200×630` RGBA 且 `min_alpha == 255`，复用未改动的 `site/src/assets/brand/app.png`（`88×88` @(72,72)）；副标、底栏、胶囊标题与 3 类图例严格采用冻结单 §2.3 双语诚实文案（区分 macOS 灵动岛与 Windows 悬浮胶囊），零 `#7E8799`、零 `U+2192`、零 commit SHA、零字节数、零未发布版本宣称；PIL 尺寸/alpha 与文字墨迹边界机检全部通过 |

### 9.9 官网三大自动化发布门禁

每次修改 `site/` 均须全部通过以下三项自动化门禁（本分支 `docs/readme-site-user-reorg` 已在 D-33 前台焦点与托盘零打扰监控下实测通过）：

1. **`npm run verify:manifest`**（`node scripts/verify-manifest.mjs`）：校验 `site/src/data/release.json` 格式、版本、资产名与 SHA-256 完整自洽（`npm run build` 自动前置调用）。本轮实测 **exit `0`**（`Release manifest OK: macos v0.4.0, windows v0.4.0.`），`release.json` / `release.ts` / `verify-manifest.mjs` / `verify-release.mjs` 全部 `0 diff`。
2. **`npm run check`（`astro check`）与 `npm run build`**：全量 Astro 组件与 TypeScript 严格类型校验。本轮实测 `npm run check` 为 **`28` 文件 `0 errors, 0 warnings, 0 hints`**（exit `0`），`npm run build` **exit `0`**（`ASTRO_TELEMETRY_DISABLED=1`）。
3. **`npm test`（Playwright + `@axe-core/playwright`，严格 headless）**：扩展 `BANNED_DOM_RE`（在原词基础上追加 `GDI 16`、两个内部提交短哈希、`PrivWS`、`Golden Oracle`、`5-L1` 及 Windows 端旧灵动岛误称与双端混称正则）并新增 7 项结构、预算与下载布局测试后，本轮实测 **`25/25` 通过（exit `0`，无 `skip` / `fixme` / `only`）**，原有断言强度零削弱：
   - **元数据与结构化数据**：双语（`/`、`/en/`）`<title>` / description / OG / canonical / hreflang 完整，JSON-LD `featureList.length >= 4`（由 `meta.jsonLdFeatureList` 独立供给，与首页 3 张结果卡解耦）。
   - **无障碍与键盘交互**：浅色、系统深色、强制深色重载下 **Axe WCAG 2.0 / 2.1 A/AA 零违例**（`moderate` / `serious` / `critical` 均为 `0`）；Hero `HeroQuotaCard.astro` 保留 `bento` / `metered` / `island` / `tokens` 4 页签、方向键与 Home/End 键盘循环、`#14161B` 胶囊、3 段 Token 与 `2.16M` 待机胶囊文案。
   - **响应式与锚点**：**5 视口（`375×812`、`768×1024`、`1280×800`、`1440×900`、`1920×1080`）× Light/Dark** 零水平溢出、零文本截断；6 屏 5 导航（`#features`、`#providers`、`#privacy`、`#download`、`#faq`）、`#interface`、`#agents`、页脚链接与文档外链全部可解析且页面内 ID 唯一。
   - **主题、降级与诚实 DOM**：三态主题持久化与 `#theme-color-light` / `#theme-color-dark` meta 同步顺序不变；禁用 JS（No-JS）完整可读；`prefers-reduced-motion` 下仅保留 `80ms` 颜色反馈；英文页除 `.language-link` 外零 CJK 泄漏；DOM 零 `_` 路径噪声、零 `U+2192` 箭头字符、零内部工程术语；OpenClaw 深色圆底托（`>= 3.0` 对比度）与深色表面卡 `box-shadow: none` 保持；零外部网络请求。
   - **6 屏与下载专项（新增）**：`main#main` 的直属子元素恰为 6 个 `<section>`（Hero `.hero`、`#features`、生态带 `.ecosystem-band`（内嵌 `div#providers` 与 `div#agents`）、`section#interface`（内嵌 `div#privacy`）、下载问答带 `.download-faq-band`（内嵌 `div#download` 与 `section#faq`）、收口横幅 `.closing-band`）且页面无重复 ID，顶栏导航恰为上述 5 项锚点；3 张结果卡等宽，`facts` 条、首页厂商价目表、`orcaHighlight`、`versionLag` 残留均为 `0`；`#providers` 6 卡 4 筛选正常联动；`#faq` 恰为 5 条闭合 `<details class="faq-item">`；下载双卡在 `768` / `1280` / `1440` / `1920` 视口浅深主题下 `align-items: stretch` 等高且 CTA 按钮顶部偏移差为 `0px`，固定中性蓝 `v0.4.0` 差异条在 `windows.tag === mac.tag` 时仍显示且背景色精确为 `rgba(0, 88, 184, 0.08)`（Light）与 `rgba(112, 190, 255, 0.12)`（Dark）。
   - **体积与代码红线（Node 实测 `dist/`）**：总产物 **`710,971 B`**（上限 `1,572,864 B`），JS 合计 **`1,667 B` gz**（上限 `3,072 B`），CSS 合计 **`8,181 B` gz**（上限 `12,288 B`），ZH `index.html` **`18,297 B` gz**、EN `en/index.html` **`16,757 B` gz**（上限各 `20,480 B`），WebFont **`0 B`**（共 21 个产物文件）；SVG 无嵌套 `<defs>` 与 `NaN` / `Infinity`，CSS 无 `transition: all`、`light-dark(`、`@supports`、`hero-reveal`。
4. **关联 Python 与文档静态门禁（本轮同步实测）**：`pytest -q tests/test_architecture.py tests/test_audit_fixes_w6_build.py` 全量通过且 `0 skipped`（保护行 `L208-209`、`L211-224`、`L257-261`、`L265-266` 逐字未动，仅改 `L267-269` 指向并新增 1 个纯增量测试函数）；README 行数与 UTF-8 字节数分别为 ZH `135` 行 / `14,649 B`（LF）、EN `137` 行 / `15,340 B`（LF）；跨 README、`docs/*.md` 与 `site.ts` 文档 URL 的相对链接与 GitHub 标题 slug 锚点检查 `broken_links == 0`、`broken_anchors == 0`；禁词负向扫描 `0` 命中。D-33 监控确认全部浏览器与构建子进程 `self_fg_steals == 0`、`NotifyIconSettings delta == 0`、前台窗口切换 `0` 次，生产进程 `PID 133584` 全程存活。
5. **UI Diff-Only 预览证据与发布流程硬锁**：本分支已用 headless Playwright 对 `site/dist/` 导出 24 张 PNG（`zh` / `en` 在 `1440×900` 与 `375×812` 的 Light/Dark 全页图各 4 张、`#download` 区块与下载网格特写各 8 张）及 `preview-geometry-receipt.json`，存放于 `C:\Users\zcx1219\AppData\Roaming\orca\agy-sessions\3785c1b5ec8add65e13aa3e4306f2c99\brain\186d1344-bcba-4583-9274-8344f18687c1\scratch\site_r10_preview\`。当前公网 `main` 仍为 `a53b2786`（对应已上线 Site-R9 `48bea8b`、Pages Run `52451308733`），**本波次未触发 `pages.yml`、未改动 tag / Release、未上线**；后续须依次完成 UI Designer Diff-Only 初筛（审两张新 OG 与预览截图）、QA Stage 1 独立签收、主人二次确认后，方可 `--ff-only` 合入 `main` 并推送触发部署。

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
| **D-11** | `2026-12-22`（`2026-12-23` 修订） | 英文界面与 macOS 开机自启（Login Item）定位为远期候选规划（`Planned`），商业代码签名与 Apple 公证视社区规模与成本再定；**`2026-12-23` Owner Item 111 拍板收口 `A-06`**：修订保留 Windows `tpm-win` 默认关闭、绝不自动注册的手动 opt-in `HKCU\...\Run\TokenPlanMonitor` 开机自启开关（回读归一化精确校验 `current_exe()`，见 `win32_sys/startup.rs`）。 | 兼顾便携零侵入与 Windows 用户的手动常驻需求，同时维持英文 i18n、macOS Login Item 与商业签名的低成本演进节奏。 | Owner 拍板（Item 45；Item 111 修订） |
| **D-12** | `2026-12-22`（`2026-12-26` 由 `D-43` 演进） | 窗口 IA 收口采用**保留 5 页签（`account`/`metered`/`preferences`/`agents`/`claude`）+ 页内统一折叠 + 套餐直达 Agent 接入双入口 + 跨视图模型拆解直跳**（顺手统一双端页签命名空格）。*（注：Windows Rust `tpm-win` 已于 Wave R9 `41de164` 按 `D-43` 演进为 5 项 L1 全高侧栏 + 独立 `MainTab::Hookup` + 4 枚粘性 L2 设置页签；macOS 与冻结 Python 保留 5 页签设置。）* | 零破坏 `segmentCount()==5` 与既有路由/preview 测试，避免 5→4 合并击穿 `700 LOC` 门禁，同时彻底消除重复填表与首屏过长痛点。 | Owner 拍板（Item 56；`D-43` 演进） |
| **D-13** | `2026-12-22` | 5 页签统一采用**标准分层**折叠粒度：默认折叠低预算/低额度告警、通知冷却、代理进阶、7+1 本机日志明细、汇率单价、自定义进程关键词与 4-CLI 高级项；保留 `refresh_minutes` 与 `base_url` 常驻展开；`prefs.alert_enabled` 迁回预算告警折叠区；小米 MiMo 仅官方域名显式勾选复用 `tp-` 监控 Key。 | 兼顾首屏大幅减负（`-53%` 至 `-71%`）、端点安全核对与既有 `checks_settings`/`checks_claude` 断言，同时守住 AK/SK 与 `tp-`/`sk-` 凭据安全边界。 | Owner 拍板（Item 56） |
| **D-14** | `2026-12-22` | Windows 配色收敛为 Win11 中性灰（浅 `#F3F4F6` / 深 `#1C1E24` 去深色卡片阴影留白），标题栏三键改贴右上角纯矩形 Fluent 控制键（关闭 `#C42B1C`）+ 左侧 `28×26*s` 微圆角主题键。 | 消除深色模式浅粉圆球关闭键（`#FF8791`）低对比度与正圆控制键违背 Win11 原生语义的视觉割裂，建立清晰和谐的窗口层级。 | Owner 拍板（Item 62）& 冻结契约 |
| **D-15** | `2026-12-22`（`2026-12-24` 由 `D-29` 修订） | 主窗与常规浮窗统一为 Win11 原生 `8px` `DWMWCP_ROUND` 平滑圆角（Tooltip/小下拉 `4px` `DWMWCP_ROUNDSMALL`），彻底移除 1-bit `CreateRoundRectRgn`、异色 `surface` 外角与废弃 Acrylic 路径；*（`UpdateLayeredWindow` 灵动岛胶囊半径已由 `D-29` 修订升级为 `r=17dp / 20dp`。）* | 根治圆角像素锯齿、四角玻璃楔形伪影与 `DWMNCRP_DISABLED` 合成冲突；随 Wave R4-C2/R5 迁至 `WS_EX_LAYERED` + `layered_shadow.rs` 后，灵动岛单独由 `D-29` 升级为真胶囊。 | Owner 拍板（Item 62；`D-29` 修订） |
| **D-16** | `2026-12-22` | 引入独立 `waiting` 阶段（`waiting_approval:0 > running:1 > completed:2 > waiting:3 > idle:4`，组聚合取 `min(parent, *children)`，柔和蓝灰静态语义色、严排除 `has_live_activity`/`PulseDriver`/`live_boost`/通知）+ 新建 `core/orca_orchestration.py` 与 `agent/orca_fusion.py` 只读接入 Orca `orchestration.db` 支持跨引擎父子树 + Agent 监控全端取消 `[:6]`/`max_visible=2` 硬截改为视口自适应展开，并锁定 **Track 1 → Track 2 → Track 3** 顺序实施。 | 解决主 Agent 等待消失、Orca 编排子 Worker 脱离主树及大窗口截断三大核心痛点，同时借独立模块与 3-Track 串行规避 `686–697 LOC` 共享文件撞车并守住隐私与 `<1%` 空载 CPU 红线。 | Owner 拍板（Item 62）& Architect-Designer / UI 终版冻结契约 |
| **D-17** | `2026-12-22` | 冻结 `T-01`–`T-06` 窗口拉伸流畅度与整机防卡顿优化契约，按文件零重叠拆分为 **`Perf Batch 1`（纯后端：`core/` + `agent/` + `metered/`）** 与 **`Perf Batch 2`（纯 UI：`ui_tk/` + `pyproject.toml`，新增 `ui_tk/resize_coordinator.py`）**，明确暂不做 `metered/proxy.py` SSE 重写（YAGNI）。 | 根治重载实机 `19.7%–21.1%` 单核空载 CPU、`build_token_stats(30d)` `178.6ms` 主线程阻塞与 Windows 拖动期 `<Configure>` PIL 重绘风暴，同时隔离改动面、保护 5 个 694–699 LOC 近线文件并守住全部既有硬门禁。 | PM / Architect-Designer / UI Designer 三方对齐冻结契约 |
| **D-18** | `2026-12-22` | 在 `main @ c0a0eae`（`1cc2e7e`）收紧 `waiting` 语义：移除 Orca 热租约 `live + settled → waiting("等待输入")`、`detector.py` 静默进程 `300s` 兜底与 `hooks.py`/`monitor.py` 存活 PID `completed` 满 `12s` 自动降级三类误报路径；修复顶层 `sleptAt > reopenedAt` 休眠判定并统一通用 `waiting` 回退中性「`等待中`」兜底文案。 | 消除 Orca 热租约、静默进程与已完结 Hook 持续误报「等待输入」的体验缺陷，确保仅真实协同等待子任务或显式 Hook `waiting` 才驻留等待态。 | `main @ c0a0eae`（`1cc2e7e`）实测修复 |
| **D-19** | `2026-12-22` | **跳过 Python 瘦身过渡，直接全量重写为 Rust 原生应用**（共享核心 `tpm-core` + Windows 原生 Win32/Direct2D/DirectWrite 外壳 `tpm-win`）：锁定全态资源红线 **`8–15 MB` Private WS / `18–28 MB` Total WS / `<0.05%` 空闲与 `0.2–0.5%` 活跃单核 CPU / `<30 GDI` / `4–8 MB` 单包 / `<250 ms` 冷启动 / `>=60 FPS` 拉伸**；批准补装 `rustup` + MSVC Build Tools + Win10/11 SDK（约 `4–6 GB` 磁盘）；重写期间（预估 `4–8+ 人月`）Python `v0.4.x` 主线自 `main @ 00af3ac` 起功能冻结仅修严重 Bug 并兼作 Golden Oracle 基准；联合否决 `PyO3` 同进程混合、Electron、Tauri/WebView2、WinUI 3、PySide6 及伪瘦身 `EmptyWorkingSet`。 | 四方对 PID `50664` / PID `40324` 实测证伪了 Python+Tk 击穿 `~42–52 MB` Private WS 物理地板与 `PyO3` 同进程降内存的可行性；直接以共享 Rust 核心 + 原生 D2D/DWrite 重写可在 5 大能力域 100% 功能对等前提下一次到位达成顶级原生轻工具体验，避免双阶段返工。 | Owner 拍板（Item 92）& 四方实测对齐 |
| **D-20** | `2026-12-22` | **允许 Windows 率先切向 Rust 原生方案，macOS 延后通过共享核心 `tpm-core`（`C ABI` / `UniFFI`）逐步接入**，阶段性放宽 `D-10`「双端同步发版」约束。 | 当前开发与实测环境以 Windows 为主且无 macOS 真机验证环境；先在 Windows 完成 `tpm-core` + `tpm-win` 闭环落地与 Golden Oracle 验收，再借 `tpm-ffi` 赋能 macOS AppKit / Swift，可在保质控险的同时不拖累主线交付节奏。 | Owner 拍板（Item 92，阶段性覆盖 `D-10`） |
| **D-21** | `2026-12-22` | **冻结《Rust 原生全量重写总体架构与分期交付契约（v1.0）》（细化并锁定 `D-19`/`D-20` 技术契约）**：① 实证否决硬件/软件 Direct2D + D3D11/DirectComposition，锁定 **`CreateDIBSection (32bpp 预乘 BGRA) + tiny-skia CPU AA + 纯 DirectWrite (dwrite.dll)`**（不透明窗 `DWMWCP_ROUND 8dp + ClearType`，透明灵动岛 `CreateAlphaTexture + UpdateLayeredWindow`）；② 锁定 `rust/` **4-crate 工作区**（`tpm-core` 零 UI 依赖与 `tpm-core::presentation`、`tpm-ffi` **`cbindgen` 扁平 `extern "C"` ABI** 取代 `UniFFI`、`tpm-win` 第 1 行零 GUI 分发 `agent-hook`/`--self-check` 与 M3 混合 Win32 `EDIT`、`tpm-oracle`）；③ 锁定全部零回归兼容硬约束：自研 `WinVaultKeyring` 双目标兼容层（**禁裸用 `keyring-rs`**，`UTF-16LE` 无 BOM 无 NUL，保留 `xiaomi_mimo_token_plan_api_key`）、`scope_hash` 剥离 `\\?\`、百炼 **`ACS3-HMAC-SHA256`**（非旧版 POP `HMAC-SHA1`）、精确文件名 `agents.json` / `metered/log_cursors.json`、`ledger.sqlite3` WAL 只读不删幂等迁移 + `M4` 双写 `<5s` 原子回退 Python `v0.4.0`；④ 锁定 6 组 Golden Oracle `0 diff` 门禁、`M0` 最小 `x86_64-pc-windows-msvc` 工具链与 `M0–M4` 分期交付退出标准。 | 本机实测硬件 Direct2D 单窗即占 `12.75 MB PrivWS / 55.32 MB Commit / 61 DLL`，软件 D2D 亦占 `8.55–14.95 MB` 直接击穿 `8–15 MB` 红线；而 `CreateDIBSection + tiny-skia + 纯 DirectWrite` 3 窗并发仅 `2.31 MB PrivWS / 6 GDI / 0 GPU DLL`（稳态 `0.686 ms` / 拉伸 `2.383 ms`，全应用预估 `7.5–11.5 MB PrivWS`）；同步锁定 FFI、凭据、路径哈希、签名、SQLite 迁移与 6 组 Oracle 基准可确保全量重写零回归与可逆灰度切流。 | Architect-Designer Item 97 冻结契约 `v1.0` |
| **D-22** | `2026-12-23` | **Windows 桌面悬浮卡采用零窗口控制键极简顶栏**：Floating Card 渲染 **0 个**最小化/最大化/关闭按钮；保留拖拽区、八方向缩放、矢量刷新按钮、模式/样式/`‹ 1/N ›` 翻页胶囊与主题切换；仅通过 **`Esc`**、托盘单击或右键菜单隐藏卡片；进程退出仅走托盘 **`退出`（`MenuAction::Exit`）** 或切流/回滚专用 **`--quit-running`** 优雅退出事件。 | 消除桌面 HUD 常驻卡片误触关闭导致退出整个常驻进程的风险，收紧顶栏视觉宽度并强化托盘常驻心智。 | Owner / Wave R1–R4 验收基线 |
| **D-23** | `2026-12-24` | **托盘独立隐藏所有者、悬停预览边界与单一卡片显隐开关**：使用独立隐藏顶层 `0×0` `WS_POPUP` 所有者 HWND（非 `HWND_MESSAGE`）、`TRAY_UID = 0`（禁用 `NIF_GUID`）、`NOTIFYICON_VERSION_4`、`[1,2,5,15]s` 重试与限频日志，绝不篡改注册表 `IsPromoted`；`HoverPreview`（`LOW-3`）严格限定仅由托盘悬停 `350ms` 触发；单一 `widget.visible` 字段（标签 `显示桌面悬浮卡`）双向同步托盘菜单。 | 根治托盘随隐藏/损坏卡片生命周期丢失、避免路径变更导致通知图标重复注册，杜绝悬浮卡本体误弹预览干扰交互。 | Wave R4-A（`753d05e`）验收基线 |
| **D-24** | `2026-12-24` | **严格 5 阶段 Agent/Orca 与 Python `00af3ac`/`c0a0eae` 100% 对等**：移除 `AgentPhase::Error`；彻底禁止 `lease_live -> running` 伪造；单行 `idle` 文案统一为 **`"等待中"`**（`"空闲"` 仅用于顶部 `agent_summary_pill` 0 活跃 0 等待）；*（静默 Orca Bot 过滤已由 `D-27` 叠加增强。）* | 消除僵尸会话、错误阶段分歧与两套状态文案打架，确保多引擎 Orca 协同与单代理体验完全一致。 | Wave R4-B（`64f445a`）验收基线 |
| **D-25** | `2026-12-24` | **无边框 Win11 非客户区、只写标题栏色值与纯 `tiny-skia` 分层阴影**：实现 `WM_NCCALCSIZE`/`WM_NCPAINT`/`WM_NCACTIVATE`；仅只写 `DWMWA_CAPTION_COLOR (35)` BGR（严禁 `DwmGetWindowAttribute(35)`）；`MARGINS {0,0,0,1}` 保 Win11 四边原生阴影；共享 `SETTINGS_SUBTAB_BAR_H_DP = 46.0`；DynamicIsland `margin=0` 视觉坐标磁吸；`layered_shadow.rs`（纯同心圆角矩形，0 模糊依赖，`HTTRANSPARENT`；Wave R5 已由 `D-29` 升至 8 层 `116 LOC`）。 | 根治顶部白条、最大化裁边、Win10/11 属性读取异常与分层透明黑边，在零 GPU 依赖与 `5.85 MiB` 包体内达成原生级阴影与磁吸手感。 | Wave R4-A/C2（`753d05e`/`09419e1`）验收基线 |
| **D-26** | `2026-12-24` | **确立 5 角色联合治理与独立 `Token-Monitor-QA` 隔离验收门禁**：引入独立 `Token-Monitor-QA` 角色负责隔离 Win32 + PNG + 数据往返验收，未经其通过不得执行生产升级签收与 PRD/官网终版同步。 | 以独立只读/隔离视角捕捉合成 PNG 与自测无法覆盖的实机 Win32 行为偏差（如 Wave R4–R7 全部实机回归）。 | Owner 治理规范（持续生效） |
| **D-27** | `2026-12-24` | **Orca 5 层静默 Bot 防御**：`orca_profile.rs` 解析 `bot_folder_ws_ids`，`OrcaSessionInfo` 增补 `is_bot`/`is_background`/`lease_last_renewed_at_ms`（`tpm-ffi` `0 diff`），`effective_activity_ms(info)` 将真实活跃时间与心跳 `updatedAt`/`lease.lastRenewedAt` 解耦，`orca_discovery.rs:357` `!s.is_bot` 阻断幽灵 open（`live_work == 0` 禁伪造 `running("思考中")`），移除死常量 `ACTIVE_PRESENCE` 与 `ORCA_DISPATCH_STALE_SECS`；静默 Orca Bot 从 `Overview` / `Dynamic Island` / `Desktop Card` **100% 隐藏**（`Agent 会话 (0)` / `空闲`，设置页保留探测数），`island_show_idle` 提至 L1 默认 `false`（*Windows 运行期默认值已于 `D-34` 升至 `true`，`tpm-core` Schema / Oracle 仍保 `false` `0 diff`*）。 | 根治 Orca 周期心跳（`~4.8s`）持续刷新 `updatedAt` 击穿 `3600s` TTL、导致 5 个静默 Bot 永久霸占主窗监控列表并误占 50% 空闲预算的问题，同时保留 `D-24` `"等待中"`/`"空闲"` 语义与活跃 Bot 实时可见性。 | Wave R5 验收基线（`D-34` 增补） |
| **D-28** | `2026-12-24` | **Token Stats UI 简化为 3 类核心构成（`输入` / `输出` / `缓存读`）**：推理 Token 改作输出行内 sub-note；采用 `draw_three_segment_bar`、3 等宽分栏与 `fold_three_dims` 总量守恒（对齐 `history_metered.rs:195-232` 与 Python `metered/chart.py:243`）；合并重复图例；UI 彻底移除旧版第四维展示；**底层 `ledger.sqlite3` / JSONL / 计费引擎 / `184/184` Oracle `0 diff` 100% 无损保留 `cache_write_tokens`**。 | 只读实证现网 `ledger.sqlite3` **`0 / 44,634`** 行与本地 JSONL **`0 / 28,733`** 行存在 `cache_write_tokens > 0`；简化 UI 消除长期全零噪声并提升视觉层级，同时无损兼容未来上游字段与账单计费。 | Wave R5 验收基线 |
| **D-29** | `2026-12-24`（`2026-12-25` 部分由 `D-31` 修订） | **Dynamic Island 2.0、主窗即时零惯性滚轮、Design System 2.0 与 Gate `#9`/`G3` 硬门禁**（修订 `D-15` 灵动岛圆角）：① 灵动岛折叠 `h=34dp / r=17dp` 动态宽 `176–328dp`（闲置紧凑 `132×28 / r=14dp`），展开 `392×242 / r=20dp` + `12dp` pad + `8dp` 子代理行 + `waiting_approval` 琥珀底托/`3dp` 左强调条 + 显式右对齐 5 阶段状态芯片 + **8 层** `layered_shadow.rs`（`116 LOC`、`HTTRANSPARENT` 统一于 `island_geom.rs`）+ 动态宽右边 `margin=0` 重钳 + `dwrite_grayscale.rs:149` CJK 灰度重叠修复；② 主窗即时零惯性滚轮（合批 `burst=1`、4 Tab `[body_y, viewport_bottom]` 剔除、`dwrite_cache.rs` O(1) LRU `512`、`GdiClipGuard::intersect`、批量 `DeferWindowPos`）；③ Design System 2.0（`layout_kit.rs`、`CONTENT_PAD_X_DP=16.0`、按钮居中 `<=0.5px`、WCAG `3.62:1` 关态开关）、Gate `#9` 零下划线与 Gate `G3` 全端图标（`AR-M1` 去重；*浅色灵动岛配色与 `openclaw` `20%` 微底托已由 `D-31` 升级为全天候 `#14161B` 与 `89/72` `35%`*）。 | 一次到位解决胶囊方正截断、滚轮掉帧卡顿、CJK 笔画重叠、下划线/中英混排与图标缺漏，在零 GPU/零模糊 crate 与 `5.85 MiB` 包体内达成原生级桌面质感。 | Wave R5 验收基线（`D-31` 增补） |
| **D-30** | `2026-12-25` | **Desktop Card 动态 `WM_GETMINMAXINFO` 最小尺寸底线与 3 档自适应重排（Option C）**：`tpm-core::presentation::layout::card_min_size_dp` 为单一真源，经 `ceil` DPI 缩放驱动 `WM_GETMINMAXINFO`（严格保留完整 Agent 芯片底栏，绝不隐藏/折叠）；`schema/config.rs:469` 默认校验下限 `133 -> 124`；单一共享 `widget.height` + 切模式自动扩高（钳至 `rcWork`）与 `_single_card_height` 恢复；`has_any_risk` 排除 `"ok"` 恢复 `66dp` 圆环；`min_track_cache` 全维度失效；`Compact (320–347dp)` / `Standard (348–439dp)` / `Spacious (>=440dp)` 重排，Stacked Plans/Metered 零静默丢行。 | 根治悬浮卡可被拖塌裁切、`hit_test` 失步、Stacked 越底覆盖 Agent 底栏与窄宽文本碰撞问题，对齐并超越 Python `00af3ac` 基准。 | Wave R6（`main @ c6f3acb`）验收基线 |
| **D-31** | `2026-12-25` | **3 层色阶模块层级与全天候黑曜石墨色灵动岛 `L2`**（增补 `D-14`/`D-29`）：① 浅/深 Desktop Card 采用 3 层色阶 + `1px` 边框（`D-14` 深色严格 `0` 阴影，Card `L0 = pal.surface` 保持 Gate `#7`，内槽 `r = 6dp`）；② Dynamic Island 在浅/深桌面主题下**全天候强制 `DARK_PALETTE` `#14161B` 黑曜石墨色**（`6/6` 浅色主题灵动岛快照实测全为 `#14161B`），L1 父行 `#21252F` / 子代理 `#1E192B` / 待审批 `#2A2015` + `#463118` 强调胶囊，L2 模型页脚内凹槽 `#0E1015` 按内容比例分配 Top-3 模型宽度（`DeepSeek V4 Pro` 零过早截断）；③ `openclaw` 暗底微底托提至 `89/72`（`35%`，`3.106:1 >= 3.0:1`），`+Δ` 用 `status_info_tint/text`，固定 `elapsed_col_w = 38dp`，`idle_compact` 光学居中；④ `layered_shadow.rs` `0 diff`（`116 LOC`），由调用方传 `ShadowSpec`（`0.34` 灵动岛 / `0.28` 深色 `HoverPreview`），`HoverPreview` 随桌面主题切换（`12dp` 右内边距）。 | 彻底解决浅色卡片 `#F3F4F6` 叠 `#F3F4F6`（`1.00:1`）、深色灵动岛行无边框混糊（`1.07:1`）及浅色灵动岛视觉廉价感，在零 GPU/零模糊 crate 与 `<=5.85 MiB` 包体内建立清晰 3 层视觉深度。 | Wave R6（`main @ c6f3acb`）验收基线 |
| **D-32** | `2026-12-25` | **纯整数 4 档排版阶梯与 DirectWrite 校准**：保持 `Segoe UI` + `Microsoft YaHei UI`（拉丁 `< 0x2100` 开启 `tnum`）；纯整数尺寸 **`18 / 15(14) / 14 · 12 · 11 · 10dp`**（零 `.5dp`）；CJK 次级胶囊回落 `400 Regular`；`TextRole::SubheadLatin` 修正为规范名 `"Segoe UI" 600`；复用 `IDWriteTextFormat`；启用原生 `centered = true`、动态 `max_h` 与 GDI 回退 `NumericBold`。 | 适配 `Microsoft YaHei UI` 仅具 `400/700` 双真实字重的物理现实，消除旧面名 `"Segoe UI Semibold"` 与全粗压平层级问题，并确保 `100%–200% DPI` 零裁剪。 | Wave R6（`main @ c6f3acb`）验收基线 |
| **D-33** | `2026-12-25` | **常驻无干扰测试窗规约**：统一单源 `no_activate_test_mode()`（`WS_EX_NOACTIVATE`、`SW_SHOWNOACTIVATE`、`WM_MOUSEACTIVATE -> MA_NOACTIVATE`、不抢焦点 `IsZoomed` `maximize()`/`restore()` 与无条件 `MockFocusGuard` REQ-03 回归），**零生产行为变更**；强制全量测试、基准、快照与隔离 Win32 探针达成 **`fg_steals == 0`**。 | 消除自动化测试与实机探针弹窗抢占用户前台焦点，保障多任务开发并行安全与可重复验收。 | Wave R6（历史 `c6f3acb`）验收基线 |
| **D-34** | `2026-12-26` | **灵动岛存活契约（`DI-01..09`，`Implemented (main @ 6c2e6c5)`）**：Windows `tpm-win` 运行期默认 `island_show_idle=true`（`tpm-core` Schema / Oracle 保持 `false` **`0 diff`**）；显式关闭为 `false` 时保留 `~35s` 宽限防抖；灵动岛窗口强制 `WS_EX_NOACTIVATE` / `MA_NOACTIVATE` 并忽略 `WM_CLOSE`；桌面悬浮卡 `AgentFooter` 点击直达主窗 Agents 页签。 | 避免短时无活跃会话导致灵动岛反复闪烁消失与误关常驻 HUD，同时严守 Golden Oracle 零偏差与零抢焦。 | Wave R7（`2026-12-26` 历史合入 `ec7f69c`）验收基线 |
| **D-35** | `2026-12-26` | **活跃/待子代理父 Orca Bot 英文 `"Bot"` 青绿高对比度徽标（`Implemented (main @ 6c2e6c5)`）**：仅对活跃或等待子代理的父 Orca Bot 渲染高对比度青绿英文 **`"Bot"`** 徽标（纳入 `gate9_display_text_tests.rs` 精确闭白名单；窄宽退化为 `10dp` 整数纯图标）；静默 Bot 仍严格按 `D-27` 100% 隐藏。 | 区分托管编排 Bot 与普通人工会话且不破坏 Gate `#9` 零下划线/中英混排防线。 | Wave R7（`2026-12-26` 历史合入 `ec7f69c`）验收基线 |
| **D-36** | `2026-12-26` | **展开态黑曜石墨色 `L2` 3 类 Token 条与折叠闲置今日合计（`Implemented (main @ 6c2e6c5)`）**：展开态灵动岛 `#0E1015` 内凹槽展示 **`输入 / 输出 / 缓存读` 3 类 Token 条**（严格零第四维展示）+ Top-3 模型（无 Top-3 时回退 `命中 XX%`）；折叠闲置态（`~176×28dp`）显示今日 Token 合计。 | 提升闲置态信息密度，并在不引入额外窗口高度的前提下实现主/子代理与模型用量同屏速览。 | Wave R7（`2026-12-26` 历史合入 `ec7f69c`）验收基线 |
| **D-37** | `2026-12-26` | **macOS Sequoia 视觉触感语言、全局浅灰清理与全载体绑定闭环（`Implemented (main @ 6c2e6c5)`）**：① Dark `L0 #1C1C1E→#161618` / `L1 #2A2B30→#24252A`，Light `L0 #F2F2F5→#ECEEF2` / `L1 #FFFFFF→#F9FAFB`，`ISLAND_DARK #14161B`；2-stop `LinearGradient`（零 `RadialGradient`）、`12dp` Inset Grouped 主窗、`6dp` 桌面卡内槽、Win11 原生右侧 `—/□/×`；② 全载体悬停/按压/松手微动效（`Copy` 小槽 + 收敛 `KillTimer` 零空闲 CPU）；③ 全局浅灰清理（深色 `EDIT` `PrintWindow` `8.172:1` / `gdi_delta=0`，深色 OFF `ToggleSwitch` `3.966:1 / 4.236:1`）；④ 闭环全载体绑定与安全缺陷（含 `B-04`/`B-05`/`B-21`/`L1-P0-1..3` 与单源 `validate_plan_base_url`）。 | 一次性解决桌面端“生硬/缺层次/浅灰残留”观感问题与 Track A 审计暴露的全量菜单/控件/安全绑定缺陷，同时严守 `<=5.85 MiB` 与零 GPU 依赖红线。 | Wave R7（`2026-12-26` 历史合入 `ec7f69c`）验收基线 |
| **D-38** | `2026-12-26` | **在线模型目录与多模型 Plan 一键 CLI 路由（`Implemented (Wave R8-0/R8-1/R8-1b @ 4decf0d)`）**：`R8-0/R8-1/R8-1b` 已交付 3 服务商（火山方舟 / 阿里云百炼 / 小米 MiMo）× 4-CLI MVP 路由闭环、手动刷新在线目录 + `models.json` 24h 软过期缓存 + 纯中文 3 态徽标（`实时查询 / 已缓存 / 内置目录回退`）+ `matrix.rs` 单一真源（`184/184` Oracle `0 diff`）。 | 把“拉目录 → 选多模型 → 一键安全接入”收敛为统一可回滚工作流，先稳 MVP 再扩长尾。 | `Wave R8-0/R8-1/R8-1b`（`main @ 4decf0d`）验收基线 |
| **D-39** | `2026-12-26` | **Plan CLI 路由端点安全边界（`Implemented (Wave R8-0/R8-1/R8-1b @ 4decf0d)`）**：在 Plan 一键 CLI 路由路径对 `/api/v3` 按量端点实施硬阻断，在 `metered/proxy/router.rs:251,293,305` 上线 Plan 域名黑名单，并全链路复用单源 `validate_plan_base_url` + `expected_version` CAS TOCTOU 校验。 | 杜绝将套餐 Key 误配到按量计费端点或本地代理转发引发意外扣费与凭据错投，严守防 SSRF 与白名单红线。 | `Wave R8-0/R8-1/R8-1b`（`main @ 4decf0d`）验收基线 |
| **D-40** | `2026-12-26` | **CLI 路由写前 Diff 预览、原子回滚、Claude 3-way 还原与 `R8-2` Option A 闭环（`Implemented (Wave R8-0/R8-1/R8-1b/R8-2 @ 0390c1a; Zhipu/MiniMax deferred to subsequent Backlog after P3 Wave R11 per FR-COMP-08)`）**：落地内联脱敏 Diff 与 3 项合规披露确认卡（`page_hookup_confirm.rs`）、`.bak.<ts>` 回滚、Claude Code 3-way 托管还原（`claude_restore.rs`）及闭源 IDE 只读复制（`page_hookup_ide.rs`）；**`Wave R8-2`（Option A，`0390c1a`）已交付 `OpenCode` 第 5 CLI 写入器 + 5-CLI 固定锁序批量同步 / `BatchRollbackJournal` 撤销 UI + `R8-1` 视觉打磨（`P2-1/P3-1/P3-2`）**；`Zhipu GLM / MiniMax` 依 `FR-COMP-08`（零编造白名单）延后至 **后续 Backlog（`P3 Wave R11` 之后，`[待确认]`）**。 | 将外部配置修改的可观测性与可逆性提升至零盲写标准，并严守合规红线不抢跑未核实厂商白名单。 | `Wave R8-0/R8-1/R8-1b/R8-2`（`main @ 0390c1a`）验收基线 & PM Option A 分拆 |
| **D-41** | `2026-12-26` | **Obsidian Gauge 统一品牌图标重构（`Implemented (main @ 6c2e6c5)`）**：单源 SVG（`assets/brand/app_icon_master.svg` + `app_icon_optical_16.svg`）导出 `assets/app.ico`（`36,335 -> 26,641 B`，`-9,694 B`，`9/9` 纯 RGBA32 PNG `ct=6`，剔除 `feDropShadow` 零脏晕）、`assets/app.png`（`512×512`）与 `assets/brand/app_icon_1024.png`（`1024×1024`，`scripts/build_macos.py` 直读）；共享纯 `tiny-skia` `render/app_icon.rs`（`204 LOC`）覆盖 7 个桌面载体（托盘 6 点钟单状态点 + 主窗标题栏 + 偏好「关于」卡 + 悬浮卡 + 悬停预览 + 灵动岛闲置态 + 右键菜单）及 `window_class.rs` 独立 `HICONSM=0x7395019F != HICON=0x35961227`；Release `6,125,568 B`（`5.8418 MiB`，净减 `-8,192 B`，软上限余量 `-8,601 B`），`--m3-telemetry active_gdi = 28 < 30`（`cycle_gdi/user_delta = 0`、`resize_p95 = 3.588 / 3.708 ms`），79.14s 稳态 `OWN_FOCUS_STEALS=0`、`GDI 20 / USER 14`、`Priv 12.07–13.89 MiB`、`0.111%` 系统 CPU；4 枚站点图标（含不透明 `180×180` `apple-touch-icon.png`）已于 `P2 Site-R7`（`main @ 09092e5`）交付上线。 | 统一桌面托盘/窗口/灵动岛与官网品牌心智，同时借精简图标资产为 `6,134,169 B` 软上限恢复 **`8,601 B`** 余量。 | `P1.5 Wave R7-Icon`（`f8ee636` / `main @ 6c2e6c5`，`PID 121944`）验收基线 |
| **D-42** | `2026-12-26` | **Option A 双 Release Profile 策略（`Implemented (Wave R8-1/R8-1b @ 4decf0d；b3206df 最新验证 4.777 MiB)`）**：`[profile.release]`（`rust/Cargo.toml:52-57`）保留 **`panic = "unwind"`**（保障 `tpm-ffi` `extern "C"` `catch_unwind` 边界、`stress_ffi`、`cl /W4 /WX`、`tpm-oracle` `184/184` 与工作区测试）；`[profile.release-win]`（`rust/Cargo.toml:68-70`，`inherits = "release"`，**`panic = "abort"`** + `atomic_io.rs::with_external_config_lock_dyn`）构建独立 `target/release-win/tpm-win.exe`（最新 `b3206df` **`5,008,896 B` / `4.777 MiB`**，余 **`1.073 MiB`** / `1,125,273 B`；历史前代 `41de164` `4.455 MiB`、`0390c1a` `4.430 MiB`、`4decf0d` `4.345 MiB`，较 `release` 剔除 `1,729,486 B` / `27.5%` MSVC 展开膨胀，软顶 **`5.85 MiB` / `6,134,169 B` 不变**）；明确否决 **Option C**（全工作区 `abort` 破坏 `tpm-ffi` 安全边界并引发 UB）与 **Option B**（上调软顶）；固化 6 项护栏：① `fatal.log` panic hook 完好；② `opt-level` 继承（`tiny-skia=3` / `tiny-skia-path="s"` / `tpm-win="z"`）；③ `Cargo.lock 0 diff`；④ `tpm-ffi 0 diff`；⑤ `tests/test_architecture.py::test_rust_release_win_panic_abort_guardrails`（`tpm-win`/`tpm-core` 生产 `catch_unwind == 0` 且 `release` 为 `unwind`）；⑥ `rust/scripts/{build_release,verify_release_gates}.ps1` 全面对齐 `release-win`。 | 根除跨 C 栈 `WndProc` unwind UB 并一次性释放 `1.50 MiB` 软顶空间，兼顾 `tpm-ffi` 与 `tpm-win` 各自安全语义。 | Architect 签核 & `Wave R8-1/R8-1b`（`4decf0d`）、`R8-2`（`0390c1a`）& `Wave R9`（`41de164`，`PID 125336`）验收基线 |
| **D-43** | `2026-12-26` | **Windows 主窗 5 项 L1 全高侧栏、独立 `MainTab::Hookup` 与 4 页签设置中心收口（`Implemented (Wave R9 @ 41de164)`，演进自 `D-12`）**：主窗由顶栏水平分段条升级为全高左侧栏——主组 **`概览 (Ctrl+1)` / `Token 统计 (Ctrl+2)` / `用量历史 (Ctrl+3)`** \| 细线 \| 配置组 **`Agent 接入 (MainTab::Hookup, Ctrl+4)`** 与 **`设置 (MainTab::Settings, Ctrl+5)`**；`MainTab::Hookup` 移除 `46dp` 粘性 L2 栏净增 `+94dp` 垂直视口（`clip_top=32dp`），`Settings` 收口为 4 枚粘性 L2（`套餐`/`按量`/`偏好`/`Agent 监控`，`clip_top=78dp`，含 `proxy_error` 红点）；顶栏置 Brand Lockup（`D-41` `24×24dp` + 双行字标 + `Ctrl+B`），右侧保留纯 Win11 `—/□/×` 与面包屑，底部工具槽容纳 Rail 展开、同步状态点+刷新、主题切换与 `v0.4.0` 关于页直跳；默认 `920×640dp` / 展开 `184dp` / 窄轨 `56dp`（`x >= 8dp` 避 `7dp` `HTLEFT`）/ `<800dp` 自动折叠 / `>=840dp` 恢复（`40dp` 迟滞且不覆盖 `user_collapsed`），`min_size_dp (420/540/540/640/640)`；状态持久化至 `appearance.extra["main_sidebar_collapsed"]`（`schema/config.rs` / `state.rs` / `184` Oracle / `tpm-ffi` **`0 diff`**）。 | 解决顶栏水平拥挤与设置页 5-CLI 切源深层嵌套痛点，提升高频工作流垂直视口并严守 `600 LOC` 与 Golden Oracle 零偏差红线。 | Owner Item 183（`e2101`）& `P1 Wave R9`（`main @ 41de164`，`PID 125336`）验收基线 |
| **D-44** | `2026-12-26` | **三层零堆分配设计 Token 体系、项目级品牌真源、`R9-3` 单缓冲统一与 `R9-4` 折行收口（`Implemented (Wave R9 @ 41de164)`）**：① 建立 `tpm-core/src/presentation/tokens.rs`（L1 原始常量）+ `tpm-win/src/render/surface_tokens.rs`（L2 语义/组件）+ `SideNavSpec`（L3 几何），新增 **`docs/brand-guidelines.md`**（`102` 行 / `8,469 B`）与 **`assets/design-tokens.json`**（`308` 行 / `8,810 B`）作为设计对照与 `gate_r9_3` 静态校验真源（严禁 `include_str!`/`build.rs` 入包）；② 侧栏遵守 Gate `#7` 不透明底色（Dark `#18191D` / Light `#ECEEF2` + `#FFFFFF` 抬升卡 + `#007AFF` `3×16dp` 指示条；**严禁将 Light `#007AFF` 用于任何正文文字**）；③ 清零 `main_window/` 中 `.5dp` 字号与硬编码 hex/`from_rgba8`，`ui-snapshot` 扩至 **`91`** 场景（`#82..#91`）并新增 `gate_r9_1..6`；④ **`R9-3` Option A**：`surfaces/backing.rs` 统一为单缓冲 `DibSurface` 直视 `PixmapMut`（消除双份位图，`backing_released_on_hide=true`，`--m3-telemetry 10.766–11.141 MiB`）；⑤ **`R9-4`**：确认卡页脚折行除数校准为 `11.6`（关闭 `P1-1`）并在 `wrap_zh_lines` 落地 CJK 标点禁行首（`is_cjk_no_line_start`）。 | 将视觉系统收敛为可验证的三层零堆分配单一真源，同时根除双份离屏位图开销与确认卡长文案孤立标点折行缺陷。 | `P1 Wave R9`（`R9-0` / `R9-2` / `R9-3` / `R9-4`，`main @ 41de164`）3/3 零缺陷签收基线 |
| **D-45** | `2026-12-26` | **主窗均衡 10 项平滑动效编排、零空闲 CPU 纪律与 6 项反模式红线（`Implemented (Wave R9 @ 41de164)`）**：复用单一 `MAIN_ANIM_TIMER_ID (0x3044)` 按需定时器（结算或隐藏即 `KillTimer`，稳态 **`0%` 空闲 CPU**）；系统减弱动效（`SPI_GETCLIENTAREAANIMATION`）/ `ui-snapshot` / `no_activate_test_mode` 统一 `0ms` 短路；落地 10 项均衡微动效（侧栏宽、指示条、悬停按压、`ToggleSwitch`、刷新旋转脉冲、主题微弹、折叠展开、Rail Tooltip `350ms` + `400ms` 预热、Motion `#10`）、完整键盘导航 + `2px` 焦点环，以及 `EditHost` 零闪烁隐藏 + 静态预览 + 单次 `DeferWindowPos` + 左侧水平裁剪护栏 + IME 即刻 snap；**显式禁止 6 项反模式**：首屏入场动画、图标常驻呼吸/摇摆、全局主题交叉淡入、快捷键过渡延迟、容器+子项批量 stagger、滚轮惯性及 `RadialGradient` / 双 `Pixmap` 交叉淡入。 | 在零 GPU DLL 与 `0%` 空载 CPU 预算内提供克制、跟手且无障碍友好的桌面交互反馈，杜绝花哨过动画与 `WS_CLIPCHILDREN` 闪烁。 | `P1 Wave R9`（`R9-0C` / `R9-1a` / `R9-1b` / `R9-2B`，`main @ 41de164`）验收基线 |
| **D-46** | `2026-12-28` | **统一柔和微棱曜石 App Icon 与品牌图标渲染管线（`Implemented (Wave R10A @ 5c1cf54; main @ b3206df)`）**：移除 `#7E8799` 不透明硬钢框与烤入 `feDropShadow` 阴影晕，`24px` 侧栏锁头描边 `<= 1.0px`，透明边距 `<= 6%`；更新 `assets/app.ico`（`27,755 B`，`9/9` RGBA32 `ct=6`）、`app.png`（`22,798 B`）、`app_icon_1024.png`（`49,230 B`）、`render/app_icon.rs`（`230 LOC`）；`42` 枚品牌 PNG（+7 暗色变体 + `zcode`/`zcode_dark`）统一接入 `BrandIconPool::scaled_cache` 的 `downsample_box_premul` 与单一暗底衬底逻辑。 | 消除深色硬框割裂、浅色脏晕与缩放锯齿，统一任务栏 `.ico` 与应用内 7 载体视觉语言。 | Owner Item 197 & `Wave R10A`（`5c1cf54`）验收基线 |
| **D-47** | `2026-12-28` | **五载体 Apple HIG 柔化、Bug #3 双阶段 `overlay.rs` 零透视与 `AC-R10-14` DPI 三联内存门禁（`Implemented (Wave R10A @ 5c1cf54; main @ b3206df)`）**：① 主窗/悬浮卡/灵动岛/悬停预览/托盘菜单 5 载体同步切为 Tonal Elevation + Whisper Hairline（`field_outline` `#757D8F`/`#6F7788`，清零 `10` 处双重内缩、`3->1` 分割线、`36` 布局热点）；② 新增零额外 Pixmap/GDI 双阶段 `main_window/overlay.rs`（`583 LOC`）+ `dib::swizzle_rect_in_place`，根治 6 处浮动 `FluentSelect` 与 Tooltip/Toast 透视，`EditHost` 遮挡、`4` 处翻转、`Esc` 对称，新增 `13` 浮层快照；③ 校准 **`AC-R10-14` v1.2 DPI 感知物理三联 Private WS 硬门禁**：`active_private_ws_mb <= 12.0 + single_dib_mb`（`100% DPI <= 14.25 MiB`、`200% DPI <= 20.98 MiB`）、`hidden_private_ws_mb <= 11.5 MiB`、`delta <= single_dib_mb + 1.5 MiB`。 | 根除 P0 浮层透视与视觉过锐割裂，并使高 DPI 内存门禁与物理单缓冲位图字节量严格对应。 | Owner Item 197、`AC-R10-14 v1.2` & `Wave R10A`（`5c1cf54`）验收基线 |
| **D-48** | `2026-12-28` | **Plan-First 三区 9-CLI 多选一键接入扩容（`Implemented (Wave R10B @ 3242ae8; main @ b3206df)`）**：废除水平 N-CLI `SegmentedBar`，在既有 5 CLI 基础上经 `FR-COMP-08` `4/4` 官方实证新增 **`Kimi Code`**（`config.toml`）、**`ZCode`**（`v4.0.0 provider_config.json`）、**`MiniMax Code`**（`config.yaml`）、**`Qwen Code`**（`settings.json`）共 **9 个开放配置 CLI**；`matrix_table.rs` 声明式压缩至 `207 LOC`；`hookup_prefs.json` 持久化勾选子集；修复 `apply_hookup_batch_undo` 陈旧草稿静默覆盖统一模型缺陷。 | 解除 5-CLI 水平宽度墙，使同套餐多端一键接入可扩展、可回滚且零臆造 Schema。 | Owner Item 197、`FR-COMP-08` & `Wave R10B`（`3242ae8`）验收基线 |
| **D-49** | `2026-12-28` | **`ZCode` 运行态进程硬拦截防覆写（`Implemented (Wave R10B @ 3242ae8; main @ b3206df)`）**：复用 `tpm-core/src/agent/` 进程探测检测 `ZCode.exe` / `ZCode Preview.exe` / `zcode.exe` 及 `node`/`bun` ZCode CLI，存活且勾选 `ZCode` 时写前硬拦截写入 `provider_config.json`（`0` 字节写盘），并显示纯中文内联警示与「重新检测」按钮。 | 规避 `ZCode v4.0.0` `1s` 轮询与 `provider_config.json.lock` 竞争导致的用户配置覆写损坏。 | Owner Item 197 & `Wave R10B`（`3242ae8`）验收基线 |
| **D-50** | `2026-12-28` | **Wave R10 → P2 发版/官网 → P2.5 CI → Wave R11 排期节奏（`Implemented (main @ 48bea8b)`）**：`Wave R10A..R10E`（`b3206df`）与 **`P2` Windows Rust `v0.4.0` 公开正式发版 + `Site-R9`（`48bea8b`）均已上线收官**；当前节奏为 **`P2 (Done @ 48bea8b) → P2.5 (CI Hygiene, Ready / Next) → P3 Wave R11 (v1.1-frozen · D-55a/b + D-57)`**。 | 避免在高频重构期反复重拍官网截图与发版，确保对外公开包与官网 SSOT 一次对齐并在进入新特性前先固稳 CI。 | Owner Item 197（`main @ 48bea8b` 现行节奏） |
| **D-51** | `2026-12-28` | **全链路 `WinVaultKeyring` 分域/域名哈希持久化与零回填密码遮罩（`Implemented (Wave R10B @ 3242ae8; main @ b3206df)`）**：新增 `vault/slots_hookup.rs`（`plan_inference:{safe_id}:{scope_slug}` / `hookup_manual:{provider}` / `hookup_manual:custom:{origin_sha256_16}` 与级联删除，严守 `D-HM-3` 与 `D-38`）及 `settings/vault_status.rs`；`hookup_save_inference_key` 默认 `true`；4 个敏感 `EDIT` 维持 `ES_PASSWORD` 零回填已保存明文，显翠绿「已保存」徽标 +「留空保持不变」+ 二次确认「清除密钥」；`"显示"/"隐藏"` 仅非空草稿可用并在提交/切换/隐藏窗口时自动重锁；`EditFieldSpec`/`Credentials` 脱敏 `Debug`（按量 AK/SK 补框 `M-MET-AKSK` 显式延后）。 | 消除用户误以为未保存而重复填钥的体验痛点，同时守住零明文回填与分域/域名防串槽红线。 | Owner Item 198 & `Wave R10B`（`3242ae8`）验收基线 |
| **D-52** | `2026-12-28` | **Codex 与 Antigravity 无常驻进程实时配额刷新与诚实离线 UX（`Implemented (Wave R10C @ 01e9250; main @ b3206df)`）**：Codex Tier 1 无头 `codex app-server`（`6s/4 MiB`、`CREATE_NO_WINDOW`、零读 `auth.json`）+ Tier 2 Orca 会话目录回退；Antigravity Tier 1 修复 3 处发现回归 + `GetExtendedTcpTable` `tcp_ports.rs` + Tier 2 官方无头 `agy --no-server usage --json`（`15s/1 MiB`、`agy server` 保持 `inactive`、`num_turns==0`、零读 Google OAuth）；共用 Tier 3 诚实离线缓存/`"重置待确认"`/每账号 `"上次更新"`/告警抑制与 `0 -> >0` 早刷。 | 恢复无需常驻客户端的配额刷新能力，杜绝 `"即将重置 后重置"`/`"YYYY-MM-DD 后重置"` 失真文案。 | Owner Item 200 & `Wave R10C`（`01e9250`）验收基线 |
| **D-53** | `2026-12-28` / `2026-12-29` | **Agent 计时统一、子代理命名修复与双端全列固定栅格（`D-53a/b/c`，`Implemented (Wave R10D @ 9d936fe; main @ b3206df)`）**：`D-53a` 灵动岛与主窗统一 `MM:SS`/`HhMM` 仅 `running`/`waiting_approval` 每 `1s` 走表 + `snapshot_received_at` + `0x3045` 零空闲 `KillTimer` + 修复 `UNIX_EPOCH`；`D-53b` `[2–3 字中文角色徽标] Brand · Workspace/CustomName` + 并发 `#1/#2` + `AgentGroupView::is_orphan` 消除孤立假父行；`D-53c` 共享 `render/agent_row_grid.rs`（`119 LOC`），灵动岛 `392dp` 5 列（`52dp`/`42dp`）与主窗 6 列（`56dp`/`42dp`）定宽对齐，非活跃行时间列绘弱色 `—`（U+2014）保 `0.00%` 空闲 CPU，主窗子行图标中心 `57.5dp`。 | 根治双倍失控计时、1970 异常值、子代理重名/下划线泄露/假父行与已完成行状态胶囊右跳 `48dp` 错位。 | Owner Items 204/214 & `Wave R10D`（`9d936fe`）验收基线 |
| **D-54** | `2026-12-28` | **全端动效丝滑度与 Agent 单调相位动态图标（`Implemented (Wave R10E @ aca8baf + b3206df)`）**：分两批完成 **`R10E-1`（`aca8baf`：`M-01..M-04`）** 与 **`R10E-2`（`b3206df`：`M-05..M-11` + `ULWIndirect Phase 2`）**：时钟下限 `.max(10)`（瞬态 `15ms/64Hz`、循环 `30ms/32Hz`、`0 timeBeginPeriod`）；`R-A` 270° 彗尾旋弧与 `W-A`/`W-C` 琥珀声呐/盒内双弧动态图标（`agent_phase_anim.rs` `385 LOC`，灰度 4 态可辨）；`SharedRenderer` 单 `48×48` RGBA 微缓冲（`9.0 KB`）；`scroll_anim.rs` 临界阻尼惯性（`wheel_burst_renders=1`）、`overview_quota_anim.rs`、速度承接打断、阻尼正弦抖动、Pass-2 浮层 `alpha==255` clip-reveal/Y 微滑移与 `0.00%` 空闲 CPU。 | 根除 `16/33ms` 时钟退化与三角波闪烁，在零 GPU / 零 `timeBeginPeriod` 与 `< 16 KB` 额外内存内实现丝滑桌面动效。 | Owner Item 206 & `Wave R10E`（`aca8baf` + `b3206df`）验收基线 |
| **D-55** | `2026-12-29` | **概览/Token 双页 Apple HIG Bento 仪表盘与 6 套双主题配色（`D-55a/b`，`Contract Frozen (v1.1-frozen · Queued after P2.5; extended by D-57)`）**：`D-55a` 不新增第 6 项一级导航，`概览`（Hero 双卡 + 2 列套餐 + Agent 树）与 `Token 统计`（4 格微折线 KPI + `62/38` 趋势占比交叉筛选 + 默认折叠 12 周热力矩阵）双页齐步支持「Bento 看板 / 经典单列」切换（`appearance.extra["dashboard_density"]`，`<700dp` 自动单栏降级）；`D-55b` 上线 6 套双主题配色（`appearance.extra["color_palette"]`：`blue`/`graphite`/`indigo`/`teal`/`warm`/`hc`，锁定 3 项实算 WCAG/AAA 色值：`teal` Light `btn_fill` `#0B6E65`、`hc` Light `#083EA0`/`#353840`、`hc` Dark `#78C8FF`+`#000000`，告警语义恒定、灵动岛恒暗 `#14161B`），并已完成 `R11-0` `CONDITIONAL_GO`（`ddl.rs` 仅追加 `idx_events_model_ts`）。 | 提升宽屏态势总览密度与 AI Tokenomics 分析效率，提供护眼与 AAA 高对比可选配色且零改动 `config.rs`/`Oracle`/`tpm-ffi`。 | Owner Item 214（`e2535` / `e2547`）& `wave-r11` `v1.1-frozen` |
| **D-56** | `2026-12-29` | **P2 Windows Rust `v0.4.0` 增量挂载与 `Site-R9` 两阶段无竞态发版（`D-56a/b/c`，`Implemented (main @ 48bea8b)`）**：`D-56a` 将纯净 3 文件 `TokenPlanMonitor-0.4.0-win64.zip`（`2,641,877 B`，SHA-256 `856fec8b522073d89d3a56aa446f4d877d1478013399786b4c74fe3ff224e1e0`）+ `.zip.sha256`（`99 B`）增量挂载至既有 `v0.4.0` Release，严禁移动 `v0.4.0` tag（保留 `f4568bc` macOS DMG）且零触发旧 Python `release.yml`；`D-56b` 零 Rust 改动复用现网已签收 `b3206df` 二进制（`5,008,896 B` / `4.777 MiB`，`rust/**` / `assets/design-tokens.json` / `.github/workflows/**` `0 diff`），旧 Python CI 与 `rust-windows` CI 延至 `P2.5 CI Hygiene`；`D-56c` 执行 Pre-Phase 独立分支零公网写入 → Stage 1 三方盲审签收硬停待主人二次放行 → Phase 1 Release 挂载 → Phase 2 回填 `release.json` / `README*.md` + 在线 `verify:release` + `pages.yml` Run `52451308733` + Stage 2 `P2_DEPLOY_ACCEPTED`。 | 规避旧 `release.yml` 标签触发误跑 PyInstaller 陷阱与 `pages.yml` 竞态死链，在零重编译、零干扰现网前提下安全完成双端 `v0.4.0` 与官网 SSOT 同步。 | Owner Item 230（`e2813` / `e2859`）& `p2-release-site-r9-spec-v1-frozen` |
| **D-57** | `2026-12-29` | **Wave R11 横向实时拖拽、Apple HIG 居中舒适列、WCAG/AAA 锁点与 P0–P2 研测新流程（`Contract Frozen (v1.1-frozen · Queued after P2.5)`）**：① 将 Win32 模态 `SC_SIZE` 实时重绘（RAII 摘钩 + `RefCell::try_borrow_mut` 防重入 + `DesktopCard` 防自递归）、屏障保序 `coalesce_events`、`on_user_resize_exit` 读 `get_client_size()`、共享 `responsive_column` 宽屏居中舒适列（`Settings 880dp` / `Hookup 1040dp + 3×3` / `Dashboard 1440dp`、`920×640` 默认 `0 px diff`）、`History`/`Tokens` 工具栏限宽收口、侧栏拖拽 snap 与 `overlay_anim` 防 panic、3 项实算 WCAG/AAA 色板锁（`teal` Light `#0B6E65`、`hc` Light `#083EA0`/`#353840`、`hc` Dark `#78C8FF`+`#000000`）及 `R11-0` `CONDITIONAL_GO`（`idx_events_model_ts`）合入 `Wave R11 v1.1-frozen` 统一交付（`AC-R11-01..12` / 18 行真值表）；② 自 `P2.5` / `Wave R11` 起正式执行 **P0–P2 研测新流程**：PM 整轮需求收口、调研与契约类 Item 冻结即结单 `Done`、单波次共享验收单（含 OpenSpec 风格 Delta 与冻结前机检硬指标）、隔离分支 UI 快速复核 + QA 门禁签收后再合入 `main`。 | 统一根治横向拖拽卡顿/宽屏失衡与色板对比度边界，同时通过精简流程与共享验收单降低多角色往返并把好合入质量关。 | Owner Item 235（`e2855`）& `wave-r11 v1.1-frozen` 规格/架构契约 |
| **D-59a** | `2026-12-30` | **README 用户向 9 节 1:1 瘦身与 5 份文档外移承接（`D-59a`，分支 `docs/readme-site-user-reorg` 已实现并本地验证，待 UI/QA 签收与主人确认后合入）**：`README.md` 实测 `135` 行 / `14,649 B`（LF，上限 `<=190` 行且 `<=16,384 B`），`README.en.md` 实测 `137` 行 / `15,340 B`（LF，上限 `<=195` 行且 `<=16,384 B`），双语严格 9 个 H2 一一对应且第 7 节保留 `## 隐私与安全边界` / `## Privacy and Security Boundaries`（`site.ts` 书签锚点兼容），`README.en.md` 顶部链接 `docs/glossary-zh-en.md`；新增 `docs/user-guide.md`、`docs/cli-hookup.md`、`docs/data-and-uninstall.md`、`docs/providers-and-pricing.md`、`docs/glossary-zh-en.md` 完整承接用户指南、CLI 接入、数据与卸载路径、厂商价目与术语表，零用户信息丢失；`docs/development.md` 承接源码运行与 `New-AppShortcuts.ps1` 并保留全部 5 处 pytest 标题锚点，`THIRD_PARTY_NOTICES.md` 承接 CC Switch（`ef7b77dee255e2c3b9a594de454eae21476ca687`）与百炼 CLI（`fa8330c27862635f7d769c5488c33a06a47063d5`）固定提交及上游源码路径（含 `packages/commands/src/commands/usage/`）；`site/src/data/site.ts` 以常量集中管理全部新文档 URL，README、`site.ts` 与开发文档链接锚点机检零失效。 | 消除 README 信息过载与内部工程细节外露，在保留全部用户信息与书签锚点兼容的前提下实现双语文档单一信息源分层。 | Owner Item 265（`e3218`）& `Site-R10` `v1.0-frozen` 共享验收单 |
| **D-59b** | `2026-12-30` | **`M24` 与 Gate 0 十二项偏差（`G0-01..G0-12`）全部清零（`D-59b`，同分支实现并验证，未上线）**：全站、双 README 与新文档统一按平台拆分 `v0.4.0` 真实范围——macOS 为 2 个云端套餐（单账号）、6 个 Agent（其中 3 个支持子代理）、2 个本地计量日志源（在按量页内展开 4 层视图，无独立 Token 统计窗）、仅 Claude Code 1-CLI 切源、`NSPanel` 悬浮窗（非硬件刘海、无 3 分类凹槽与 `Bot` 徽标）、单账号 3 列按量卡；术语统一为 `macOS 灵动岛` / `Windows 悬浮胶囊`（EN：`macOS Dynamic Island` / `Windows Floating Pill`）；Windows Hermes 默认路径更正为 `%LOCALAPPDATA%\hermes\config.yaml`（macOS/Linux 为 `~/.hermes/config.yaml`）；Windows 凭据管理器卸载表补齐 `plan:{safe_id}:credentials`、`plan_inference:{safe_id}:{scope_slug}`、`hookup_manual:{provider}`、`hookup_manual:custom:{origin_sha256_16}` 共 4 个槽位；百炼配额监控（北京地域）与 Coding Plan CLI 接入（支持国际站端点 `coding-intl.dashscope.aliyuncs.com`）明确拆开；清除 `PLANNER_RESPONSE`、commit 短哈希与内部工程指标；官网 `#history` 槽位更名 `#interface`（`真实桌面界面` / `Real Desktop Interface`，图注标明 Windows 主窗概览预览示例数据），`history{,-dark}.png` 保持字节 `0 diff`；`Site-R10` 合入后 `Phase M0` 对 `site/**`、`README*.md`、`docs/*.md` 严格 `0 diff`。 | 关闭只读审计发现的 12 项 Gate 0 诚实性偏差，使对外表述与双端已发布二进制真实能力一致，并避免后续 `Phase M0` 文档二次返工。 | Owner Item 265（`e3218`）& `Site-R10` `v1.0-frozen` 共享验收单 |
| **D-59c** | `2026-12-30` | **官网 6 屏重组、下载等高与固定差异条、OG 双语重绘及三段发布硬锁（`D-59c`，同分支实现并验证，未上线）**：`<main id="main">` 收敛为严格 6 个直属 `<section>`（Band 1 Hero `.hero`；Band 2 `#features` 3 张等宽结果卡；Band 3 `.ecosystem-band` 内嵌 `div#providers` 6 卡 4 筛选 `all`/`cloud`/`local`/`metered` 与子锚点 `div#agents`；Band 4 `section#interface` 内嵌 `div#privacy`；Band 5 `.download-faq-band` 内嵌 `div#download` 与 `section#faq`；Band 6 `.closing-band` 收口 CTA），顶栏 5 项 `#features`/`#providers`/`#privacy`/`#download`/`#faq`，页脚 3 列；移除 `facts` 指标条、首页厂商价目表、`orcaHighlight` 自指 CSS/SVG 文案（保留 OpenClaw 深色圆底托 `--openclaw-backing: rgba(255,255,255,0.35)` 与无边框 `Bot` 徽标）、`versionLag` 分支与 AI 腔口号；`#features` 改为 3 张等宽用户收益卡并以 `meta.jsonLdFeatureList`（`>=4` 项）与 JSON-LD `featureList` 解耦；`HeroQuotaCard.astro` 保持 `0 diff`（4 页签、`#14161B`、3 段 Token、键盘无障碍契约不变）；下载区 `>=768px` 双卡 `align-items: stretch` 等高、`margin-top: auto` 对齐 CTA 且按钮顶差 `0px`，固定中性蓝 `v0.4.0` 差异条（`rgba(0,88,184,0.08)` / `rgba(112,190,255,0.12)`）在 `windows.tag === mac.tag` 时照常显示，`#faq` 为 5 条 `<details class="faq-item">`；OG 双语图按冻结文案重绘（`1200×630`、`min_alpha == 255`）且全部非 OG PNG 严格 `0 diff`；发布流程硬锁为 UI Designer Diff-Only 初筛、QA Stage 1 独立签收、主人二次确认后才 `--ff-only` 合入 `main` 并推送触发 `pages.yml`（零 tag 变更）。 | 以真实用户任务流替代工程汇报式首页，消除同 tag 双端能力错位下的下载误导，并用三段签收门禁保障公网发布质量。 | Owner Item 265（`e3218`）& `Site-R10` `v1.0-frozen` 共享验收单 |

### 10.2 待确认假设清单（Open Assumptions）

> `A-01`（主 PRD 路径与必检机制，已固化为 `D-09`）、`A-02`（双端术语与页签空格，已固化为 `D-10`/`D-12`）、`A-03`（Windows 追平发版与截图刷新，已固化为 `D-10`）、`A-04`（Batch 1+2 合入顺序与上线口径，已合入 `main @ 0f421be`）、`A-05`（英文界面 / 开机自启 / 商业签名定位，已固化为 `D-11`）与 `A-06`（Windows 手动开机自启开关对齐，已由 Owner Item 111 拍板修订 `D-11`）均已收口。以下仅保留面向后续 Backlog（`P3 Wave R11` 之后）的 **2 项外部协议 `[待确认]` 假设**：

| ID | 状态 | 事项与收口说明 | 归档依据 |
| :-: | :--- | :--- | :--- |
| **A-04** | **已收口** | **Batch 1+2 启动时机与上线口径**：Hermes / OpenClaw Batch 1 与 Batch 2 均已验收合入 `main @ 0f421be`；官网第 9 章已同步 14 Agent、7 日志源与 9-CLI 切源（`M1`、`M2`、`M4`、`N1–N8`、`S1` 已于 `48bea8b` 全量消化，`M3` `docs/development.md` 见 §8.2）。 | `main @ 0f421be`（`48bea8b` 复核） |
| **A-06** | **已收口** | **开机自启开关与 `D-11` 决策对齐**：`2026-12-23` Owner Item 111 拍板：保留 Windows `tpm-win` 默认 **OFF**、绝不自动注册的手动 opt-in `HKCU\...\Run\TokenPlanMonitor` 开关（`win32_sys/startup.rs`，`RegCreateKeyExW` + 归一化精确比对 `current_exe()`）并修订 `D-11`；macOS 开机自启（Login Item）维持 `Planned`。 | `2026-12-23` Owner Item 111 |
| **A-07** | **`[待确认]`** | **智谱 GLM / MiniMax / 阿里云百炼 `coding-intl` 官方端点、白名单与范围边界（`FR-COMP-08`）**：已延后至 **后续 Backlog（`P3 Wave R11` 之后）**；推进前需实测核实各家官方文档端点、地域枚举、额度/模型白名单响应字段，并待 Owner 拍板 **Hookup-only 预设 vs Full Provider 配额监控** 范围。 | 后续 Backlog 前置核验 |
| **A-08** | **`[待确认]`** | **火山方舟 Agent Plan 最新端点收敛与区域路由演进**：后续 Backlog 前置核验时确认是否存在新控制台/推理端点调整与旧地域兼容策略。 | 后续 Backlog 前置核验 |
