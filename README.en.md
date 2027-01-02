[中文](README.md) | [English](README.en.md)

<p align="center">
  <img src="assets/app.png" width="88" alt="Token Plan Monitor E-Glass icon">
</p>

<h1 align="center">Token Plan Quota Monitor</h1>

<p align="center">
  <strong>Live agent monitoring, 1-click plan hookup.</strong><br>
  Local-first, zero-telemetry native app (E-Glass icon) for agent status, approval alerts, and subagent trees in the macOS Dynamic Island or Windows Floating Pill, plus Plan-first writes across 9 CLIs with auth preflight, redacted diff preview, backups, and reverse rollback. Both platforms share one Rust core: 21 agents, 16 passive local logs, 5 plan sources, and 5 metered APIs (68 price rules).
</p>

<p align="center">
  <a href="https://zzcx2002.github.io/token-plan-monitor/en/">Product Site</a> ·
  <a href="#quick-download">Download</a> ·
  <a href="#privacy-and-security-boundaries">Privacy</a> ·
  <a href="https://github.com/Zzcx2002/token-plan-monitor/releases/tag/v0.5.0">v0.5.0 Release</a>
</p>

> **Note:** The in-app UI is currently Chinese-only. Use the [Chinese-English glossary](docs/glossary-zh-en.md) for on-screen labels.

## Quick Download

