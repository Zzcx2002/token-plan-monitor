# Workflow v4.1 仓内单一真源契约（Token Plan Monitor）

本文档定义 `Token Plan Monitor` 双端原生仓库的 Workflow v4.1 工程门禁、通道划分、`HARD-STOP` 红线、收据校验、跨机同步与遗留台账规则。机械可执行约束位于 `scripts/precheck_policy.json`、`scripts/workflow_guards.py`、`scripts/precheck_eval.py`、`docs/carryover-ledger.json` 与 `tests/test_architecture.py`。

## 1. 通道划分与门禁

- **Light 通道**：仅修改文档、脚本或纯静态规则，且不触及 `rust/crates/**`、`macos-app/Sources/**`、`site/**` 或发布工作流时，执行 `lint-and-architecture`（`ruff` + `compileall` + `tests/test_architecture.py`）与对应 `precheck` `fast` 模式。
- **Heavy Delta 通道**：凡涉及 `rust/**`、`macos-app/**`、`scripts/**`、`tests/**` 或 `.github/workflows/{ci,release}.yml` 的波次，均须执行双端隔离验证：
  - Windows：`scripts/precheck.ps1 -WaveScope <scope> -BaseRef <sha> -Mode full -OutJson <receipt.json>`，覆盖 `fmt`/`clippy`、`loc`、`blacklist`、`banned_terms`、`hygiene`、`carryover_ledger`、`workflow_contracts`、`oracle`（`184/184`、`0 diff`）与 `release_win`（`<= 6,134,169 B`、`+crt-static`、`0` delay-load）。
  - macOS：`scripts/precheck.sh`、`libtpm_ffi.a`（`MACOSX_DEPLOYMENT_TARGET=14.0`）、`swift build -c release`、`swift test --no-parallel`（连跑 3 轮）与 `oracle_diff.py --all`。

## 2. `HARD-STOP` 红线

1. 未经显式门禁通过与签收，禁止 `git push`、`git tag`、创建/修改 GitHub Release 或触发 `.github/workflows/pages.yml` 部署。
2. 禁止触碰或重启现网运行中的桌面进程与用户凭据库/数据目录（Windows `TokenPlanMonitor` 与 macOS `/Applications/TokenPlanMonitor.app`）。
3. 禁止修改 `core_behavior_blacklist` 中的核心文件；`wave_scope_allowed_paths` 仅允许精确路径豁免 `version_and_release_linked_blacklist`，任何通配符或与 `core_behavior_blacklist` 重叠的路径均直接失败（fail closed）。
4. 所有 GUI / Win32 / 快照测试必须设置 `TPM_TEST_NO_ACTIVATE=1` 与 `TPM_NO_TRAY=1`，保证零前台抢焦（`D-33 self_fg_steals == 0`）。
5. 严格遵守两级 LOC 红线：常规文件 `<= 600` LOC，`TOTAL_OVER_600 <= 3`，`OVER_2000 == 0`。

## 3. 收据 SHA-256 校验规则

- `scripts/precheck_eval.py` 输出标准化 JSON 收据（纯 LF、UTF-8），并对剔除 `receipt_sha256` 字段后的规范 JSON（`sort_keys=True, separators=(",", ":"), ensure_ascii=False`）计算 `receipt_sha256`。
- 跨角色汇报与签收时同时记录收据文件原始 SHA-256 与 JSON 内规范 `receipt_sha256`，二者任一不一致即视为无效收据。
- 非 Windows 宿主执行 `full` 模式时，`release_win` 必须如实标记 `skipped_non_win_host`，禁止伪造 `passed: true`。

## 4. `C1` 左移验证

- 凡修改 `rust/crates/tpm-core/src/runtime/**` 或 `rust/crates/tpm-ffi/**` 的波次，必须在提交 `C1` 后先在 macOS 端完成 `libtpm_ffi.a` 构建、`tpm-core`/`tpm-ffi`/`tpm-oracle` 单测、`ffi-test-probes` 与 `oracle_diff.py --all`，确认零回归后再推进 `C2` Swift 侧改动。
- `.github/workflows/release.yml` 提供 `workflow_dispatch` `dry_run` 输入（默认 `true`）；当 `dry_run == false` 且非 tag push 时必须在 `verify-tag` 阶段 fail closed。`publish-release` 仅在 `DRY_RUN != "true"` 且 `event_name == "push"` 且 `ref` 匹配 `refs/tags/v*` 时允许创建 Release。

## 5. `0 PNG diff` 快速路径

- 当波次对 `site/**` 与 `docs/images/**` 保持严格 `0 diff`（收据 `changed_pngs == []`）时，跳过视觉 PNG 导出与高分截图审图 worker，仅由 UI 侧通过静态代码与 `scripts/check_design_tokens.py` 机检及 `ui-snapshot` 语义不变量测试签收。
- 需要重导截图或调整官网视觉基线的改动统一归入独立站点波次（如 `Wave Site-Polish`），将 `pages.yml` 部署收敛至单次触发。

## 6. 跨机离线 Bundle 同步（`scripts/bundle_sync.py`）

- Windows 与 macOS 工作机之间优先通过 `scripts/bundle_sync.py` 执行零合并线性同步：
  - 创建：`python scripts/bundle_sync.py create --base <base-sha> --head HEAD --out <bundle-path>`（同步生成纯 LF `.sha256` 侧车文件）。
  - 校验：`python scripts/bundle_sync.py verify --bundle <bundle-path>`（校验 SHA-256 与 `git bundle verify`，篡改 1 字节即 fail closed）。
  - 拉取：`python scripts/bundle_sync.py fetch --bundle <bundle-path> --ref HEAD --branch <branch>`（先验签再隔离 fetch，不改当前检出分支）。
- 接收方校验通过后仅允许 `git pull --ff-only <bundle> HEAD`，保持历史线性（`0` merge commits）。

## 7. 二值遗留台账策略（`docs/carryover-ledger.json`）

- 仓内遗留问题台账采用严格二值状态：`"open"` 或 `"closed"`，严禁使用 `"deferred"` 规避上限。
- `max_open_defects` 硬上限为 `10`；所有 `"open"` 条目必须包含非空 `target_wave`、`owner`、`severity`、`evidence` 及通过 `git ls-files` 验证存在的 `files[]` 路径；所有 `"closed"` 条目必须记录 `closed_in`。
- `tests/test_architecture.py` 与 `scripts/precheck_eval.py` 均强制校验台账结构、唯一 `id`、二值状态、路径存在性与 `open <= 10` 上限。

## 8. 零 `pnpm` 环境说明

- 仓库根目录不含 `package.json`、`pnpm-lock.yaml` 或任何 `pnpm` 工作区配置；仅 `site/` 目录使用 `npm`（锁文件为 `site/package-lock.json`）。
- 在 macOS 创建或切换工作树时请使用 `--setup skip`（或跳过自动 `pnpm` 安装钩子），仅在需要构建/测试官网时进入 `site/` 执行 `npm ci`。
- 本地门禁脚本 `scripts/precheck.ps1` 与 `scripts/precheck.sh` 在 `TZ` 未显式设置时默认注入 `TZ=UTC`（CI/Release 显式固定 `TZ: UTC`），并对带 `.repo_root` 戳记的临时 scratch/pytest 缓存执行失配清理，绝不误删有效的 `CARGO_TARGET_DIR`。
