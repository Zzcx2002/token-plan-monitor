# CLI 接入说明与逐工具安全边界

[返回中文 README](../README.md) · [Back to English README](../README.en.md) · [数据位置与卸载](data-and-uninstall.md) · [支持范围与价格](providers-and-pricing.md)

本文说明「把套餐接入 CLI 工具」时的目标文件、环境变量覆写、写入键范围、备份回滚与合规边界。

> **平台范围（重要）**：
> - **完整 9-CLI 接入矩阵**适用于 **Windows `v0.4.0` 原生 Rust 版**（主窗左侧栏独立「Agent 接入」页，`Ctrl+4`）。当前 `main` 的 Rust 源码与之对应。
> - **macOS `v0.4.0` DMG 只支持 Claude Code 1 个 CLI**：入口在「设置 > Claude Code」（第 5 个设置页签，名称就是 `Claude Code`），写入 `~/.claude/settings.json` 与 `~/.claude.json` 的引导标记。macOS `v0.4.0` DMG **不包含** Codex CLI、Hermes、OpenClaw、OpenCode、Kimi Code、ZCode、MiniMax Code、Qwen Code 的一键写入，也不包含 Antigravity Hook 安装或独立的 Codex CLI 配置区。
> - 闭源桌面 IDE（如 Cursor、Windsurf、Kiro、Qoder、Trae 等）不提供配置写入，只提供只读复制指引，由你自行粘贴到 IDE 设置中。

![Windows Agent 接入页离线预览（9-CLI 选择网格，示例数据）](images/hookup-9cli.png)

## 1. 所有写入共有的安全保证

1. **先预览、确认后才写**：点击写入后先弹出逐条变更清单（脱敏对比预览），只有主动确认后才落盘；推理 Key 不会出现在确认清单文本里。界面监控与日志扫描本身均为只读，从不后台偷改外部工具配置。
2. **确认框显示绝对路径**：弹窗列出解析后的真实绝对路径——从 macOS 访达或 Windows 资源管理器双击启动的应用**不继承终端里的环境变量**，所以实际写到哪里一律以确认弹窗显示的路径为准。
3. **时间戳备份与原子写**：写入前将原文件备份为 `<文件名>.bak.<时间戳>`（例如 `settings.json.bak.…`）。在 macOS / Linux 上原文件与备份（包括此前遗留的全局可读旧备份）都会收紧为仅所有者可读写（`0600`）；写入采用同目录临时文件原子替换，写后重新解析校验。Windows 上 `chmod` 只能切换只读属性，真正的访问控制由所在目录的 **NTFS ACL 继承**决定。
4. **只合并不重建、损坏拒写**：只合并本工具负责的键，其余配置保留。原文件不是合法 JSON / TOML / YAML（视目标格式）或关键字段类型不符时，**中止写入且不动原文件**；重复执行相同写入结果一致（幂等）。
5. **批量固定顺序与逆序回滚**：多选 CLI 批量写入时按固定顺序执行（`claude` -> `codex` -> `hermes` -> `openclaw` -> `opencode` -> `kimi_code` -> `zcode` -> `minimax_code` -> `qwen_code`），任一目标失败时通过批量回滚日志对已完成写入**逆序原子回滚**（含多文件目标）；并发版本校验（`expected_version`）防止覆盖外部刚发生的修改。各目标均支持恢复默认 / 撤销本工具写入（Claude Code 提供 3-way 托管还原「恢复 Claude 默认」，Codex 提供「恢复 OpenAI 默认」，其余目标支持恢复默认配置或移除托管项）。
6. **环境变量路径覆写**：写入路径遵循各工具官方环境变量（`CLAUDE_CONFIG_DIR`、`CODEX_HOME`、`HERMES_HOME`、`OPENCLAW_CONFIG_PATH`、`OPENCODE_CONFIG`、`KIMI_CODE_HOME`、`ZCODE_PERSONAL_PROVIDER_CONFIG_FILE`、`MINIMAX_DATA_DIR`、`QWEN_HOME` 等），详见下表与第 2 节。
7. **凭据与偏好分开存放**：平时推理 Key 只存系统凭据库（macOS 钥匙串 / Windows 凭据管理器），非密偏好（服务商、模型、Base URL、鉴权方式、勾选的目标子集）存在数据目录的 `claude.json`、`codex.json`、`hookup_prefs.json` 中，不含任何 Key。切换服务商时各自填过的模型与 Base URL 会分别记住；推理 Key 只在本次运行内存里保留草稿且不回显，标题提示「已保存，留空保持不变」。字段取值优先级为：**本次填写 > 磁盘上的真实配置 > 该服务商上次保存的偏好 > 服务商默认**（把磁盘配置排在已存偏好之前，是为了你手工改过的配置不被下一次写入悄悄还原）。

