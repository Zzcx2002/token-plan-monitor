[中文](README.md) | [English](README.en.md)

<p align="center">
  <img src="assets/app.png" width="88" alt="Token Plan Monitor icon">
</p>

<h1 align="center">Token Plan Quota Monitor</h1>

<p align="center">
  <strong>Live agent monitoring, 1-click plan hookup.</strong><br>
  Local-first, zero-telemetry tool for agent status, approval alerts, and subagent trees in the macOS Dynamic Island or Windows Floating Pill, plus Plan-first CLI writes that skip manual JSON/TOML edits and repeated setup. Windows v0.4.0 covers 14 agents (5 subagent trackers) and 9-CLI hookup with rollback; macOS v0.4.0 covers 6 agents (3 trackers) and Claude Code.
</p>

<p align="center">
  <a href="https://zzcx2002.github.io/token-plan-monitor/en/">Product Site</a> ·
  <a href="#quick-download">Download</a> ·
  <a href="#privacy-and-security-boundaries">Privacy</a> ·
  <a href="https://github.com/Zzcx2002/token-plan-monitor/releases">Releases</a>
</p>

> **Note:** The in-app UI is currently Chinese-only. Use the [on-screen Chinese–English glossary](docs/glossary-zh-en.md) to map menu and settings labels while using the app.

## Quick Download

| Platform | Release | Download & checksum | Requirements |
| --- | --- | --- | --- |
| macOS | `v0.4.0` DMG (published 2026-12-02) | [TokenPlanMonitor-0.4.0-arm64.dmg](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-arm64.dmg) · [.sha256](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-arm64.dmg.sha256) | macOS 14+ · Apple Silicon |
| Windows | `v0.4.0` native Rust portable ZIP (published 2026-12-29) | [TokenPlanMonitor-0.4.0-win64.zip](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-win64.zip) · [.sha256](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.4.0/TokenPlanMonitor-0.4.0-win64.zip.sha256) | Windows 10 / 11 · 64-bit |

