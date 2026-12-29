# 支持的服务商、档位价格与平台范围

[返回中文 README](../README.md) · [Back to English README](../README.en.md) · [使用指南](user-guide.md) · [CLI 接入说明](cli-hookup.md)

本文集中说明各套餐与按量 API 的计量口径、目录价（原价）、官方文档链接，以及 Windows `v0.4.0` 与 macOS `v0.4.0` 两个公开发行包的支持差异。官网首页只展示能力卡摘要，完整档位表统一放在本文。

> **双端版本范围提醒**：两个安装包都标为 `v0.4.0`，但发布时间相差 27 天。macOS `v0.4.0` DMG 发布于 `2026-12-02`，属于较早的基线；Windows `v0.4.0` 便携 ZIP 发布于 `2026-12-29`，为原生 Rust 全量版本。下方每项均标明适用平台。macOS `v0.4.0` 的范围依据该 tag 对应源码核对，macOS 14+ 真机运行表现仍建议实机复核。

## 1. 平台支持总览

| 能力 | Windows `v0.4.0`（原生 Rust 便携 ZIP） | macOS `v0.4.0`（DMG，Apple Silicon） |
| --- | --- | --- |
| 云端套餐配额 | 3 家：火山方舟（Agent Plan / Coding Plan）、阿里云百炼（Token Plan 个人版 / Coding Plan）、小米 MiMo Token Plan；支持多套餐、多账号同时展示 | 2 家：火山方舟（Agent Plan / Coding Plan）、阿里云百炼（Token Plan 个人版 / Coding Plan）；同一时间各用 1 个账号在设置中切换 |
| 本机免密钥配额 | 2 项：Antigravity 2.0、Codex | 无独立套餐配额项（Antigravity 与 Codex 在 macOS `v0.4.0` 中仅作为本机 Agent 活动被识别） |
| 按量计费 API | 5 类：火山方舟、阿里云百炼、DeepSeek、小米 MiMo、自定义 OpenAI / Anthropic 兼容 HTTPS 端点；本地 `127.0.0.1` 代理计量 + 官方账单对账，支持多账号堆叠余额卡片 | 火山方舟与阿里云百炼按量监控（可用 AK/SK 或复用套餐凭据）；桌面按量卡为单账号 3 列布局，无多账号堆叠余额卡 |
| 内置 Agent 活动识别 | 14 个内置 Agent + 自定义进程关键词；5 项子代理追踪（Claude Code、Codex、Antigravity、Hermes、Trae） | 6 个内置 Agent（Claude Code、Codex、Antigravity、Cursor、OpenCode、Gemini CLI）+ 自定义进程关键词；3 项日志/子代理追踪（Claude Code、Codex、Antigravity） |
| 免代理本机 Token 日志 | 7 个只读来源：Claude Code、Codex、Antigravity、MiMo Code、OpenCode、Hermes（`state.db`）、OpenClaw（`sessions/*.jsonl`） | 2 个只读来源：Claude Code、Codex |
| Token 统计界面 | 左侧栏独立「Token 统计」页，按「输入 / 输出（含推理内联附注）/ 缓存读」3 分类展示，附缓存命中率与趋势 | 无独立「Token 统计」菜单项、窗口或 `⌘T` 快捷键；「按量监控」窗口按输入、缓存读、输出、推理 4 段分层展示 |
| 悬浮状态胶囊 | `Windows 悬浮胶囊`：曜石黑 `#14161B` 浮窗，含 3 分类 Token 槽、会话状态与无边框 `Bot` 徽标（规范产品名 `Windows 悬浮胶囊`） | 规范产品名 `macOS 灵动岛`；`v0.4.0` DMG 菜单中显示为 `Agent 悬浮胶囊`，是定位在屏幕可用区域内的浮窗胶囊（非硬件刘海形态），不含 3 分类 Token 槽或 `Bot` 徽标 |
| CLI 接入 | 9 个开放配置 CLI（见 [CLI 接入说明](cli-hookup.md)），另有 Antigravity Hook | 仅 Claude Code（设置第 5 个页签名为「Claude Code」） |

### 百炼地域口径：配额监控与 CLI 接入分开看

