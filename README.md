[中文](README.md) | [English](README.en.md)

<p align="center">
  <img src="assets/app.png" width="88" alt="Token Plan Monitor 图标">
</p>

<h1 align="center">Token Plan 用量监控</h1>

<p align="center">
  <strong>Agent 实时监控，套餐一键接入。</strong><br>
  本地优先、零遥测：在 macOS 灵动岛或 Windows 悬浮胶囊查看 Agent 状态、待审批提醒与子代理树，按套餐 Plan-first 一键写入 CLI 配置，省去手改 JSON/TOML 与逐款重复配置，支持预览备份与回滚。Windows v0.4.0 支持 14 个 Agent（5 项子代理）与 9 款 CLI 接入；macOS v0.4.0 支持 6 个 Agent（3 项子代理）与 Claude Code 接入。
</p>

<p align="center">
  <a href="https://zzcx2002.github.io/token-plan-monitor/">产品官网</a> ·
  <a href="#快速下载">快速下载</a> ·
  <a href="#隐私与安全边界">隐私</a> ·
  <a href="https://github.com/Zzcx2002/token-plan-monitor/releases">Releases</a>
</p>

## 快速下载

| 平台 | 发布版本 | 下载与校验文件 | 系统要求 |
| --- | --- | --- | --- |
| macOS | `v0.4.0` DMG（2026-12-02 发布） | [TokenPlanMonitor-0.4.0-arm64.dmg](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-arm64.dmg) · [.sha256](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-arm64.dmg.sha256) | macOS 14+ · Apple Silicon |
| Windows | `v0.4.0` 原生 Rust 便携 ZIP（2026-12-29 发布） | [TokenPlanMonitor-0.4.0-win64.zip](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-win64.zip) · [.sha256](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-win64.zip.sha256) | Windows 10 / 11 · 64 位 |

