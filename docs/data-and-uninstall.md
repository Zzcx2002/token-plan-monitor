# 数据位置、凭据槽位与彻底卸载

[返回中文 README](../README.md) · [Back to English README](../README.en.md) · [使用指南](user-guide.md) · [CLI 接入说明](cli-hookup.md)

本文列出应用写入本机的全部目录、缓存、日志、系统凭据条目和外部配置修改，以及对应的彻底清理步骤。

## 1. 数据与日志目录

### 1.1 Windows `v0.4.0`（原生 Rust 便携版）

原生 Rust 版按以下优先级选择目录（**数据目录**与**日志目录**规则略有不同）：

- **数据目录**：环境变量 `TOKEN_PLAN_MONITOR_DATA_DIR`（非空且支持 `~` 展开）> exe 同目录下的 `data\`（需可写）> `%LOCALAPPDATA%\TokenPlanMonitor`。
- **日志目录**：exe 同目录下的 `logs\`（需可写）> `%LOCALAPPDATA%\TokenPlanMonitor\logs` > `%TEMP%\TokenPlanMonitor\logs`。注意：**日志目录不读取 `TOKEN_PLAN_MONITOR_DATA_DIR`**，请单独留意回退位置。
- 把 ZIP 解压到当前用户私有可写目录（推荐，如 `%LOCALAPPDATA%\Programs\TokenPlanMonitor` 或文档下自建文件夹）时，数据与日志默认就落在 exe 旁的 `data\` 与 `logs\`，整个文件夹搬走即完成迁移。若因目录不可写而回退到了 `%LOCALAPPDATA%\TokenPlanMonitor`，迁移或卸载时也要一并处理该目录。
- 源码运行（Python `python -m token_plan_monitor`）默认使用项目根目录下的 `data\` 与 `logs\`（数据同样受 `TOKEN_PLAN_MONITOR_DATA_DIR` 影响）。旧的 PyInstaller onedir 构建使用 exe 旁的 `data\`、`logs\`；原生 Rust 单文件 exe 不依赖 `_internal\` 目录，图标内嵌在 exe 中。
- 单实例通过 Windows **命名互斥锁**实现，**不产生锁文件**。

典型目录内容（具体文件按启用过的功能生成）：

```text
<数据目录>\                     （默认 <exe 目录>\data\，或 %LOCALAPPDATA%\TokenPlanMonitor）
  config.json                   服务商、多套餐账号、地域、刷新间隔、告警设置等非敏感配置
  claude.json                   Claude Code 接入非密偏好（模型 / Base URL 等，不含 Key）
  codex.json                    Codex 接入非密偏好（服务商 / 模型 / Base URL / 鉴权方式，不含 Key）
  hookup_prefs.json             CLI 接入勾选子集与偏好（不含 Key）
  models.json                   服务商模型目录缓存
  agents.json                   本机 Agent 监控、自定义关键词与 Hook 偏好
  metered.json                  按量计费账号与本地代理配置
  metered_pricing.json          按量计费自定义单价覆盖
  metered\                      按量账本 ledger.sqlite3（含 SQLite 的 -wal / -shm 伴生文件）及账单/事件缓存
  snapshots\<服务商>\<地域>\…     各套餐来源最近成功的用量快照缓存
  history\<服务商>.<地域>.jsonl    追加式用量历史（仅百分比/额度 + AK 单向指纹，90 天 / 1 万行轮转）
  agent-state\                  本机 Agent Hook 运行状态文件（*.json）
  locks\                        运行期锁协调目录（非实例互斥锁文件）
  widget.json                   桌面卡片位置、尺寸、可见性与置顶状态
  window_geometry.json          各窗口尺寸与位置
  appearance.json               外观选择（light / dark / system）与侧栏折叠等界面偏好
<日志目录>\                     （默认 <exe 目录>\logs\）
  app.log                       脱敏运行日志（按 2 MiB 轮转并保留 2 份滚动备份）
  fatal.log                     未捕获致命异常日志（启动失败排查）