- **配额监控（套餐余量查询）**：阿里云百炼仅支持北京地域 `cn-beijing`。小米 MiMo 支持 `cn`（中国）、`sgp`（新加坡）、`ams`（欧洲）三个集群，需与购买集群一致；火山方舟默认 `cn-beijing`；Antigravity 与 Codex 为 `local` 本机探测。
- **Coding Plan 的 CLI 接入 Base URL**：Windows `v0.4.0` 的 CLI 写入校验白名单同时放行国内官方域名 `coding.dashscope.aliyuncs.com` 与国际官方域名 `coding-intl.dashscope.aliyuncs.com`（路径支持 Anthropic `/apps/anthropic` 与 OpenAI `/v1`）。国际站端点在写入侧受支持，但其可用模型与套餐白名单以百炼国际站控制台实际开通为准（国际站字段细节仍列为待核实项）；这**不代表**国际站支持套餐余量监控。Token Plan 接入还可使用 `token-plan.maas.qianwenaiapi.com`。

## 2. 火山方舟（Volcengine Ark）

- **支持计划**：Agent Plan 个人版（Small / Medium / Large / Max）、Coding Plan 个人版（Lite / Pro）。
- **计量与展示**：查询 `5 小时`、`每周`、`每月` 窗口，接口提供时同时显示 AFP 或额度绝对值。Agent Plan 用 AFP 计量，Coding Plan 按请求次数计量。
- **监控平台**：Windows `v0.4.0` 与 macOS `v0.4.0` 均支持配额监控（macOS `v0.4.0` 单账号切换）；CLI 接入在 Windows `v0.4.0` 支持 9-CLI，在 macOS `v0.4.0` 仅 Claude Code。
- **官方文档**：[Agent Plan 套餐概览](https://docs.volcengine.com/docs/ark/agent-plan-personal-plan-overview?lang=zh) · [Coding Plan 套餐概览](https://docs.volcengine.com/docs/ark/coding-plan-personal-plan-overview?lang=zh) · [Agent Plan 接入 Claude Code](https://docs.volcengine.com/docs/ark/agent-plan-personal-claude-code?lang=zh) · [Coding Plan 控制台](https://console.volcengine.com/ark/region%3Acn-beijing/docs/coding-plan-personal-ai-other-tools)

目录价（原价）与月额度，核实日期 `2026-11-19`：

| 套餐 | 档位 | 目录价 | 月额度 |
| --- | --- | --- | --- |
| Agent Plan 个人版 | Small | ¥40/月 | 20,000 AFP |
| Agent Plan 个人版 | Medium | ¥200/月 | 100,000 AFP |
| Agent Plan 个人版 | Large | ¥500/月 | 250,000 AFP |
| Agent Plan 个人版 | Max | ¥1000/月 | 500,000 AFP |
| Coding Plan 个人版 | Lite | ¥40/月 | 按请求次数计量 |
| Coding Plan 个人版 | Pro | ¥200/月 | 按请求次数计量 |

说明：方舟 Coding Plan 官方概览页已不再公布具体请求次数，实际额度以控制台开通管理页为准。限时优惠（如方舟普惠折扣活动）以官方活动页为准。Agent Plan 控制台另有「超额后付费」开关，额度用尽后可能产生按量扣费，本工具从不代为开启该开关。

## 3. 阿里云百炼（Alibaba Cloud Model Studio）

- **支持计划**：Token Plan 个人版（Lite / Essential / Standard / Pro）、Coding Plan（Pro；Lite 已停售但存量订阅仍可监控）。
- **计量与展示**：Token Plan 个人版按订阅月计量，接口只返回各窗口的使用比例与重置时间，没有绝对额度，界面只显示百分比，不虚构绝对数字。Coding Plan 按额度/请求次数口径返回展示。
- **不支持项**：百炼新人免费额度（按模型赠送的免费 token）和 Token Plan 团队版暂不支持监控。
- **监控平台**：Windows `v0.4.0` 与 macOS `v0.4.0` 均支持（macOS `v0.4.0` 单账号切换），监控地域限 `cn-beijing`。
- **官方文档**：[Token Plan 个人版订阅与权益](https://help.aliyun.com/zh/model-studio/token-plan-personal-overview) · [Coding Plan 概述](https://help.aliyun.com/zh/model-studio/coding-plan)

目录价（原价）与月额度，核实日期 `2026-11-19`：

| 套餐 | 档位 | 目录价 | 月额度 |
| --- | --- | --- | --- |
| Token Plan 个人版 | Lite | ¥39/月 | 20,000 Credits |
| Token Plan 个人版 | Essential | ¥79/月 | 45,000 Credits |
| Token Plan 个人版 | Standard | ¥139/月 | 80,000 Credits |
| Token Plan 个人版 | Pro | ¥312/月 | 200,000 Credits |
| Coding Plan（旧版） | Pro | ¥200/月 | 90,000 次请求 |
| Coding Plan（旧版） | Lite（已停售） | ¥40/月 | 18,000 次请求（历史口径） |

说明：百炼 Coding Plan Lite 自 `2026-03-20` 停止新购、`2026-04-13` 停止续费与升级，存量订阅仍可被本工具监控。新用户限时价等活动以官方活动页为准。百炼 Token Plan 个人版部分渠道首次使用需在官方控制台签署数据授权协议（协议签署只能在控制台完成，本工具不代签也不绕过）。

## 4. 小米 MiMo Token Plan

- **支持档位**：Lite / Pro / Max / Ultra，分个人版与团队版。
- **密钥与集群**：个人版用 `tp-…` 前缀专属 Key，团队版用 `ttp-…` 前缀专属 Key。二者都是套餐 Key，与按量计费用的 `sk-…` Key 严格区分，程序会互相拒收填错的槽位。集群分 `cn`（中国，`token-plan-cn.xiaomimimo.com`）、`sgp`（新加坡，`token-plan-sgp.xiaomimimo.com`）、`ams`（欧洲，`token-plan-ams.xiaomimimo.com`），必须与套餐购买集群一致。
- **展示口径**：直接展示接口实时返回的 Credits 总量、已用量、剩余量与周期重置时间，不把 Credits 换算成 Token。
- **平台范围**：配额监控仅 **Windows `v0.4.0`**（macOS `v0.4.0` DMG 不含小米 MiMo 配额监控；当前 `main` 源码运行版的 macOS 支持不等于 `v0.4.0` DMG）。Windows `v0.4.0` 同时支持 MiMo 按量 `sk-…` Key 的按量 API 监控与 MiMo Code 本地日志统计。

## 5. 本机免密钥配额探测（仅 Windows `v0.4.0`）

- **Antigravity 2.0**：无需填写密钥。优先查询本机 `127.0.0.1` 回环端口上的 Antigravity Language Server 获取模型余量与重置时间，并只读解析 `~/.gemini/antigravity/brain` 中的本地规划响应 Token 计数；客户端未常驻时还可通过官方无头命令行查询用量。绝不读取 Google OAuth 凭据，绝不请求 `cloudcode-pa.googleapis.com`。
- **Codex**：无需填写密钥。优先通过本机 `codex app-server` 子进程的 JSON-RPC 接口查询 5 小时与每周剩余百分比，离线或不可用时回退只读扫描 `~/.codex/sessions/` 的限流快照。绝不读取或修改 `~/.codex/auth.json`。

## 6. 按量计费 API

- **Windows `v0.4.0`（5 类）**：
  1. 火山方舟按量 API：AK/SK（可复用套餐凭据）查询官方账单与余额，配合本地代理统计。
  2. 阿里云百炼按量 API：AK/SK 查询官方账单与余额，配合本地代理统计。
  3. DeepSeek：官方余额查询 + 本地代理计量。
  4. 小米 MiMo API：使用按量 `sk-…` Key（`api.xiaomimimo.com`），与 Token Plan 的 `tp-…`/`ttp-…` Key 严格分槽；填错前缀会被拒绝。支持日账单对账。
  5. 自定义 OpenAI / Anthropic 兼容端点：用户自配 HTTPS Base URL，走本地 `127.0.0.1` 代理计量。
  - 计量口径：本地代理只监听 `127.0.0.1`，统计输入、输出（推理 Token 作为输出内联附注）、缓存读与费用；界面统一为 3 分类分段条与堆叠多账号余额卡（4 种桌面卡布局：条形 `bar`、环形 `ring`、堆叠套餐 `stacked_plans`、堆叠按量 `stacked_metered`）。内置模型参考单价可在设置中查看或自定义覆盖；未命中单价时如实不估算费用，绝不编造单价。同一请求在代理与日志两侧按请求 ID 等规则去重。
- **macOS `v0.4.0`**：仅火山方舟与阿里云百炼按量监控（「按量监控」与「按量设置…」菜单项），桌面按量卡为单账号 3 列布局，无 DeepSeek / MiMo / 自定义多余额堆叠卡。

## 7. 价格与额度免责说明

以上目录价（原价）核实于 `2026-11-19`，单位均为人民币（CNY），可能随厂商调价或活动变化，购买前请以官方文档与控制台实时价格为准。本工具只展示接口真实返回的比例、重置时间、AFP/Credits 或账单金额；接口未返回绝对值时只显示百分比或「暂无数据」。
