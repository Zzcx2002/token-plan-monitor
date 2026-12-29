[中文](README.md) | [English](README.en.md)

<p align="center">
  <img src="assets/app.png" width="88" alt="Token Plan Monitor logo">
</p>

<h1 align="center">Token Plan Quota Monitor</h1>

<p align="center">
  <strong>Know what’s left, at a glance.</strong><br>
  A standalone Windows tray / macOS menu-bar utility that shows <strong>how much capacity your subscription plan has left</strong> across the 5-hour, weekly and monthly windows.
</p>

<p align="center">
  <a href="https://zzcx2002.github.io/token-plan-monitor/en/">Product site</a> ·
  <a href="#quick-download">Quick download</a> ·
  <a href="#install">Install</a> ·
  <a href="#privacy-and-security-boundaries">Privacy</a> ·
  <a href="https://github.com/Zzcx2002/token-plan-monitor/releases">Releases</a>
</p>

<p align="center">
  <strong>3</strong> cloud plans · <strong>2</strong> local quota probes · <strong>5</strong> metered APIs · <strong>14</strong> built-in agents · <strong>7</strong> read-only log sources · <strong>9</strong>-CLI hookup · <strong>0</strong> telemetry or usage uploads
</p>

| Desktop card · light | Desktop card · dark |
| --- | --- |
| <img src="docs/images/card-ark.png" width="380" alt="Desktop card in light appearance"> | <img src="docs/images/card-ark-dark.png" width="380" alt="Desktop card in dark appearance"> |

> Screenshots come from the offline UI preview harness with fake numbers. They do not include the out-of-window shadow or the desktop backdrop blur, so the real thing looks slightly softer.