### Windows 便携版目录权限提醒

Claude Code 通过环境变量消费 Key，因此明文模式下写入后的 `settings.json` 与它的 `.bak.*` 备份里 `ANTHROPIC_AUTH_TOKEN` 都是明文（以你本机账户运行的进程可以读到）。Windows 便携版请解压到**当前用户私有的目录**（如 `%USERPROFILE%` 下或文档目录），**不要放在所有人可写的共享文件夹**，否则明文配置与备份会继承过宽的 NTFS 权限。

## 2. 9 个 CLI 目标逐项说明

下表的「默认路径」中，`~` 指当前用户主目录（Windows 上即 `%USERPROFILE%`）。勾选前界面会逐项展示实际解析路径。

| # | 目标 CLI | 默认配置文件（Windows 默认路径） | 环境变量覆写 | 支持的鉴权方式 | 关键安全边界 |
| :-: | --- | --- | --- | --- | --- |
| 1 | Claude Code | `~/.claude/settings.json`（`%USERPROFILE%\.claude\settings.json`），另更新 `~/.claude.json` | `CLAUDE_CONFIG_DIR` | 仅 `api_key`（`ANTHROPIC_AUTH_TOKEN`） | 删除遮蔽键 `env.ANTHROPIC_API_KEY`；`.claude.json` 解析失败跳过不重建 |
| 2 | Codex CLI | `~/.codex/config.toml`（`%USERPROFILE%\.codex\config.toml`） | `CODEX_HOME` | 直写 token（bearer）或环境变量引用 | 保留注释与无关段；绝不读取或修改 `auth.json` |
| 3 | Hermes | Windows 默认 `%LOCALAPPDATA%\hermes\config.yaml`（macOS/Linux 为 `~/.hermes/config.yaml`） | `HERMES_HOME`（设为 `<目录>` 时写 `<HERMES_HOME>/config.yaml`） | `api_key` 或环境变量引用 | 仅合并具名 `providers.tpm-*` 与 `model` 字段；绝不读写 `.env` |
| 4 | OpenClaw | `~/.openclaw/openclaw.json` + `agents/<agent_id>/agent/auth-profiles.json` + 按需 `models.json` | `OPENCLAW_CONFIG_PATH`（主配置文件路径；状态目录亦可由 `OPENCLAW_STATE_DIR` 指定） | `api_key` 或环境变量引用（`{env:VAR}`） | 保持 `models.mode="merge"`；不改 OAuth profile 与无关服务商 |
| 5 | OpenCode | `~/.config/opencode/opencode.json`（或 `opencode.jsonc`） | `OPENCODE_CONFIG` > `XDG_CONFIG_HOME/opencode/` > `~/.config/opencode/` | `api_key` 或 `{env:VAR}` | JSON / JSONC 非破坏性合并；仅清理 `tpm-*` 托管项；不碰 `auth.json` 或 `opencode.db` |
| 6 | Kimi Code | `~/.kimi-code/config.toml`（`%USERPROFILE%\.kimi-code\config.toml`） | `KIMI_CODE_HOME` | `api_key` 或环境变量名引用（`api_key_env`） | 最小合并对应 provider 段与默认模型；支持 `openai` / `openai_responses` / `anthropic` 协议模式 |
| 7 | ZCode | `~/.zcode/v2/provider_config.json`（`%USERPROFILE%\.zcode\v2\provider_config.json`） | `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` > `ZCODE_DATA_BASE_DIR` > 默认路径 | 仅 `api_key` | 严格 JSON `schemaVersion` 与 `group: "standard-personal"`；**进程运行中硬拦截写入** |
| 8 | MiniMax Code | `~/.minimax/config.yaml`（`%USERPROFILE%\.minimax\config.yaml`） | `MINIMAX_DATA_DIR` > `MAVIS_DATA_DIR` > `MINIMAX_PROFILE` > 默认目录 | 仅 `api_key` | 只合并顶层 `custom_provider:`，绝不改 `provider.minimax` |
| 9 | Qwen Code | `~/.qwen/settings.json`（`%USERPROFILE%\.qwen\settings.json`） | `QWEN_HOME`（未设置时回退 `~/.qwen`） | `api_key`（写 `env` + `envKey`）或 `env_key`（写 `envKey`） | 保持 `$version: 4` 结构做最小合并 |