| Platform | Release | Download & checksum | Requirements |
| --- | --- | --- | --- |
| macOS | `v0.5.0` DMG (2027-01-02) | [TokenPlanMonitor-0.5.0-arm64.dmg](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.5.0/TokenPlanMonitor-0.5.0-arm64.dmg) · [.sha256](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.5.0/TokenPlanMonitor-0.5.0-arm64.dmg.sha256) | macOS 14+ · Apple Silicon |
| Windows | `v0.5.0` portable ZIP (2027-01-02) | [TokenPlanMonitor-0.5.0-windows-x64.zip](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.5.0/TokenPlanMonitor-0.5.0-windows-x64.zip) · [.sha256](https://github.com/Zzcx2002/token-plan-monitor/releases/download/v0.5.0/TokenPlanMonitor-0.5.0-windows-x64.zip.sha256) | Windows 10 / 11 · 64-bit |

> Both packages are native `v0.5.0` builds sharing the Rust `tpm-core` engine (macOS links `libtpm_ffi.a` from SwiftPM). See [Platform and Support Scope](#platform-and-support-scope).

<details>
<summary>Install steps, SHA-256 verification, and first-launch prompts</summary>

- **macOS**: Mount the DMG and drag `TokenPlanMonitor.app` (`com.zzcx2002.tokenplanmonitor`) into Applications. Verify with `shasum -a 256 -c TokenPlanMonitor-0.5.0-arm64.dmg.sha256`. Builds are ad-hoc signed without notarization: right-click Open, or click Open Anyway in System Settings > Privacy & Security.
- **Windows**: Verify with `sha256sum -c TokenPlanMonitor-0.5.0-windows-x64.zip.sha256` (or PowerShell `Get-FileHash -Algorithm SHA256`). The ZIP contains only `TokenPlanMonitor.exe` and `LICENSE`; extract to a private user-writable folder and run (named mutex single-instance, `--self-check` supported). Unsigned: click More info > Run anyway on SmartScreen.
- Source builds and shortcuts: [developer guide](docs/development.md#从源码构建与运行).

</details>

## Visual Preview

| Desktop card · Light sample preview | Desktop card · Dark sample preview |
| --- | --- |
| <img src="docs/images/card-ark.png" width="380" alt="Light desktop card sample preview (sample data)"> | <img src="docs/images/card-ark-dark.png" width="380" alt="Dark desktop card sample preview (sample data)"> |

> Offline sample-data desktop card previews (no desktop blur or OS shadow). See the [user guide](docs/user-guide.md) and [site interface section](https://zzcx2002.github.io/token-plan-monitor/en/#interface) for main window, history, 9-CLI hookup, and capsule previews.

## Key Capabilities and Non-Goals

- **Live agent monitoring and remote pill**: 21 built-in agents + custom keywords, `dsh` plain JSON (`session_projcache`), read-only Orca cross-host Remote pill (zero SSH/network), and `11+3+7` manual-only update checks (11 `VerifiedPublic`, 3 `Deferred`, 7 `LocalOnly`; 12h TTL + `ETag`, zero startup/idle requests). Uses `D-62` Scheme B icons and a neutral slate Waiting capsule.
- **Plan-first 9-CLI hookup**: Writes `claude`, `codex`, `hermes`, `openclaw`, `opencode`, `kimi_code`, `zcode`, `minimax_code`, and `qwen_code` with auth preflight probe, redacted diff preview, `/api/v3` blocking on plan routes, `.bak.*` backups, reverse-order batch rollback, and Claude 3-way restore.
- **5 plan quota sources and trends**: 5h/weekly/monthly remaining ratios and reset countdowns across Volcengine Ark, Bailian, Xiaomi MiMo, Antigravity, and Codex; offline snapshots stay labeled cached and unconfirmed rollovers show reset pending.
- **5 metered APIs, 68 price rules, and 3-category token stats**: 16 passive local read-only logs + optional `127.0.0.1` proxy reconciliation; 68 price rules (`CATALOG_UPDATED_AT = 2026-12-01`) and 18 canonical tier mappings (`Entry` / `Standard` / `Top`). Token stats show input, output, and cache read only (reasoning noted under output).
- **Visuals and accessibility**: `E-Glass` (`D-64f`) icon, Bento v2, and 4-mode palettes (Light, Dark, HC-Light, HC-Dark).

Non-goals and planned/deferred items:

- No AFP/Credits-to-token conversion; never read or write CC Switch or Bailian CLI configs/DBs; never read `~/.codex/auth.json`, Google OAuth, or Hermes `.env`; zero telemetry, no prompt collection, no silent auto-updates.
- **Planned / Deferred**: English in-app UI (Chinese-only with glossary), macOS Login Item, commercial code signing and Apple notarization, `dsh` `.zstd` logs, and Zhipu GLM / MiniMax plan monitoring.

## Platform and Support Scope

| Capability | Windows `v0.5.0` (native Rust) | macOS `v0.5.0` (native SwiftPM + Rust) |
| --- | --- | --- |
| Plan and keyless quotas | 5 sources, multi-account | 5 sources (shared `tpm-core`), multi-account |
| Metered APIs and pricing | 5 sources + 68 rules + 18 tier mappings | 5 sources + 68 rules + 18 tier mappings |
| Agents and log sources | 21 agents; 16 passive logs; `dsh` plain JSON | 21 agents; 16 passive logs; `dsh` plain JSON |
| Remote pill and updates | Orca Remote pill; `11+3+7` manual check | Orca Remote pill; `11+3+7` manual check |
| Floating status surface | `Windows Floating Pill` | `macOS Dynamic Island` |
| 9-CLI hookup writes | 3-way (`plan`/`proxy`/`manual`) + preflight/diff/rollback/Claude 3-way | Plan-first default + preflight/diff/rollback/Claude 3-way |
| Themes and icon | `E-Glass`, Bento v2, 4-mode (6 themes) | `E-Glass`, Bento v2, 4-mode semantic |
| Vault and signing | Windows Credential Manager; unsigned | macOS Keychain (`com.zzcx2002.tokenplanmonitor`); ad-hoc |
| Launch at login | Off by default, opt-in | Not included (Planned: Login Item) |

Bailian Beijing monitoring vs `coding-intl` CLI endpoint: [providers and pricing](docs/providers-and-pricing.md); CLI rules: [CLI hookup guide](docs/cli-hookup.md).

## First Setup

| Provider / source | Credentials | Common pitfalls |
| --- | --- | --- |
| Volcengine Ark | Control-plane AK/SK (`open.volcengineapi.com`) | Inference `sk-...` cannot query quotas; use read-only RAM role |
| Alibaba Cloud Bailian | AK/SK + `AliyunTokenPlanReadOnlyAccess` (plus `AliyunBSSReadOnlyAccess` for billing) | Monitoring is Beijing-only; inference keys are not AK/SK |
| Xiaomi MiMo | `tp-...` / `ttp-...` + cluster `cn`/`sgp`/`ams` | `sk-...` is not a plan key; wrong cluster fails auth |
| Antigravity / Codex | Local signed-in session, keyless | Needs `127.0.0.1` service or `agy`; Codex needs `codex` |

- Keep system clock accurate and prefer least-privilege sub-accounts; blank secret fields keep saved keys with no plaintext echo.
- Daily usage: [user guide](docs/user-guide.md); CLI rules: [CLI hookup guide](docs/cli-hookup.md).

## Data Locations and Uninstall

| Platform | Config and history data | Log directory |
| --- | --- | --- |
| Windows `v0.5.0` | `data\` beside exe (fallback `%LOCALAPPDATA%\TokenPlanMonitor`; `TOKEN_PLAN_MONITOR_DATA_DIR` overrides) | `logs\` beside exe (fallback `%LOCALAPPDATA%\TokenPlanMonitor\logs`) |
| macOS `v0.5.0` | `~/Library/Application Support/TokenPlanMonitor/` | `~/Library/Logs/TokenPlanMonitor/` |

- **Windows Credential Manager**: `TargetName` is `TokenPlanMonitor` or `<slot>@TokenPlanMonitor`; slots include `plan:{safe_id}:credentials` (legacy `ak`/`sk`), `plan_inference:{safe_id}:{scope_slug}`, `xiaomi_mimo_token_plan_api_key`, `metered:`, `hookup_manual:{provider}`, and `hookup_manual:custom:{origin_sha256_16}`.
- **macOS Keychain**: service `TokenPlanMonitor` (bundle ID `com.zzcx2002.tokenplanmonitor`), matching shared core slot names.

Clean uninstall:

1. Quit from the tray/menu bar and turn off Launch at Login (Windows: `reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v TokenPlanMonitor /f`).
2. Delete app files, data/log dirs above, and `Token Plan Monitor.lnk` shortcuts if created.
3. Remove vault items as needed and restore edited CLI files from `.bak.*` backups or in-app restore actions.

Full reference: [data and uninstall](docs/data-and-uninstall.md).

## Privacy and Security Boundaries

- **Constrained egress**: Only configured official HTTPS hosts and loopback `127.0.0.1`; manual update checks send no cookies (12h TTL + `ETag`), zero startup/idle requests, zero telemetry.
- **OS vault only**: Stored in Windows Credential Manager or macOS Keychain (`TokenPlanMonitor`) with no plaintext fallback; control-plane and inference keys stay isolated (MiMo `tp-` keys are never auto-reused for CLI writes).
- **Read-only local logs**: Antigravity connects only to `127.0.0.1` and reads planner response token counts (no Google OAuth); Codex never reads `~/.codex/auth.json`; Hermes reads `state.db` counts only; OpenClaw skips trajectory bodies; `dsh` reads plain JSON only; Remote pill reads Orca SQLite structural columns (zero SSH/network); local proxy stores no prompts; history keeps percentages/amounts and AK fingerprint only.
- **Confirmed external writes**: Auth preflight, redacted diff preview, `.bak.*` backups (POSIX `0600` / NTFS ACL), reverse-order rollback; Codex skips `auth.json`, Hermes defaults to `%LOCALAPPDATA%\hermes\config.yaml` on Windows and skips `.env`, ZCode blocks writes while running (0 bytes). See [CLI hookup guide](docs/cli-hookup.md).
- **Third-party boundary**: CC Switch and Bailian CLI configs/DBs are never read or written.

## FAQ

- **Auth failed or plan not found?** Check credential types (AK/SK for Ark/Bailian, `tp-...`/`ttp-...` + cluster for MiMo), system clock, and proxy settings.
- **Blocked by Gatekeeper or SmartScreen?** Builds lack commercial signatures (macOS is ad-hoc). Verify SHA-256 first, then right-click Open / Open Anyway or More info > Run anyway.
- **Stale numbers or percentages only offline?** Offline snapshots stay labeled cached; ratio-only APIs omit invented token counts.
- **UI is Chinese-only?** Use the [Chinese-English glossary](docs/glossary-zh-en.md) (English UI is Planned).
- **How do I uninstall?** See [Data Locations and Uninstall](#data-locations-and-uninstall) and [uninstall reference](docs/data-and-uninstall.md).

## Docs, Development and License

- [User guide](docs/user-guide.md) · [CLI hookup guide](docs/cli-hookup.md) · [Data and uninstall](docs/data-and-uninstall.md) · [Providers and pricing](docs/providers-and-pricing.md) · [Chinese-English glossary](docs/glossary-zh-en.md) · [Brand guidelines](docs/brand-guidelines.md)
- Development & notices: [developer guide](docs/development.md) (native Rust/SwiftPM builds, Oracle, CI gates) · [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) (credits for [CC Switch](https://github.com/farion1231/cc-switch) and [Alibaba Cloud Model Studio CLI](https://github.com/modelstudioai/cli)) · [MIT](LICENSE)
- Website: `site/` ([site/README.md](site/README.md), `.github/workflows/pages.yml`), [中文站](https://zzcx2002.github.io/token-plan-monitor/) / [English](https://zzcx2002.github.io/token-plan-monitor/en/).

Independent open-source project, not affiliated with Volcengine, Alibaba Cloud, Xiaomi, or any AI agent vendor.
