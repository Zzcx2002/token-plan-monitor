# 数据位置、凭据槽位与彻底卸载

[返回中文 README](../README.md) · [Back to English README](../README.en.md) · [使用指南](user-guide.md) · [CLI 接入说明](cli-hookup.md)

本文列出 **`v0.5.0` 双端原生应用**写入本机的全部目录、缓存、日志、系统凭据条目与外部配置修改，以及对应的彻底清理步骤。

## 1. 数据与日志目录

### 1.1 Windows `v0.5.0`（原生 Rust 便携版 `TokenPlanMonitor.exe`）

- **数据目录**：环境变量 `TOKEN_PLAN_MONITOR_DATA_DIR`（非空且支持 `~` 展开）> exe 同目录下的 `data\`（需可写）> `%LOCALAPPDATA%\TokenPlanMonitor`。
- **日志目录**：exe 同目录下的 `logs\`（需可写）> `%LOCALAPPDATA%\TokenPlanMonitor\logs` > `%TEMP%\TokenPlanMonitor\logs`（注意：**日志目录不读取 `TOKEN_PLAN_MONITOR_DATA_DIR`**）。
- 推荐将 ZIP（内含 `TokenPlanMonitor.exe` 与 `LICENSE`）解压到当前用户私有可写目录（如 `%LOCALAPPDATA%\Programs\TokenPlanMonitor`），数据与日志默认落在 exe 旁的 `data\` 与 `logs\`。
- 单实例通过 Windows **命名互斥锁**实现，**不产生锁文件**。

典型目录内容（按启用功能按需生成）：

```text
<数据目录>\                         （默认 <exe 目录>\data\，或 %LOCALAPPDATA%\TokenPlanMonitor）
  config.json                       服务商、多套餐账号、地域、刷新间隔、告警设置等非敏感配置
  claude.json                       Claude Code 接入非密偏好（不含 Key）
  codex.json                        Codex 接入非密偏好（不含 Key）
  hookup_prefs.json                 9-CLI 接入勾选子集与偏好（不含 Key）
  models.json                       服务商在线模型目录缓存（24h 软过期）
  agents.json                       本机 21 Agent 监控、自定义关键词与 Hook 偏好
  metered.json                      按量计费账号与本地代理配置
  metered_pricing.json              按量计费自定义单价覆盖
  metered\                          按量账本 ledger.sqlite3（含 -wal / -shm）及账单/事件缓存
  snapshots\<服务商>\<地域>\...     各套餐来源最近成功的用量快照缓存
  history\<服务商>.<地域>.jsonl     追加式用量历史（百分比/额度 + AK 指纹，90 天 / 1 万行轮转）
  agent-state\                      本机 Agent Hook 运行状态文件（*.json）
  locks\                            运行期外部写入锁协调目录
  widget.json                       桌面卡片位置、尺寸、可见性与置顶状态
  window_geometry.json              各窗口尺寸与位置
  appearance.json                   外观主题（light / dark / system）、Bento 密度、色板与侧栏折叠偏好
<日志目录>\                         （默认 <exe 目录>\logs\）
  app.log                           脱敏运行日志（2 MiB 轮转，保留 2 份）
  fatal.log                         未捕获致命异常日志
```

### 1.2 macOS `v0.5.0`（原生 SwiftPM + Rust DMG，`com.zzcx2002.tokenplanmonitor`）

```text
~/Library/Application Support/TokenPlanMonitor/
  config.json / claude.json / codex.json / hookup_prefs.json / models.json
  agents.json / metered.json / metered_pricing.json
  metered/                          按量账本 ledger.sqlite3 与事件缓存
  snapshots/<服务商>/<地域>/<账号>.json
  history/<服务商>.<地域>.jsonl     追加式用量历史（90 天 / 1 万行轮转）
  agent-state/                      本机 Agent Hook 运行状态文件（*.json）
  locks/                            运行期外部写入锁协调目录
  widget.json / window_geometry.json / appearance.json
  instance-*.lock                   POSIX 单实例锁文件（退出后文件保留，锁由系统释放）
~/Library/Logs/TokenPlanMonitor/
  app.log                           脱敏运行日志
  fatal.log                         未捕获致命异常日志