### 2.1 Claude Code 详细写入键与代价（Windows 与 macOS `v0.4.0` 通用）

写入位置默认 `~/.claude/settings.json`（Windows 为 `%USERPROFILE%\.claude\settings.json`），遵循 `CLAUDE_CONFIG_DIR`。另外会把 `~/.claude.json` 的 `hasCompletedOnboarding` 设为 `true` 以跳过首次引导：若该文件不存在会创建并收紧权限；若已存在但无法解析则**直接跳过**该文件，绝不重建（因为它还保存你的项目历史）。

只改动下列键，其余一律保留：

| 键 | 行为 |
| --- | --- |
| `env.ANTHROPIC_BASE_URL` / `env.ANTHROPIC_AUTH_TOKEN` / `env.ANTHROPIC_MODEL` | 总是写入所选值 |
| `env.ANTHROPIC_API_KEY` | 若存在则删除（它会遮蔽 `ANTHROPIC_AUTH_TOKEN`） |
| 顶层 `model` 指向的别名对应档位（`opus` -> `ANTHROPIC_DEFAULT_OPUS_MODEL`，`sonnet` / `haiku` 同理） | 改为所选模型 |
| 其他模型档位变量 | 原本为空才填；已有值不动 |
| `env.CLAUDE_CODE_SUBAGENT_MODEL`（可选） | 选「默认」：已有值保留、原本为空才回填主模型；显式选择模型：覆盖写入并单独列入确认清单 |
| `env.CLAUDE_CODE_AUTO_MODE_MODEL`（可选） | 选「不设置」：完全不碰（不写、不填、不删，手写值原样保留）；显式选择后随本次写入更新 |

- **为什么动档位变量**：Claude Code 里顶层 `model: "opus"` 只是别名，真正决定模型的是 `ANTHROPIC_DEFAULT_OPUS_MODEL`，只写 `ANTHROPIC_MODEL` 对这种配置基本无效。副作用是顶层 `model` 改成具体模型 ID 后，会话内再敲 `/model opus` 会走 `ANTHROPIC_DEFAULT_OPUS_MODEL`（此时等于所选模型），与原先纯靠别名的分层用法不同。
- **已知代价**：
  - 明文模式下 `ANTHROPIC_AUTH_TOKEN` 与 `.bak.*` 备份里保存的是明文推理 Key；备份同样按 `0600`（POSIX）或目录 ACL（Windows）保护。
  - 重写 JSON 会丢弃 `//`、`/* */` 注释与原有键顺序（键的值不受影响）；`~/.claude.json` 会被整体重新序列化格式化。
  - 官方只承诺 permissions / hooks / apiKeyHelper 一类编辑热重载，未承诺 `env` 与 `model` 热重载，所以写入后请**新开一个 Claude Code 会话**确认生效。
- **Auto mode 分类模型建议**：`CLAUDE_CODE_AUTO_MODE_MODEL` 用于 Claude Code auto mode 判断命令安全性。建议选轻量模型（如 `qwen3.6-flash`）：分类模型过重容易判断超时，进而导致 auto mode 拦下工具调用并要求重试（该键在 Claude Code `2.1.322` 实测生效；更早版本可能忽略它，忽略时不影响其他配置）。

### 2.2 Codex CLI 详细边界

- 写入 `$CODEX_HOME/config.toml`（未设 `CODEX_HOME` 时为 `~/.codex/config.toml`，Windows 为 `%USERPROFILE%\.codex\config.toml`）。支持火山方舟、阿里云百炼、小米 MiMo 三家兼容 Codex 的套餐服务商（均指 Windows `v0.4.0`；macOS `v0.4.0` DMG 无此写入器）。
- 保留文件原有注释与无关小节（如 `notify`、`[mcp_servers.*]`），写入前备份、原子替换并重新解析校验。
- **绝不读取或修改 `~/.codex/auth.json`**，本机 ChatGPT OAuth 登录态完全不受影响。
- 鉴权二选一：直写 Token（明文写入 `config.toml`）；或填写环境变量名（`env_key` 模式，只写变量名，应用不保存 Token，需要你在运行 Codex 的环境里自行导出该变量）。