```

配置或缓存 JSON 损坏时会回退到安全默认值或空状态，不会导致启动崩溃。

### 1.2 macOS（`v0.4.0` DMG）

```text
~/Library/Application Support/TokenPlanMonitor/
  config.json                 服务商、账号、地域、刷新间隔和告警设置
  claude.json                 Claude Code 接入选择（模型 / Base URL，不含 Key）
  models.json                 服务商模型清单缓存
  agents.json                 Agent 悬浮胶囊（规范名 macOS 灵动岛）与监控偏好
  metered.json                按量计费配置
  metered_pricing.json        按量计费单价配置
  metered/                    按量账单缓存与事件记录
  snapshots/<服务商>/<地域>/<账号>.json   套餐最近成功的用量缓存
  history/<服务商>.<地域>.jsonl 追加式用量历史（90 天 / 1 万行轮转）
  agent-state/                本机 Agent 运行状态文件（*.json）
  widget.json                 桌面卡片位置、尺寸、可见性、置顶状态和显示模式
  window_geometry.json        各窗口与卡片的尺寸位置
  appearance.json             外观选择（light / dark / system）及卡片样式偏好
  instance-*.lock             单实例锁文件（退出后文件本身保留，锁由操作系统释放，属正常现象）
~/Library/Logs/TokenPlanMonitor/
  app.log                     脱敏运行日志
  fatal.log / fatal.log.1     未捕获致命异常日志（启动失败排查）
```

说明：`codex.json`、小米 MiMo 专属凭据等是后续源码版本新增的文件/槽位，`v0.4.0` DMG 不会生成它们；若你运行的是当前 `main` 源码版 macOS 应用，目录中可能出现更多按功能生成的 `*.json` 文件，清理方式相同。

## 2. 系统凭据存储与槽位明细

控制面 AK/SK 与推理 Key 平时只存操作系统凭据库，service（服务名）统一为 **`TokenPlanMonitor`**。切换服务商不会读取或覆盖另一家的凭据，控制面 AK/SK 与推理 Key 互不复用。拒绝钥匙串或凭据库访问会直接报错，**不会降级写入明文文件**。

- **小米 MiMo 前缀互斥保护**：Token Plan 套餐 Key（`tp-…` / `ttp-…`）与按量 Key（`sk-…`）写入对方槽位时会被程序拒绝。
- **`{safe_id}` 含义**：账号 ID 经安全字符过滤后的标识（允许字母、数字开头，后接字母、数字、`.`、`_`、`-`，最长 64 字符；旧文档写作 `<account_id>`）。默认账号通常形如 `default_volcengine`、`default_bailian`、`default_xiaomi_mimo`；本机免密钥来源 ID 为 `default_antigravity`、`default_codex`（后两者无云端密钥）。

### 2.1 Windows 凭据管理器槽位明细

打开方式：控制面板 / 开始菜单搜索「凭据管理器」->「Windows 凭据」->「普通凭据」（Generic Credentials）。

本工具写入的普通凭据在凭据管理器里可能显示为以下两种形态之一，查找时看「用户名」与「Internet 或网络地址」两列：

- **Internet 或网络地址（`TargetName`）** 为 `<槽位名>@TokenPlanMonitor`，且「用户名」（`UserName`）为对应槽位名；或
- **Internet 或网络地址** 为裸的 `TokenPlanMonitor`（最近一次写入的通用目标项），「用户名」列同样是槽位名。

删除时按「用户名」（槽位名）核对，避免误删同名服务下的其他软件条目（本工具独占 `TokenPlanMonitor` 服务名）。完整槽位模式如下：

| 用途 | 槽位名模式（即凭据的「用户名」字段） | 说明 |
| --- | --- | --- |
| 火山方舟默认控制面 AK/SK | `volcengine_access_key_id`、`volcengine_secret_access_key` | 默认账号控制面凭据（兼容读取槽） |
| 百炼默认控制面 AK/SK | `bailian_access_key_id`、`bailian_secret_access_key` | 同上 |
| 小米 MiMo 默认控制面 | `xiaomi_mimo_access_key_id`、`xiaomi_mimo_token_plan_api_key` | 注意 SK/Key 槽名是 `xiaomi_mimo_token_plan_api_key`，命名不与其他家对称 |
| 多套餐账号控制面 JSON 对 | `plan:{safe_id}:credentials` | 存 `{"ak","sk"}` JSON 对；同时兼容读取 `plan:{safe_id}:ak` 与 `plan:{safe_id}:sk` |
| 多套餐账号分离 AK / SK 槽 | `plan:{safe_id}:ak`、`plan:{safe_id}:sk` | 旧版或分离写入形态，卸载时一并检查 |
| 按账号与套餐范围划分的推理 Key | `plan_inference:{safe_id}:{scope_slug}` | `{scope_slug}` 取 5 个标准值之一：`coding_plan`、`coding_plan_team`、`agent_plan`、`agent_plan_team`、`token_plan`；另检查旧版单槽 `plan_inference:{safe_id}` |
| 手动填写的推理 Key（按服务商） | `hookup_manual:{provider}` | 手动接入某个服务商时保存的推理 Key |
| 手动填写的自定义端点推理 Key | `hookup_manual:custom:{origin_sha256_16}` | `{origin_sha256_16}` 为规范化源（`scheme://host[:port]`）的 SHA-256 前 16 位十六进制字符 |
| 旧版按服务商推理 Key | `volcengine_inference_api_key`、`bailian_inference_api_key`、`xiaomi_mimo_inference_api_key` | 兼容/迁移来源槽位 |
| 按量计费 API 凭据与本地代理令牌 | `metered:{safe_id}:api_key`、`metered:{safe_id}:access_key_id`、`metered:{safe_id}:secret_access_key`、`metered:__proxy__:token` | 按量账号密钥、AK/SK 与本地回环代理访问令牌 |

