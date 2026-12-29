[中文](README.md) | [English](README.en.md)

<p align="center">
  <img src="assets/app.png" width="88" alt="Token Plan Monitor 图标">
</p>

<h1 align="center">Token Plan 用量监控</h1>

<p align="center">
  <strong>套餐余量，一眼看清。</strong><br>
  独立的 Windows 托盘 / macOS 菜单栏小工具，随时查看订阅套餐在 5 小时、每周、每月三个窗口<strong>还剩多少容量</strong>。
</p>

<p align="center">
  <a href="https://zzcx2002.github.io/token-plan-monitor/">产品官网</a> ·
  <a href="#快速下载">快速下载</a> ·
  <a href="#安装">安装说明</a> ·
  <a href="#隐私与安全边界">隐私与安全</a> ·
  <a href="https://github.com/Zzcx2002/token-plan-monitor/releases">Releases</a>
</p>

<p align="center">
  <strong>3</strong> 家云端套餐 · <strong>2</strong> 项本机配额探测 · <strong>5</strong> 类按量 API · <strong>14</strong> 个内置 Agent · <strong>7</strong> 项只读日志 · <strong>9</strong>-CLI 接入 · <strong>0</strong> 遥测与用量上传
</p>

| 桌面卡片 · 浅色 | 桌面卡片 · 深色 |
| --- | --- |
| <img src="docs/images/card-ark.png" width="380" alt="浅色下的桌面卡片"> | <img src="docs/images/card-ark-dark.png" width="380" alt="深色下的桌面卡片"> |

> 截图来自离线界面预览，数值是假数据；渲染不含窗口外阴影与桌面背景模糊，实际观感以真机为准。

当前支持三家云端套餐服务商——**火山方舟**（Agent Plan / Coding Plan）、**阿里云百炼**（Token Plan 个人版 / Coding Plan）与**小米 MiMo Token Plan**（`tp-…` / `ttp-…`，支持 `cn` / `sgp` / `ams` 集群 Credits），以及两项免密钥本机配额探测——**Antigravity 2.0**（本机回环端口）与 **Codex CLI**（本机 `codex app-server` 子进程，离线回退只读 `~/.codex/sessions/`）；同时支持 **5 类按量计费 API 双轨监控与多余额桌面卡片**（火山方舟、阿里云百炼、DeepSeek、Xiaomi MiMo 及自定义 OpenAI / Anthropic 兼容端点）、**分模型 Token 统计**（7 项本机只读日志含 Hermes `state.db` 与 OpenClaw `sessions/*.jsonl`）以及 **Agent Island** 本机 14 个内置 AI Agent（Claude Code、Codex、Antigravity、MiMo Code、Hermes、Trae、Qoder、OpenClaw、Cursor、OpenCode、Gemini CLI、Windsurf、Kiro、Qwen Code）与自定义进程关键词识别。支持多套餐配置与统一展示。

## 快速下载

| 平台 | 版本 | 下载 | 系统要求 |
| --- | --- | --- | --- |
| macOS | v0.4.0 | [TokenPlanMonitor-0.4.0-arm64.dmg](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-arm64.dmg) | macOS 14+ · Apple Silicon (arm64) |
| Windows | v0.3.0（公开包）；main 已合入原生 Rust v0.4.0 | [TokenPlanMonitor-0.3.0-win64.zip](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.3.0/TokenPlanMonitor-0.3.0-win64.zip) | Windows 10 / 11 · 64 位 |

> **Windows 原生 Rust `v0.4.0`（`b3206df` 实测签收）指标**：单文件 **`4.777 MiB`**（精确 `5,008,896 B` · `FileVersion 0.4.0.0`），`PrivWS 13.12–17.09 MiB`、`GDI 16 / USER 14`、`0 GPU / VCRUNTIME140 / winmm DLL`、`123` 个 ClearType 离线快照、`184/184` Golden Oracle `0 diff`。上方下载链接在 Pre-Phase 仍指向已发布的 `v0.3.0` 便携包，待 `v0.4.0` Windows ZIP 公开挂载后切换。