### 2.3 Hermes 详细边界

- **默认路径分平台**：Windows 未设 `HERMES_HOME` 时为 **`%LOCALAPPDATA%\hermes\config.yaml`**；macOS / Linux 未设 `HERMES_HOME` 时为 `~/.hermes/config.yaml`；设置了 `HERMES_HOME` 时一律写 `<HERMES_HOME>/config.yaml`。
- 仅合并具名 provider 段 `providers.tpm-volcengine` / `tpm-bailian` / `tpm-mimo` / 自定义 `tpm-custom` 与 `model.provider` / `model.default`，并主动剥离旧版 `model` 下残留的连接键（旧 `base_url` / `api_key` / `api_mode`），保留其他 provider 与无关配置。支持协议模式 `chat_completions` / `codex_responses` / `anthropic_messages`。
- **绝不读取、绝不写入 Hermes 的 `.env` 文件**；若选择环境变量引用鉴权，环境变量需由你在运行 Hermes 的环境中提供。

### 2.4 其余目标的合并要点

- **OpenClaw**：采用三文件模型——主配置 `openclaw.json`（保持 `models.mode="merge"`）、`agents/<agent_id>/agent/auth-profiles.json`（默认 `agent_id` 为 `main`）、以及存在托管 `tpm-*` provider 时同步的 `models.json`。只管理 `tpm-*` 前缀的托管条目，移除时也只清理托管键；**绝不修改 OAuth profile 或无关服务商**。支持环境变量引用鉴权（写成 `{env:VAR}` 形式的 SecretRef）。
- **OpenCode**：路径优先级 `OPENCODE_CONFIG` > `XDG_CONFIG_HOME/opencode/` > `~/.config/opencode/`。支持 `opencode.json` 与带注释的 `opencode.jsonc` 非破坏性合并；清理时只移除 `tpm-*` 托管项，绝不触碰 `auth.json` 或 `opencode.db`。
- **Kimi Code**：写 `config.toml`（`KIMI_CODE_HOME` 覆写目录），支持 `openai` / `openai_responses` / `anthropic` 接口模式与 `api_key` / `api_key_env` 鉴权字段。
- **ZCode 运行锁硬保护**：ZCode 运行时会周期性回写 `provider_config.json` 并持有锁文件。只要检测到 `ZCode.exe`、`ZCode Preview.exe`、`zcode.exe` 或 ZCode 的 `node` / `bun` CLI 进程仍在运行，本工具就**拒绝写入（0 字节落盘）**，显示内联警示和「重新检测」按钮。请先完全退出 ZCode，再点「重新检测」后写入。写入遵循严格 JSON `schemaVersion` 与 `group: "standard-personal"` 结构。
- **MiniMax Code**：只合并 YAML 顶层 `custom_provider:` 下本工具管理的条目，绝不改动 `provider.minimax` 官方 provider 配置。
- **Qwen Code**：写 `settings.json`（保持 `$version: 4` 结构），`api_key` 模式同时写环境变量映射与 `envKey`，`env_key` 模式写 `envKey` 引用外部变量。

## 3. Agent Hook（Antigravity）

在 Windows `v0.4.0`（及当前源码运行版）启用 Antigravity 本机 Hook 监控时，工具会在你确认后向 `~/.gemini/config/hooks.json`（Windows 即 `%USERPROFILE%\.gemini\config\hooks.json`）合并本工具的 Hook 项，写前备份。卸载或不再使用时，可先在设置中点击移除 Hook，或手动删除该文件中对应的 Hook 项（见 [数据位置与卸载](data-and-uninstall.md)）。macOS `v0.4.0` DMG 不含该 Hook 安装器。

## 4. Base URL、模型与套餐路由端点白名单

### 4.1 Base URL 通用规则

