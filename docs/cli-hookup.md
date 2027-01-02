# CLI 接入说明与逐工具安全边界

[返回中文 README](../README.md) · [Back to English README](../README.en.md) · [数据位置与卸载](data-and-uninstall.md) · [支持范围与价格](providers-and-pricing.md)

本文说明 **`v0.5.0` 双端共享的 9-CLI 一键接入引擎**（目标文件、环境变量覆写、鉴权预检探测、脱敏 Diff、备份回滚与端点白名单）。

> **平台范围（`v0.5.0`）**：
> - **9-CLI 写入引擎双端共享**：Windows `v0.5.0`（侧栏独立「Agent 接入」页，`Ctrl+4`）与 macOS `v0.5.0`（原生 SwiftPM + `libtpm_ffi.a` ABI v2）均支持全部 **9 个开放配置 CLI** 的写入、鉴权预检探测、脱敏 Diff 预览、`.bak.*` 备份、逆序回滚与 Claude 3-way 还原。
> - **来源选择差异**：Windows 支持 **`plan` / `proxy` / `manual` 三源切换**；macOS 默认提供 **Plan-first 模板**接入流程。
> - **闭源桌面 IDE**：Cursor、Windsurf、Kiro、Qoder、Trae 等闭源 IDE 不提供配置文件写入，仅提供只读复制指引由你自行粘贴。

![Windows Agent 接入页离线预览（9-CLI 选择网格，示例数据）](images/hookup-9cli.png)

## 1. 所有写入共有的安全保证

1. **鉴权预检探测**：写入前校验目标源、端点白名单、鉴权模式与凭据槽位状态，拦截错误凭据类型与套餐路由下的按量 `/api/v3` 端点。
2. **先看脱敏 Diff、确认后才写**：点击写入后先弹出内联脱敏 Diff 与 3 项合规披露确认卡，推理 Key 不会出现在确认文本中；仅在用户主动确认后才落盘。界面监控与日志扫描始终只读。
3. **绝对路径确认**：弹窗列出解析后的真实绝对路径——从 macOS 访达或 Windows 资源管理器双击启动的应用不继承终端环境变量，实际目标以确认弹窗路径为准。
4. **时间戳备份与原子写**：写入前将原文件备份为 `<文件名>.bak.<时间戳>`；POSIX 上原文件与备份均收紧为 `0600`，写入采用同目录临时文件原子替换并写后重新解析校验。Windows 上的访问控制由所在目录的 **NTFS ACL 继承**决定。
5. **只合并不重建、损坏拒写**：只合并本工具负责的键，其余配置原样保留；原文件语法损坏或关键字段类型不符时**中止写入且不动原文件**。
6. **固定锁序与批量逆序回滚**：多选批量写入严格按 `claude -> codex -> hermes -> openclaw -> opencode -> kimi_code -> zcode -> minimax_code -> qwen_code` 顺序执行，任一目标失败立即按逆序原子回滚已写入文件；支持 `expected_version` CAS 校验防并发覆写。
7. **凭据与偏好分离**：推理 Key 仅存于系统凭据库（Windows 凭据管理器 / macOS 钥匙串），界面采用零明文回填密码框与「已保存」徽标；非密偏好保存在 `claude.json`、`codex.json`、`hookup_prefs.json` 中。

### Windows 便携版目录权限提醒

Claude Code 等 CLI 通过环境变量或配置明文消费推理 Key，因此写入后的配置文件及其 `.bak.*` 备份里可能含明文 Key。请把 Windows 便携版解压到**当前用户私有的可写目录**（避开所有人可写的共享目录），避免过宽 NTFS ACL 暴露备份。

## 2. 9 个 CLI 目标逐项说明

下表中 `~` 指当前用户主目录（Windows 上即 `%USERPROFILE%`）。