完整安装步骤、SHA-256 校验与 Gatekeeper / SmartScreen 首次打开说明见下方[安装](#安装)；同样的下载入口也在[产品官网下载区](https://zzcx2002.github.io/token-plan-monitor/#download)。Windows 还可以[从源码运行](#从源码运行)。

## 目录

- [快速下载](#快速下载)
- [它能做什么 / 不做什么](#它能做什么--不做什么)
- [支持范围](#支持范围)
- [安装](#安装)
- [首次配置：需要哪套凭据](#首次配置需要哪套凭据)
- [开始使用](#开始使用)
- [外观](#外观)
- [接入 Claude Code](#接入-claude-code)
- [接入 Codex CLI](#接入-codex-cli)
- [文件和凭据在哪里，怎么彻底删除](#文件和凭据在哪里怎么彻底删除)
- [隐私与安全边界](#隐私与安全边界)
- [常见问题](#常见问题)
- [许可与致谢](#许可与致谢)
- [开发者](#开发者)

## 它能做什么 / 不做什么

**做**：

- **多套餐余量与按量多余额双轨监控**：后台按间隔（默认 15 分钟，可设 5–1440 分钟）查询官方接口或本机无密钥配额；支持火山方舟、阿里云百炼、小米 MiMo Token Plan 多套餐与 Antigravity 2.0、Codex CLI 本机配额同时监控，以及火山方舟、百炼、DeepSeek、Xiaomi MiMo 和自定义 OpenAI / Anthropic 兼容端点的本地代理精确计量与账单/日志对账。菜单栏 / 托盘悬停看摘要，点开看剩余百分比、进度条和重置时间；桌面上放一张可拖动、可调整大小的常驻卡片（macOS 含自适应环形卡片与 Bento 网格，按量模式支持堆叠多账户余额卡片）。
- **分模型 Token 统计与灵动岛联动**：独立「Token 统计」视图聚合 7 类本机只读日志（Claude Code、Codex、Antigravity、MiMo Code、OpenCode、Hermes `state.db`、OpenClaw `sessions/*.jsonl`）与本地代理计数，按模型统一展示 **输入 / 输出（含推理内联附注）/ 缓存读** 3 类核心分段条（底层账本无损留存原始字段），展示缓存命中率与趋势；灵动岛实时探测本机运行的 14 个内置 AI Agent（Claude Code、Codex、Antigravity、MiMo Code、Hermes、Trae、Qoder、OpenClaw、Cursor、OpenCode、Gemini CLI、Windsurf、Kiro、Qwen Code）、自定义进程关键词与子代理（subagent）会话状态，配备单调相位状态图标与 `+Δ` 脉冲联动。
- **本地历史与提前提醒**：每次成功查询追加进本机历史，据此估算消耗速率与预计耗尽时刻；任一窗口剩余低于可配置阈值（默认 10%）时发一次系统通知（macOS 通知中心 / Windows 托盘提示），窗口重置或剩余回升后自动重新启用。查询失败或未确认重置时保留上次成功数据，明确显示「缓存」与「重置待确认」徽章。所有趋势与耗尽时刻都是基于本地记录的估算。
- **可选 9-CLI 接入（Claude Code、Codex CLI、Hermes、OpenClaw、OpenCode、Kimi Code、ZCode、MiniMax Code、Qwen Code）**：在独立 L1「Agent 接入」页签采用计划优先（Plan-First）批量预览与固定锁序写入，逐项确认后合并本地配置，并保留时间戳备份与逆序原子回滚（ZCode 含运行中进程锁定保护；闭源 IDE 仅提供只读复制指引）。Claude Code / Codex 写入可能在 `~/.claude/settings.json` 或 `~/.codex/config.toml` 中留下明文推理 Key（绝不触碰 `~/.codex/auth.json`）；Hermes 仅合并 `~/.hermes/config.yaml` 中具名 `providers.tpm-*` 与 `model.{provider,default}` 并主动剥离旧 `model` 连接键（绝不读写 `.env`）；OpenClaw 仅合并 `openclaw.json` / `auth-profiles.json` / 按需 `models.json`，绝不修改 OAuth profile 或无关服务商。详见下方[9-CLI 接入与安全边界](#接入-claude-code)。

**不做**：

- 不把 AFP 或额度换算成 token，也不根据请求日志猜测容量。接口只返回百分比时，就只显示百分比，不虚构绝对数字。
- 不读取、不修改 CC Switch 或百炼 CLI 的配置和数据库（协议实现参考二者，但不依赖它们）。
- 不上传任何用量数据到第三方，无遥测。程序只访问官方 HTTPS（火山方舟、百炼、DeepSeek、Xiaomi MiMo 及用户配置的 OpenAI / Anthropic 兼容端点）与本机 127.0.0.1（Antigravity 与按量本地代理），不允许自定义脚本或任意非配置地址。
- 默认不开启开机自启（仅在用户于设置中主动开启时生效；便携解压本身绝不自动写入自启项）。

## 支持范围

| | macOS | Windows |
| --- | --- | --- |
| 获取方式 | GitHub Release 的 DMG（最新 v0.4.0，说明见下） | GitHub Release 的便携 zip（当前公开 v0.3.0）；原生 Rust 单文件 v0.4.0 已在 `b3206df` 验收（`4.777 MiB` / `5,008,896 B`） |
| 系统要求 | macOS 14 及以上，仅 Apple Silicon（arm64） | Windows 10 / 11 64 位（原生 exe 零外部运行库：`0 GPU / VCRUNTIME140 / winmm DLL`）；旧版源码运行需 Python 3.11+ |
| 服务商 | 火山方舟 + 阿里云百炼 + 小米 MiMo Token Plan + Antigravity / Codex 本机探测 + 按量计费 API，支持多套餐与多账号 | 相同 |
| 桌面卡片 | 三列（5 小时 / 每周 / 每月）或 Bento 环形 / 按量多余额堆叠卡片，可切换悬浮卡片或桌面组件 | 无最小化/最大化/关闭按钮，保留拖动、刷新、八方向缩放、主题切换与 4 种布局（条形 / 环形 / 堆叠套餐 / 堆叠按量），支持置顶或隐藏 |
| 9-CLI 接入 | Claude Code / Codex CLI / Hermes / OpenClaw（macOS AppKit 维持「设置 > Agent 接入」5 页签基线） | 完整 9-CLI 计划优先接入（独立 L1「Agent 接入」侧栏页 + 4 子页签设置中心） |
| Token 统计 | 有（独立「Token 统计」窗口，菜单与详情底部直达，`⌘T`） | 有（L1 侧栏「Token 统计」页签与托盘菜单直达） |
| 低额度告警 | 系统通知中心，阈值可配置，点击通知打开详情 | 托盘气泡提示，阈值可配置；气泡点击受限（见告警一节） |
| 用量历史与趋势 | 有（详情窗趋势行 + 用量历史窗口） | 有（详情窗趋势行 + 用量历史窗口） |
| 外观 | 浅色 / 深色 / 跟随系统，应用内可切换 | 浅色 / 深色 / 跟随系统，应用内可切换 |
| 凭据存放 | macOS 登录钥匙串 | Windows 凭据管理器 |

百炼 Token Plan 个人版按订阅月计量，接口只返回各窗口的使用比例与重置时间，没有绝对额度；百炼新人免费额度（按模型的免费 token）和 Token Plan 团队版暂不支持。

### 套餐档位与价格

以下为各套餐的目录价（原价）与月额度，2026-11-19 核实自官方文档；限时优惠（方舟 2.5 折普惠活动、百炼新用户限时价等）以官方活动页为准。

**火山方舟**（[Agent Plan 套餐概览](https://docs.volcengine.com/docs/ark/agent-plan-personal-plan-overview?lang=zh) · [Coding Plan 套餐概览](https://docs.volcengine.com/docs/ark/coding-plan-personal-plan-overview?lang=zh)）

| 套餐 | 档位 | 目录价 | 月额度 |
| --- | --- | --- | --- |
| Agent Plan 个人版 | Small | ¥40/月 | 20,000 AFP |
| Agent Plan 个人版 | Medium | ¥200/月 | 100,000 AFP |
| Agent Plan 个人版 | Large | ¥500/月 | 250,000 AFP |
| Agent Plan 个人版 | Max | ¥1000/月 | 500,000 AFP |
| Coding Plan 个人版 | Lite | ¥40/月 | 按请求次数计量 |
| Coding Plan 个人版 | Pro | ¥200/月 | 按请求次数计量 |

**阿里云百炼**（[Token Plan 个人版订阅与权益](https://help.aliyun.com/zh/model-studio/token-plan-personal-overview) · [Coding Plan 概述](https://help.aliyun.com/zh/model-studio/coding-plan)）

| 套餐 | 档位 | 目录价 | 月额度 |
| --- | --- | --- | --- |
| Token Plan 个人版 | Lite | ¥39/月 | 20,000 Credits |
| Token Plan 个人版 | Essential | ¥79/月 | 45,000 Credits |
| Token Plan 个人版 | Standard | ¥139/月 | 80,000 Credits |
| Token Plan 个人版 | Pro | ¥312/月 | 200,000 Credits |
| Coding Plan（旧版） | Pro | ¥200/月 | 90,000 次请求 |
| Coding Plan（旧版） | Lite（已停售） | ¥40/月 | 18,000 次请求（历史口径） |

说明：方舟 Coding Plan 官方概览页已不再公布具体请求次数，实际额度以控制台开通管理页为准；百炼 Coding Plan Lite 自 2026-03-20 停止新购、2026-04-13 停止续费与升级，存量订阅仍可被本工具监控。小米 MiMo Token Plan（Lite / Pro / Max / Ultra）按接口实时返回的 Credits 总量、已用与周期重置展示；Codex 仅按本机官方上报或日志限流快照展示 5 小时与每周剩余百分比，不虚构绝对额度。

## 安装

### macOS

从 [GitHub Release v0.4.0](https://github.com/Zzcx2002/token-plan-monitor/releases/tag/v0.4.0) 下载 [TokenPlanMonitor-0.4.0-arm64.dmg](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-arm64.dmg)，打开后把 `TokenPlanMonitor.app` 拖进 Applications，双击启动。应用自带 Python 运行时，不需要另外安装任何东西。

想确认下载完整，把 DMG 和 [SHA-256 校验文件](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-arm64.dmg.sha256) 放在同一目录后执行：

```sh
shasum -a 256 -c TokenPlanMonitor-0.4.0-arm64.dmg.sha256
```

本地仅作 ad-hoc 签名，没有 Developer ID 签名，也没有 Apple 公证。从网络下载的副本首次打开可能被 Gatekeeper 阻止；确认来源后，在系统设置「隐私与安全性」里点「仍要打开」，再确认「打开」。**不要**关闭系统安全保护，也不要删除应用的 quarantine 属性。

> `v0.4.0` 当前先发布 macOS Apple Silicon DMG；Windows 便携 zip 仍保持 `v0.3.0`，如需在 Windows 上使用 `v0.4.0` 新功能，可直接[从源码运行](#从源码运行)。

### Windows

#### 便携版（推荐）

从 [GitHub Release v0.3.0](https://github.com/Zzcx2002/token-plan-monitor/releases/tag/v0.3.0) 下载 [TokenPlanMonitor-0.3.0-win64.zip](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.3.0/TokenPlanMonitor-0.3.0-win64.zip) 和同名 [.sha256 校验文件](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.3.0/TokenPlanMonitor-0.3.0-win64.zip.sha256)，放到同一目录。先校验完整性，PowerShell 里执行：

```powershell
$expected = (Get-Content .\TokenPlanMonitor-0.3.0-win64.zip.sha256 -TotalCount 1).Split(" ")[0].ToLower()
$actual = (Get-FileHash .\TokenPlanMonitor-0.3.0-win64.zip -Algorithm SHA256).Hash.ToLower()
if ($expected -eq $actual) { "OK" } else { "MISMATCH" }
```

装了 Git Bash 或 coreutils 时也可以 `sha256sum -c TokenPlanMonitor-0.3.0-win64.zip.sha256`，输出 `OK` 才算通过。

校验通过后把 zip 解压到**当前用户有权限的目录**（如 `%LOCALAPPDATA%\Programs` 或文档目录；不要放进 `C:\Program Files` 这类受保护位置），双击其中的 `TokenPlanMonitor.exe` 启动。应用是便携的：配置、历史和日志都写在 exe 旁边的 `data\` 与 `logs\` 目录，整个文件夹搬走即完成迁移，删掉文件夹即卸载（凭据管理器里的条目需另行手动删除，见下文）。不需要管理员权限，也不会设置开机自启。

exe 没有购买代码签名证书，首次运行可能弹出 SmartScreen「Windows 已保护你的电脑」。确认下载自本仓库 Release 且 sha256 校验通过后，点「更多信息 > 仍要运行」。

程序用 Windows 命名互斥锁防止重复启动，重复双击不会开出第二个托盘实例。

#### 从源码运行

也可以直接跑源码。把项目放到你喜欢的目录（下面用 `<项目目录>` 指代），在终端里：

```bat
cd /d <项目目录>
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\pythonw.exe -m token_plan_monitor
```

装好依赖后执行一次快捷方式脚本，桌面和当前用户开始菜单会各出现一个「Token Plan Monitor」，之后双击即可启动，不会闪控制台窗口。移动项目或重建 `.venv` 后要重新执行：

```bat
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\New-AppShortcuts.ps1
```

源码运行时数据写在 `<项目目录>\data\`（与便携版的 exe 旁目录规则相同，见下文）。

## 首次配置：需要哪套凭据

首次启动会自动打开设置窗口。**火山方舟与阿里云百炼需要控制面 AK/SK，小米 MiMo 需要专属 Token Plan Key，Antigravity 与 Codex 无需填写任何密钥**：

| 服务商 | 需要 | 从哪拿 |
| --- | --- | --- |
| 火山方舟 | AccessKey ID + Secret AccessKey | 火山引擎控制台的用户级 AK/SK，用于签名调用 `open.volcengineapi.com` |
| 阿里云百炼 | AccessKey ID + Secret AccessKey | 阿里云账号的 AK/SK；RAM 子账号需授予 `AliyunTokenPlanReadOnlyAccess` 与 `AliyunBSSReadOnlyAccess` 只读策略 |
| 小米 MiMo Token Plan | Token Plan API Key（`tp-…` / `ttp-…`） | 小米 MiMo 开放平台 Token Plan 控制台专属 Key（个人版 `tp-…` / 团队版 `ttp-…`），不可与按量 `sk-…` Key 混用 |
| Antigravity 2.0 / Codex | 无需密钥（本机探测） | Antigravity 经 `127.0.0.1` 回环端口查询；Codex 经本机 `codex app-server` 子进程查询，离线回退只读扫描 `~/.codex/sessions/` |

容易踩的坑：

- `sk-...`（百炼还有 `sk-sp-...` 套餐 Key）是**推理 API Key**，不能当火山/百炼 AK/SK 用，也不能替代小米 MiMo 的 `tp-…`/`ttp-…` Token Plan Key。只有要用「Agent 接入」页签的 Claude Code / Codex CLI 接入时才需要额外填推理 Key（小米 MiMo 可按提示复用同款套餐 Key）。
- Region：火山方舟默认 `cn-beijing`；阿里云百炼目前仅支持 `cn-beijing`（已移除海外地域支持）；小米 MiMo 支持 `cn`（中国）、`sgp`（新加坡）与 `ams`（欧洲），需与套餐购买集群一致；Antigravity 与 Codex 固定 `local`。
- 本机系统时间要准确，签名依赖它。
- Secret 输入框留空表示保留已保存的值，界面上不会回显原 Secret。
- 建议使用只具备用量查询所需权限的子账号凭据。

填完点「保存设置」。程序只访问固定的官方 HTTPS 地址，访问令牌只在内存里持有，不落盘、不写日志。

## 开始使用

### macOS 菜单栏

| 操作 | 结果 |
| --- | --- |
| 左键单击图标 | 打开用量详情窗口 |
| 右键 / Control-单击 | 菜单：各套餐/窗口的剩余与已用百分比、按量汇总、最近成功更新时间，以及打开用量详情 / 用量历史 / 立即刷新 / 按量监控 / Token 统计 / 按量设置… / 桌面卡片 / Agent 悬浮胶囊 / 显示模式 / 卡片置顶 / 设置… / 退出（应用顶部「视图」菜单亦提供 `⌘T` 直达 Token 统计） |
| 悬停 | 摘要提示，只列 5 小时和每周 |

图标右下角的圆形徽标会随状态改变颜色和标记：正常、警告（过期或额度偏低）、错误、未配置。关闭窗口只是隐藏，进程还在；要结束程序请用菜单里的「退出」（⌘Q）。

### macOS 桌面卡片

| 操作 | 结果 |
| --- | --- |
| 普通单击 | **不**打开窗口（与 Windows 相反） |
| 拖动空白处 | 移动卡片 |
| 拖动边缘 / 角落 | 调整大小 |
| 右键 / Control-单击 | 操作菜单（没有「打开用量详情」，详情只从菜单栏打开） |
| 右下角圆形箭头 | 立即刷新；刷新中禁用。只有可见按钮区域响应点击，透明外圈仍由卡片处理 |
| Esc | 隐藏卡片，并在重启后保持隐藏 |

卡片以三列显示 5 小时 / 每周 / 每月剩余量，标出最低项（并列时都标），剩余低于告警阈值（默认 10%，可在设置中改）显示「额度偏低」。位置、尺寸、可见性和显示模式重启后恢复；卡片按显示器可用区域定位，支持负坐标布局，屏幕拔掉后会自动校正，不会霸占其他应用的全屏空间。

「显示模式」可在**悬浮卡片**和**桌面组件**之间切换。桌面组件落在所有普通桌面的桌面层，其他应用窗口可以盖住它，全屏应用中不显示；仍可拖动、缩放和刷新。桌面模式下「卡片置顶」不可用，切回悬浮卡片会恢复你之前的置顶选择。退出应用后组件随之消失。

### 用量详情

<img src="docs/images/details-ark.png" width="560" alt="Windows 原生主窗口概览页（深色 ClearType）：各套餐剩余容量、进度条与重置时间">

数字和进度条统一表示**剩余**容量，已用百分比是辅助说明；有绝对额度的套餐额外显示绝对值（火山方舟为 AFP，百炼 Coding Plan 为额度，百炼 Token Plan 只有百分比）。顶部是状态、最近成功更新和错误原因，底部操作栏固定可见，中间容量区可滚动并随窗口宽度重排；后台刷新和缩放窗口时保持滚动位置与键盘焦点。

每个窗口的重置时间下方还有一行趋势说明：由本机历史算出的消耗速率（约 x%/小时，有绝对额度时附绝对速率）与预计耗尽时刻；预计耗尽早于重置时用警告色标出。样本不足时明说「记录不足，持续使用后可预测」，近期没有消耗时显示「近期无消耗」——所有预测都带「预计/约」字样，只百分比的套餐不会凭空出现绝对数字。

### Windows

Windows 原生 Rust 版采用统一主窗口与 **5-L1 全高左侧导航**（**概览** / **Token 统计** / **用量历史** / **Agent 接入** / **设置**），支持 `184dp <-> 56dp` 折叠窄轨与 `<800dp / >=840dp` 迟滞切换；「设置」收敛为 **4 个粘性子页签**（**套餐** / **按量** / **偏好** / **Agent 监控**）。单击托盘图标打开主窗口（悬停看摘要，右键看各窗口详情、Token 统计与快捷操作）。桌面卡片采用无控制键设计（**无最小化 / 最大化 / 关闭按钮**），保留拖动、刷新状态指示、八方向缩放及主题切换；支持 **4 种布局**（条形 `bar`、环形 `ring`、堆叠套餐 `stacked_plans`、堆叠按量 `stacked_metered`）。**单击打开主窗口**（拖动不会误触），默认置顶，可取消置顶或隐藏并通过托盘菜单「桌面卡片」恢复。

<img src="docs/images/island-expanded.png" width="460" alt="Windows 原生灵动岛展开态（深色 125% DPI）：对齐会话树、无描边 Bot 徽章、待审批提醒与 3 分类 Token 凹槽（离线预览、示例数据）">

### 多套餐、按量多余额、Token 统计与 Wave R10A–R10E 亮点

- **导航与设置中心**：macOS 维持原生 AppKit / PyObjC 5 页签设置基线（「套餐」「按量」「偏好」「Agent」「Agent 接入」）；Windows 将「Agent 接入」提升至 L1 全高侧栏，「设置」内收敛为 4 个子页签（「套餐」「按量」「偏好」「Agent 监控」），采用渐进披露折叠区块管理多套云端与本机配额、5 类按量计费账号与本地代理、外观/刷新/告警及本机 Agent（14 个内置 + 自定义进程关键词）监控。
- **Token 统计与灵动岛联动**：独立「Token 统计」视图按模型展示 **输入 / 输出（含推理内联附注）/ 缓存读** 3 类核心分段条、缓存命中率圆环及多日趋势（底层账本无损保留原始字段）；灵动岛实时监测本机 14 个内置 Agent（含 Hook 精确追踪与 5 项子代理状态）及自定义进程关键词，支持任务完成与等待审批提醒。
- **Wave R10A–R10E 关键改进（`b3206df`）**：柔和微棱曜石仪表盘图标与双主题自适应图标池（42 枚 PNG / 16 对深色变体，含 `zcode`）；Pass-2 不透明 L3 下拉与悬停提示浮层；离线断网「缓存」与「重置待确认」琥珀色徽章；对齐 Agent 会话树与无描边青色 `Bot` 徽章；单调相位状态图标（`R-A` / `W-A` / `W-C` / 异常叉号）与减弱动效瞬间切换。

### 用量历史与低额度告警

- **历史**：每次成功查询追加一行到 `history/<服务商>.<地域>.jsonl`（见下文数据目录），只含接口已报告的百分比/额度数字和 AccessKey ID 的单向指纹，不含任何凭据。数值没变化时 15 分钟内只记一条，有变化立即记录；保留 90 天、单文件上限 1 万行，超出自动轮转。切换服务商或账号**不清历史**（趋势只按当前账号和当前窗口周期计算），想删除直接删文件。 macOS 历史窗口可为当前账号的旧版记录一次性指定地域。原始文件保留。
- **历史窗口**：托盘/菜单栏菜单「用量历史」打开独立窗口（Windows 在统一窗口切到「用量历史」标签），按当前快照里实际存在的窗口各画一张剩余%折线/面积图（固定 0–100 轴）。顶部一行时间范围选择器（24小时 / 7天 / 30天 / 90天，默认 24小时，90 天即保留上限）同步作用于全部图表。每个窗口周期一条独立线段，**重置处断开不连线**，重置位置有细线与「重置」标注（周期过密时自动省略标注）；告警阈值画成虚线参考线（剩余低于阈值即告警的位置）。悬停显示十字线与提示（数值领先：剩余%、时间，绝对值仅在接口报告过时显示）；每张图下有「数据列表」披露表格，不悬停也能读到每个采样桶的数值。只展示**当前账号**的历史；只报比例的套餐绝不显示编造的绝对额度；记录不足时如实说明。启动时从磁盘播种历史，刷新失败保留上次数据。两端图表由同一套布局数据驱动：macOS 用原生绘图，Windows 原生 Rust `v0.4.0` 使用 DirectWrite / tiny-skia 渲染（公开 `v0.3.0` 包仍为 Tk Canvas），数据、断点、阈值线与交互行为一致。
- **告警**：设置窗「低额度告警」组可开关系统通知、设阈值（1–99%）、可选「窗口重置时提醒」。任一窗口剩余下穿阈值时通知一次；剩余回到阈值以上或窗口重置后自动重新启用，不会重复轰炸。重启应用后若仍低于阈值会再提醒一次。
- **通知渠道**：macOS 走通知中心（首次会请求授权；被拒绝时降级为旧版通知 API，再不可用则在设置窗如实说明），点击通知打开用量详情；低额度通知为**时效性通知**，专注/勿扰模式下也可突破（需系统「允许时效性通知」开启，默认开）。ad-hoc 签名重新构建后系统可能要求重新授权。Windows 原生 Rust `v0.4.0` 使用原生 Win32 `Shell_NotifyIconW` 托盘通知；受 `pystray 0.19.5` 能力限制而**无法点击气泡打开应用**的限制仅适用于已发布的 `v0.3.0` ZIP 及旧版 Python 源码运行，请单击或右键托盘图标打开主窗口与菜单。源码运行 / `--preview` 模式不发系统通知，设置窗会说明原因。

<img src="docs/images/history-ark.png" width="560" alt="Windows 原生用量历史页（深色 ClearType）：周期折线、重置断点与告警虚线（离线预览渲染、假数据）">

## 外观

- **macOS**：支持**浅色 / 深色 / 跟随系统**三段式外观切换（可在用量详情窗口或「设置 > 偏好」实时预览并切换，取消或按 Esc 回滚）。颜色全部使用系统动态色或按外观配对的自定色，切换系统外观或应用内主题时已打开的窗口立即重绘。强调色、按钮高亮和焦点环跟随系统「强调色」；卡片圆角、阴影和背景材质是原生的，并遵循系统「辅助功能 > 显示 > 降低透明度」。
- **Windows**：默认跟随系统应用主题，每 2 秒检查一次；主窗口右上角 ◐ 菜单和设置里的三段选择器可立即选浅色 / 深色 / 跟随系统，选择实时预览，取消或按 Esc 会回滚。系统关闭「透明效果」时自动改用实心背景。

设置正文可滚动，Tab / 回车保存 / Esc 取消，以及 ⌘C、⌘V 等原生文本编辑快捷键都可用。校验失败时保留你输入的内容并聚焦到出错的字段；鉴权或配置错误优先提示「检查凭据」，网络错误优先提示「重试」。断网时保留上次成功数据并标记过期；从睡眠唤醒后如果已到期，只会合并刷新一次。

## 接入 Claude Code 与 Codex CLI

<a id="接入-claude-code"></a>

选好服务商后可以顺带选模型，一键把接入信息写进 **9 个受支持的 CLI 工具**（Windows 原生 Rust `v0.4.0` 独立 L1「Agent 接入」页签，采用 Plan-First 批量预览、凭据掩码清除与固定锁序写入；闭源 IDE 仅提供只读复制指引）。macOS 维持「设置 > Agent 接入」基线。

<img src="docs/images/hookup-9cli.png" width="560" alt="Windows 原生 L1「Agent 接入」页签（深色 ClearType，9-CLI 网格与 ZCode 运行锁提示，零虚线调试框）">

### 9-CLI 接入总览

| 目标 CLI | 默认配置文件 | 环境变量覆写 | 关键安全边界 |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/settings.json`（及 `~/.claude.json`） | `CLAUDE_CONFIG_DIR` | 删除遮蔽键 `ANTHROPIC_API_KEY`；不解析失败不重建 `.claude.json` |
| Codex CLI | `~/.codex/config.toml` | `CODEX_HOME` | 保留注释与无关小节；支持 `env_key`；绝不触碰 `auth.json` |
| Hermes | `~/.hermes/config.yaml` | `HERMES_HOME` | 写入具名 `providers.tpm-*` 与 `model.{provider,default}`，剥离旧连接键；绝不读写 `.env` |
| OpenClaw | `~/.openclaw/` 下 `openclaw.json` / `auth-profiles.json` / 按需 `models.json` | `OPENCLAW_CONFIG_PATH` | 不修改 OAuth profile 或无关服务商；多文件逆序原子回滚 |
| OpenCode | `~/.config/opencode/opencode.json`（或 `.jsonc`） | `OPENCODE_CONFIG` | 支持 `api_key` 或 `{env:VAR}` |
| Kimi Code | `~/.kimi-code/config.toml` | `KIMI_CODE_HOME` | 支持 `api_key` 或 `api_key_env` |
| ZCode | `~/.zcode/v2/provider_config.json` | `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` | **运行中自动锁定禁止写入**，防止覆盖内存态 |
| MiniMax Code | `~/.minimax/config.yaml` | `MINIMAX_DATA_DIR` | 仅合并顶层 `custom_provider:`，绝不改 `provider.minimax` |
| Qwen Code | `~/.qwen/settings.json` | `QWEN_HOME` | 支持 `api_key` 或 `envKey` |

**写到哪里**：

- **Claude Code**：默认 `~/.claude/settings.json`（Windows 上是 `%USERPROFILE%\.claude\settings.json`），并遵循 `CLAUDE_CONFIG_DIR`。另外会把 `~/.claude.json` 的 `hasCompletedOnboarding` 置为 true 以跳过首次引导；该文件若无法解析则**跳过**，绝不重建（它还保存项目历史）。
- **Codex CLI**：写入 `~/.codex/config.toml`（Windows 上是 `%USERPROFILE%\.codex\config.toml`），保留用户原有注释与 `notify` / `[mcp_servers.*]` 等无关段落，写入前先通过 `tomllib.loads` 校验并使用带时间戳的 `.bak.*` 备份。**绝不触碰** `~/.codex/auth.json`，以保证 ChatGPT OAuth 登录会话完整不受影响。
- 确认弹窗都会显示解析后的绝对路径——从访达 / Windows 资源管理器启动的应用不继承终端里的环境变量，所以以弹窗显示的路径为准。

**改哪些键**，其余一律保留：

| 键 | 行为 |
| --- | --- |
| `env.ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN` / `ANTHROPIC_MODEL` | 总写 |
| `env.ANTHROPIC_API_KEY` | 存在则删除（它会遮蔽 `ANTHROPIC_AUTH_TOKEN`） |
| 顶层 `model` 指向的别名那一档（`opus` -> `ANTHROPIC_DEFAULT_OPUS_MODEL`，sonnet/haiku 同理） | 改为所选模型 |
| 其他档位 | 原本为空才填；已有值不动 |
| `env.CLAUDE_CODE_SUBAGENT_MODEL`（可选） | 不选：原本为空才填、已有值不动；选择后：写入所选模型 |
| `env.CLAUDE_CODE_AUTO_MODE_MODEL`（可选） | 选择了才写；不选则完全不碰（不写、不填、不删） |
| 顶层 `model` | 改为所选的具体模型名 |

为什么要动档位：Claude Code 里 `model: "opus"` 只是别名，真正选出模型的是 `ANTHROPIC_DEFAULT_OPUS_MODEL`。只写 `ANTHROPIC_MODEL` 对这种配置基本无效。副作用是顶层 `model` 变成具体模型名后，`/model opus` 走的是 `ANTHROPIC_DEFAULT_OPUS_MODEL`（现在等于所选模型），与你原来纯靠别名的分层用法不同。

**安全**：每次写入前先把原文件备份为 `settings.json.bak.<时间戳>`——备份里是上一版的明文 Key，所以它和原文件一样收紧为仅所有者可读写（macOS 上是 `0600`，并顺手把此前遗留的全局可读备份一起收紧），只合并不重建；文件不是有效 JSON 或 `env` 不是对象时**放弃写入且不动原文件**；重复点击结果一致。点击后先弹出逐条变更清单，确认才写。Windows 上 Python 的 `chmod 0600` 只能切换只读属性，真正的访问控制由文件所在目录的 NTFS ACL 继承决定——`%USERPROFILE%\.claude` 默认仅本用户可访问；**便携版请解压在用户私有目录，不要放在所有人可写的共享文件夹**，否则明文文件会继承过宽的权限。

**要知道的代价**：

- 推理 Key 平时只存系统凭据库（macOS 钥匙串 / Windows 凭据管理器），但 Claude Code 通过环境变量消费它，所以写入后的 `settings.json` 里 `ANTHROPIC_AUTH_TOKEN` 是明文（macOS 权限 `0600`；Windows 上依赖上一段说明的 NTFS ACL；以本账户运行的进程仍能读到），它的备份同样是明文。确认弹窗会说明这一点。
- 重写 `settings.json` 会丢掉 `//`、`/* */` 注释和键的顺序（值不受影响）；`~/.claude.json` 会被整体重新格式化并同样收紧权限，不存在时会被创建。
- 官方只承诺 permissions / hooks / apiKeyHelper 一类编辑会热重载，没点名 `env` 和 `model`，所以**请重开一个 Claude Code 会话**确认生效。

**Base URL 与模型**：留空时用服务商默认地址，而拼进这个地址的 Region 会先按「格式 + 该服务商支持的地域」校验，与保存凭据用的是同一条规则。带账号密码的地址（`https://user:pass@host`）一律拒绝：`@` 之前的部分不是主机名，看起来正规的域名可能被悄悄替换成别的主机，而密钥正要发往那里。百炼默认是已验证的 `https://token-plan.<region>.maas.aliyuncs.com/apps/anthropic`，粘贴 OpenAI 兼容地址（`/compatible-mode/v1`）会被自动改写，填你自己域名下的代理地址可以原样保留；百炼提供一份模型清单（默认 `auto`），自定义模型 ID 只能包含字母、数字和 `. _ : / + -`。火山方舟可在设置中选择 [Agent Plan](https://docs.volcengine.com/docs/ark/agent-plan-personal-claude-code?lang=zh) 或 [Coding Plan](https://console.volcengine.com/ark/region%3Acn-beijing/docs/coding-plan-personal-ai-other-tools)。两个官方地址分别为 `https://ark.cn-beijing.volces.com/api/plan` 和 `https://ark.cn-beijing.volces.com/api/coding`，模型 ID 可自行填写。

**Auto mode 分类模型（可选）**：Claude Code 的 auto mode 用一个轻量模型（分类器）判断每条命令是否安全。设置里默认是「不设置」，此时 `CLAUDE_CODE_AUTO_MODE_MODEL` 完全不写入、也不改动（你在文件里手写的值原样保留）。选择后会随一次写入一并更新，确认清单会逐条说明。**建议选轻量模型**（如 `qwen3.6-flash`）：分类模型偏重时判断容易超时，auto mode 会因此拦下工具调用、要求重试（实测该键在 Claude Code 2.1.322 生效；更早版本可能忽略它，忽略时不影响其他配置）。

**Subagent 模型（可选）**：`CLAUDE_CODE_SUBAGENT_MODEL` 决定子代理（subagent）默认用哪个模型。设置里默认是「默认」，沿用既有规则：文件里已有值原样保留、原本为空则回填所选主模型。显式选择某个模型（或填自定义 ID）后，切换/写入时会把它写进该键、覆盖已有值；确认清单会单独列出一行。想让它跟随主模型就保持「默认」。

在支持接入的服务商之间来回切换时，各自填的模型与 Base URL 会被记住；推理 Key 只在本次运行的内存里留草稿、不回显，但字段标题会提示「已保存，留空保持不变」。取值优先级是：本次填写 > 磁盘上的真实配置 > 该服务商上次保存的偏好 > 服务商默认。把磁盘配置排在已存偏好之前，是为了你手工改过的接入地址不会被下一次写入悄悄还原成旧值。

## 接入 Codex CLI

「Agent 接入」页签里还有一个 Codex CLI 接入区，支持把火山方舟、阿里云百炼、小米 MiMo 三家兼容 Codex 的服务商一键写入本机 Codex CLI 配置，免掉手抄 Base URL、模型名与鉴权方式。

**写到哪里**：`$CODEX_HOME/config.toml`；未设置 `CODEX_HOME` 时是 `~/.codex/config.toml`（Windows 上为 `%USERPROFILE%\.codex\config.toml`）。确认弹窗会显示解析后的绝对路径。

**安全边界**：

- 只有主动点击「写入 Codex 配置」并在逐条变更清单上确认后才会写；写入前先把原文件备份为带时间戳的副本，再以 `0600` 权限原子替换，写入后的文档会经 `tomllib` 重新解析校验。
- **绝不读取或修改 `~/.codex/auth.json`**，ChatGPT 登录态保持不变；配置里的注释与无关小节（如 `notify`、`[mcp_servers.*]`）原样保留，只合并不重建。
- 鉴权方式二选一：直写 Token（明文写入 `config.toml`，权限 `0o600`——Windows 上 chmod 仅切换只读属性，实际访问控制取决于 `~/.codex` 目录的 NTFS ACL，请勿放在多人可写位置）；或写入环境变量名（`env_key`），此模式本工具不保存 Token，需由你在运行环境中自行导出该变量。服务商、模型、Base URL 等非密选择记在数据目录的 `codex.json`，不含任何 Key。

## 文件和凭据在哪里，怎么彻底删除

### macOS

```text
~/Library/Application Support/TokenPlanMonitor/
  config.json                 服务商、多套餐账号、Region、刷新间隔和告警设置
  claude.json                 Claude Code 接入选择（模型 / Base URL，不含 Key）
  codex.json                  Codex CLI 接入选择（Provider / 模型 / Base URL / 鉴权方式，不含 Key）
  models.json                 服务商模型清单缓存
  agents.json                 Agent Island 与 Hook 偏好配置
  metered.json                按量计费账号与本地代理配置
  metered_pricing.json        按量计费单价配置
  metered/                    按量账单缓存（bills/*.json）与事件日志（events/*.jsonl）
  snapshots/<服务商>/<地域>/<账号指纹>.json   对应来源最近成功的用量缓存
  history/<服务商>.<地域>.jsonl   追加式用量历史（百分比/额度 + AK 指纹，90 天 / 1 万行轮转）
  agent-state/                本机 Agent Hook 运行状态文件（*.json）
  widget.json                 卡片位置、尺寸、可见性、置顶状态和桌面组件模式
  window_geometry.json        各窗口与卡片的尺寸位置
  appearance.json             外观选择：light / dark / system 及卡片样式偏好
  instance-*.lock             单实例锁；退出后保留文件，由系统释放锁
~/Library/Logs/TokenPlanMonitor/
  app.log                     脱敏运行日志
  fatal.log / fatal.log.1     未捕获致命异常日志（启动失败排查）
```

AK/SK 与 API Key 只存 macOS 登录钥匙串，service 为 `TokenPlanMonitor`，按用途分条目存储（升级后仍可读取旧的 `_access_key_id` 和 `_secret_access_key` 后缀条目）：

| 用途 | account |
| --- | --- |
| 火山方舟 / 百炼 / 小米 MiMo 默认控制面 | `volcengine_credentials` / `bailian_credentials` / `xiaomi_mimo_credentials` |
| 多套餐账号控制面 | `plan:<account_id>:credentials`（或 `plan:<account_id>:ak` / `plan:<account_id>:sk`） |
| 按量计费 API 与代理令牌 | `metered:<account_id>:api_key`、`metered:<account_id>:access_key_id`、`metered:<account_id>:secret_access_key`、`metered:__proxy__:token` |
| 接入 Agent 的推理 Key | `volcengine_inference_api_key` / `bailian_inference_api_key` / `xiaomi_mimo_inference_api_key` |

切换服务商不会读取或覆盖另一家的凭据，控制面 AK/SK 与推理 Key 互不复用。拒绝钥匙串访问会直接报错，**不会**降级成明文文件。

彻底清除：在「钥匙串访问」里删除 service 为 `TokenPlanMonitor` 的上述条目，删掉上面的数据目录和日志目录，并清理外部写入——`~/.claude/settings.json` 里的明文 Key 与每一份 `settings.json.bak.*` 备份，如接入过 Codex CLI 则从 `~/.codex/config.toml`（或 `$CODEX_HOME/config.toml`）移除本工具写入的配置段及其 `config.toml.bak.*` 备份（`auth.json` 本工具从不触碰，无需处理），以及如接入过 Antigravity Hook 则从 `~/.gemini/config/hooks.json` 移除本工具写入的 Hook 项（或先在设置中点击移除）。切换服务商、地域或账号时只读取对应来源的快照（历史记录按服务商保留，可手动删 `history/` 下对应文件），不会自动迁移 Windows 的配置。

### Windows

便携版的可写数据全部落在 exe 旁边，源码运行时落在项目目录下，下面用 `<根目录>` 统一指代：

```text
<根目录>\
  data\config.json              服务商、多套餐账号、Region、刷新间隔、告警设置等非敏感配置
  data\claude.json              Claude Code 接入选择（模型 / Base URL，不含 Key）
  data\codex.json               Codex CLI 接入选择（Provider / 模型 / Base URL / 鉴权方式，不含 Key）
  data\models.json              服务商模型清单缓存
  data\agents.json              Agent Island 与 Hook 偏好配置
  data\metered.json             按量计费账号与本地代理配置
  data\metered_pricing.json     按量计费单价配置
  data\metered\                 按量账单缓存（bills\*.json）与事件日志（events\*.jsonl）
  data\snapshots\<服务商>\<地域>\<账号指纹>.json   多套餐用量缓存
  data\history\<服务商>.<地域>.jsonl   追加式用量历史（百分比/额度 + AK 指纹，90 天 / 1 万行轮转）
  data\agent-state\             本机 Agent Hook 运行状态文件（*.json）
  data\widget.json              卡片位置、可见性和置顶状态
  data\window_geometry.json     各窗口与卡片的尺寸
  data\appearance.json          外观选择：light / dark / system
  logs\app.log                  脱敏运行日志
  logs\fatal.log / fatal.log.1  未捕获致命异常日志（启动失败排查）
```

源码运行的根目录下还有 `assets\app.ico`（快捷方式与窗口图标）；便携版的图标是只读资源，随 exe 打包在应用内部，不进数据目录。单实例靠 Windows 命名互斥锁实现，不产生锁文件。

AK/SK 与 API Key 只存 Windows 凭据管理器，service 为 `TokenPlanMonitor`，按用途分条目存储：

| 用途 | account |
| --- | --- |
| 火山方舟 / 百炼 / 小米 MiMo 默认控制面 | `volcengine_access_key_id` / `volcengine_secret_access_key`、`bailian_access_key_id` / `bailian_secret_access_key`、`xiaomi_mimo_access_key_id` / `xiaomi_mimo_token_plan_api_key` |
| 多套餐账号控制面 | `plan:<account_id>:ak` / `plan:<account_id>:sk` |
| 按量计费 API 与代理令牌 | `metered:<account_id>:api_key`、`metered:<account_id>:access_key_id`、`metered:<account_id>:secret_access_key`、`metered:__proxy__:token` |
| 接入 Agent 的推理 Key | `volcengine_inference_api_key` / `bailian_inference_api_key` / `xiaomi_mimo_inference_api_key` |

切换服务商不会读取或覆盖另一家的凭据，控制面 AK/SK 与推理 Key 互不复用。程序不会自动删除它们；不想保留时到「凭据管理器 > Windows 凭据」手动删除 service 为 `TokenPlanMonitor` 的上述条目，清理上述 9-CLI 写入的配置文件及 `.bak.*` 备份（如曾接入；`auth.json` 与 `.env` 无需处理）和 `%USERPROFILE%\.gemini\config\hooks.json` 中的对应写入（如曾接入），再删掉便携文件夹（或项目目录）。配置或缓存损坏时会用安全默认值或空状态，不会导致启动崩溃。

## 隐私与安全边界

- 只访问固定的官方 HTTPS 地址（火山引擎 OpenAPI、阿里云 Model Studio 与百炼控制台网关、DeepSeek、Xiaomi MiMo 套餐/按量网关 `token-plan-{cn,sgp,ams}.xiaomimimo.com` / `api.xiaomimimo.com`）以及用户显式配置的 OpenAI / Anthropic 兼容 HTTPS 端点，不允许自定义脚本，无遥测。
- **Antigravity 本地监测**：仅通过本机 `127.0.0.1` 回环端口向运行中的 Antigravity Language Server 查询配额，或只读增量解析 `~/.gemini/antigravity/brain` 中的 `PLANNER_RESPONSE` Token 计数；**绝不**读取 Google OAuth 凭据，**绝不**请求 `cloudcode-pa.googleapis.com`，也不读取或落盘对话正文与代码。
- **Codex 本机监测**：优先经本机 `codex app-server` 的 JSON-RPC 接口查询订阅剩余百分比，未安装或超时时只读扫描 `~/.codex/sessions/` 的限流记录；**绝不**读取或修改 `~/.codex/auth.json` 中的 ChatGPT OAuth 登录态，也不访问非公开云端接口。
- **按量计费本地代理**：可选的本地转发代理仅监听 `127.0.0.1` 回环地址，仅统计请求与 token 用量元数据，不记录或落盘对话正文与代码。
- 控制面 Secret 只进系统凭据库，不进配置文件、缓存或日志；例外仅限你主动在 9-CLI「Agent 接入」中经 Plan-First 确认的明文模式写入（含时间戳备份；Codex、Hermes、OpenClaw、OpenCode、Kimi Code 与 Qwen Code 均可选 `env_key` 模式不写明文 Key）。百炼的控制台访问令牌只在内存中持有。
- 用量数据只在本机显示和缓存，不上传任何第三方。历史文件只含接口已报告的百分比/额度数字与 AccessKey ID 的单向指纹（sha256 前 12 位），不含 Secret、推理 Key 或任何可还原凭据的内容。
- 界面监控本身只做本地读取，不修改外部工具配置；仅在你主动确认写入或配置 Hook 时，才会按环境变量覆写（`CLAUDE_CONFIG_DIR`、`CODEX_HOME`、`HERMES_HOME`、`OPENCLAW_CONFIG_PATH`、`OPENCODE_CONFIG`、`KIMI_CODE_HOME`、`ZCODE_PERSONAL_PROVIDER_CONFIG_FILE`、`MINIMAX_DATA_DIR`、`QWEN_HOME`）合并写入对应目标配置或 `~/.gemini/config/hooks.json`，全部保留备份并在失败时逆序原子回滚。
- 点击「写入 Codex 配置」时才合并写入 `$CODEX_HOME/config.toml`（默认 `~/.codex/config.toml`）：先显示逐条变更清单，确认后带时间戳备份、`0600` 原子写并重新解析校验；保留注释与 `notify`、`[mcp_servers.*]` 等无关小节，**绝不触碰 `~/.codex/auth.json`**。
- **Hermes 接入边界**：仅合并 `$HERMES_HOME/config.yaml`（默认 `~/.hermes/config.yaml`）中的具名 `providers.tpm-*` 与 `model.{provider,default}` 字段并主动剥离旧 `model` 连接键，写前保留带时间戳 `.bak.*` 备份并回读校验，**绝不读取或写入 `.env`**。
- **OpenClaw 接入边界**：仅按三文件模型合并 `openclaw.json`、`auth-profiles.json` 与按需同步的 `models.json`，写前保留带时间戳备份并在任一写入失败时执行**逆序原子回滚**；**绝不修改 OAuth profile 或无关服务商**。
- **扩展 5-CLI 边界**：OpenCode（`opencode.json`/`.jsonc`）、Kimi Code（`~/.kimi-code/config.toml`）、ZCode（`~/.zcode/v2/provider_config.json`，**运行中拒绝写入**）、MiniMax Code（`~/.minimax/config.yaml` 顶层 `custom_provider:`）与 Qwen Code（`~/.qwen/settings.json`）均仅做最小范围合并、带备份并支持恢复默认。

## 常见问题

- **提示鉴权失败**：确认用的是账号 AK/SK 而不是 `sk-...` 推理 Key，检查 IAM/RAM 权限和本机系统时间。
- **显示未找到套餐**：确认账号确实订阅了对应套餐（火山方舟 Agent Plan 或 Coding Plan；百炼 Token Plan 个人版或 Coding Plan；小米 MiMo Token Plan，且使用了 `tp-…`/`ttp-…` 专属 Key 与匹配的地域）。
- **数据可能过期**：检查网络、代理或服务状态；界面显示的是最近一次成功数据，不会假装是实时的。
- **没有绝对额度 / 没有 token 总数**：接口只返回百分比时，程序不会虚构绝对容量。百炼 Token Plan 个人版就是只有百分比。
- **首次打开被 macOS 阻止**：见上面 Gatekeeper 说明，用「仍要打开」，不要关掉系统安全保护。
- **界面只有中文**：目前确实如此，屏上文案尚未做英文本地化。[English README](README.en.md) 里有一份中英对照表可以帮你认字。
- **想换账号**：改凭据后旧账号的内存快照和缓存会被清除，避免串号展示。

## 许可与致谢

MIT 许可，见 [LICENSE](LICENSE)。签名与响应解析参考 [CC Switch](https://github.com/farion1231/cc-switch)（`src-tauri/src/services/coding_plan.rs`，调研固定 revision `ef7b77dee255e2c3b9a594de454eae21476ca687`）与 [阿里云百炼 CLI](https://github.com/modelstudioai/cli)（`packages/core/src/client/acs.ts`、`packages/core/src/console/gateway.ts`、`packages/core/src/console/models.ts`、`packages/commands/src/commands/usage/`，调研固定 revision `fa8330c27862635f7d769c5488c33a06a47063d5`），但不依赖二者。两者的版权与许可文本（MIT / Apache-2.0）以及随应用打包的第三方运行时许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 开发者

源码运行、打包 macOS DMG 与 Windows 便携包、离线界面预览与验收、测试与实时验证：[docs/development.md](docs/development.md)。

### 产品网站

双语产品官网（[中文](https://zzcx2002.github.io/token-plan-monitor/) / [English](https://zzcx2002.github.io/token-plan-monitor/en/)）是 `site/` 目录下的 Astro 静态站点，通过 GitHub Actions 部署到 GitHub Pages（工作流：[.github/workflows/pages.yml](.github/workflows/pages.yml)）。本地开发、图标与 OG 图生成、发布数据更新和浏览器验证见 [site/README.md](site/README.md)；网站不使用分析脚本或外部字体，仅使用轻量原生 JavaScript 处理 Hero 视图切换、服务商筛选、浅色/深色主题切换与移动端导航菜单关闭交互。
