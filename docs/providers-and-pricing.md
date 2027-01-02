# 支持的服务商、档位价格与平台范围

[返回中文 README](../README.md) · [Back to English README](../README.en.md) · [使用指南](user-guide.md) · [CLI 接入说明](cli-hookup.md)

本文集中说明 **`v0.5.0` 双端共享 `tpm-core` 核心**覆盖的 5 类套餐配额来源、5 类按量计费 API、68 条内置参考单价（`CATALOG_UPDATED_AT = 2026-12-01`）与 18 项规范档位映射。

> **双端统一范围（`v0.5.0`）**：Windows 原生 Rust 便携版与 macOS 原生 SwiftPM + Rust DMG 共享同一 `tpm-core`（含 5 类套餐、5 类按量、68 条参考单价、21 个内置 Agent、16 项被动本机日志与 9-CLI 接入引擎）。智谱 GLM / MiniMax 套餐配额监控列为后续 `Deferred`。

## 1. 平台支持总览

| 能力 | Windows `v0.5.0`（原生 Rust） | macOS `v0.5.0`（原生 SwiftPM + Rust） |
| --- | --- | --- |
| 云端套餐配额 | 3 家：火山方舟（Agent / Coding）、阿里云百炼（Token / Coding）、小米 MiMo Token Plan；多账号 | 3 家（共享 `tpm-core`），多账号 |
| 本机免密钥配额 | 2 项：Antigravity 2.0、Codex CLI | 2 项（共享 `tpm-core`） |
| 按量计费 API | 5 类：火山方舟、百炼、DeepSeek、小米 MiMo、自定义 OpenAI / Anthropic 兼容端点 | 5 类（共享 `tpm-core`） |
| 内置参考单价目录 | **68 条**（`CATALOG_UPDATED_AT = 2026-12-01`） | **68 条**（`CATALOG_UPDATED_AT = 2026-12-01`） |
| 规范档位映射 | **18 项别名** -> 3 桶（`Entry` / `Standard` / `Top`） | **18 项别名** -> 3 桶（`Entry` / `Standard` / `Top`） |
| 内置 Agent 与只读日志 | 21 个内置 Agent + 自定义关键词；16 项被动只读日志源（含 `dsh` 纯 JSON） | 21 个内置 Agent + 自定义关键词；16 项被动只读日志源（含 `dsh` 纯 JSON） |
| CLI 接入引擎 | 9-CLI（含 `plan` / `proxy` / `manual` 三源切换） | 9-CLI（Plan-first 默认模板） |
| 悬浮状态载体 | `Windows 悬浮胶囊` | `macOS 灵动岛` |

### 百炼地域口径：配额监控与 CLI 接入分开看

- **配额监控（套餐余量查询）**：阿里云百炼仅支持北京地域 `cn-beijing`。小米 MiMo 支持 `cn`、`sgp`、`ams` 三个集群（须与购买集群一致）；火山方舟默认 `cn-beijing`；Antigravity 与 Codex 为 `local` 本机探测。
- **Coding Plan 的 CLI 接入 Base URL**：CLI 写入校验白名单同时放行国内官方域名 `coding.dashscope.aliyuncs.com` 与国际官方域名 `coding-intl.dashscope.aliyuncs.com`（路径支持 `/apps/anthropic` 与 `/v1`）。Token Plan 接入另支持 `token-plan.maas.qianwenaiapi.com`。这**不代表**国际站支持套餐余量监控。

## 2. 18 项规范档位映射（3 桶分类）

对齐 `rust/crates/tpm-core/src/providers/plan_tier.rs`（`D-60c`）：仅对官方接口明确返回或用户显式覆写的档位显示徽标，绝不为缺失字段来源编造档位。

| 档位桶 | 规范别名总数 | 原始输入别名（不区分大小写） | 规范展示标签 |
| :--- | :---: | :--- | :--- |
| **`Entry`** | `5` | `free`, `lite`, `small`, `go`, `basic` | `Free`, `Lite`, `Small`, `Go`, `Basic` |
| **`Standard`** | `6` | `plus`, `essential`, `standard`, `medium`, `pro`, `edu` | `Plus`, `Essential`, `Standard`, `Medium`, `Pro`, `Edu` |
| **`Top`** | `7` | `ultra`, `max`, `large`, `team`, `teams`, `business`, `enterprise` | `Ultra`, `Max`, `Large`, `Team`（`team`/`teams` 合并）, `Business`, `Enterprise` |

## 3. 火山方舟（Volcengine Ark）