> **The app interface is currently Chinese-only.** There is no English localization yet, so the Chinese terms quoted throughout this document are exactly what you will see on screen. They are all collected in the [glossary](#glossary-of-on-screen-chinese) below. The English product site and this README do not change the in-app language.

Three cloud plan providers today — **Volcengine Ark (火山方舟)** (Agent Plan / Coding Plan), **Alibaba Cloud Model Studio (阿里云百炼)** (Token Plan Individual / Coding Plan), and **Xiaomi MiMo Token Plan (小米 MiMo)** (`tp-…` / `ttp-…`, `cn` / `sgp` / `ams` clusters, Credits) — alongside two keyless local quota probes (**Antigravity 2.0** over a local loopback port, and **Codex CLI** via a local `codex app-server` subprocess with read-only `~/.codex/sessions/` fallback). Also included: **5 metered API providers** with stacked multi-balance desktop cards (Volcengine Ark, Model Studio, DeepSeek, Xiaomi MiMo, and custom OpenAI / Anthropic-compatible endpoints with local proxy metering + log/billing reconciliation), **per-model Token Usage Statistics** (7 read-only local log sources including Hermes `state.db` and OpenClaw `sessions/*.jsonl`), and **Agent Island** local detection for 14 built-in AI Agents (Claude Code, Codex, Antigravity, MiMo Code, Hermes, Trae, Qoder, OpenClaw, Cursor, OpenCode, Gemini CLI, Windsurf, Kiro, Qwen Code) plus custom process keywords. Multi-plan setups are supported.

## Quick download

| Platform | Version | Download | Requirements |
| --- | --- | --- | --- |
| macOS | v0.4.0 | [TokenPlanMonitor-0.4.0-arm64.dmg](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-arm64.dmg) | macOS 14+ · Apple Silicon (arm64) |
| Windows | v0.3.0 (published); native Rust v0.4.0 on `main` | [TokenPlanMonitor-0.3.0-win64.zip](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.3.0/TokenPlanMonitor-0.3.0-win64.zip) | Windows 10 / 11 · 64-bit |

> **Native Rust Windows `v0.4.0` (`b3206df` verified baseline) footprint**: single-file **`4.777 MiB`** (exact `5,008,896 B` · `FileVersion 0.4.0.0`), `PrivWS 13.12–17.09 MiB`, `GDI 16 / USER 14`, `0 GPU / VCRUNTIME140 / winmm DLL`, `123` ClearType scenes, `184/184` Golden Oracle `0 diff`. During Pre-Phase the download link above still points to the published `v0.3.0` portable ZIP until the `v0.4.0` Windows ZIP is uploaded to Releases.

Full install steps, SHA-256 checksums and Gatekeeper / SmartScreen first-launch guidance are under [Install](#install); the [product site download section](https://zzcx2002.github.io/token-plan-monitor/en/#download) links to the same files. Windows can also [run from source](#run-from-source).

## Contents

- [Quick download](#quick-download)
- [What it does / what it does not](#what-it-does--what-it-does-not)
- [Support matrix](#support-matrix)
- [Install](#install)
- [First setup: which credentials you need](#first-setup-which-credentials-you-need)
- [Using it](#using-it)
- [Appearance](#appearance)
- [Claude Code hookup](#claude-code-hookup)
- [Codex CLI hookup](#codex-cli-hookup)
- [Where files and credentials live, and how to remove them](#where-files-and-credentials-live-and-how-to-remove-them)
- [Privacy and security boundaries](#privacy-and-security-boundaries)
- [FAQ](#faq)
- [Glossary of on-screen Chinese](#glossary-of-on-screen-chinese)
- [License and acknowledgements](#license-and-acknowledgements)
- [Developers](#developers)

## What it does / what it does not

**Does**:

- **Multi-plan capacity & metered multi-balance dual-track**: queries official APIs or keyless local quota probes on a schedule (every 15 minutes by default, configurable 5–1440 minutes); supports multiple Volcengine Ark / Model Studio / Xiaomi MiMo Token Plan accounts plus local Antigravity 2.0 and Codex CLI quota probes, and metered API tracking across Volcengine Ark, Model Studio, DeepSeek, Xiaomi MiMo, and custom OpenAI / Anthropic-compatible endpoints via local proxy metering and log/billing reconciliation. Hover for a summary and click for remaining percentages, progress bars, and reset times; keeps a draggable, resizable card on your desktop (with adaptive HUD rings, Bento grids, and stacked multi-account metered balance cards on macOS).
- **Per-model Token Stats & Dynamic Island linkage**: dedicated Token 统计 (Token Statistics) view aggregates 7 read-only local log sources (Claude Code, Codex, Antigravity, MiMo Code, OpenCode, Hermes `state.db`, OpenClaw `sessions/*.jsonl`) plus local proxy metering into strictly 3 UI segments — **Input / Output (inline reasoning note) / Cache read** (raw ledger fields remain lossless) — with cache-hit rings and multi-day trends; Dynamic Island detects 14 built-in AI Agents, custom process keywords, and subagent activity in real time with monotonic phase icons and live `+Δ` pulse linkage.
- **Local history and early alerts**: every successful query is appended to local history, which powers consumption-rate and exhaustion-time estimates; one system notification (macOS Notification Center / Windows tray toast) is sent when any window's remaining drops below a configurable threshold (default 10%), re-arming after a reset or recovery. When offline or past an unconfirmed reset, the last successful result is preserved with explicit `缓存` (Cached) and `重置待确认` (Reset pending) pills. Every trend and exhaustion time is explicitly an estimate based on local records.
- **Optional 9-CLI hookup (Claude Code, Codex CLI, Hermes, OpenClaw, OpenCode, Kimi Code, ZCode, MiniMax Code, Qwen Code)**: from the top-level L1 **Agent 接入** sidebar tab, use Plan-First batch preview with fixed lock-order writes, timestamped backups, and reverse-order atomic rollback (ZCode enforces a running-process lock guard; closed-source IDEs show read-only copy guidance). Claude Code / Codex direct writes may leave a plaintext inference key in `~/.claude/settings.json` or `~/.codex/config.toml` (`~/.codex/auth.json` is never touched); Hermes merges named `providers.tpm-*` and `model.{provider,default}` in `~/.hermes/config.yaml` while stripping legacy connection keys and never touching `.env`; OpenClaw merges only `openclaw.json`, `auth-profiles.json`, and conditional `models.json` without modifying OAuth profiles or unrelated providers. See [9-CLI hookup & security boundaries](#claude-code-hookup).

**Does not**:

- It never converts AFP or quota units into tokens, and never infers capacity from request logs. If the API only returns a percentage, you only get a percentage — no invented absolute numbers.
- It does not read or modify the configuration or databases of CC Switch or the Model Studio CLI (the protocol implementations were studied from both, but nothing depends on them).
- It uploads no usage data anywhere; there is no telemetry. The program only contacts official HTTPS endpoints (Volcengine Ark, Model Studio, DeepSeek, Xiaomi MiMo, and user-configured OpenAI / Anthropic-compatible HTTPS URLs) and local `127.0.0.1` (Antigravity and the metered local proxy), and accepts no custom scripts or arbitrary unconfigured URLs.
- Launch at login is OFF by default (opt-in only in Settings; extracting the portable ZIP never registers auto-start).

## Support matrix

| | macOS | Windows |
| --- | --- | --- |
| Distribution | DMG on GitHub Releases (latest is v0.4.0, see note below) | portable zip on GitHub Releases (`v0.3.0`); native Rust single-file `v0.4.0` verified at `b3206df` (`4.777 MiB` / `5,008,896 B`) |
| Requirements | macOS 14 or later, Apple Silicon (arm64) only | Windows 10 / 11 64-bit (native exe, `0 GPU / VCRUNTIME140 / winmm DLL`); Python 3.11+ for legacy source runs |
| Providers | Volcengine Ark + Model Studio + Xiaomi MiMo Token Plan + local Antigravity / Codex probes + Metered APIs (multi-plan & multi-account) | same |
| Desktop card | three columns, Bento rings, or stacked metered multi-balance card; floating card or desktop component | minimal floating card: no min/max/close buttons; keeps drag, refresh, 8-direction resize, theme toggle, and 4 layouts (`bar`, `ring`, `stacked_plans`, `stacked_metered`) |
| 9-CLI hookup | Claude Code, Codex CLI, Hermes, OpenClaw (macOS AppKit keeps Settings > Agent 接入 5-tab baseline) | Full 9-CLI Plan-First hookup (top-level L1 Agent 接入 sidebar tab + 4-subtab Settings Center) |
| Token stats | yes (dedicated Token 统计 window from menu bar, details footer, or `⌘T`) | yes (L1 sidebar Token 统计 tab & tray menu) |
| Low-quota alerts | Notification Center, configurable threshold, click opens details | tray balloon toast, configurable threshold; toast clicks are limited (see Alerts) |
| Usage history & trends | yes (trend line in the details window + usage-history window) | yes (trend line in the details window + usage-history window) |
| Appearance | light / dark / system, switchable in-app | light / dark / system, switchable in-app |
| Credential storage | macOS login keychain | Windows Credential Manager |

Model Studio Token Plan (Individual) is metered per subscription month: the API returns only usage ratios and reset times, with no absolute amounts. Model Studio free per-model token allowances and the Token Plan team edition are not supported.

### Plan tiers and pricing

List prices (CNY) and monthly allowances below, verified against the official docs on 2026-11-19. Limited-time promotions (Ark's 75%-off campaign, Model Studio new-user prices, etc.) are subject to the providers' official campaign pages.

**Volcengine Ark** ([Agent Plan overview](https://docs.volcengine.com/docs/ark/agent-plan-personal-plan-overview?lang=zh) · [Coding Plan overview](https://docs.volcengine.com/docs/ark/coding-plan-personal-plan-overview?lang=zh))

| Plan | Tier | List price | Monthly allowance |
| --- | --- | --- | --- |
| Agent Plan (Individual) | Small | ¥40/mo | 20,000 AFP |
| Agent Plan (Individual) | Medium | ¥200/mo | 100,000 AFP |
| Agent Plan (Individual) | Large | ¥500/mo | 250,000 AFP |
| Agent Plan (Individual) | Max | ¥1000/mo | 500,000 AFP |
| Coding Plan (Individual) | Lite | ¥40/mo | metered by requests |
| Coding Plan (Individual) | Pro | ¥200/mo | metered by requests |

**Alibaba Cloud Model Studio** ([Token Plan (Individual) overview](https://help.aliyun.com/zh/model-studio/token-plan-personal-overview) · [Coding Plan overview](https://help.aliyun.com/zh/model-studio/coding-plan))

| Plan | Tier | List price | Monthly allowance |
| --- | --- | --- | --- |
| Token Plan (Individual) | Lite | ¥39/mo | 20,000 Credits |
| Token Plan (Individual) | Essential | ¥79/mo | 45,000 Credits |
| Token Plan (Individual) | Standard | ¥139/mo | 80,000 Credits |
| Token Plan (Individual) | Pro | ¥312/mo | 200,000 Credits |
| Coding Plan (legacy) | Pro | ¥200/mo | 90,000 requests |
| Coding Plan (legacy) | Lite (discontinued) | ¥40/mo | 18,000 requests (historical) |

Notes: Ark's Coding Plan overview page no longer publishes exact request counts — see the console's subscription page for actual quotas. Model Studio Coding Plan Lite stopped new purchases on 2026-03-20 and renewals/upgrades on 2026-04-13; existing subscriptions can still be monitored by this tool. Xiaomi MiMo Token Plan (Lite / Pro / Max / Ultra) displays live API-reported total, used, and remaining Credits with cycle reset; Codex displays only official local 5-hour and weekly remaining percentages without inventing absolute amounts.

## Install

### macOS

Download [TokenPlanMonitor-0.4.0-arm64.dmg](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-arm64.dmg) from the [GitHub Release v0.4.0](https://github.com/Zzcx2002/token-plan-monitor/releases/tag/v0.4.0) page, open it, drag `TokenPlanMonitor.app` into Applications, and launch it. The app bundles its own Python runtime — you do not need to install anything else.

To confirm the download is intact, put the DMG and the [SHA-256 checksum file](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-arm64.dmg.sha256) in the same folder and run:

```sh
shasum -a 256 -c TokenPlanMonitor-0.4.0-arm64.dmg.sha256
```

The bundle is only ad-hoc signed locally: no Developer ID signature, no Apple notarization. A copy downloaded from the network may be blocked by Gatekeeper on first launch. Once you are satisfied with the source, use **Open Anyway** under System Settings > Privacy & Security, then confirm **Open**. Do **not** turn off your system security protections or strip the app's quarantine attribute.

> `v0.4.0` ships the macOS Apple Silicon DMG first; the Windows portable zip stays at `v0.3.0`. Windows users wanting `v0.4.0` features can [run from source](#run-from-source).

### Windows

#### Portable build (recommended)

Download [TokenPlanMonitor-0.3.0-win64.zip](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.3.0/TokenPlanMonitor-0.3.0-win64.zip) and its matching [.sha256 checksum file](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.3.0/TokenPlanMonitor-0.3.0-win64.zip.sha256) from the [GitHub Release v0.3.0](https://github.com/Zzcx2002/token-plan-monitor/releases/tag/v0.3.0) page into the same folder. Verify the archive first, in PowerShell:

```powershell
$expected = (Get-Content .\TokenPlanMonitor-0.3.0-win64.zip.sha256 -TotalCount 1).Split(" ")[0].ToLower()
$actual = (Get-FileHash .\TokenPlanMonitor-0.3.0-win64.zip -Algorithm SHA256).Hash.ToLower()
if ($expected -eq $actual) { "OK" } else { "MISMATCH" }
```

With Git Bash or coreutils you can instead run `sha256sum -c TokenPlanMonitor-0.3.0-win64.zip.sha256` — it must print `OK`.

Once verified, extract the zip into a folder **your user can write to** (e.g. under `%LOCALAPPDATA%\Programs` or Documents; do not use protected locations such as `C:\Program Files`) and double-click `TokenPlanMonitor.exe`. The app is portable: config, history and logs are written to the `data\` and `logs\` folders next to the exe. Moving the whole folder migrates everything; deleting it uninstalls the app (the Credential Manager entries must be removed separately, see below). No administrator rights needed, no login item.

The exe has no paid code-signing certificate, so SmartScreen may show "Windows protected your PC" on first launch. After confirming the download comes from this repository's Release and the sha256 check matches, choose **More info > Run anyway**.

A Windows named mutex prevents duplicate launches, so double-clicking twice will not create a second tray instance.

#### Run from source

You can also run the source directly. Put the project wherever you like (referred to as `<project dir>` below), then in a terminal:

```bat
cd /d <project dir>
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\pythonw.exe -m token_plan_monitor
```

After installing dependencies, run the shortcut script once. It creates one "Token Plan Monitor" shortcut on the Desktop and one in the current user's Start Menu, so you can launch by double-clicking without a console window flashing. Re-run it if you move the project or recreate `.venv`:

```bat
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\New-AppShortcuts.ps1
```

Source runs keep their data under `<project dir>\data\` (the same exe-side folder rule as the portable build, see below).

## First setup: which credentials you need

The Settings window opens automatically on first launch. **Volcengine Ark and Model Studio need control-plane AK/SK credentials, Xiaomi MiMo needs a dedicated Token Plan key, and Antigravity / Codex probes are fully local and need no keys**:

| Provider | Required | Where to get it |
| --- | --- | --- |
| Volcengine Ark | AccessKey ID + Secret AccessKey | account-level AK/SK from the Volcengine console, used to sign requests to `open.volcengineapi.com` |
| Alibaba Cloud Model Studio | AccessKey ID + Secret AccessKey | AK/SK from your Alibaba Cloud account; a RAM sub-account needs the read-only policies `AliyunTokenPlanReadOnlyAccess` and `AliyunBSSReadOnlyAccess` |
| Xiaomi MiMo Token Plan | Token Plan API key (`tp-…` / `ttp-…`) | Dedicated Token Plan key from Xiaomi MiMo Open Platform (`tp-…` personal / `ttp-…` team), separate from metered `sk-…` keys |
| Antigravity 2.0 / Codex | None (keyless local probe) | Antigravity queries `127.0.0.1` loopback; Codex talks to a local `codex app-server` subprocess, falling back to read-only scans of `~/.codex/sessions/` |

Common traps:

- `sk-...` keys (Model Studio also issues `sk-sp-...` plan keys) are **inference API keys**. They cannot be used as Ark/Model Studio AK/SK, nor in place of Xiaomi MiMo's `tp-…`/`ttp-…` Token Plan keys. You only need an inference key in addition if you use the Claude Code / Codex CLI hookup under the **Agent 接入** tab (Xiaomi MiMo lets you reuse its plan key).
- Region: Volcengine Ark defaults to `cn-beijing`. Model Studio accepts only `cn-beijing` (overseas regions such as `ap-southeast-1` are disabled). Xiaomi MiMo accepts `cn` (China), `sgp` (Singapore), or `ams` (Europe) matching your subscription cluster. Antigravity and Codex use `local`.
- Your system clock must be accurate — request signing depends on it.
- Leaving the Secret field empty keeps the stored secret; the UI never echoes the original secret back.
- Prefer a sub-account whose permissions are limited to quota reading.

Click 保存设置 (Save settings). The program only contacts fixed official HTTPS endpoints, and the Model Studio console access token is held in memory only — never written to disk, never logged.

## Using it

### macOS menu bar

| Action | Result |
| --- | --- |
| Left click the icon | opens the usage details window |
| Right click / Control-click | menu: remaining and used percentages for active plans/windows, metered summary, last successful update time, then 打开用量详情 (Open usage details) / 用量历史 (Usage history) / 立即刷新 (Refresh now) / 按量监控 (Metered monitor) / Token 统计 (Token statistics) / 按量设置… (Metered settings…) / 桌面卡片 (Desktop card) / Agent 悬浮胶囊 (Agent Island) / 显示模式 (Display mode) / 卡片置顶 (Keep on top) / 设置… (Settings…) / 退出 (Quit) (also `⌘T` in the View menu for Token 统计) |
| Hover | tooltip summary, listing only the 5-hour and weekly windows |

The round badge on the icon changes color and mark with the status: OK, warning (stale or low quota), error, or not configured. Closing a window only hides it — the process keeps running; use 退出 (Quit, ⌘Q) in the menu to end it.

### macOS desktop card

| Action | Result |
| --- | --- |
| Plain click | does **not** open a window (opposite of Windows) |
| Drag empty area | moves the card |
| Drag an edge / corner | resizes the card |
| Right click / Control-click | action menu (without 打开用量详情 — details open only from the menu bar) |
| Round arrow, bottom right | refresh now; disabled while refreshing. Only the visible button area responds; the transparent outer ring still belongs to the card |
| Esc | hides the card, and it stays hidden after restart |

The card shows remaining capacity for 5-hour / weekly / monthly in three columns, marks the lowest one (ties included), and shows 额度偏低 (Low quota) when anything drops below the alert threshold (default 10%, configurable in Settings). Position, size, visibility and display mode are restored after restart. The card is placed against each display's available area, supports negative coordinates, self-corrects when a screen disappears, and never takes over another app's full-screen space.

**显示模式 (Display mode)** switches between **悬浮卡片 (Floating card)** and **桌面组件 (Desktop component)**. A desktop component sits at the desktop layer on all normal Spaces: other app windows can cover it and it is hidden inside full-screen apps, but it still drags, resizes and refreshes. 卡片置顶 is unavailable in that mode; switching back restores your previous top-most choice. Quitting the app removes the component.

### Usage details

<img src="docs/images/details-ark.png" width="560" alt="Native Windows main window Overview tab (dark ClearType): remaining capacity, progress bars and reset times">

Numbers and progress bars always mean **remaining** capacity; the used percentage is secondary. Plans with absolute amounts show them too (AFP for Volcengine Ark, quota units for Model Studio Coding Plan; Model Studio Token Plan reports percentages only). The header holds status, last successful update and the error reason, the footer action bar stays pinned, and the middle section scrolls and re-flows with window width. Scroll position and keyboard focus survive background refreshes and resizing.

Below each reset time there is a trend caption: consumption rate (about x%/hour, plus an absolute rate when the plan reports one) and an estimated exhaustion time computed from the local history; exhaustion before the reset is warning-colored. Thin evidence says "记录不足" (not enough records yet), idle consumption says "近期无消耗" (no consumption lately). Every prediction is marked as an estimate, and percent-only plans never gain invented absolute numbers.

### Windows

Native Rust Windows uses a unified main window with a **5-L1 full-height left sidebar**: **概览 (Overview)**, **Token 统计 (Token statistics)**, **用量历史 (Usage history)**, **Agent 接入 (Agent hookup)**, and **设置 (Settings)** — with collapsible rail (`184dp <-> 56dp`, `<800dp / >=840dp` hysteresis) and **4 sticky Settings subtabs** (**套餐 / 按量 / 偏好 / Agent 监控**). Single-click the tray icon to open the main window (hover for a summary, right-click for window details, Token 统计, and actions). The desktop card omits **min / max / close buttons**, keeping drag, refresh dot/spinner, 8-direction resize, theme toggle, and **4 layouts** (`bar`, `ring`, `stacked_plans`, `stacked_metered`). A **single click opens the main window** (a drag never misfires); it starts top-most and can be un-pinned or restored from the tray menu 桌面卡片.

<img src="docs/images/island-expanded.png" width="460" alt="Native Windows Dynamic Island expanded state (dark 125% DPI): aligned session tree, borderless Bot pill, approval highlight, and 3-category token trough (offline preview, sample data)">

### Multi-plan, metered multi-balance, Token Stats & Wave R10A–R10E highlights

- **Navigation & Settings Center**: macOS keeps its native AppKit / PyObjC 5-tab Settings baseline (**套餐 / 按量 / 偏好 / Agent / Agent 接入**); Windows promotes **Agent 接入** to the top-level L1 sidebar and keeps **4** sticky Settings subtabs (**套餐 / 按量 / 偏好 / Agent 监控**) with collapsible sections for cloud/local quota sources, 5 metered API providers & local proxy, appearance/refresh/alerts, and 14 built-in local Agents + custom keywords.
- **Token Stats & Dynamic Island linkage**: the dedicated **Token 统计** view breaks down strictly 3 UI segments — **Input / Output (inline reasoning note) / Cache read** (raw ledger lossless) — with cache-hit rings and multi-day trends, linked live via `+Δ` pulses to the Dynamic Island (14 built-in Agents, Hook tracking, 5 subagent trackers).
- **Wave R10A–R10E highlights (`b3206df`)**: Soft-Bevel Obsidian Gauge icon & dual-theme icon pool (42 PNGs / 16 dark pairs incl. `zcode`); Pass-2 opaque L3 dropdowns & hover tooltips; offline `缓存` (Cached) and `重置待确认` (Reset pending) amber pills; aligned Agent tree & borderless cyan `Bot` pill; monotonic phase icons (`R-A` / `W-A` / `W-C` / error cross) with instant reduced-motion snapping.

### Usage history and low-quota alerts

- **History**: every successful query appends one row to `history/<provider>.<region>.jsonl` (see the data directory below), containing only the percentages/amounts the API reported plus a one-way fingerprint of the AccessKey ID — never credentials. Unchanged values are recorded at most once per 15 minutes; any change is recorded immediately. Retention is 90 days and 10,000 rows per file with automatic rotation. Switching provider or account does **not** clear history (trends only use the current account and window cycle); delete the file to remove it. On macOS, the history window can assign the current account’s legacy rows to a region once. The original file is retained.
- **History window**: the menu's 用量历史 (Usage history) opens a standalone window (or switches to the 用量历史 tab in the Windows unified window) with one remaining-% line/area chart per quota window present in the current snapshot (fixed 0–100 axis). A single range selector at the top (24小时 / 7天 / 30天 / 90天 — 24 hours / 7 / 30 / 90 days, default 24 hours; 90 days is the retention cap) rescopes every chart at once. Each window cycle is its own line segment — **the line breaks at resets, never connects across them** — with a hairline and a 重置 (Reset) caption at the cut (captions drop out automatically when cycles are too dense); the alert threshold is a dashed reference line at the remaining-% threshold. Hovering shows a crosshair and a value-first tooltip (remaining %, time, and absolutes only when the API reported them); each chart has a 数据列表 (Data list) disclosure table so every bucketed sample is readable without hovering. Only the **current account**'s history is shown; percent-only plans never display fabricated absolutes; thin evidence says so in words. History is seeded from disk at launch and retained across failed refreshes. Both platforms draw from the same layout data: macOS renders natively, while native Rust Windows `v0.4.0` renders via DirectWrite / tiny-skia (the published `v0.3.0` ZIP still uses Tk Canvas); data, reset breaks, threshold lines and interactions match.
- **Alerts**: the Settings "低额度告警" group toggles system notifications, sets the threshold (1–99%) and optionally reminds on window resets. A window notifies once per downward crossing; recovery above the threshold or a window reset re-arms it, so there is no repeat spam. Restarting the app while still low reminds once more.
- **Channels**: macOS uses Notification Center (authorization is requested once; if denied it falls back to the legacy notification API, and if that is unavailable the Settings window says so honestly); clicking a notification opens the details window. Low-quota notifications are **time-sensitive**, so they can break through Focus/Do Not Disturb (requires the system "Allow Time-Sensitive Notifications" toggle, on by default). After an ad-hoc-signed rebuild macOS may ask for authorization again. Native Rust Windows `v0.4.0` uses Win32 `Shell_NotifyIconW`; the `pystray 0.19.5` limitation (**clicking the toast does not open the app**) applies only to the published `v0.3.0` ZIP and legacy Python source runs. Single-click or right-click the tray icon to open the main window and menu instead. Source runs and `--preview` never send system notifications; the Settings window explains why.

<img src="docs/images/history-ark.png" width="560" alt="Native Windows Usage History tab (dark ClearType): cycle lines with reset breaks and dashed alert threshold (offline preview render, fake data)">

## Appearance

- **macOS**: supports a three-way **light / dark / system** appearance switch (in the usage details window and under Settings > 偏好 (Preferences), with live preview and rollback on cancel or Esc). Colors are all system dynamic colors or appearance-paired custom colors, so open windows redraw immediately when you change the system or in-app appearance. Accent color, button highlights and focus rings follow the system **Accent color**; card corners, shadows and materials are native and respect System Settings > Accessibility > Display > **Reduce transparency**.
- **Windows**: follows the app theme by default, re-checked every 2 seconds; the ◐ menu in the main window corner and the three-way selector in Settings apply light / dark / system immediately, with live preview and rollback on cancel or Esc. When the system turns off **Transparency effects**, solid theme backgrounds are used instead.

The Settings body scrolls; Tab, Enter to save, Esc to cancel, and native text-editing shortcuts such as ⌘C / ⌘V all work. Validation keeps what you typed and focuses the offending field; authentication or configuration errors lead with 检查凭据 (Check credentials), network errors lead with 重试 (Retry). Offline, the last successful data is retained and marked stale; after a wake, an overdue deadline triggers at most one coalesced refresh.

## Claude Code & Codex CLI hookup

<a id="claude-code-hookup"></a>

After picking a provider you can also pick a model and write connection details into **9 supported CLI tools** (via the top-level L1 **Agent 接入** sidebar tab in Windows Rust `v0.4.0`, with Plan-First batch preview, saved-key masking/clear, and fixed lock-order writes; closed-source IDEs show read-only copy guidance). macOS keeps its Settings > Agent 接入 baseline.

<img src="docs/images/hookup-9cli.png" width="560" alt="Native Windows L1 Agent Hookup tab (dark ClearType, 9-CLI grid with ZCode running-lock guard, zero wireframe boxes)">

### 9-CLI Hookup Matrix

| Target CLI | Default config path | Env override | Key safety boundary |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/settings.json` (plus `~/.claude.json`) | `CLAUDE_CONFIG_DIR` | Removes shadowing `ANTHROPIC_API_KEY`; skips unparseable `.claude.json` |
| Codex CLI | `~/.codex/config.toml` | `CODEX_HOME` | Preserves comments & unrelated sections; supports `env_key`; never touches `auth.json` |
| Hermes | `~/.hermes/config.yaml` | `HERMES_HOME` | Merges named `providers.tpm-*` + `model.{provider,default}`, strips legacy keys; never touches `.env` |
| OpenClaw | `~/.openclaw/` `openclaw.json` / `auth-profiles.json` / conditional `models.json` | `OPENCLAW_CONFIG_PATH` | Never modifies OAuth profiles or unrelated providers; reverse-order rollback |
| OpenCode | `~/.config/opencode/opencode.json` (or `.jsonc`) | `OPENCODE_CONFIG` | Supports `api_key` or `{env:VAR}` |
| Kimi Code | `~/.kimi-code/config.toml` | `KIMI_CODE_HOME` | Supports `api_key` or `api_key_env` |
| ZCode | `~/.zcode/v2/provider_config.json` | `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE` | **Blocked while ZCode is running** to avoid state overwrite |
| MiniMax Code | `~/.minimax/config.yaml` | `MINIMAX_DATA_DIR` | Patches top-level `custom_provider:` only, never `provider.minimax` |
| Qwen Code | `~/.qwen/settings.json` | `QWEN_HOME` | Supports `api_key` or `envKey` |

**Where it writes**:

- **Claude Code**: `~/.claude/settings.json` by default (`%USERPROFILE%\.claude\settings.json` on Windows), honouring `CLAUDE_CONFIG_DIR`. It also sets `hasCompletedOnboarding` to true in `~/.claude.json` to skip the first-run wizard; if that file cannot be parsed the step is **skipped**, never rebuilt (it also holds your project history).
- **Codex CLI**: writes `~/.codex/config.toml` (`%USERPROFILE%\.codex\config.toml` on Windows), preserving user comments and unrelated sections such as `notify` and `[mcp_servers.*]`, validating with `tomllib.loads` and backing up to `.bak.<timestamp>` before writing. It **never touches** `~/.codex/auth.json`, keeping ChatGPT OAuth sessions intact.
- The confirmation dialog always shows the resolved absolute path — an app launched from Finder or Windows Explorer does not inherit your shell environment, so trust the path in the dialog.

**Which keys change** — everything else is preserved:

| Key | Behaviour |
| --- | --- |
| `env.ANTHROPIC_BASE_URL` / `ANTHROPIC_AUTH_TOKEN` / `ANTHROPIC_MODEL` | always written |
| `env.ANTHROPIC_API_KEY` | deleted if present (it shadows `ANTHROPIC_AUTH_TOKEN`) |
| the tier the top-level `model` alias points at (`opus` -> `ANTHROPIC_DEFAULT_OPUS_MODEL`, same for sonnet/haiku) | set to the chosen model |
| other tiers | filled only when empty; existing values untouched |
| `env.CLAUDE_CODE_SUBAGENT_MODEL` (optional) | unselected: filled only when empty, existing values untouched; selected: set to the chosen model |
| `env.CLAUDE_CODE_AUTO_MODE_MODEL` (optional) | written only when you pick a model; otherwise untouched (never written, backfilled or removed) |
| top-level `model` | set to the concrete model name you chose |

Why touch a tier: in Claude Code `model: "opus"` is only an alias — what actually selects a model is `ANTHROPIC_DEFAULT_OPUS_MODEL`. Writing `ANTHROPIC_MODEL` alone does almost nothing for such a config. The side effect is that once top-level `model` becomes a concrete name, `/model opus` resolves through `ANTHROPIC_DEFAULT_OPUS_MODEL` (now your chosen model), which differs from your previous alias-only layering.

**Safety**: every write is preceded by a backup to `settings.json.bak.<timestamp>` — that backup holds the previous plaintext key, so it is tightened to owner-only read/write like the file itself (on macOS that is mode `0600`, and any older world-readable backup left behind is tightened too); it merges rather than rebuilds; if the file is not valid JSON or `env` is not an object it **aborts without touching the original**; clicking twice is idempotent. You see an itemized change list first and must confirm. On Windows, Python's `chmod 0600` only toggles the read-only attribute — real access control comes from the folder's inherited NTFS ACL. `%USERPROFILE%\.claude` is user-private by default; **keep the portable build inside a user-private folder, not a world-writable share**, or the plaintext file inherits overly broad permissions.

**Costs to know about**:

- The inference key normally lives only in the OS credential store (macOS keychain / Windows Credential Manager), but Claude Code consumes it through an environment variable, so `ANTHROPIC_AUTH_TOKEN` in `settings.json` ends up in **plaintext** (mode `0600` on macOS; on Windows protected by the NTFS ACL described above; any process running as your user can still read it), and each backup is plaintext too. The confirmation dialog says so.
- Rewriting `settings.json` drops `//` and `/* */` comments and key order (values are unaffected); `~/.claude.json` is re-serialized wholesale with the same permission tightening, and created if absent.
- Official docs only promise hot reload for permissions / hooks / apiKeyHelper edits, not for `env` or `model`, so **start a new Claude Code session** to confirm it took.

**Base URL and models**: an empty Base URL uses the provider default, and the Region interpolated into that address is validated first — same format-and-supported-region rule as credential saving. URLs carrying credentials (`https://user:pass@host`) are refused outright: everything before the `@` is not the host, so a plausible-looking domain can silently become the machine your key is sent to. For Model Studio the default is the verified `https://token-plan.<region>.maas.aliyuncs.com/apps/anthropic`; pasting an OpenAI-compatible address (`/compatible-mode/v1`) is rewritten automatically, and a proxy host you own under a known domain is kept verbatim. Model Studio ships a model catalogue (default `auto`); custom model IDs may contain only letters, digits and `. _ : / + -`. For Volcengine Ark, select the Ark Agent Plan endpoint `https://ark.cn-beijing.volces.com/api/plan` or the Coding Plan endpoint `https://ark.cn-beijing.volces.com/api/coding`, then enter the model ID.

**Auto mode classifier model (optional)**: Claude Code's auto mode judges whether each command is safe using a small classifier model. The setting defaults to "不设置" (not set), in which case `CLAUDE_CODE_AUTO_MODE_MODEL` is never written or modified — a value you put in the file by hand is preserved as is. Once you pick a model it is updated with the same write, itemized in the confirmation list. **Pick a lightweight model** (e.g. `qwen3.6-flash`): a heavy classifier tends to time out its judgement, and auto mode then holds tool calls back and asks for a retry (verified against Claude Code 2.1.322; older versions may ignore the key, harmlessly).

**Subagent model (optional)**: `CLAUDE_CODE_SUBAGENT_MODEL` decides which model subagents default to. The setting defaults to "默认" (default), which keeps the existing rule: a value already in the file is preserved as is, and an empty one is backfilled with the chosen main model. Picking a model (or typing a custom ID) writes it into that key on switch/apply, overriding any existing value; the confirmation list itemizes it on its own line. Leave it at "default" to keep following the main model.

Switching back and forth between providers remembers each one's model and Base URL; the inference key is kept only as an in-memory draft for this run and is never echoed back, though the field label notes "已保存，留空保持不变" (saved — leave empty to keep). Precedence is: what you typed this session > the real on-disk config > that provider's saved preferences > provider defaults. Ranking the on-disk config above saved preferences is deliberate: an endpoint you edited by hand must never be silently reverted by the next write.

## Codex CLI hookup

The **Agent 接入 (Agent hookup)** tab also contains a Codex CLI section that can write the three Codex-compatible providers — Volcengine Ark, Model Studio and Xiaomi MiMo — into your local Codex CLI configuration in one click, so you no longer hand-copy Base URLs, model names or auth styles.

**Where it writes**: `$CODEX_HOME/config.toml`, falling back to `~/.codex/config.toml` when `CODEX_HOME` is unset (`%USERPROFILE%\.codex\config.toml` on Windows). The confirmation dialog shows the resolved absolute path.

**Security boundaries**:

- Nothing is written until you click 写入 Codex 配置 (Write Codex config) and confirm an itemized change list. The original file is backed up with a timestamp first, then atomically replaced with mode `0600`, and the patched document is re-parsed via `tomllib` for verification.
- It **never reads or modifies `~/.codex/auth.json`**, so ChatGPT login state stays intact. Comments and unrelated sections such as `notify` and `[mcp_servers.*]` are preserved — the file is merged, never rebuilt.
- Two auth styles: a direct token, written into `config.toml` in plaintext with mode `0o600` (on Windows chmod only toggles the read-only attribute — effective access control comes from the NTFS ACL of the `~/.codex` folder, so keep it out of world-writable locations); or an environment-variable name (`env_key`), in which mode the app does not store the token at all — you export the variable in your own shell. Non-secret choices (provider, model, Base URL, auth style) are stored in `codex.json` in the app data directory and contain no keys.

## Where files and credentials live, and how to remove them

### macOS

```text
~/Library/Application Support/TokenPlanMonitor/
  config.json                 provider, multi-plan accounts, region, refresh interval, alert settings
  claude.json                 Claude Code choices (model / base URL, never the key)
  codex.json                  Codex CLI choices (provider / model / base URL / auth style, never the key)
  models.json                 cached provider model catalogue
  agents.json                 Agent Island and hook preferences
  metered.json                metered API accounts and local proxy config
  metered_pricing.json        metered API pricing table
  metered/                    metered bill caches (bills/*.json) and event logs (events/*.jsonl)
  snapshots/<provider>/<region>/<account>.json       last successful usage cache
  history/<provider>.<region>.jsonl   append-only usage history (percentages/amounts + AK fingerprint, 90-day / 10k-row rotation)
  agent-state/                local Agent hook state files (*.json)
  widget.json                 card position, size, visibility, top-most state, display mode
  window_geometry.json        saved sizes and positions for windows and the card
  appearance.json             light / dark / system appearance and card style preferences
  instance-*.lock             single-instance lock; the file survives exit, the OS releases the lock
~/Library/Logs/TokenPlanMonitor/
  app.log                     sanitized run log
  fatal.log / fatal.log.1     uncaught fatal crash log for startup diagnostics
```

AK/SK and API keys go only into the macOS login keychain under service `TokenPlanMonitor`, separated by purpose (older pairs with `_access_key_id` and `_secret_access_key` suffixes remain readable):

| Purpose | Account |
| --- | --- |
| Volcengine Ark / Model Studio / Xiaomi MiMo default control plane | `volcengine_credentials` / `bailian_credentials` / `xiaomi_mimo_credentials` |
| Multi-plan control plane | `plan:<account_id>:credentials` (or `plan:<account_id>:ak` / `plan:<account_id>:sk`) |
| Metered API & local proxy token | `metered:<account_id>:api_key`, `metered:<account_id>:access_key_id`, `metered:<account_id>:secret_access_key`, `metered:__proxy__:token` |
| Inference key for Agent hookup | `volcengine_inference_api_key` / `bailian_inference_api_key` / `xiaomi_mimo_inference_api_key` |

Switching providers never reads or overwrites the other provider's credentials, and control-plane AK/SK are never reused as inference keys. Denying keychain access surfaces an error — it does **not** fall back to a plaintext file.

To remove everything: delete all `TokenPlanMonitor` service entries listed above in Keychain Access, delete the data and log directories above, and clean up external hookups — `~/.claude/settings.json` with its plaintext key and every `settings.json.bak.*` copy of it, the sections this tool wrote into `~/.codex/config.toml` (or `$CODEX_HOME/config.toml`) plus their `config.toml.bak.*` backups if you used the Codex CLI hookup (`auth.json` was never touched and needs no action), plus any hook entry added to `~/.gemini/config/hooks.json` if you enabled the Antigravity Hook (or remove it from Settings first). Changing provider, region or credentials selects that source’s snapshot (history is kept per provider; delete the matching file under `history/` to remove it); nothing is migrated automatically from Windows.

### Windows

The portable build writes everything next to the exe; source runs use the project directory. `<root>` below means either location:

```text
<root>\
  data\config.json              provider, multi-plan accounts, region, refresh interval, alert settings
  data\claude.json              Claude Code choices (model / base URL, never the key)
  data\codex.json               Codex CLI choices (provider / model / base URL / auth style, never the key)
  data\models.json              cached provider model catalogue
  data\agents.json              Agent Island and hook preferences
  data\metered.json             metered API accounts and local proxy config
  data\metered_pricing.json     metered API pricing table
  data\metered\                 metered bill caches (bills\*.json) and event logs (events\*.jsonl)
  data\snapshots\<provider>\<region>\<account>.json   multi-plan usage caches
  data\history\<provider>.<region>.jsonl   append-only usage history (percentages/amounts + AK fingerprint, 90-day / 10k-row rotation)
  data\agent-state\             local Agent hook state files (*.json)
  data\widget.json              card position, visibility, top-most state
  data\window_geometry.json     saved sizes for each window and the card
  data\appearance.json          light / dark / system
  logs\app.log                  sanitized run log
  logs\fatal.log / fatal.log.1  uncaught fatal crash log for startup diagnostics
```

Source runs also keep `assets\app.ico` (shortcut and window icon) under the root; in the portable build the icon is a read-only resource packaged inside the app, not in the data folder. The single-instance guarantee uses a Windows named mutex, so no lock file is created.

AK/SK and API keys go only into Windows Credential Manager under service `TokenPlanMonitor`, separated by purpose:

| Purpose | Account |
| --- | --- |
| Volcengine Ark / Model Studio / Xiaomi MiMo default control plane | `volcengine_access_key_id` / `volcengine_secret_access_key`, `bailian_access_key_id` / `bailian_secret_access_key`, `xiaomi_mimo_access_key_id` / `xiaomi_mimo_token_plan_api_key` |
| Multi-plan control plane | `plan:<account_id>:ak` / `plan:<account_id>:sk` |
| Metered API & local proxy token | `metered:<account_id>:api_key`, `metered:<account_id>:access_key_id`, `metered:<account_id>:secret_access_key`, `metered:__proxy__:token` |
| Inference key for Agent hookup | `volcengine_inference_api_key` / `bailian_inference_api_key` / `xiaomi_mimo_inference_api_key` |

Switching providers never reads or overwrites the other provider's credentials, and control-plane AK/SK are never reused as inference keys. The program never deletes them on its own; to get rid of them, delete the `TokenPlanMonitor` entries above under Credential Manager > Windows Credentials, clean up any files written by the 9-CLI hookups (and their `.bak.*` backups; `auth.json` and `.env` need no action), plus `%USERPROFILE%\.gemini\config\hooks.json` if you enabled hooks, then delete the portable folder (or the project directory). Corrupt config or cache files fall back to safe defaults or an empty state rather than crashing at startup.

## Privacy and security boundaries

- Only fixed official HTTPS endpoints (Volcengine OpenAPI, Alibaba Cloud Model Studio and the Bailian console gateway, DeepSeek, Xiaomi MiMo `token-plan-{cn,sgp,ams}.xiaomimimo.com` / `api.xiaomimimo.com`) and user-configured OpenAI / Anthropic-compatible HTTPS endpoints are contacted. No custom scripts, no telemetry.
- **Local Antigravity monitoring**: queries only the local `127.0.0.1` loopback port of the running Antigravity Language Server or incrementally reads `PLANNER_RESPONSE` token counts from `~/.gemini/antigravity/brain`; it **never** reads Google OAuth credentials, **never** contacts `cloudcode-pa.googleapis.com`, and never reads or stores prompts or code.
- **Local Codex monitoring**: first queries subscription percentages through the local `codex app-server` JSON-RPC interface, and when it is unavailable or times out, only read-only scans the rate-limit records under `~/.codex/sessions/`; it **never** reads or modifies the ChatGPT OAuth login state in `~/.codex/auth.json` and contacts no non-public cloud endpoints.
- **Local metered proxy**: the optional metered forwarding proxy binds only to `127.0.0.1` loopback, recording only request and token-count metadata without storing prompts or code.
- Control-plane secrets go only into the OS credential store, never into config files, caches or logs. Exceptions are limited to plaintext 9-CLI hookup writes confirmed via Plan-First review (all backed up with timestamps; Codex, Hermes, OpenClaw, OpenCode, Kimi Code, and Qwen Code also support `env_key` mode without writing plaintext keys). The Model Studio console access token is memory-only.
- Usage data is displayed and cached locally only; nothing is uploaded to any third party. History files contain only the percentages/amounts the API reported and a one-way fingerprint of the AccessKey ID (first 12 hex chars of sha256) — no Secret, no inference key, nothing credential-recoverable.
- Reading usage requires no write access to external tools; external writes only happen on explicit user confirmation and respect env overrides (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `HERMES_HOME`, `OPENCLAW_CONFIG_PATH`, `OPENCODE_CONFIG`, `KIMI_CODE_HOME`, `ZCODE_PERSONAL_PROVIDER_CONFIG_FILE`, `MINIMAX_DATA_DIR`, `QWEN_HOME`) or `~/.gemini/config/hooks.json`, with timestamped backups and reverse-order atomic rollback.
- Clicking 写入 Codex 配置 (Write Codex config) merges into `$CODEX_HOME/config.toml` (default `~/.codex/config.toml`): an itemized change list is shown first, and after confirmation the file is backed up with a timestamp, atomically rewritten with mode `0600` and re-parsed for verification. Comments and unrelated sections such as `notify` and `[mcp_servers.*]` are preserved, and `~/.codex/auth.json` is **never** touched.
- **Hermes hookup boundary**: merges named `providers.tpm-*` and `model.{provider,default}` in `$HERMES_HOME/config.yaml` (default `~/.hermes/config.yaml`) while stripping legacy `model` connection keys, creates a timestamped `.bak.*` backup before writing, re-parses to verify, and **never reads or writes `.env`**.
- **OpenClaw hookup boundary**: merges only `openclaw.json`, `auth-profiles.json`, and conditional `models.json` with timestamped backups and **reverse-order atomic rollback** on partial failure; **never modifies OAuth profiles or unrelated providers**.
- **Extended 5-CLI boundaries**: OpenCode (`opencode.json`/`.jsonc`), Kimi Code (`~/.kimi-code/config.toml`), ZCode (`~/.zcode/v2/provider_config.json`, **blocked while ZCode is running**), MiniMax Code (`~/.minimax/config.yaml` top-level `custom_provider:`), and Qwen Code (`~/.qwen/settings.json`) all apply minimal scoped merges with backups and restore-default support.

## FAQ

- **Authentication failed**: confirm you used account AK/SK rather than an `sk-...` inference key, then check IAM/RAM permissions and your system clock.
- **No plan found**: confirm the account actually subscribes to a supported plan (Volcengine Ark Agent Plan or Coding Plan; Model Studio Token Plan Individual or Coding Plan; Xiaomi MiMo Token Plan with a `tp-…`/`ttp-…` key and matching cluster region).
- **Data may be stale**: check your network, proxy or the service status; the UI is showing the last successful result and will not pretend it is live.
- **No absolute amounts / no token totals**: when the API returns only percentages, the program will not invent absolute capacity. Model Studio Token Plan Individual is exactly this case.
- **macOS blocks the first launch**: see the Gatekeeper note under Install — use Open Anyway, do not disable system security.
- **The interface is Chinese-only**: yes, for now. This README's [glossary](#glossary-of-on-screen-chinese) maps every on-screen label.
- **Switching accounts**: changing credentials clears the previous account's in-memory snapshot and cache, so figures from two accounts cannot mix.

## Glossary of on-screen Chinese

| On screen | English |
| --- | --- |
| 立即刷新 | Refresh now |
| 打开用量详情 | Open usage details |
| 用量历史 | Usage history |
| 24小时 / 7天 / 30天 / 90天 | 24 hours / 7 days / 30 days / 90 days |
| 剩余% | Remaining % |
| 告警线 | Alert threshold line |
| 重置 | Reset |
| 数据列表 / 收起数据列表 | Data list / Collapse data list |
| 尚无历史记录：成功查询一次后开始记录。 | No history yet: recording starts after one successful query. |
| 记录不足，持续使用后此处显示曲线。 | Not enough samples yet; the curve appears with continued use. |
| 桌面卡片 | Desktop card |
| 显示模式 | Display mode |
| 悬浮卡片 / 桌面组件 | Floating card / Desktop component |
| 卡片置顶 | Keep on top |
| 设置… / 退出 | Settings… / Quit |
| 取消 / 保存设置 | Cancel / Save settings |
| 数据正常 | Data OK |
| 数据过期 | Data stale |
| 查询失败 | Query failed |
| 正在刷新… | Refreshing… |
| 未配置 | Not configured |
| 额度偏低 | Low quota |
| 剩余 72.0% | 72.0% remaining |
| 已用 28.0% | 28.0% used |
| 暂无数据 | No data |
| 重置时间：… | Resets at … |
| 更新于：… / 最近成功更新：… | Updated / Last successful update |
| 5 小时 / 每周 / 每月 | 5-hour / Weekly / Monthly |
| · 最低 | lowest |
| 拖动移动 · 边缘/角落调整大小 | Drag to move · drag edges or corners to resize |
| 服务商 | Provider |
| 刷新间隔（分钟，5–1440） | Refresh interval (minutes, 5–1440) |
| 凭据说明 | Credential help |
| 检查凭据 / 重试 / 连接账号 | Check credentials / Retry / Connect account |
| Agent 接入 | Agent hookup (settings tab containing the Claude Code / Codex CLI sections) |
| Claude Code 接入 / 写入 Claude 配置 / 确认写入 | Claude Code hookup / Write Claude config / Confirm write |
| Codex CLI 接入 / 写入 Codex 配置 | Codex CLI hookup / Write Codex config |
| 概览 / Token 统计 | Overview / Token statistics |
| 小米 MiMo / 按量监控 / 按量设置… | Xiaomi MiMo / Metered monitor / Metered settings… |
| 灵动岛 / Agent 监控 | Dynamic Island / Agent Monitoring |
| 套餐 / 按量 / 偏好 / Agent 监控（Windows 4 子页签） | Plans / Metered / Preferences / Agent Monitoring (4 Settings subtabs on Windows) |
| 输入 / 输出 / 缓存读 / 命中率 | Input / Output / Cache read / Hit rate |
| 缓存 | Cached (offline snapshot retained) |
| 重置待确认 | Reset pending (unconfirmed window rollover) |
| 已保存 | Saved |
| 清除密钥 | Clear key |
| 重新检测 | Re-check |
| 异常 | Error |
| 待审批 | Awaiting approval |

## License and acknowledgements

MIT licensed — see [LICENSE](LICENSE). Signing and response parsing were studied from [CC Switch](https://github.com/farion1231/cc-switch) (`src-tauri/src/services/coding_plan.rs`, pinned revision `ef7b77dee255e2c3b9a594de454eae21476ca687`) and the [Alibaba Cloud Model Studio CLI](https://github.com/modelstudioai/cli) (`packages/core/src/client/acs.ts`, `packages/core/src/console/gateway.ts`, `packages/core/src/console/models.ts`, `packages/commands/src/commands/usage/`, pinned revision `fa8330c27862635f7d769c5488c33a06a47063d5`); neither is a runtime dependency. Their copyright and license texts (MIT / Apache-2.0), plus the licenses of the third-party runtime bundled into the app, are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Developers

Source runs, macOS DMG and Windows portable-zip packaging, offline UI preview and validation, tests and live verification: [docs/development.md](docs/development.md).

### Product site

The bilingual product site ([中文](https://zzcx2002.github.io/token-plan-monitor/) / [English](https://zzcx2002.github.io/token-plan-monitor/en/)) is an Astro static site under `site/`, deployed to GitHub Pages through GitHub Actions (workflow: [.github/workflows/pages.yml](.github/workflows/pages.yml)). See [site/README.md](site/README.md) for local development, icon and OG-image generation, release-manifest updates and browser verification. The site uses no analytics or external fonts, and uses lightweight vanilla JavaScript only for the Hero showcase tabs, provider category filter, theme switcher, and mobile navigation menu dismissal.