### 2.2 macOS 钥匙串

打开「钥匙串访问」，选择「登录」钥匙串，在搜索框输入 `TokenPlanMonitor` 即可筛出全部条目；service 为 `TokenPlanMonitor`，「账户」字段为槽位名：

| 用途 | 账户名（account） | 平台版本说明 |
| --- | --- | --- |
| 默认套餐控制面（JSON 对） | `volcengine_credentials`、`bailian_credentials` | macOS `v0.4.0` DMG 写这两项；同时兼容读取旧的 `volcengine_access_key_id` / `volcengine_secret_access_key` 与 `bailian_access_key_id` / `bailian_secret_access_key` |
| 接入 Claude Code 的推理 Key | `volcengine_inference_api_key`、`bailian_inference_api_key` | macOS `v0.4.0` DMG 写入；`xiaomi_mimo_inference_api_key` 与 `xiaomi_mimo_credentials` / `xiaomi_mimo_token_plan_api_key` 仅当前源码运行版使用 |
| 多套餐与手动/分域推理 Key（当前源码运行版） | `plan:{safe_id}:credentials`、`plan:{safe_id}:ak` / `plan:{safe_id}:sk`、`plan_inference:{safe_id}:{scope_slug}`、`hookup_manual:{provider}`、`hookup_manual:custom:{origin_sha256_16}` | 源码运行版与 Rust 核心一致的命名；`v0.4.0` DMG 不含其中后续新增项 |
| 按量计费与本地代理 | `metered:<account_id>:api_key`、`metered:<account_id>:access_key_id`、`metered:<account_id>:secret_access_key`、`metered:__proxy__:token` | `v0.4.0` DMG 使用实际配置的 `<account_id>`（默认账号形态见上） |

切换服务商不会读取或覆盖另一家的钥匙串条目；百炼控制台访问令牌等会话令牌只在内存中持有，不写入钥匙串或磁盘。

## 3. 外部工具配置被写入过哪些文件

只有你在「Agent 接入 / Claude Code / Agent Hook」中主动确认写入后，以下文件才可能被修改（括号内为对应环境变量覆写位置，详见 [CLI 接入说明](cli-hookup.md)）：

- **Claude Code**（Windows `v0.4.0` 与 macOS `v0.4.0` 均支持）：`~/.claude/settings.json`（`CLAUDE_CONFIG_DIR` 可改目录）与 `~/.claude.json`，以及同目录的 `settings.json.bak.*` 备份。明文模式下 `ANTHROPIC_AUTH_TOKEN` 与所有 `.bak.*` 备份都含历史明文 Key，卸载清理时**不要漏掉备份文件**。
- **Codex CLI**（仅 Windows `v0.4.0` / 当前源码运行版）：`$CODEX_HOME/config.toml`（默认 `~/.codex/config.toml`）与 `config.toml.bak.*` 备份。`~/.codex/auth.json` 本工具从不读写，**无需也不应删除它**（删了会登出你的 ChatGPT/Codex 登录）。
- **Hermes**（仅 Windows `v0.4.0` / 当前源码运行版）：`$HERMES_HOME/config.yaml`，Windows 默认 `%LOCALAPPDATA%\hermes\config.yaml`，macOS/Linux 默认 `~/.hermes/config.yaml`，以及相邻 `.bak.*` 备份。移除 `providers.tpm-*`、`tpm-custom` 与 `model` 中由本工具设置的字段即可；`.env` 从不被本工具读写。
- **OpenClaw**（仅 Windows `v0.4.0` / 当前源码运行版）：`openclaw.json`、对应 `agents/<agent_id>/agent/auth-profiles.json`、按需写入过的 `models.json` 中的 `tpm-*` 托管项及 `.bak.*` 备份；OAuth profile 与无关服务商不受本工具影响。
- **OpenCode / Kimi Code / ZCode / MiniMax Code / Qwen Code**（仅 Windows `v0.4.0` / 当前源码运行版）：分别清理 `opencode.json` / `opencode.jsonc` 中的 `tpm-*` 项、`~/.kimi-code/config.toml`、`~/.zcode/v2/provider_config.json`（或 `ZCODE_*` 指定路径）、`~/.minimax/config.yaml` 顶层 `custom_provider:` 中托管项、`~/.qwen/settings.json` 中写入项，以及各自 `.bak.*` 备份。
- **Antigravity Hook**（仅 Windows `v0.4.0` / 当前源码运行版）：`~/.gemini/config/hooks.json`（Windows `%USERPROFILE%\.gemini\config\hooks.json`）中本工具写入的 Hook 项（也可先在应用设置中点「移除 Hook」）。