| # | 目标 CLI | 默认配置文件（Windows 默认路径） | 环境变量覆写 | 支持的鉴权方式 | 关键安全边界 |
| :-: | --- | --- | --- | --- | --- |
| 1 | Claude Code (`claude`) | `~/.claude/settings.json`（`%USERPROFILE%\.claude\settings.json`），另更新 `~/.claude.json` | `CLAUDE_CONFIG_DIR` | 仅 `api_key`（`ANTHROPIC_AUTH_TOKEN`） | 删除遮蔽键 `env.ANTHROPIC_API_KEY`；支持 **3-way 托管还原**；`.claude.json` 损坏跳过不重建 |
| 2 | Codex CLI (`codex`) | `~/.codex/config.toml`（`%USERPROFILE%\.codex\config.toml`） | `CODEX_HOME` | 直写 token 或环境变量引用 | 保留注释与无关段；**绝不读取或修改 `auth.json`** |
| 3 | Hermes (`hermes`) | Windows 默认 `%LOCALAPPDATA%\hermes\config.yaml`（macOS/Linux 为 `~/.hermes/config.yaml`） | `HERMES_HOME` | `api_key` 或环境变量引用 | 仅合并具名 `providers.tpm-*` 与 `model` 字段；**绝不读写 `.env`** |
| 4 | OpenClaw (`openclaw`) | `~/.openclaw/openclaw.json` + `agents/<agent_id>/agent/auth-profiles.json` + 按需 `models.json` | `OPENCLAW_CONFIG_PATH` / `OPENCLAW_STATE_DIR` | `api_key` 或 `{env:VAR}` | 保持 `models.mode="merge"`；不改 OAuth profile 与无关服务商 |
| 5 | OpenCode (`opencode`) | `~/.config/opencode/opencode.json`（或 `opencode.jsonc`） | `OPENCODE_CONFIG` > `XDG_CONFIG_HOME/opencode/` > 默认 | `api_key` 或 `{env:VAR}` | JSON / JSONC 非破坏性合并；仅清理 `tpm-*` 托管项；不碰 `auth.json` / `opencode.db` |
| 6 | Kimi Code (`kimi_code`) | `~/.kimi-code/config.toml`（`%USERPROFILE%\.kimi-code\config.toml`） | `KIMI_CODE_HOME` | `api_key` 或 `api_key_env` | 最小合并对应 provider 段与默认模型；支持 `openai` / `openai_responses` / `anthropic` |
| 7 | ZCode (`zcode`) | `~/.zcode/v2/provider_config.json`（`%USERPROFILE%\.zcode\v2\provider_config.json`） | `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` > `ZCODE_DATA_BASE_DIR` > 默认 | 仅 `api_key` | 严格 `schemaVersion` 与 `group: "standard-personal"`；**进程运行中硬拦截写入（需先退出 ZCode）** |
| 8 | MiniMax Code (`minimax_code`) | `~/.minimax/config.yaml`（`%USERPROFILE%\.minimax\config.yaml`） | `MINIMAX_DATA_DIR` > `MAVIS_DATA_DIR` > `MINIMAX_PROFILE` > 默认 | 仅 `api_key` | 只合并顶层 `custom_provider:`，绝不改 `provider.minimax` |
| 9 | Qwen Code (`qwen_code`) | `~/.qwen/settings.json`（`%USERPROFILE%\.qwen\settings.json`） | `QWEN_HOME` | `api_key` 或 `env_key` | 保持 `$version: 4` 结构做最小合并 |

### 2.1 Claude Code 详细写入键与 3-way 还原

默认写入 `~/.claude/settings.json`（遵循 `CLAUDE_CONFIG_DIR`）并合并 `~/.claude.json` 中的 `hasCompletedOnboarding: true`（已有文件无法解析时直接跳过，绝不重建）。

| 键 | 行为 |
| --- | --- |
| `env.ANTHROPIC_BASE_URL` / `env.ANTHROPIC_AUTH_TOKEN` / `env.ANTHROPIC_MODEL` | 写入所选值 |
| `env.ANTHROPIC_API_KEY` | 若存在则删除（它会遮蔽 `ANTHROPIC_AUTH_TOKEN`） |
| 顶层 `model` 别名对应档位（`opus` -> `ANTHROPIC_DEFAULT_OPUS_MODEL`，`sonnet` / `haiku` 同理） | 改为所选模型 |
| 其他模型档位变量 | 原本为空才填；已有值不动 |
| `env.CLAUDE_CODE_SUBAGENT_MODEL`（可选） | 默认保留已有值（空则回填）；显式选择后覆盖写入 |
| `env.CLAUDE_CODE_AUTO_MODE_MODEL`（可选） | 选「不设置」完全不碰；显式选择后更新（建议轻量模型） |

- **3-way 托管还原**：支持「恢复 Claude 默认」，根据基线与当前托管键精确剥离本工具写入内容，保留你后续新增的无关配置；写入后请**新开一个 Claude Code 会话**确认 `env` / `model` 生效。

### 2.2 Codex CLI 与 Hermes 边界

- **Codex CLI**：写入 `$CODEX_HOME/config.toml`，保留注释与无关小节；**绝不读取或修改 `~/.codex/auth.json`**，保护本机 ChatGPT OAuth 登录态。
- **Hermes**：Windows 默认 `%LOCALAPPDATA%\hermes\config.yaml`，macOS/Linux 默认 `~/.hermes/config.yaml`（均遵循 `HERMES_HOME`）；仅合并具名 `providers.tpm-*` 与 `model` 字段并剥离旧残留连接键；**绝不读写 `.env`**。

### 2.3 其余目标合并与 ZCode 运行锁保护