```

注意：`v0.5.0` macOS 原生版不含开机自启（Login Item），因此不会向 `LaunchAgents` 或系统登录项写入任何启动配置。

## 2. 系统凭据存储与槽位明细

控制面 AK/SK、套餐 Key、按量 API Key 与 CLI 推理 Key 均只存操作系统凭据库，service 统一为 **`TokenPlanMonitor`**。拒绝凭据库访问时直接报错，**绝不降级写入明文文件**。

- **小米 MiMo 前缀互斥保护**：Token Plan 套餐 Key（`tp-...` / `ttp-...`）与按量 Key（`sk-...`）互相拒收错误槽位。
- **`{safe_id}` 含义**：账号 ID 经安全字符过滤后的标识（字母/数字开头，后接字母/数字、`.`、`_`、`-`，最长 64 字符）。本机免密钥来源 ID（如 `default_antigravity`、`default_codex`）无云端密钥。

### 2.1 Windows 凭据管理器槽位明细

打开方式：控制面板 / 开始菜单搜索「凭据管理器」->「Windows 凭据」->「普通凭据」。`TargetName` 为 `<槽位名>@TokenPlanMonitor` 或 `TokenPlanMonitor`，`UserName` 列为以下槽位名：

| 用途 | 槽位名模式（「用户名」字段） | 说明 |
| --- | --- | --- |
| 火山方舟默认控制面 AK/SK | `volcengine_access_key_id`、`volcengine_secret_access_key` | 默认账号兼容读取槽 |
| 百炼默认控制面 AK/SK | `bailian_access_key_id`、`bailian_secret_access_key` | 同上 |
| 小米 MiMo 默认控制面 | `xiaomi_mimo_access_key_id`、`xiaomi_mimo_token_plan_api_key` | SK/Key 槽名为 `xiaomi_mimo_token_plan_api_key` |
| 多套餐账号控制面 JSON 对 | `plan:{safe_id}:credentials` | 存 `{"ak","sk"}` JSON 对；兼容读取 `plan:{safe_id}:ak` / `sk` |
| 分域 CLI 推理 Key | `plan_inference:{safe_id}:{scope_slug}` | `{scope_slug}` 为 `coding_plan`、`coding_plan_team`、`agent_plan`、`agent_plan_team`、`token_plan` 之一 |
| 手动填写推理 Key（按服务商） | `hookup_manual:{provider}` | 手动接入某个服务商时保存的推理 Key |
| 手动填写自定义端点推理 Key | `hookup_manual:custom:{origin_sha256_16}` | `{origin_sha256_16}` 为规范化源的 SHA-256 前 16 位十六进制 |
| 按量 API 凭据与本地代理令牌 | `metered:{safe_id}:api_key`、`metered:{safe_id}:access_key_id`、`metered:{safe_id}:secret_access_key`、`metered:__proxy__:token` | 按量账号密钥、AK/SK 与回环代理令牌 |

### 2.2 macOS 钥匙串

打开「钥匙串访问」->「登录」钥匙串，搜索 `TokenPlanMonitor`（Bundle ID：`com.zzcx2002.tokenplanmonitor`）。共享 `tpm-core` 使用与上表一致的槽位命名作为账户名（account），包括：

- `plan:{safe_id}:credentials`（兼容 `plan:{safe_id}:ak` / `sk`）
- `plan_inference:{safe_id}:{scope_slug}`
- `hookup_manual:{provider}`、`hookup_manual:custom:{origin_sha256_16}`
- `metered:{safe_id}:api_key`、`metered:{safe_id}:access_key_id`、`metered:{safe_id}:secret_access_key`、`metered:__proxy__:token`
- 历史默认兼容项：`volcengine_credentials`、`bailian_credentials`、`xiaomi_mimo_token_plan_api_key`、`volcengine_inference_api_key`、`bailian_inference_api_key`

## 3. 外部工具配置被写入过哪些文件

只有你在「Agent 接入」或「Agent Hook」中主动确认写入后，以下文件才会被修改（详见 [CLI 接入说明](cli-hookup.md)）：

- **Claude Code**：`~/.claude/settings.json` 与 `~/.claude.json`（及 `.bak.*` 备份；支持 3-way 托管还原）。
- **Codex CLI**：`$CODEX_HOME/config.toml`（默认 `~/.codex/config.toml`）及 `.bak.*` 备份。本工具从不读写 `~/.codex/auth.json`，**切勿误删 `auth.json`**。
- **Hermes**：`$HERMES_HOME/config.yaml`（Windows 默认 `%LOCALAPPDATA%\hermes\config.yaml`，macOS 默认 `~/.hermes/config.yaml`）中 `providers.tpm-*` 与 `model` 字段；`.env` 从不被读写。
- **OpenClaw**：`openclaw.json`、`agents/<agent_id>/agent/auth-profiles.json` 与按需 `models.json` 中 `tpm-*` 托管项。
- **OpenCode / Kimi Code / ZCode / MiniMax Code / Qwen Code**：分别为 `opencode.json(c)`、`~/.kimi-code/config.toml`、`~/.zcode/v2/provider_config.json`、`~/.minimax/config.yaml`（仅 `custom_provider:`）、`~/.qwen/settings.json` 及各自 `.bak.*` 备份。
- **Antigravity Hook**：`~/.gemini/config/hooks.json` 中本工具写入的 Hook 项。

推荐卸载前先在应用内点击「恢复默认 / 恢复 Claude 默认 / 恢复 OpenAI 默认 / 移除 Hook」，再核对残留 `.bak.*` 备份。

## 4. 彻底卸载步骤

### 4.1 Windows

1. **退出应用**：右键托盘图标选「退出」，确认任务管理器中 `TokenPlanMonitor.exe` 已结束。
2. **移除开机自启（仅当开启过）**：在设置关闭自启，或执行：
   ```bat
   reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v TokenPlanMonitor /f
   ```
3. **还原外部配置**：按第 3 节恢复托管项并清理 `.bak.*` 备份（保留 `auth.json` 与 `.env`）。
4. **删除凭据管理器条目**：按第 2.1 节在「凭据管理器 > Windows 凭据 > 普通凭据」删除属于 `TokenPlanMonitor` 的条目。
5. **删除程序与数据目录**：删除便携版解压目录；若曾回退或覆写路径，一并删除 `%LOCALAPPDATA%\TokenPlanMonitor`、`%TEMP%\TokenPlanMonitor` 与 `TOKEN_PLAN_MONITOR_DATA_DIR` 指向目录。若创建过快捷方式，删除桌面及 `%APPDATA%\Microsoft\Windows\Start Menu\Programs` 中的 `Token Plan Monitor.lnk`。

### 4.2 macOS

1. **退出应用**：菜单栏点「退出」或按 `⌘Q`。
2. **还原外部配置**：按第 3 节恢复 9-CLI 托管项与 Antigravity Hook，清理对应 `.bak.*` 备份。
3. **删除钥匙串条目**：在「钥匙串访问」搜索 `TokenPlanMonitor` 并按第 2.2 节删除不再需要的条目。
4. **删除数据与日志目录并移除 App**：删除 `~/Library/Application Support/TokenPlanMonitor/` 与 `~/Library/Logs/TokenPlanMonitor/`，再将「应用程序」里的 `TokenPlanMonitor.app` 移入废纸篓。