> 两端同为 `v0.4.0` 标签，功能范围不同：Windows 包是原生 Rust 全量版，macOS DMG 是较早的 PyObjC/AppKit 基线，差异见[平台与支持范围](#平台与支持范围)。

<details>
<summary>安装步骤、SHA-256 校验与首次打开提示</summary>

- **macOS**：挂载 DMG 并把 `TokenPlanMonitor.app` 拖入「应用程序」（已内置 Python 运行时）。在下载目录运行 `shasum -a 256 -c TokenPlanMonitor-0.4.0-arm64.dmg.sha256` 校验完整性。应用只有本地 ad-hoc 签名、未经 Apple 公证；若 Gatekeeper 拦截，到「系统设置 > 隐私与安全性」点「仍要打开」，请勿关闭系统安全机制或移除隔离属性。
- **Windows**：把 zip 与同名的 `.sha256` 下载到同一目录，用 `sha256sum -c TokenPlanMonitor-0.4.0-win64.zip.sha256` 校验（或在 PowerShell 执行 `(Get-FileHash .\TokenPlanMonitor-0.4.0-win64.zip -Algorithm SHA256).Hash.ToLower()` 与 `.sha256` 内容比对）。解压到当前用户可写的私有目录（避开 `C:\Program Files` 和所有人可写的共享目录），运行 `TokenPlanMonitor.exe`（单文件原生程序，无需 Python，命名互斥体保证单实例，可加 `--self-check` 自检）。exe 未购买代码签名证书，SmartScreen 提示时点「更多信息 > 仍要运行」。
- 从 Python 源码运行或创建桌面/开始菜单快捷方式见[开发者指南](docs/development.md#windows从源码运行与快捷方式)。

</details>

## 界面预览

| 桌面卡片 · 浅色预览 | 桌面卡片 · 深色预览 |
| --- | --- |
| <img src="docs/images/card-ark.png" width="380" alt="浅色主题桌面卡片预览（示例数据）"> | <img src="docs/images/card-ark-dark.png" width="380" alt="深色主题桌面卡片预览（示例数据）"> |

> 上图为 macOS 离线预览套件渲染的桌面卡片（示例数据），不含窗口外阴影与桌面背景模糊，也不代表 macOS `v0.4.0` DMG 的完整窗口或 Windows `v0.4.0` 主窗口截图。更多平台界面预览与说明见[用户指南](docs/user-guide.md)及[产品官网界面区](https://zzcx2002.github.io/token-plan-monitor/#interface)。

## 核心能力与非目标

- **Agent 实时监控**：跟踪本机 Agent 运行、空闲与待审批状态，按父会话展开子代理树，在 `macOS 灵动岛`（菜单内浮窗）或 `Windows 悬浮胶囊` 常驻提醒。Windows `v0.4.0` 覆盖 14 个 Agent（5 项子代理），macOS `v0.4.0` 覆盖 6 个 Agent（3 项子代理）。
- **Plan-first CLI 一键接入与回滚**：按套餐带出官方端点与模型，拦截套餐路由下的按量 `/api/v3` 端点，省去手改 JSON/TOML 与逐款重复配置。逐项预览、时间戳备份后落盘，失败逆序回滚；Windows `v0.4.0` 支持 9 款 CLI（含 Hermes、OpenClaw），macOS `v0.4.0` DMG 仅 Claude Code。
- **套餐余量与倒计时**：汇总 5 小时、每周、每月窗口的余量比例与重置倒计时；Windows 支持多账号并排，macOS `v0.4.0` 每家单账号。断网保留上次结果并标「缓存」，不编造数值。
- **按量成本与 3 分类 Token 统计**：监控按量余额与消耗，Token 仅按输入、输出、缓存读统计（推理计入输出附注）。Windows `v0.4.0` 有 5 类按量来源与独立「Token 统计」窗口；macOS `v0.4.0` DMG 提供火山与百炼单账号 3 列按量卡。

非目标：

- 不把 AFP、Credits 或请求次数硬换算成 Token；接口只给配额比例时就只展示官方百分比或计数。
- 不读取、不修改 CC Switch 或百炼 CLI 的配置文件与数据库；不读取 `~/.codex/auth.json`、Google OAuth 令牌或 Hermes `.env`。
- 不上传遥测与使用行为数据，不采集对话正文；开机自启默认关闭。

## 平台与支持范围

| 能力 | Windows `v0.4.0`（原生 Rust） | macOS `v0.4.0` DMG（PyObjC 基线） |
| --- | --- | --- |
| 云端套餐配额 | 火山方舟（Agent/Coding）、百炼（Token/Coding）、小米 MiMo Token Plan，多账号 | 火山方舟、百炼，各 1 个账号 |
| 免密钥本机配额 | Antigravity 2.0（本机回环）、Codex CLI（`codex app-server`） | 不含 |
| 按量计费 API 与卡片 | 5 类来源（火山方舟、百炼、DeepSeek、小米 MiMo、自定义 OpenAI/Anthropic 兼容端点），4 种布局 | 火山方舟、百炼单账号 3 列卡 |
| 内置 Agent 与子代理 | 14 个内置 Agent + 自定义关键词，5 项子代理跟踪 | 6 个内置 Agent（Claude Code、Codex、Antigravity、Cursor、OpenCode、Gemini CLI），3 项子代理跟踪 |
| 只读 Token 日志与统计 | 7 项日志来源，独立「Token 统计」窗口（3 分类） | 2 项日志来源，无独立 Token 统计窗口 |
| 悬浮胶囊形态 | `Windows 悬浮胶囊`：桌面置顶胶囊浮窗（非硬件刘海界面） | `macOS 灵动岛`：菜单中名为「Agent 悬浮胶囊」的系统置顶浮窗面板（非硬件刘海界面） |
| CLI 接入写入 | 9 款：Claude Code、Codex、Hermes、OpenClaw、OpenCode、Kimi、ZCode、MiniMax、Qwen | 仅 Claude Code（设置内 `Claude Code` 标签页）；`Agent` 设置页可只读复制部分闭源 IDE 配置片段 |
| 凭据存储 | Windows 凭据管理器 | macOS 钥匙串 |
| 开机自启 | 默认关闭，手动开启 | 默认关闭，手动开启 |

macOS `v0.4.0` 范围依据对应发布标签源码核对，macOS 14+ 实机表现以真机为准。套餐档位刊例价（核对日期 `2026-11-19`）、百炼配额监控地域（北京）与 Coding Plan CLI 接入端点（支持国际站）的区别见[服务商与价格说明](docs/providers-and-pricing.md)；CLI 支持细节见 [CLI 接入指南](docs/cli-hookup.md)。

## 首次配置

| 服务商 / 来源 | 需要的凭据 | 常见卡点 |
| --- | --- | --- |
| 火山方舟 | 控制面 AK/SK（请求 `open.volcengineapi.com`） | 推理用的 `sk-…` Key 查不了套餐配额；子账号需套餐只读权限 |
| 阿里云百炼 | 阿里云 AK/SK + RAM 权限 `AliyunTokenPlanReadOnlyAccess`（查按量费用另需 `AliyunBSSReadOnlyAccess`） | 配额监控只查北京地域；`sk-…` / `sk-sp-…` 推理 Key 不能当控制面 AK/SK |
| 小米 MiMo（监控仅 Windows `v0.4.0`） | `tp-…` 或 `ttp-…` 套餐 Key + 集群 `cn` / `sgp` / `ams` | `sk-…` 按量 Key 不是套餐 Key；集群选错会报鉴权失败 |
| Antigravity / Codex（仅 Windows `v0.4.0`） | 本机已登录使用即可免密钥探测 | Antigravity 需本地服务监听 `127.0.0.1`；Codex 需本机可运行 `codex` |

- 保持系统时间准确（云端签名请求对时钟偏差敏感）；建议为监控单独创建最小权限子账号，别用主账号全权 AK/SK。
- 密钥输入框留空表示保留已保存的密钥，界面不回显明文；密钥只写入系统凭据库。
- 菜单栏/托盘、桌面卡片、用量历史、告警阈值与外观设置见[用户指南](docs/user-guide.md)；CLI 端点、模型与写入规则见 [CLI 接入指南](docs/cli-hookup.md)。

## 数据位置与卸载

| 平台 | 配置与历史数据 | 日志目录 |
| --- | --- | --- |
| Windows `v0.4.0` | exe 旁 `data\`（不可写时回退 `%LOCALAPPDATA%\TokenPlanMonitor`，可用 `TOKEN_PLAN_MONITOR_DATA_DIR` 覆盖） | exe 旁 `logs\`（不可写回退 `%LOCALAPPDATA%\TokenPlanMonitor\logs`；不跟随 `TOKEN_PLAN_MONITOR_DATA_DIR`） |
| macOS `v0.4.0` | `~/Library/Application Support/TokenPlanMonitor/` | `~/Library/Logs/TokenPlanMonitor/` |

凭据存放位置：

- **Windows 凭据管理器**：`UserName` 等于槽位名，`TargetName` 为 `TokenPlanMonitor` 或 `<槽位名>@TokenPlanMonitor`。主要槽位包括套餐凭据 `plan:{safe_id}:credentials`（及 `plan:{safe_id}:ak` / `sk`）、推理凭据 `plan_inference:{safe_id}:{scope_slug}`（`scope_slug` 为用量域标识，共 5 种）、小米套餐 Key `xiaomi_mimo_token_plan_api_key`、`metered:` 前缀按量 Key，以及接入手动凭据 `hookup_manual:{provider}` 和 `hookup_manual:custom:{origin_sha256_16}`。`{safe_id}` 由账号标识清洗得到。
- **macOS 钥匙串**：服务名为 `TokenPlanMonitor` 的密码项；`v0.4.0` DMG 与后续源码版的条目差异见数据手册。

彻底卸载步骤：

1. 在托盘或菜单栏退出程序并关闭「开机自启」。Windows 自启项也可执行 `reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v TokenPlanMonitor /f` 清除。
2. 删除程序文件与上表的数据、日志目录；源码运行版还要删除桌面和开始菜单的 `Token Plan Monitor.lnk`。
3. 按需删除上述凭据管理器槽位或钥匙串项；曾通过「Agent 接入」改过的 CLI 配置文件，用同目录 `.bak.*` 备份恢复或手动还原。

完整文件树、全部槽位说明与命令见[数据位置与卸载手册](docs/data-and-uninstall.md)。

## 隐私与安全边界

- **网络出口收敛**：只向你配置的 HTTPS 端点、官方固定 HTTPS 域名和本机回环 `127.0.0.1` 发起请求；不加载第三方统计脚本，零遥测上报。
- **凭据只进系统保险库**：统一存 Windows 凭据管理器或 macOS 钥匙串（命名空间 `TokenPlanMonitor`），不落明文配置文件、不降级到明文存储；控制面 AK/SK 与推理 API Key 分开存放。
- **本机日志只读、最小采集**：Antigravity 只连 `127.0.0.1` 并只读本地规划响应的 Token 计数，不碰 Google OAuth、不访问 `cloudcode-pa.googleapis.com`；Codex 走本机 `codex app-server` 或只读 `~/.codex/sessions/`，绝不读取 `~/.codex/auth.json`；Hermes 只读 `state.db` 计数，OpenClaw 只读 `sessions/*.jsonl` 并跳过轨迹正文；本地代理只统计 `127.0.0.1` 转发流量且不记录提示词。历史记录只存百分比或金额以及 AK 的 SHA-256 前 12 位指纹。
- **外部写入必须显式确认**：修改任何 CLI 配置前逐项预览，写入前生成 `.bak.*` 备份（POSIX `0600` 或 Windows NTFS 权限保护），批量写入失败按逆序回滚。Codex 只写 `~/.codex/config.toml`（可选环境变量引用，绝不触碰 `auth.json`）；Hermes 在 Windows 默认写 `%LOCALAPPDATA%\hermes\config.yaml`（macOS/Linux 为 `~/.hermes/config.yaml`），仅按命名合并 `providers` 条目且绝不改 `.env`；OpenClaw 三文件合并、不改 OAuth 配置；ZCode 检测到进程运行即拒绝写入。完整白名单与路径见 [CLI 接入指南](docs/cli-hookup.md)。
- **第三方生态与清理边界**：从不读写 CC Switch、百炼 CLI 的配置与数据库。卸载时凭据与配置清理方法见[数据位置与卸载手册](docs/data-and-uninstall.md)。

## 常见问题

- **提示鉴权失败或找不到套餐？** 先核对凭据类型：火山/百炼要控制面 AK/SK（百炼另需 RAM 只读权限），小米 MiMo 要 `tp-…`/`ttp-…` 套餐 Key 并选对集群；`sk-…` 推理 Key 查不了套餐额度。再确认系统时间准确、代理未拦截官方域名。
- **首次打开被 Gatekeeper 或 SmartScreen 拦截？** 发布包未购买商业代码签名（macOS 为本地 ad-hoc 签名）。先按「快速下载」核对 SHA-256，一致后再用「仍要打开」或「更多信息 > 仍要运行」。
- **断网后数字不动或只显示百分比？** 断网时展示上次成功结果并标「缓存」；接口只返回配额比例时不换算 Token 绝对数，仅展示官方百分比。
- **界面只有中文，英文用户怎么看懂？** 应用界面当前仅提供中文，菜单与设置项英文对照见[中英界面术语对照](docs/glossary-zh-en.md)。
- **如何彻底卸载？** 按[数据位置与卸载](#数据位置与卸载)操作，或查看[卸载手册](docs/data-and-uninstall.md)中的逐步命令。

## 文档、开发与许可

- [用户指南](docs/user-guide.md)：菜单栏与托盘、桌面卡片、悬浮胶囊、历史曲线、告警与外观设置。
- [CLI 接入指南](docs/cli-hookup.md)：各 CLI 配置路径、键位合并、预览/备份/回滚、Base URL 与端点白名单。
- [数据位置与卸载手册](docs/data-and-uninstall.md)：目录优先级、凭据槽位全表与卸载命令。
- [服务商与价格说明](docs/providers-and-pricing.md)：套餐档位刊例价（核对日期 `2026-11-19`，以服务商实时公示为准）、百炼地域差异与能力矩阵。
- [中英界面术语对照](docs/glossary-zh-en.md)：中文界面词条与英文对照（另见 [English README](README.en.md)）。
- 开发与第三方声明：[开发者指南 `docs/development.md`](docs/development.md)（源码运行、快捷方式、打包、测试与发布）、[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)（协议参考与许可证全文，含 [CC Switch](https://github.com/farion1231/cc-switch) 与[阿里云百炼 CLI](https://github.com/modelstudioai/cli) 固定版本致谢）。项目以 [MIT](LICENSE) 许可证开源。
- 产品官网：源码在 `site/`（说明见 [site/README.md](site/README.md)，部署工作流为 `.github/workflows/pages.yml`），Astro 静态构建，无统计脚本与 Web 字体；线上地址[中文站](https://zzcx2002.github.io/token-plan-monitor/) / [English](https://zzcx2002.github.io/token-plan-monitor/en/)。

本项目为独立开源工具，与火山引擎、阿里云、小米及各 AI Agent 厂商无隶属或官方背书关系。
