[中文](README.md) | [English](README.en.md)

<p align="center">
  <img src="assets/app.png" width="88" alt="Token Plan Monitor E-Glass 图标">
</p>

<h1 align="center">Token Plan 用量监控</h1>

<p align="center">
  <strong>Agent 实时监控，套餐一键接入。</strong><br>
  本地优先、零遥测的原生桌面工具（E-Glass 图标）：在 macOS 灵动岛或 Windows 悬浮胶囊查看 Agent 状态、待审批提醒与子代理树，Plan-first 一键写入 9 款 CLI 配置，支持鉴权预检、脱敏 Diff 预览、备份与逆序回滚。双端共享 Rust 核心，覆盖 21 个内置 Agent、16 项只读本机日志、5 类套餐与 5 类按量来源（68 条参考单价）。
</p>

<p align="center">
  <a href="https://zzcx2002.github.io/token-plan-monitor/">产品官网</a> ·
  <a href="#快速下载">快速下载</a> ·
  <a href="#隐私与安全边界">隐私</a> ·
  <a href="https://github.com/Zzcx2002/token-plan-monitor/releases/tag/v0.5.0">v0.5.0 Release</a>
</p>

## 快速下载

| 平台 | 发布版本 | 下载与校验文件 | 系统要求 |
| --- | --- | --- | --- |
| macOS | `v0.5.0` DMG（2027-01-02） | [TokenPlanMonitor-0.5.0-arm64.dmg](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.5.0/TokenPlanMonitor-0.5.0-arm64.dmg) · [.sha256](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.5.0/TokenPlanMonitor-0.5.0-arm64.dmg.sha256) | macOS 14+ · Apple Silicon |
| Windows | `v0.5.0` 便携 ZIP（2027-01-02） | [TokenPlanMonitor-0.5.0-windows-x64.zip](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.5.0/TokenPlanMonitor-0.5.0-windows-x64.zip) · [.sha256](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.5.0/TokenPlanMonitor-0.5.0-windows-x64.zip.sha256) | Windows 10 / 11 · 64 位 |