- **OpenClaw**：三文件模型（`openclaw.json` + `auth-profiles.json` + 按需 `models.json`），仅管理 `tpm-*` 条目，绝不修改 OAuth profile。
- **OpenCode**：支持 `opencode.json` / `opencode.jsonc` 非破坏性合并，仅清理 `tpm-*`，绝不碰 `auth.json` 或 `opencode.db`。
- **Kimi Code**：最小合并 `config.toml` 对应段与默认模型，支持 `api_key` 或 `api_key_env`。
- **ZCode**：运行时会周期性回写 `provider_config.json` 并持锁。只要检测到 `ZCode.exe`、`ZCode Preview.exe`、`zcode.exe` 或 ZCode 的 `node` / `bun` CLI 进程存活，本工具即**硬拦截写入（0 字节落盘）**并提示「重新检测」；请完全退出 ZCode 后再写入。
- **MiniMax Code**：仅合并 YAML 顶层 `custom_provider:` 条目，绝不改动 `provider.minimax`。
- **Qwen Code**：保持 `$version: 4` 结构最小合并 `settings.json`。

## 3. Agent Hook（Antigravity）

启用 Antigravity 本机 Hook 监控时，确认后向 `~/.gemini/config/hooks.json`（Windows 为 `%USERPROFILE%\.gemini\config\hooks.json`）合并本工具 Hook 项，写前自动备份。卸载或停用时可在设置内点击「移除 Hook」，详见 [数据位置与卸载](data-and-uninstall.md)。

## 4. Base URL、模型与套餐路由端点白名单

### 4.1 通用规则

- **留空用默认**：Region 需符合该服务商地域白名单。
- **拒绝内嵌账号密码**：一律拒绝 `user:pass@host` 格式 URL。
- **百炼地址归一**：默认 Anthropic 地址 `https://token-plan.<region>.maas.aliyuncs.com/apps/anthropic`，粘贴 `/compatible-mode/v1` 自动改写为 `/apps/anthropic`。
- **防误扣费拦截**：套餐（Plan）路由硬阻断按量 `/api/v3` 端点，并限制伪造客户端标识的请求头。
- **模型清单缓存**：支持手动刷新在线模型目录并缓存至 `models.json`，离线或失败自动回退内置目录。

### 4.2 各套餐允许的端点组合（CLI 写入校验）

注意「余量监控地域」与「CLI 接入端点」的区别：百炼**配额监控限北京 `cn-beijing`**，而百炼 **Coding Plan CLI 接入同时放行国内与国际官方域名 `coding-intl.dashscope.aliyuncs.com`**（详见 [支持范围与价格](providers-and-pricing.md#百炼地域口径配额监控与-cli-接入分开看)）。

| 套餐类型 | 允许的官方主机名（Host） | Anthropic 路径 | OpenAI 路径 | 互斥 / 限制说明 |
| --- | --- | --- | --- | --- |
| 火山方舟 Coding Plan（个人 / 团队） | `ark.<region>.volces.com` | `/api/coding` | `/api/coding/v3` | 拒绝 `/api/plan` 前缀路径 |
| 火山方舟 Agent Plan（个人 / 团队） | `ark.<region>.volces.com` | `/api/plan` | `/api/plan/v3` | 拒绝 `/api/coding` 前缀路径 |
| 百炼 Coding Plan | `coding.dashscope.aliyuncs.com` 或 `coding-intl.dashscope.aliyuncs.com` | `/apps/anthropic` | `/v1` | 不支持 Responses 协议；与 Token Plan 域名互斥 |
| 百炼 Token Plan | `token-plan.<region>.maas.aliyuncs.com` 或国际站 `token-plan.maas.qianwenaiapi.com` | `/apps/anthropic` | `/compatible-mode/v1` | 与 Coding Plan 域名互斥 |
| 小米 MiMo Token Plan | `token-plan-cn.xiaomimimo.com`、`token-plan-sgp.xiaomimimo.com`、`token-plan-ams.xiaomimimo.com` | `/anthropic` | `/v1` | 集群须与套餐 Key 所属地域一致 |

**`D-HM-3` 凭据隔离铁律**：所有套餐（含小米 MiMo）的 CLI 接入推理 Key 均须单独填写并保存至分域接入凭据槽位，**绝不支持自动复用监控用控制面 AK/SK 或小米 MiMo 监控 `tp-` Key 写入 CLI 配置**（槽位命名见 [数据位置与卸载](data-and-uninstall.md#21-windows-凭据管理器槽位明细)）。

## 5. 订阅条款与合规提醒

1. 各厂商 Coding Plan / Agent Plan / Token Plan 面向**个人交互式编码或 Agent 使用**，请勿用于转售、多人共享或无人值守后端服务。
2. 部分个人版套餐数据授权条款允许将交互内容用于模型优化；涉密或商业敏感项目请改用企业版或按量计费 API。
3. 火山方舟 Agent Plan 控制台的「超额后付费」开关开启后，额度用尽可能继续产生按量扣费；本工具从不代为开启。
4. 首次开通如需在官方控制台签署数据授权协议，本工具从不代签也不绕过。
