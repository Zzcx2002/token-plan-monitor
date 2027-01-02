# 开发者指南

面向使用者（安装、配置、日常使用、凭据、隐私）的说明在 [README.md](../README.md) / [README.en.md](../README.en.md)。本文只讲 **`v0.5.0` 纯原生双端架构**（Rust `tpm-win` + SwiftPM/Rust `macos-app`）的源码构建、测试门禁、Oracle 校验与发布流程。

- [环境与目录](#环境与目录)
- [从源码构建与运行](#从源码构建与运行)
- [FFI ABI v2 与 Golden Oracle](#ffi-abi-v2-与-golden-oracle)
- [质量门禁与 precheck 脚本](#质量门禁与-precheck-脚本)
- [截图与站点资产再生成](#截图与站点资产再生成)
- [CI 与原生发布流水线](#ci-与原生发布流水线)
- [版本发布同步清单](#版本发布同步清单)
- [研发工作流契约（Workflow v4.1）](workflow-contract.md)
- [遗留问题与门禁台账（Carryover Ledger）](carryover-ledger.json)

## 环境与目录

应用版本号以 `rust/Cargo.toml` 的 `[workspace.package] version` 为唯一真源（当前 `0.5.0`）。

```text
rust/
  Cargo.toml              工作区定义与唯一版本真源（[workspace.package] version = "0.5.0"）
  crates/tpm-core/        共享零 UI 核心（配额、按量、68 条单价、21 Agent、16 日志、9-CLI、runtime/）
  crates/tpm-ffi/         libtpm_ffi.a C-ABI v2（14 生产 + 3 测试探针 = 17 项 extern "C" 导出）
  crates/tpm-win/         Windows 原生外壳（Win32 + CreateDIBSection + tiny-skia + DirectWrite）
  crates/tpm-oracle/      黑盒回归 CLI 与 184 份静态冻结 Golden Oracle 夹具（fixtures/）
  scripts/                verify_release_gates.ps1 等 Windows 验证与切换脚本
macos-app/
  Package.swift           SwiftPM 6.0 工程（macOS 14+ arm64，链接 libtpm_ffi.a）
  Sources/                SwiftUI 原生界面、四模式 DesignTokens.swift、Motion.swift 与桥接层
  scripts/                build_dev_app.sh 与 build_dmg.sh
assets/
  app.ico / app.png       E-Glass（D-64f）应用图标资产
  design-tokens.json      三层设计 Token 静态对照真源（v1.2.0 / H4-B，供 gate_r9_3 校验）
  TokenPlanMonitor.manifest  Windows 程序清单（version="0.5.0.0"）
  brand/ / brand_icons/   图标源文件与 48 枚品牌 PNG
scripts/
  precheck.ps1 / precheck.sh  统一本地波次门禁脚本（波次白名单/黑名单、收据与校验）
  oracle_diff.py          静态冻结 184/184 Golden Oracle 差分校验器
  New-AppShortcuts.ps1    为已构建的 TokenPlanMonitor.exe 创建桌面/开始菜单快捷方式
tests/
  test_architecture.py    7 项仓库级架构不变式测试
site/                     Astro 静态官网（npm run verify:manifest / verify:release / check / build / test）
docs/                     用户指南、CLI 接入、数据卸载、价格、术语、品牌规范、PRD 与本指南
```

- **数据与日志目录**：Windows 默认使用 exe 旁 `data\` 与 `logs\`（不可写时回退 `%LOCALAPPDATA%\TokenPlanMonitor`，仅数据目录受 `TOKEN_PLAN_MONITOR_DATA_DIR` 覆盖）；macOS 使用 `~/Library/Application Support/TokenPlanMonitor/` 与 `~/Library/Logs/TokenPlanMonitor/`。
- **隔离构建目录**：在 Windows 上建议设置纯连字符临时目录（如 `CARGO_TARGET_DIR`）避免干扰常驻实例；运行离屏 UI 测试与快照时务必设置 `TPM_TEST_NO_ACTIVATE=1` 与 `TPM_NO_TRAY=1`，保证零前台抢焦（`self_fg_steals == 0`）。

## 从源码构建与运行

### Windows（原生 Rust `tpm-win`）

前置要求：Windows 10/11 64 位、Rust stable 工具链（`x86_64-pc-windows-msvc`）。

```powershell
# 1. 构建单文件原生 Release 产物（release-win: panic = "abort" + opt-level = "z"）
cargo build --manifest-path rust/Cargo.toml --profile release-win -p tpm-win --locked

# 2. 运行工作区单元测试（非激活无托盘模式）
$env:TPM_TEST_NO_ACTIVATE = "1"
$env:TPM_NO_TRAY = "1"
cargo test --manifest-path rust/Cargo.toml --workspace

# 3. 执行 Windows 发布静态审计、--self-check 与 agent-hook 探针
powershell -NoProfile -ExecutionPolicy Bypass -File rust/scripts/verify_release_gates.ps1

# 4. 直接运行或创建桌面/开始菜单快捷方式
.\rust\target\release-win\tpm-win.exe
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/New-AppShortcuts.ps1 -TargetExe .\rust\target\release-win\tpm-win.exe
```

说明：

- `[profile.release]` 保留 `panic = "unwind"`，用于 `tpm-ffi`（`extern "C"` `catch_unwind` 安全边界）、`tpm-oracle` 与工作区测试；`[profile.release-win]` 继承 `release` 并启用 `panic = "abort"`，产物为单文件无依赖 `tpm-win.exe`（发布 ZIP 内重命名为 `TokenPlanMonitor.exe` 并仅附 `LICENSE`）。
- 仅校验 `assets/design-tokens.json` 静态一致性可运行：

```powershell
$env:TPM_TEST_NO_ACTIVATE = "1"
$env:TPM_NO_TRAY = "1"
cargo test --manifest-path rust/Cargo.toml -p tpm-win --locked gate_r9_3_design_tokens_json_static_parity
```

### macOS（原生 SwiftPM + Rust `libtpm_ffi.a`）

前置要求：Apple Silicon Mac（`arm64`）、macOS 14+、Xcode Command Line Tools（Swift 6.0+）、Rust stable（`aarch64-apple-darwin`）。

```sh
# 1. 构建本地开发用 .app（CFBundleIdentifier 固定为 com.zzcx2002.tokenplanmonitor）
bash macos-app/scripts/build_dev_app.sh

# 2. 运行 Swift 单元测试
swift test --package-path macos-app

# 3. 构建并校验 arm64 DMG（含 otool -L、vtool minos 14.0、48 枚品牌 PNG 一致性、ad-hoc 签名与 .sha256）
bash macos-app/scripts/build_dmg.sh
```

`build_dmg.sh` 产出的签名仅为本地 ad-hoc（不含商业 Developer ID 与 Apple 公证）。

### 产品官网（`site/`）

前置要求：Node.js LTS 与 `npm`（运行 Playwright 端到端测试需 Chromium）。

```sh
cd site
npm ci
npm run verify:manifest   # 从 rust/Cargo.toml [workspace.package] 校验 release.json
npm run verify:release    # 在线校验 GitHub Release 资产与 .sha256（需网络）
npm run check
npm run build
npm test                  # 无头 Playwright 端到端与体积/无障碍预算检查
```

## FFI ABI v2 与 Golden Oracle

- **`libtpm_ffi.a` ABI v2（`14+3=17` 项 `extern "C"` 导出）**：`rust/crates/tpm-ffi` 冻结 `TPM_FFI_ABI_VERSION == 2`，包含 **14 项生产导出**与 **3 项 feature-gated 测试探针导出**（合计 **`14+3=17`** 项），跨边界全量 `catch_unwind` 防展开，且仅向 Vault 写入受限凭据接口。
- **184 份静态冻结 Golden Oracle 夹具**：`rust/crates/tpm-oracle/fixtures/` 保存 `184/184` 份冻结黄金夹具；离线差分校验命令：

```sh
python scripts/oracle_diff.py
```

## 质量门禁与 precheck 脚本

### 架构不变式与脚本静态检查

```sh
# 7 项仓库级架构不变式测试
uvx --with ruff pytest -q tests/test_architecture.py

# scripts/ 与 tests/ 代码风格与静态检查
uvx ruff check scripts/ tests/
```

### 统一波次门禁（`precheck`）

- Windows：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/precheck.ps1 -WaveScope dual-h4b -BaseRef <base-sha> -Mode fast -OutJson <receipt.json>
```

- macOS / Linux：

```sh
bash scripts/precheck.sh --wave-scope dual-h4b --base-ref <base-sha> --mode fast --out-json <receipt.json>
```

波次白名单与黑名单策略位于 `scripts/precheck_policy.json`（含 `dual-h4b`、`dual-h4a`、`dual-h2`、`ffi_abi` 作用域）。

## 截图与站点资产再生成

- **桌面端图标与官网社交图**：`assets/app.png` 逐字节同步至 `site/src/assets/brand/app.png`；在 `site/` 下运行 `npm run make:assets`（`site/scripts/make-icons-and-og.mjs`）可重生成 `favicon-32.png`、`apple-touch-icon.png`（全出血不透明 Clear/Light `E-Glass`，四角 `alpha == 255`）与 `og-zh.png` / `og-en.png`（`1200x630`，`D-62` 方案 B 状态图标，命中率 `71.6%` 示例口径）。
- **离线 zero-PII Windows 截图**：使用 `tpm-win` 的离线 `ui-snapshot` 导出器（务必设置 `TPM_TEST_NO_ACTIVATE=1`、`TPM_NO_TRAY=1`，使用临时零隐私示例数据目录），更新 `site/src/assets/screenshots/history{,-dark}.png` 与匹配的 `docs/images/*.png`。所有引用截图须在图注标明「示例数据」与所属平台。

## CI 与原生发布流水线

- **`.github/workflows/ci.yml`**：覆盖 `lint-and-architecture`（`ruff` + `tests/test_architecture.py` `7/7`）、`rust-windows`（工作区测试 + `gate_r9_3`）、`rust-macos`（SwiftPM + `libtpm_ffi.a` + `swift test`）与 `site`（`verify:manifest` + `check` + `build` + Playwright）。
- **`.github/workflows/release.yml`**：推送 `v*` 标签触发纯原生双端构建——Windows 产出严格 2 文件的 `TokenPlanMonitor-<版本>-windows-x64.zip`（`TokenPlanMonitor.exe` + `LICENSE`）及 `.sha256`；macOS 产出 `TokenPlanMonitor-<版本>-arm64.dmg` 及 `.sha256`，校验标签与 `rust/Cargo.toml` `[workspace.package] version` 严格一致后发布 GitHub Release。
- **`.github/workflows/pages.yml`**：监听 `site/**`、`rust/Cargo.toml` 与 `.github/workflows/pages.yml` 变更，执行 `verify:manifest` + `build` 后部署 GitHub Pages。

## 版本发布同步清单

发新版本时按顺序同步以下位置（所有版本号派生自 `rust/Cargo.toml`）：

1. `rust/Cargo.toml`：更新 `[workspace.package] version = "X.Y.Z"`（唯一版本真源）。
2. `assets/TokenPlanMonitor.manifest`：同步 `assemblyIdentity` 的 `version="X.Y.Z.0"`。
3. macOS 构建元数据：确认 `CFBundleIdentifier` 保持 `com.zzcx2002.tokenplanmonitor` 并递增构建号（如适用）。
4. 推送 `vX.Y.Z` tag 触发原生 `release.yml`，下载核对 Windows ZIP 与 macOS DMG 及其 `.sha256`。
5. `site/src/data/release.json`：回填 `latestTag`、`verifiedAt` 与双端资产 URL/SHA-256，运行 `cd site && npm run verify:manifest && npm run verify:release`。
6. `README.md`、`README.en.md` 与 `docs/PRD.md`：同步下载链接、版本状态与变更日志。