> 双端均为原生 `v0.5.0` 发布包（共享 Rust `tpm-core`，macOS 经 `libtpm_ffi.a` 接入 SwiftPM 外壳），差异见[平台与支持范围](#平台与支持范围)。

<details>
<summary>安装步骤、SHA-256 校验与首次打开提示</summary>

- **macOS**：挂载 DMG 并把 `TokenPlanMonitor.app`（`com.zzcx2002.tokenplanmonitor`）拖入「应用程序」。运行 `shasum -a 256 -c TokenPlanMonitor-0.5.0-arm64.dmg.sha256` 校验。仅本地 ad-hoc 签名、无 Apple 公证；遇 Gatekeeper 提示请右键「打开」或在「系统设置 > 隐私与安全性」点「仍要打开」。
- **Windows**：用 `sha256sum -c TokenPlanMonitor-0.5.0-windows-x64.zip.sha256` 校验（或 PowerShell `Get-FileHash -Algorithm SHA256` 比对）。ZIP 仅含 `TokenPlanMonitor.exe` 与 `LICENSE`；解压到当前用户私有可写目录运行（单实例互斥锁，支持 `--self-check`）。未商业签名，遇 SmartScreen 点「更多信息 > 仍要运行」。
- 源码构建与快捷方式见[开发者指南](docs/development.md#从源码构建与运行)。

</details>

## 界面预览

| 桌面卡片 · 浅色示例预览 | 桌面卡片 · 深色示例预览 |
| --- | --- |
| <img src="docs/images/card-ark.png" width="380" alt="浅色主题桌面卡片示例预览（示例数据）"> | <img src="docs/images/card-ark-dark.png" width="380" alt="深色主题桌面卡片示例预览（示例数据）"> |

> 上图为示例数据渲染的桌面卡片预览（浅色/深色），不含桌面模糊与系统阴影；主窗、历史、9-CLI 接入与悬浮胶囊预览见[用户指南](docs/user-guide.md)及[产品官网界面区](https://zzcx2002.github.io/token-plan-monitor/#interface)。

## 核心能力与非目标

- **Agent 实时监控与远程胶囊**：21 个内置 Agent + 自定义关键词，`dsh` 纯 JSON（`session_projcache`），只读 Orca 跨主机「远程」胶囊（零 SSH/联网），以及 `11+3+7` 仅手动更新检查（11 公开源 + 3 延后 + 7 仅本机，12h TTL + `ETag`，启动/空闲 0 请求）。采用 `D-62` 方案 B 四模式状态图标与中性板岩灰等待胶囊。
- **Plan-first 9-CLI 一键接入**：支持 `claude`、`codex`、`hermes`、`openclaw`、`opencode`、`kimi_code`、`zcode`、`minimax_code`、`qwen_code`；写入前执行鉴权预检与脱敏 Diff 预览，拦截套餐路由下的 `/api/v3`，生成 `.bak.*` 备份并支持批量逆序回滚与 Claude 3-way 还原。
- **5 类套餐配额与趋势**：火山方舟、百炼、小米 MiMo、Antigravity、Codex 的 5h/周/月窗口余量与倒计时；离线标「缓存」，未确认 rollover 标「重置待确认」。
- **5 类按量、68 条单价与 3 分类 Token 统计**：16 项被动本机只读日志 + 可选 `127.0.0.1` 代理对账；68 条内置参考单价（`CATALOG_UPDATED_AT = 2026-12-01`）与 18 项规范档位映射（`Entry` / `Standard` / `Top`）；Token 统计仅按输入、输出、缓存读 3 类展示（推理附注于输出行）。
- **视觉与无障碍**：`E-Glass`（`D-64f`）图标、Bento v2 与四模式配色（浅/深/HC-浅/HC-深）。

非目标与规划中（Planned / Deferred）：

- 不将 AFP、Credits 或次数换算成 Token；不读写 CC Switch、百炼 CLI 配置库；不读 `~/.codex/auth.json`、Google OAuth 或 Hermes `.env`；零遥测、不采正文、不静默自动升级。
- **Planned / Deferred**：英文应用界面（当前仅中文，附双语术语表）、macOS 登录项（Login Item）、商业代码签名与 Apple 公证、`dsh` `.zstd` 日志、智谱 GLM / MiniMax 套餐监控。

## 平台与支持范围

| 能力 | Windows `v0.5.0`（原生 Rust） | macOS `v0.5.0`（原生 SwiftPM + Rust） |
| --- | --- | --- |
| 套餐与免密钥本机配额 | 5 类来源，多账号 | 5 类来源（共享 `tpm-core`），多账号 |
| 按量 API 与单价目录 | 5 类来源 + 68 条单价 + 18 档位映射 | 5 类来源 + 68 条单价 + 18 档位映射 |
| Agent 与只读日志 | 21 Agent；16 被动日志；`dsh` 纯 JSON | 21 Agent；16 被动日志；`dsh` 纯 JSON |
| 远程胶囊与更新检查 | Orca「远程」胶囊；`11+3+7` 手动检查 | Orca「远程」胶囊；`11+3+7` 手动检查 |
| 悬浮状态载体 | `Windows 悬浮胶囊` | `macOS 灵动岛` |
| 9-CLI 接入写入 | 三源切换（`plan`/`proxy`/`manual`）+ 预检/Diff/回滚/Claude 3-way 还原 | Plan-first 默认模板 + 预检/Diff/回滚/Claude 3-way 还原 |
| 主题与图标 | `E-Glass`、Bento v2、4 模式（6 套色板） | `E-Glass`、Bento v2、4 模式语义色板 |
| 凭据与签名 | Windows 凭据管理器；未商业签名 | macOS 钥匙串（`com.zzcx2002.tokenplanmonitor`）；ad-hoc |
| 开机自启 | 默认关闭，手动 opt-in | 暂不包含（Planned：Login Item） |

百炼北京监控与 Coding Plan `coding-intl` 接入端点差异见[服务商与价格说明](docs/providers-and-pricing.md)；CLI 细节见 [CLI 接入指南](docs/cli-hookup.md)。

## 首次配置

| 服务商 / 来源 | 所需凭据 | 常见卡点 |
| --- | --- | --- |
| 火山方舟 | 控制面 AK/SK（`open.volcengineapi.com`） | 推理 `sk-...` 查不了配额；子账号需只读权限 |
| 阿里云百炼 | AK/SK + `AliyunTokenPlanReadOnlyAccess`（账单另需 `AliyunBSSReadOnlyAccess`） | 配额监控限北京地域；推理 Key 不能当 AK/SK |
| 小米 MiMo | `tp-...` / `ttp-...` + 集群 `cn`/`sgp`/`ams` | `sk-...` 非套餐 Key；选错集群报鉴权失败 |
| Antigravity / Codex | 本机已登录，免密钥探测 | Antigravity 需监听 `127.0.0.1` 或 `agy`；Codex 需 `codex` |

- 保持系统时间准确，建议使用最小权限子账号；密钥框留空保留原值、不回显明文。
- 日常设置见[用户指南](docs/user-guide.md)，CLI 规则见 [CLI 接入指南](docs/cli-hookup.md)。

## 数据位置与卸载

| 平台 | 配置与历史数据 | 日志目录 |
| --- | --- | --- |
| Windows `v0.5.0` | exe 旁 `data\`（回退 `%LOCALAPPDATA%\TokenPlanMonitor`，支持 `TOKEN_PLAN_MONITOR_DATA_DIR`） | exe 旁 `logs\`（回退 `%LOCALAPPDATA%\TokenPlanMonitor\logs`） |
| macOS `v0.5.0` | `~/Library/Application Support/TokenPlanMonitor/` | `~/Library/Logs/TokenPlanMonitor/` |

- **Windows 凭据管理器**：`TargetName` 为 `TokenPlanMonitor` 或 `<槽位名>@TokenPlanMonitor`，含 `plan:{safe_id}:credentials`（兼容 `ak`/`sk`）、`plan_inference:{safe_id}:{scope_slug}`、`xiaomi_mimo_token_plan_api_key`、`metered:`、`hookup_manual:{provider}` 与 `hookup_manual:custom:{origin_sha256_16}`。
- **macOS 钥匙串**：服务名 `TokenPlanMonitor`（Bundle ID `com.zzcx2002.tokenplanmonitor`），槽位与共享核心一致。

彻底卸载：

1. 托盘/菜单栏退出并关闭「开机自启」（Windows 可跑 `reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v TokenPlanMonitor /f`）。
2. 删除程序、上表数据/日志目录及快捷方式 `Token Plan Monitor.lnk`。
3. 按需删除凭据管理器/钥匙串项，并从 `.bak.*` 备份或应用内恢复已改过的 CLI 配置。

详见[数据位置与卸载手册](docs/data-and-uninstall.md)。

## 隐私与安全边界

- **网络出口收敛**：仅请求配置的官方 HTTPS 域名与本机 `127.0.0.1`；手动更新检查禁用 Cookie（12h TTL + `ETag`），启动与空闲 0 请求，零遥测。
- **凭据只进系统保险库**：统一存 Windows 凭据管理器或 macOS 钥匙串（`TokenPlanMonitor`），无明文降级；控制面与推理 Key 分槽隔离（MiMo `tp-` 绝不自动复用于 CLI 写入）。
- **本机日志只读、最小采集**：Antigravity 只连 `127.0.0.1` 并只读规划响应 Token 计数（不碰 Google OAuth）；Codex 绝不读 `~/.codex/auth.json`；Hermes 只读 `state.db` 计数、OpenClaw 跳过轨迹正文、`dsh` 仅纯 JSON；「远程」胶囊仅只读 Orca SQLite 结构列（零 SSH/联网）；代理不记提示词；历史仅存百分比/金额及 AK 指纹。
- **外部写入显式确认**：写入前鉴权预检并展示脱敏 Diff，生成 `.bak.*` 备份（POSIX `0600` / NTFS ACL），批量失败逆序回滚；Codex 不碰 `auth.json`，Hermes Windows 默认 `%LOCALAPPDATA%\hermes\config.yaml` 且不改 `.env`，ZCode 运行中硬拦截（0 字节落盘）。见 [CLI 接入指南](docs/cli-hookup.md)。
- **第三方边界**：从不读写 CC Switch、百炼 CLI 配置与数据库。

## 常见问题

- **鉴权失败或找不到套餐？** 核对凭据类型（火山/百炼要 AK/SK，MiMo 要 `tp-...`/`ttp-...` 与集群），确认系统时间与代理。
- **首次打开被 Gatekeeper/SmartScreen 拦截？** 未商业签名（macOS 为 ad-hoc）。核对 SHA-256 后右键「打开」/「仍要打开」或「更多信息 > 仍要运行」。
- **断网后只显示旧数据或百分比？** 离线保留结果并标「缓存」；接口仅报比例时不换算 Token。
- **界面只有中文？** 当前仅中文（英文界面为后续规划），对照见[中英界面术语对照](docs/glossary-zh-en.md)。
- **如何彻底卸载？** 见[数据位置与卸载](#数据位置与卸载)与[卸载手册](docs/data-and-uninstall.md)。

## 文档、开发与许可

- [用户指南](docs/user-guide.md) · [CLI 接入指南](docs/cli-hookup.md) · [数据位置与卸载手册](docs/data-and-uninstall.md) · [服务商与价格说明](docs/providers-and-pricing.md) · [中英界面术语对照](docs/glossary-zh-en.md) · [品牌与设计规范](docs/brand-guidelines.md)
- 开发与声明：[开发者指南](docs/development.md)（原生 Rust 与 SwiftPM 构建、Oracle 校验、门禁与发布 CI）· [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)（致谢 [CC Switch](https://github.com/farion1231/cc-switch) 与[阿里云百炼 CLI](https://github.com/modelstudioai/cli)）· [MIT](LICENSE)
- 官网：`site/`（[site/README.md](site/README.md)，`.github/workflows/pages.yml`），[中文站](https://zzcx2002.github.io/token-plan-monitor/) / [English](https://zzcx2002.github.io/token-plan-monitor/en/)。

独立开源工具，与火山引擎、阿里云、小米及各 AI Agent 厂商无隶属关系。