- **留空即用默认**：Base URL 留空时使用服务商官方默认地址；拼入地址的 Region 会先按「格式合法 + 属于该服务商地域白名单」校验，与保存凭据时用的是同一套规则。
- **拒绝内嵌账号密码**：带 `user:pass@host` 的 URL 一律拒绝——`@` 之前的内容不是主机名，看似正规的域名可能被悄悄替换为另一台主机，而你的 Key 正要发往那里。
- **百炼地址自动归一**：百炼 Token Plan 默认 Anthropic 地址为 `https://token-plan.<region>.maas.aliyuncs.com/apps/anthropic`；粘贴 OpenAI 兼容地址（`/compatible-mode/v1`）时会自动改写为对应的 Anthropic `/apps/anthropic` 路径；填你自己域名下的合法代理地址则原样保留。
- **套餐路由防误扣费**：套餐（Plan）路由的端点校验会**拦截按量计费的 `/api/v3` 端点**，防止把套餐 Key 配到按量计费地址造成意外扣费；套餐路由同时限制伪造客户端标识的自定义请求头（如 `user-agent`、`x-client-*`）。
- **模型清单**：服务商模型清单默认值为 `auto`；支持拉取在线模型目录并缓存到数据目录 `models.json`，拉取失败或离线时回退内置目录。百炼自定义模型 ID 仅允许字母、数字及 `.`、`_`、`:`、`/`、`+`、`-`。
- **火山方舟官方接入地址参考**：[Agent Plan 文档](https://docs.volcengine.com/docs/ark/agent-plan-personal-claude-code?lang=zh) 对应 Anthropic 地址 `https://ark.cn-beijing.volces.com/api/plan`，[Coding Plan 文档](https://console.volcengine.com/ark/region%3Acn-beijing/docs/coding-plan-personal-ai-other-tools) 对应 `https://ark.cn-beijing.volces.com/api/coding`，模型 ID 可按套餐支持列表自行填写。

### 4.2 各套餐允许的端点组合（CLI 写入校验）

下表是 Windows `v0.4.0` CLI 写入器接受的白名单组合。注意它与「余量监控地域」是两回事：百炼**余量监控只支持北京 `cn-beijing`**，而百炼 **Coding Plan 的 CLI 写入同时支持国内与国际官方域名**（国际站可用模型与套餐范围以国际站控制台为准，见 [支持范围与价格](providers-and-pricing.md#百炼地域口径配额监控与-cli-接入分开看)）。

| 套餐类型 | 允许的官方主机名（Host） | Anthropic 路径 | OpenAI 路径 | 互斥 / 限制说明 |
| --- | --- | --- | --- | --- |
| 火山方舟 Coding Plan（个人 / 团队） | `ark.<region>.volces.com` | `/api/coding` | `/api/coding/v3` | 拒绝 `/api/plan` 前缀路径 |
| 火山方舟 Agent Plan（个人 / 团队） | `ark.<region>.volces.com` | `/api/plan` | `/api/plan/v3` | 拒绝 `/api/coding` 前缀路径 |
| 百炼 Coding Plan | `coding.dashscope.aliyuncs.com` 或 `coding-intl.dashscope.aliyuncs.com` | `/apps/anthropic` | `/v1` | 不支持 Responses 协议（选 Chat / Chat Completions）；与 Token Plan 域名互斥 |
| 百炼 Token Plan | `token-plan.<region>.maas.aliyuncs.com` 或国际站 `token-plan.maas.qianwenaiapi.com` | `/apps/anthropic` | `/compatible-mode/v1` | 与 Coding Plan 域名互斥 |
| 小米 MiMo Token Plan | `token-plan-cn.xiaomimimo.com`、`token-plan-sgp.xiaomimimo.com`、`token-plan-ams.xiaomimimo.com` | `/anthropic` | `/v1` | 集群须与套餐 Key 所属地域一致 |

所有套餐（含小米 MiMo）的 CLI 接入推理 Key 均需单独填写并保存至独立的分域接入凭据槽位，不支持复用监控用的控制面 AK/SK 或小米 MiMo 监控 `tp-…` Key 写入 CLI 配置（槽位命名见 [数据位置与卸载](data-and-uninstall.md#21-windows-凭据管理器槽位明细)）。

## 5. 订阅条款与合规提醒

在确认写入的界面中也会展示以下合规披露：

1. 各厂商 Coding Plan / Agent Plan / Token Plan 面向**个人交互式编码或 Agent 使用**，请勿用于转售、多人共享或无人值守的后端服务（具体以服务协议为准）。
2. 部分个人版套餐的数据授权条款允许厂商将交互内容用于模型优化。涉密或商业敏感项目请改用企业版（使用分配给你的企业席位 Key）或按量计费 API。
3. 火山方舟 Agent Plan 控制台的「超额后付费」开关开启后，套餐额度耗尽可能继续产生按量扣费。本工具从不替你开启该开关，如需关闭请在火山方舟控制台操作。
4. 部分渠道或首次开通要求你在官方控制台签署数据授权协议；本工具从不代签也不绕过该步骤。