> Both packages share the `v0.4.0` tag but ship different feature scopes: Windows is the full native Rust release, while the macOS DMG is an earlier PyObjC/AppKit baseline. See [Platform and Support Scope](#platform-and-support-scope).

<details>
<summary>Install steps, SHA-256 verification, and first-launch prompts</summary>

- **macOS**: Mount the DMG and drag `TokenPlanMonitor.app` to Applications (Python is bundled). Verify with `shasum -a 256 -c TokenPlanMonitor-0.4.0-arm64.dmg.sha256`. It has only local ad-hoc signing (no Apple notarization): if Gatekeeper blocks it, open System Settings > Privacy & Security and click Open Anyway. Do not disable system security or strip quarantine.
- **Windows**: Download the zip and `.sha256` together and run `sha256sum -c TokenPlanMonitor-0.4.0-win64.zip.sha256` (or compare `(Get-FileHash .\TokenPlanMonitor-0.4.0-win64.zip -Algorithm SHA256).Hash.ToLower()` in PowerShell). Extract to a private user-writable folder (avoid `C:\Program Files` or public shares) and run `TokenPlanMonitor.exe` (single native binary, no Python, single-instance mutex, `--self-check` supported). No commercial code signature: click More info > Run anyway on SmartScreen.
- To run the Python shell from source or create Desktop/Start Menu shortcuts, see the [developer guide](docs/development.md#windows从源码运行与快捷方式).

</details>

## Visual Preview

| Desktop card · Light preview | Desktop card · Dark preview |
| --- | --- |
| <img src="docs/images/card-ark.png" width="380" alt="Light desktop card preview (sample data)"> | <img src="docs/images/card-ark-dark.png" width="380" alt="Dark desktop card preview (sample data)"> |

> Offline renders from the macOS preview harness with sample data (no desktop shadow or background blur). They show neither the full macOS `v0.4.0` DMG windows nor the Windows `v0.4.0` main window; see the [user guide](docs/user-guide.md) and [site interface section](https://zzcx2002.github.io/token-plan-monitor/en/#interface) for labeled platform previews.

## Key Capabilities and Non-Goals

- **Live agent monitoring**: Track running, idle, and approval-waiting states, expand subagent trees by parent session, and stay alerted in macOS Dynamic Island (menu panel) or the Windows Floating Pill. Windows `v0.4.0` covers 14 agents (5 trackers); macOS `v0.4.0` covers 6 agents (3 trackers).
- **Plan-first CLI hookup and rollback**: Pull plan endpoints and models from your plan and block metered `/api/v3` URLs on plan routes, skipping manual JSON/TOML edits and repeated setup. Itemized preview, timestamped backups, and reverse-order rollback on failure apply to each write. Windows `v0.4.0` writes 9 CLIs (Hermes and OpenClaw included); macOS `v0.4.0` DMG writes Claude Code only.
- **Quotas and reset timers**: Track 5-hour, weekly, and monthly remaining ratios and reset countdowns. Windows shows multiple accounts per provider; macOS `v0.4.0` tracks one each. Offline snapshots stay marked as cached without invented values.
- **Metered spend and 3-category token stats**: Track metered balances and count input, output, and cache read tokens (reasoning noted under output). Windows `v0.4.0` has 5 metered types and a standalone Token Stats window; macOS `v0.4.0` DMG has a single-account 3-column metered card for Ark and Bailian.

Non-goals:

- No hard conversion of AFP, Credits, or request counts into tokens; when an API reports percentages only, the app shows official percentages or counts as returned.
- Never read or modify CC Switch or Bailian CLI configuration files or databases; never read `~/.codex/auth.json`, Google OAuth tokens, or the Hermes `.env` file.
- No telemetry or usage-behavior uploads and no prompt-body collection; launch at login is off by default.

## Platform and Support Scope

| Capability | Windows `v0.4.0` (native Rust) | macOS `v0.4.0` DMG (PyObjC baseline) |
| --- | --- | --- |
| Cloud plan quotas | Volcengine Ark (Agent/Coding), Alibaba Cloud Model Studio / Bailian (Token/Coding), Xiaomi MiMo Token Plan; multi-account | Volcengine Ark and Bailian, one account each |
| Keyless local quota probes | Antigravity 2.0 (loopback port), Codex CLI (`codex app-server`) | Not included |
| Metered APIs and card | 5 sources (Volcengine, Bailian, DeepSeek, Xiaomi MiMo, custom OpenAI/Anthropic-compatible endpoints), 4 layouts | Single-account 3-column card for Volcengine and Bailian metered |
| Built-in agents and subagents | 14 built-in agents + custom keyword matching, 5 subagent trackers | 6 built-in agents (Claude Code, Codex, Antigravity, Cursor, OpenCode, Gemini CLI), 3 subagent trackers |
| Read-only token logs and stats | 7 log sources, separate Token Stats window with 3 categories | 2 log sources, no standalone Token Stats window |
| Floating capsule | `Windows Floating Pill`: desktop always-on-top pill (floating window, separate from the hardware notch) | `macOS Dynamic Island`: floating panel toggled by the "Agent 悬浮胶囊" menu item in the Chinese UI (desktop panel, separate from the hardware notch) |
| CLI hookup writes | 9 CLIs: Claude Code, Codex, Hermes, OpenClaw, OpenCode, Kimi, ZCode, MiniMax, Qwen | Claude Code only (`Claude Code` settings tab); the `Agent` settings tab offers read-only copy snippets for some closed-source IDEs |
| Credential storage | Windows Credential Manager | macOS Keychain |
| Launch at login | Off by default, opt-in | Off by default, opt-in |

macOS `v0.4.0` scope is verified from tagged source (macOS 14+ live runtime not re-tested). Tier list prices (checked `2026-11-19`), Bailian Beijing-only monitoring vs Coding Plan CLI endpoints (international endpoint supported), and per-provider rules: [providers and pricing](docs/providers-and-pricing.md) and [CLI hookup guide](docs/cli-hookup.md).

## First Setup

| Provider / source | Credentials required | Common pitfalls |
| --- | --- | --- |
| Volcengine Ark | Control-plane AK/SK (calls `open.volcengineapi.com`) | Inference `sk-…` keys cannot query plan quotas; RAM sub-accounts need plan read permission |
| Alibaba Cloud Bailian | Alibaba Cloud AK/SK + RAM policy `AliyunTokenPlanReadOnlyAccess` (plus `AliyunBSSReadOnlyAccess` for metered billing) | Quota monitoring queries Beijing region only; inference `sk-…` / `sk-sp-…` keys are not control-plane AK/SK |
| Xiaomi MiMo (monitoring in Windows `v0.4.0` only) | `tp-…` or `ttp-…` plan key + cluster `cn` / `sgp` / `ams` | `sk-…` pay-as-you-go keys are not plan keys; picking the wrong cluster causes auth failures |
| Antigravity / Codex (Windows `v0.4.0` only) | Local signed-in session, keyless probe | Antigravity needs its local service on `127.0.0.1`; Codex needs a working local `codex` binary |

- Keep your system clock accurate (cloud signing is clock-sensitive) and prefer a dedicated least-privilege RAM sub-account over root AK/SK.
- Leaving a secret field blank keeps the stored secret; secrets are never echoed back and are written only to the OS credential vault.
- Menu bar/tray, desktop card, history, alert thresholds, and appearance options are covered in the [user guide](docs/user-guide.md); CLI endpoints and write rules are in the [CLI hookup guide](docs/cli-hookup.md).

## Data Locations and Uninstall

| Platform | Config and history data | Log directory |
| --- | --- | --- |
| Windows `v0.4.0` | `data\` beside the exe (falls back to `%LOCALAPPDATA%\TokenPlanMonitor` if not writable; `TOKEN_PLAN_MONITOR_DATA_DIR` overrides) | `logs\` beside the exe (falls back to `%LOCALAPPDATA%\TokenPlanMonitor\logs` if not writable; ignores `TOKEN_PLAN_MONITOR_DATA_DIR`) |
| macOS `v0.4.0` | `~/Library/Application Support/TokenPlanMonitor/` | `~/Library/Logs/TokenPlanMonitor/` |

Where credentials live:

- **Windows Credential Manager**: `UserName` equals the slot name and `TargetName` is `TokenPlanMonitor` or `<slot>@TokenPlanMonitor`. Key slots include plan credentials `plan:{safe_id}:credentials` (plus `plan:{safe_id}:ak` / `sk`), inference credentials `plan_inference:{safe_id}:{scope_slug}` (`scope_slug` is one of 5 scope slugs), the MiMo plan key `xiaomi_mimo_token_plan_api_key`, `metered:` metered keys, and hookup manual keys `hookup_manual:{provider}` and `hookup_manual:custom:{origin_sha256_16}`. `{safe_id}` is the sanitized account identifier.
- **macOS Keychain**: password items under service name `TokenPlanMonitor`; differences between the `v0.4.0` DMG and later source builds are listed in the data reference.

Clean uninstall:

1. Quit from the tray or menu bar and turn off Launch at Login. On Windows you can also run `reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v TokenPlanMonitor /f`.
2. Delete the app files and the data/log directories above. For source checkouts, also delete `Token Plan Monitor.lnk` from Desktop and Start Menu Programs.
3. Remove any of the credential slots or Keychain items above if you no longer need them. Restore external CLI files edited by hookup from their sibling `.bak.*` backups or edit them back manually.

Full file trees, every slot, and cleanup commands: [data and uninstall reference](docs/data-and-uninstall.md).

## Privacy and Security Boundaries

- **Constrained network egress**: Requests go only to your configured HTTPS endpoints, fixed official HTTPS hosts, and loopback `127.0.0.1`. No third-party analytics scripts and zero telemetry uploads.
- **OS credential vault only**: Secrets go to Windows Credential Manager or macOS Keychain under `TokenPlanMonitor`, with no plaintext file fallback; control-plane AK/SK is stored apart from inference keys.
- **Read-only local logs, minimal fields**: Antigravity talks only to `127.0.0.1` and reads local planner response token counts, never Google OAuth or `cloudcode-pa.googleapis.com`. Codex uses local `codex app-server` or read-only `~/.codex/sessions/` and never reads `~/.codex/auth.json`. Hermes reads `state.db` counts only; OpenClaw reads `sessions/*.jsonl` and skips trajectory bodies. The local proxy counts loopback `127.0.0.1` traffic only and stores no prompts. History stores percentages or amounts plus only the first 12 hex characters of an AK SHA-256 fingerprint.
- **External writes only after explicit confirmation**: Every CLI change shows an itemized preview, writes timestamped `.bak.*` backups first (POSIX `0600` or Windows NTFS ACL protection), and rolls back in reverse order on batch failure. Codex touches only `~/.codex/config.toml` (optional env-var reference mode omits inline tokens; `auth.json` is never touched). Hermes defaults to `%LOCALAPPDATA%\hermes\config.yaml` on Windows (`~/.hermes/config.yaml` on macOS/Linux), merges named `providers` entries only, and never edits `.env`. OpenClaw merges its three config files without changing OAuth settings, and ZCode writes are blocked while ZCode is running. Full allowlists and paths are in the [CLI hookup guide](docs/cli-hookup.md).
- **Third-party tools boundary**: CC Switch and Bailian CLI config files and databases are never read or written. For credential and data cleanup during uninstall, see the [data and uninstall reference](docs/data-and-uninstall.md).

## FAQ

- **Auth failed or plan not found?** Check the credential type first: Ark and Bailian need control-plane AK/SK (Bailian also needs the RAM read policies), while Xiaomi MiMo needs a `tp-…`/`ttp-…` plan key and the matching cluster. Inference `sk-…` keys cannot query plan quotas. Also verify system clock accuracy and proxy rules for official hosts.
- **Blocked by Gatekeeper or SmartScreen on first launch?** Release binaries are not commercially code-signed (macOS uses ad-hoc signing). Verify SHA-256 as shown in Quick Download first, then use Open Anyway or More info > Run anyway.
- **Stale numbers offline, or percentages only?** Offline refreshes keep the last good snapshot labeled as cached. When an API reports only quota ratios, the app shows the reported percentage and leaves token totals unestimated.
- **UI is Chinese-only — where do I look up labels?** Use the [Chinese–English glossary](docs/glossary-zh-en.md) for exact menu, tab, and settings labels.
- **How do I uninstall cleanly?** Follow [Data Locations and Uninstall](#data-locations-and-uninstall) above or the step-by-step commands in the [uninstall reference](docs/data-and-uninstall.md).

## Docs, Development and License

- [User guide](docs/user-guide.md): menu bar and tray, desktop card, floating capsule, history, alerts, and appearance.
- [CLI hookup guide](docs/cli-hookup.md): per-CLI paths, key merging, preview/backup/rollback, Base URL and endpoint allowlists.
- [Data and uninstall reference](docs/data-and-uninstall.md): directory precedence, full credential slot table, uninstall commands.
- [Providers and pricing](docs/providers-and-pricing.md): tier list prices (checked `2026-11-19`, official sites prevail), Bailian region split, and platform matrix.
- [Chinese–English UI glossary](docs/glossary-zh-en.md): bilingual on-screen label mapping ([中文说明](README.md)).
- Development and notices: [developer guide `docs/development.md`](docs/development.md) (source runs, shortcuts, packaging, tests, release CI) and [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) (license texts plus pinned upstream revisions and source paths for [CC Switch](https://github.com/farion1231/cc-switch) and [Alibaba Cloud Model Studio CLI](https://github.com/modelstudioai/cli)). Licensed under [MIT](LICENSE).
- Product website: source lives in `site/` (see [site/README.md](site/README.md), deployed by `.github/workflows/pages.yml`), built with Astro as static pages with no analytics scripts or web fonts. Live at [中文站](https://zzcx2002.github.io/token-plan-monitor/) / [English](https://zzcx2002.github.io/token-plan-monitor/en/).

This is an independent open-source project and is not affiliated with or endorsed by Volcengine, Alibaba Cloud, Xiaomi, or any AI agent vendor.