- **支持计划**：Agent Plan 个人版（Small / Medium / Large / Max）、Coding Plan 个人版（Lite / Pro）。
- **计量与展示**：查询 `5 小时`、`每周`、`每月` 窗口；Agent Plan 按 AFP 计量，Coding Plan 按请求次数计量。
- **官方文档**：[Agent Plan 套餐概览](https://docs.volcengine.com/docs/ark/agent-plan-personal-plan-overview?lang=zh) · [Coding Plan 套餐概览](https://docs.volcengine.com/docs/ark/coding-plan-personal-plan-overview?lang=zh) · [Agent Plan 接入 Claude Code](https://docs.volcengine.com/docs/ark/agent-plan-personal-claude-code?lang=zh) · [Coding Plan 控制台](https://console.volcengine.com/ark/region%3Acn-beijing/docs/coding-plan-personal-ai-other-tools)

目录价（原价）与月额度（核实日期 `2026-11-19`）：

| 套餐 | 档位 | 目录价 | 月额度 |
| --- | --- | --- | --- |
| Agent Plan 个人版 | Small | ¥40/月 | 20,000 AFP |
| Agent Plan 个人版 | Medium | ¥200/月 | 100,000 AFP |
| Agent Plan 个人版 | Large | ¥500/月 | 250,000 AFP |
| Agent Plan 个人版 | Max | ¥1000/月 | 500,000 AFP |
| Coding Plan 个人版 | Lite | ¥40/月 | 按请求次数计量 |
| Coding Plan 个人版 | Pro | ¥200/月 | 按请求次数计量 |

说明：Agent Plan 控制台「超额后付费」开关开启后额度用尽将产生按量扣费，本工具从不代为开启。

## 4. 阿里云百炼（Alibaba Cloud Model Studio）

- **支持计划**：Token Plan 个人版（Lite / Essential / Standard / Pro）、Coding Plan（Pro；存量 Lite 可监控）。
- **计量与展示**：Token Plan 个人版接口只返回使用比例与重置时间，界面仅显示百分比；Coding Plan 按官方返回口径展示。
- **不支持项**：新人免费额度与 Token Plan 团队版暂不支持监控。
- **官方文档**：[Token Plan 个人版订阅与权益](https://help.aliyun.com/zh/model-studio/token-plan-personal-overview) · [Coding Plan 概述](https://help.aliyun.com/zh/model-studio/coding-plan)

目录价（原价）与月额度（核实日期 `2026-11-19`）：

| 套餐 | 档位 | 目录价 | 月额度 |
| --- | --- | --- | --- |
| Token Plan 个人版 | Lite | ¥39/月 | 20,000 Credits |
| Token Plan 个人版 | Essential | ¥79/月 | 45,000 Credits |
| Token Plan 个人版 | Standard | ¥139/月 | 80,000 Credits |
| Token Plan 个人版 | Pro | ¥312/月 | 200,000 Credits |
| Coding Plan（旧版） | Pro | ¥200/月 | 90,000 次请求 |
| Coding Plan（旧版） | Lite（已停售） | ¥40/月 | 18,000 次请求（历史口径） |

## 5. 小米 MiMo Token Plan 与本机免密钥配额

- **小米 MiMo Token Plan**：支持 Lite / Pro / Max / Ultra（个人版 `tp-...`、团队版 `ttp-...`），与按量 `sk-...` Key 严格互斥分槽；集群支持 `cn` / `sgp` / `ams`；直接展示接口返回的 Credits 总额、已用、剩余与重置时间。
- **Antigravity 2.0（免密钥）**：优先查询本机 `127.0.0.1` 回环端口，未常驻时回退官方无头 `agy --no-server usage --json`；绝不读取 Google OAuth，绝不访问 `cloudcode-pa.googleapis.com`。
- **Codex（免密钥）**：优先走本机 `codex app-server` JSON-RPC，离线回退只读扫描 `~/.codex/sessions/`；绝不读取或修改 `~/.codex/auth.json`。

## 6. 5 类按量计费 API 与 68 条内置参考单价

双端共享 5 类按量来源（火山方舟按量、阿里云百炼按量、DeepSeek、小米 MiMo 按量 `sk-...`、自定义 OpenAI / Anthropic 兼容 HTTPS 端点）：

- **内置参考单价目录**：共 **68 条规则**，目录更新基准日期 **`CATALOG_UPDATED_AT = 2026-12-01`**，支持在设置内查看与自定义覆盖。未命中单价规则时如实返回无估算值，绝不编造单价。
- **计量口径（`D-28`）**：本地代理仅监听 `127.0.0.1`（零提示词/零对话正文落盘），与 16 项被动本机只读日志按请求 ID 等规则去重；界面统一仅展示**输入 / 输出（推理计入输出行内附注）/ 缓存读** 3 类核心 Token 构成。

## 7. 后续规划与免责说明

- **智谱 GLM / MiniMax 套餐配额监控**：列为后续 `Deferred`（待核实官方公开端点与白名单字段后推进）。
- **价格与额度免责**：套餐刊例价核实于 `2026-11-19`，内置按量参考单价基准日期为 `2026-12-01`（均以人民币 CNY 或官方返回币种为准）。实际价格与权益以服务商官方控制台实时公示为准；本工具仅展示接口真实返回的比例、额度或账单金额。