推荐做法：卸载前若应用仍能打开，优先在各接入页点击**「恢复默认 / 恢复 Claude 默认 / 恢复 OpenAI 默认 / 移除 Hook」**，让应用用自带备份安全还原，再手动核对残留 `.bak.*` 备份文件。

## 4. 彻底卸载步骤

### 4.1 Windows

1. **退出应用**：右键托盘图标选「退出」（或主窗菜单退出），确认托盘图标消失、任务管理器中 `TokenPlanMonitor.exe` 已结束。
2. **移除开机自启（仅当开启过）**：在设置里关闭自启后再退出，或执行：
   ```bat
   reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v TokenPlanMonitor /f
   ```
3. **还原外部配置写入**：按第 3 节恢复或删除 CLI 配置中的托管项、Antigravity Hook 项，并清理对应的 `.bak.*` 备份（保留 `auth.json` 与 `.env`）。
4. **删除凭据管理器条目**：在「凭据管理器 > Windows 凭据 > 普通凭据」中，按第 2.1 节表格删除「用户名」匹配本工具槽位（含 `plan:{safe_id}:credentials`、`plan_inference:{safe_id}:{scope_slug}`、`hookup_manual:{provider}`、`hookup_manual:custom:{origin_sha256_16}` 等）且服务为 `TokenPlanMonitor` 的条目。程序自己不会删这些条目。
5. **删除便携文件夹与数据/日志目录**：删除解压出的整个文件夹；若曾在不可写目录运行或设过环境变量，再检查并删除 `%LOCALAPPDATA%\TokenPlanMonitor`、`%TEMP%\TokenPlanMonitor` 以及 `TOKEN_PLAN_MONITOR_DATA_DIR` 指向的目录。若用 `New-AppShortcuts.ps1` 创建过源码运行快捷方式，删除桌面和当前用户「开始 > 程序」里的 `Token Plan Monitor` 快捷方式（位于 `%APPDATA%\Microsoft\Windows\Start Menu\Programs`）。源码运行版还可删除 `<项目目录>\data`、`<项目目录>\logs` 与 `.venv`。

### 4.2 macOS

1. **退出应用**：菜单栏点「退出」或按 `⌘Q`，确认应用已结束（仅关窗口不会退出进程）。
2. **还原 Claude Code 配置（如接入过）**：清理 `~/.claude/settings.json` 中本工具写入的 `env` 键与模型档位键（或先从备份还原）以及 `~/.claude/settings.json.bak.*` 明文备份；`~/.claude.json` 中的 `hasCompletedOnboarding` 若只由本工具设置可按需处理。macOS `v0.4.0` DMG 未写入 Codex、Hermes 或 Antigravity Hook；若你运行的是源码版且用过这些功能，按第 3 节对应条目清理。
3. **删除钥匙串条目**：在「钥匙串访问」搜索 `TokenPlanMonitor`，按第 2.2 节核对并删除相关条目。
4. **删除数据与日志目录并移除 App**：删除 `~/Library/Application Support/TokenPlanMonitor/` 和 `~/Library/Logs/TokenPlanMonitor/`，再将「应用程序」里的 `TokenPlanMonitor.app` 移到废纸篓。若环境变量 `TOKEN_PLAN_MONITOR_DATA_DIR` 曾指向自定义目录，一并清理该目录。
