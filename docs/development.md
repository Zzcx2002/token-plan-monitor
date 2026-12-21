# 开发者指南

面向使用者（安装、配置、日常使用、凭据、隐私）的说明在 [README.md](../README.md) / [README.en.md](../README.en.md)。本文只讲源码运行、打包、测试与验收。

- [环境与目录](#环境与目录)
- [macOS：源码运行](#macos源码运行)
- [macOS：打包 DMG](#macos打包-dmg)
- [macOS：离线界面验证](#macos离线界面验证)
- [macOS：通知链路交互验证](#macos通知链路交互验证)
- [README 截图的再生成](#readme-截图的再生成)
- [Windows：依赖与测试](#windows依赖与测试)
- [Windows：离线界面预览与交互检查](#windows离线界面预览与交互检查)
- [Windows：打包便携版](#windows打包便携版)
- [CI 发布（打 tag 触发）](#ci-发布打-tag-触发)
- [显式实时验证](#显式实时验证)
- [验收记录](#验收记录)

## 环境与目录

版本号以 `src/token_plan_monitor/__init__.py` 中的 `__version__` 为唯一真源（`pyproject.toml`、`setup_macos.py` 与 `scripts/build_windows.py` 均从此派生）。

- 顶层入口（`src/token_plan_monitor/`）：`__init__.py`、`__main__.py`（CLI 与双端入口）、`runtime.py`（`AppRuntime` 统一持有 `UsageMonitor`、`AgentActivityMonitor`、`MeteredMonitor`、`ClaudeHookupState`、`CodexHookupState` 与共享视图模式状态）。
- `src/token_plan_monitor/core/`：数据契约与共享基础设施，包含 `models.py`、`paths.py`、`atomic_io.py`、`process_utils.py`、`agent_log_common.py`、`agent_prefs.py`、`agent_discovery_probe.py`（纯只读 14 Agent 单次探测，零 `agent/` 依赖）、`brand_icons.py`、`orca_discovery.py`、`orca_sqlite.py`、`instance.py`、`assets.py`、`appearance.py`、`alerts.py`、`history.py`、`history_chart.py`、`trends.py`、`presentation.py`、`export.py`、`island_snap.py`、`controller_base.py`、`claude_code.py`、`claude_controller.py`、`codex_cli.py`（Codex CLI `config.toml` 合并写入：纯函数、路径显式、备份 + `0600` 原子写，不碰 `auth.json`）、`codex_controller.py`（`CodexHookupState` 与 `CodexProviderPrefs`，非密选择落 `codex.json`）、`model_catalog.py`、`provider_constants.py`、`plan_profiles.py`、`plan_account_sync.py`、`plan_poll_runner.py`、`plan_monitor_helper.py`、`plan_partial_helper.py`、`plan_presentation.py`、`secrets_keys.py`、`settings_rules.py`、`settings_saver.py`、`macos_keychain.py`、`storage.py`、`storage_history.py`、`monitor.py`。
- `src/token_plan_monitor/providers/`：套餐服务商注册表与客户端，包含 `registry.py`（`__init__.py` 重导出；5 个 ProviderSpec：volcengine、bailian、antigravity、xiaomi_mimo、codex）、`http_common.py`、`signing_common.py`、`volcengine_signer.py`、`aliyun_signer.py`、`volcengine.py`、`bailian.py`、`mimo.py`（小米 MiMo Token Plan）、`antigravity.py`、`antigravity_discovery.py`、`antigravity_parser.py`、`codex.py`（本机 `codex app-server` JSON-RPC，离线回退会话日志）、`codex_parser.py`（`~/.codex/sessions/` 限流记录只读解析）。
- `src/token_plan_monitor/agent/`：本机 14 个内置 AI Agent 监控与 Hook 子系统（`models.py`、`activity.py`、`detector.py`、`grouping.py`、`hooks.py`、`hook_cli.py`、`hook_install.py`、`log_parsers.py`、`log_scanner.py`、`log_watcher.py`、`antigravity_watcher.py`、`extra_db_watchers.py`、`extra_jsonl_watchers.py`、`extra_watchers.py`、`orca_watcher.py`、`monitor.py`、`notifications.py`、`presentation.py`）。
- `src/token_plan_monitor/metered/`：按量 API 监控、本地代理、对账与分模型 Token 统计（`types.py`、`models.py`、`providers.py`、`pricing.py`、`alerts.py`、`chart.py`、`presentation.py`、`card_presentation.py`、`token_sources.py`、`token_stats.py`、`token_presentation.py`、`polling.py`、`log_sources.py`、`log_scan_state.py`、`sqlite_log_reader.py`、`hermes_sqlite_reader.py`、`reconcile_cache.py`、`reconciler.py`、`storage.py`、`log_reader.py`、`log_line_parsers.py`、`proxy_parser.py`、`proxy_handler.py`、`proxy_transport.py`、`proxy.py`、`state_builder.py`、`monitor.py`、`monitor_log_poll.py`、`settings_rules.py` 及 `metered/clients/`：`__init__.py`（`create_metered_client`）、`base.py`、`volcengine_metered.py`、`bailian_metered.py`、`deepseek.py`、`mimo.py`、`generic_openai.py`）。
- `src/token_plan_monitor/ui_tk/`：Windows Tk 壳（`ui.py` 与组合控制器 `ui_theme.py` / `ui_popup.py` / `ui_claude.py` / `ui_codex.py` / `ui_tray.py` / `ui_events.py` / `ui_lifecycle.py`，以及 `desktop_widget.py`、`desktop_widget_input.py`、`quota_card*.py`、`agent_island*.py`、`token_stats_*.py`、`history_*.py`、`settings_*.py`、`claude_panel.py`、`codex_panel.py`、`metered_*.py`、`popup_*.py`、`win32_display.py`、`win32_effects.py`、`tk_*.py`）。
- `src/token_plan_monitor/macos/`：macOS AppKit 壳（`ui.py`、`ui_lifecycle.py`、`actions.py`、`controller_base.py`、`controls.py`、`motion.py`、`theme.py`、`widgets.py`、`window_views.py` 与组合控制器 `card_window.py` / `card_layout.py` / `card_plans.py` / `card_metered.py` / `card_hover.py`、`details_window.py` / `details_plans.py` / `details_metered.py` / `details_quota.py`、`history_window.py` / `history_metered.py` / `history_signature.py` / `history_table.py`、`token_stats_window.py` / `token_stats_views.py` / `token_stats_card.py`、`settings_window.py` / `settings_account_page.py` / `settings_prefs_page.py` / `settings_cache.py` / `metered_settings*.py` / `agent_settings.py` / `claude_settings.py` / `claude_catalog.py` / `codex_settings.py`、`agent_island*.py` / `agent_details.py` / `agent_widgets.py`、`notify_probe.py` 等）。离线预览套件位于 `tests/macos_preview/`。
- CI 与架构守卫：`.github/workflows/ci.yml` 运行 `ruff check src tests scripts setup_macos.py`、`mypy`（阻断门禁）、`compileall`、`tests/test_architecture.py`、Windows/macOS 全量 `pytest`（Python 3.11 / 3.12 / 3.13）以及路径过滤的 `site` 构建与 Playwright 测试（`ruff` 与 `mypy` 配置见 `pyproject.toml`）。`[tool.mypy].files` 覆盖 `core/`、`providers/`、`agent/`、`metered/`、`runtime.py` 与 `__main__.py`，`ui_tk/`、`macos/` 两个 UI 包尚未纳入。
- 数据目录：macOS 用 `~/Library/Application Support/TokenPlanMonitor/` 与 `~/Library/Logs/TokenPlanMonitor/`；Windows 源码运行用项目内 `data/` 和 `logs/`，PyInstaller 便携版改用 **exe 旁边的 `data/` 和 `logs/`**（`core/paths.py` 的 `is_frozen()` 分支，两者都在 `.gitignore` 里）。
- `artifacts/`、`build/`、`dist/` 同样被忽略，都是可随时重生的输出目录。

## macOS：源码运行

需要 Apple Silicon Mac，以及 **python.org 官方 Python 3.13 framework 版本**加 Xcode Command Line Tools。py2app 不支持用 uv 的便携解释器打包；纯源码运行可以用兼容的 Python 3.11 及以上。

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m token_plan_monitor
```

## macOS：打包 DMG

```sh
.venv/bin/python scripts/build_macos.py
```

构建脚本要求 framework Python（guard 会拒绝 uv 便携解释器）。若开发用 `.venv` 不是 framework 构建，另建 `.venv-build/`（已在 `.gitignore`）：`/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13 -m venv .venv-build`，装 `requirements-macos-build.txt` 与 `--no-deps -e .` 后用 `.venv-build/bin/python scripts/build_macos.py`。

脚本替换生成的 `build/`、`dist/TokenPlanMonitor.app` 和 DMG 暂存目录，产出独立应用、DMG 和可用 `shasum -a 256 -c` 校验的同名 `.dmg.sha256`。构建过程会检查所有 Mach-O 文件是 arm64、最低系统版本不高于 14、动态链接不依赖开发机路径，并验证项目及第三方许可证资源已入包、本地 ad-hoc 签名有效。Bundle ID 固定为 `com.zzcx2002.tokenplanmonitor`，应用数据不写进 `.app` 内。

发布签名只有本地 ad-hoc（`codesign -dv` 报 `flags=0x2(adhoc)`、`Signature=adhoc`、`TeamIdentifier=not set`），没有 Developer ID 签名、没有公证。

## macOS：离线界面验证

```sh
.venv/bin/python -m pytest
.venv/bin/python -m compileall -q src scripts
.venv/bin/python -m tests.macos_preview --smoke-test
.venv/bin/python -m tests.macos_preview --state stale
```

界面改版需要逐外观复核时，用 `--appearance` 固定浅色或深色，并把两次运行写入不同目录：

```sh
.venv/bin/python -m tests.macos_preview --smoke-test --appearance light --artifacts artifacts/macos-light
.venv/bin/python -m tests.macos_preview --smoke-test --appearance dark --artifacts artifacts/macos-dark
```

预览与界面检查使用临时数据目录、内存凭据和假监控，不读真实钥匙串、不访问云端。状态包括 `agent`、`coding`、`refreshing`、`stale`、`unconfigured`、`error`、长文本 `long`，以及边界值 `limits`、周期缺失 `missing`、最低值并列 `tied`，两个服务商各跑一遍。

检查覆盖：默认/较小/加宽窗口的内容重排、进度条与无障碍标签、焦点和滚动保持、设置校验与帮助、卡片刷新按钮的单次命令路由、刷新中禁用、无障碍标签、父视图/翻转卡片坐标转换、可见按钮逐边与透明外圈命中、按钮/角落缩放分流、点击/移动/缩放的按下-拖动-释放事件路径、菜单入口、最小与加宽卡片布局、尺寸重启恢复。输出在 `artifacts/macos/`，含原生视图截图与通过记录。

**视图截图不包含**桌面合成后的完整背景模糊、窗口外阴影和系统焦点环（输入框的聚焦描边由卡片自绘，会出现在截图里；系统控件的原生焦点环不会），所以这三项必须实机目视。离线预览套件（`python -m tests.macos_preview`）仅在源码检出中可用；校验打包后的 `.app` 请直接通过 LaunchServices 启动或运行通知链路探针：

```sh
open dist/TokenPlanMonitor.app
.venv/bin/python scripts/verify_macos_notifications.py dist/TokenPlanMonitor.app
```

## macOS：通知链路交互验证

通知授权/投递/点击/拒绝降级无法离线断言，使用编排脚本对着**已构建的 bundle** 运行（通过 `open -n -W` 经 LaunchServices 拉起，裸 venv 无 bundle proxy 会报 unavailable）：

```sh
.venv/bin/python scripts/verify_macos_notifications.py
```

首跑按提示点「允许」再点通知横幅（exit 0 = 点击回环成立）；到系统设置→通知里拒绝后重跑，验证 legacy 降级横幅与点击（同样 exit 0）。exit 2 = 没收到点击，exit 1 = 环境不是 bundle。

呈现层三个已取证的坑：同 identifier 重投被 UNC 当静默更新（故每次投递唯一标识）；专注/勿扰吞默认级通知（故 low_quota 设 timeSensitive）；覆盖安装版后授权身份漂移需 `lsregister -f` + 重拨开关。探针本身必须 `open -n -W` 启动并 `finishLaunching()`；PyObjC block 不接受 builtin method（如 `list.append`），bound method 可以。

## README 截图的再生成

`docs/images/` 里的五张图来自离线预览，数值是假数据。重新生成后按下面的对应关系复制：

| `docs/images/` | 来源 |
| --- | --- |
| `card-ark.png` | `artifacts/macos-light/card-agent.png` |
| `card-ark-dark.png` | `artifacts/macos-dark/card-agent.png` |
| `details-ark.png` | `artifacts/macos-light/details-agent.png` |
| `history-ark.png` | `artifacts/macos-light/history-agent.png` |
| `settings-claude-code.png` | `artifacts/macos-light/settings-claude.png` |

```sh
.venv/bin/python -m tests.macos_preview --smoke-test --appearance light --artifacts artifacts/macos-light
.venv/bin/python -m tests.macos_preview --smoke-test --appearance dark --artifacts artifacts/macos-dark
cp artifacts/macos-light/card-agent.png       docs/images/card-ark.png
cp artifacts/macos-dark/card-agent.png        docs/images/card-ark-dark.png
cp artifacts/macos-light/details-agent.png    docs/images/details-ark.png
cp artifacts/macos-light/history-agent.png    docs/images/history-ark.png
cp artifacts/macos-light/settings-claude.png  docs/images/settings-claude-code.png
```

改界面文案或状态配色后记得同步更新，README 里的图注承诺了「离线预览渲染、假数据」。

## Windows：依赖与测试

```bat
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest
.venv\Scripts\python.exe -m compileall src
```

普通测试完全离线，实时测试默认跳过。覆盖内容包括：

- 火山签名 V4 的 canonical query、固定签名头顺序、scope 和确定性签名；阿里云 ACS3-HMAC-SHA256 签名。
- Agent / Coding Plan 与百炼 Token Plan / Coding Plan 的响应解析、重置时间、零配额回退和错误分类。
- 鉴权/网络错误不错误回退，HTTP 200 内嵌 OpenAPI 错误不会被当作成功。
- 配置与缓存恢复、Secret 不进入 JSON、损坏或版本不匹配的 JSON 回退安全默认值。
- 托盘摘要与三窗口菜单格式、原生 tooltip 长度上限，桌面卡片偏好恢复和损坏配置回退。
- 后台刷新单 flight、手动刷新合并、旧设置结果丢弃、断网保留快照、切换服务商清缓存。
- Claude Code 写入：键合并范围、备份及**备份文件自身**的 `0600` 权限、历史全局可读备份的收紧、JSONC 读取、损坏文件拒绝写入、幂等重放、推理 Key 不进入确认文本；Region 与服务商地域白名单、Base URL 拒绝含账号密码（`user:pass@host`）的地址；可选的 `CLAUDE_CODE_AUTO_MODE_MODEL`（不选完全不碰、选择才写、重型分类模型的超时警告文案）与可选的 `CLAUDE_CODE_SUBAGENT_MODEL`（不选沿用 tier 规则：已有值保留、为空回填主模型；选择则覆盖写入并退出回填）、偏好文件旧格式向后兼容。
- 在线模型清单：compatible-mode 地址推导（保留 region/代理主机）、图像/视频/语音/决策模型过滤、恶意模型 ID 形状拒绝、去重保序、非 200/断网/坏 JSON/空列表回退内置清单、合并保留内置标签与轻量标记并追加新模型、缓存按服务商隔离与损坏回退、新模型进下拉框而非自定义框；macOS smoke 以注入桩驱动「拉取→主线程排空→原地刷新下拉框」全链路并验证选中保留与下架模型降级。

## Windows：离线界面预览与交互检查

以下命令使用假数据覆盖 Agent Plan、Coding Plan、低余额、刷新中、过期、未配置和错误七种场景，不读取真实凭据、不访问云端。浅色与深色主题都会以 100%、150%、200% DPI 检查收起/展开弹窗、卡片文字边界与设置窗口滚动布局：

```bat
.venv\Scripts\python.exe tests\manual_gui\gui_preview.py
```

- `tests\manual_gui\gui_material_smoke.py`：独立假数据窗口里验证点击、拖动、置顶、悬停、隐藏恢复、无额外阴影窗口、字段内联校验、设置保存、主题保存与取消回滚、系统主题变化及主题切换不触发查询，不操作正在运行的监控实例。
- `tests\manual_gui\gui_material_preview.py`：额外生成浅色、深色条纹背景下的材质对照图（`artifacts\material-*.png`）。背景模糊与内部柔和阴影以屏幕截图为准，PrintWindow 窗口截图不含完整合成效果。
- `tests\manual_gui\gui_resize_smoke.py`：三档 DPI 下的最小尺寸、边缘缩放、刷新与主题切换保留尺寸、重启恢复。
- `tests\manual_gui\gui_chrome_smoke.py`：完整原生窗口边界、八方向缩放命中、最大化工作区、最小化恢复、关闭回滚与正常尺寸保留；完整窗口截图在 `artifacts\chrome-*-full.png`。
- `tests\manual_gui\gui_shell_smoke.py`：完整的托盘与桌面卡片原生交互检查，使用独立假数据外壳，先关闭其他监控实例再运行。它会实际操作托盘悬停/右键、卡片悬停/单击/拖动/置顶/隐藏与恢复，并通过托盘退出和重启验证偏好持久化及屏外位置校正。所有数据在临时目录，凭据后端禁用，不访问云端；截图在 `artifacts\native-*.png`。**运行期间不要移动鼠标或操作键盘。**
- `tests\manual_gui\gui_smoke.py`：兼容入口，同样运行隔离交互检查，不需要预先启动应用。
- `tests\manual_gui\gui_settings_provider_smoke.py`：设置窗服务商切换全链路——双 provider 的 keyring 预置、切换后 region 回退与告警值保留、AK/SK 按 provider 隔离不串号、保存后监控收到正确 provider、旧 provider 凭据不变；不访问云端、不起托盘。
- `tests\manual_gui\gui_history_smoke.py`：用量历史窗口与 macOS 同源规则——每个存在的窗口一张图、重置断点不连线、24 小时/7/30/90 天范围切换、悬停提示走共享纯函数、「数据列表」披露表（无绝对值时隐藏该列）、空/薄数据文案、主题重绘与窗口生命周期；全部使用临时目录假数据。
- `tests\manual_gui\gui_claude_smoke.py`：Claude Code 接入——所有写入经 `claude_paths_override` 落临时目录，**绝不触碰真实 `~/.claude`**；模型清单拉取与确认框均为注入桩。覆盖带备份的校验写入与 onboarding 合并、推理 Key 不回显、取消/校验失败零写入、按 provider 的草稿记忆、后台清单更新、shutdown 清空内存 Key 草稿。

GUI smoke 依赖 Tk 事件循环，曾观察到偶发的 Tk GIL 致命错误（与改动无关的环境抖动）；改动 Windows 壳后每个相关 smoke 至少连跑两遍，单跑一次通过不能作为绿灯依据。

截图保存在 `artifacts\theme-*.png`，其中 `theme-light-popup.png`、`theme-dark-popup.png`、`theme-light-widget.png`、`theme-dark-widget.png`、`theme-light-settings.png`、`theme-dark-settings.png` 是两套主题的代表截图（另按 DPI 与场景输出 `theme-popup-<mode>-<scale>-<scenario>.png`）。需要重新生成多尺寸应用图标 `assets\app.ico` 和 README 使用的 `assets\app.png` 时，运行 `.venv\Scripts\python.exe scripts\generate_app_icon.py`，再重新执行快捷方式脚本。

## Windows：打包便携版

构建依赖固定在 `requirements-windows-build.txt`（等价于可选依赖组 `.[windows-build]` 加上版本钉死），在 Windows 10/11 + Python 3.13 的 venv 里执行：

```bat
.venv\Scripts\python.exe -m pip install -r requirements-windows-build.txt
.venv\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e .
.venv\Scripts\python.exe scripts\build_windows.py
```

脚本一条龙完成，任一步失败即中止：

1. 清理旧的 `build\` 与 `dist\TokenPlanMonitor`（Defender 扫描新 exe 时会短暂占用文件，删除带 6 次线性退避重试）。
2. PyInstaller **onedir** 打包：`--windowed --name TokenPlanMonitor --icon assets/app.ico --add-data "assets;assets"`，hidden imports 显式带上 `pystray._win32` 与 `keyring.backends.Windows`。入口是包外的 `scripts/app_launcher.py`——直接把包内 `__main__.py` 当脚本会被 PyInstaller 当成顶层脚本，相对导入失败。
3. 校验 `TokenPlanMonitor.exe` 与 `_internal\assets\app.ico` 存在，把 `THIRD_PARTY_NOTICES.md` 与 `licenses\` 复制进产物目录。
4. 运行 `TokenPlanMonitor.exe --self-check`：windowed bootloader 没有 stdout，自检把结果写到 exe 旁的 `self-check-result.txt`。检查项包括 frozen 平台、全部关键导入（含 pystray / keyring 的 Windows 后端）、keyring 实际后端是 `WinVaultKeyring`、便携 data/logs 路径、打包图标与 CA 证书可解析、配置与历史 JSON 往返、凭据管理器真实 set/get/delete 往返（用完即删）。
5. 托盘存活探针：实际启动 exe，轮询 12 秒确认进程稳定、`logs\app.log` 生成且无 Traceback，然后 `taskkill /PID /T /F` 收尾。
6. 清掉探针产生的 data/logs，暂存 `dist\TokenPlanMonitor-<版本>-win64\` 并压缩为同名 zip，生成 `.sha256`（LF 行尾、basename 文件名，保证 `sha256sum -c` 直接可用），再回读压缩包复核摘要。

产物是便携布局：`TokenPlanMonitor.exe` + `_internal\`（运行时、DLL、tcl/tk、只读资源）+ 声明文件；运行期数据只写 exe 旁的 `data\`、`logs\`。版本号从 `token_plan_monitor.__version__` 推导，脚本里不硬编码。选 onedir 而非 onefile 是有意的：pystray / keyring 后端加载更稳、没有每次启动的解压临时目录、杀软误报面更小。

发布资产校验：

```bat
certutil -hashfile TokenPlanMonitor-<版本>-win64.zip SHA256
sha256sum -c TokenPlanMonitor-<版本>-win64.zip.sha256
```

exe 未购买代码签名证书，首次运行的 SmartScreen 拦截是预期行为；面向使用者的安装与校验说明在 README 的 Windows 安装节。

## CI 发布（打 tag 触发）

推送 `v*` tag 会触发 `.github/workflows/release.yml`：gate 作业（ruff + mypy + compileall + 架构守卫与构建不变式测试）通过后，Windows / macOS 两个 runner 分别跑 `scripts/build_windows.py` 与 `scripts/build_macos.py`；verify 作业复核 `.sha256`、解包运行 `TokenPlanMonitor.exe --self-check` 并断言 `SELF-CHECK OK`（macOS 侧挂载 DMG 校验 ad-hoc 签名、`.app` 结构与冻结 `agent-hook` 探针），最后 release 作业先断言 **tag 名与 `token_plan_monitor.__version__` 一致**（防止版本号忘 bump 产出错标 artifact），再发布 GitHub Release 并附全部 zip/dmg 与校验文件。手动重跑可用 `workflow_dispatch`（只构建和校验，不发布 Release）。

## 显式实时验证

先通过应用设置保存真实 AK/SK，再在本机执行。实时查询默认永远跳过，必须显式启用。

macOS：

```sh
TOKEN_PLAN_MONITOR_LIVE=1 .venv/bin/python -m pytest -m live -s
```

Windows：

```bat
set TOKEN_PLAN_MONITOR_LIVE=1
.venv\Scripts\python.exe -m pytest -m live -s
set TOKEN_PLAN_MONITOR_LIVE=
```

实时测试只打印套餐名称和脱敏百分比，不打印 AK/SK、Authorization 或原始响应。单元测试里的固定签名只能防止实现回归，不能证明云端一定接受签名，因此首次使用必须与火山控制台或百炼控制台的数值交叉核对。

## 验收记录

每轮改动的验证结果与尚需实机复核的场景应在内部验收记录中留痕，该记录不随公开仓库分发。macOS 14 最低版本声明和二进制检查不能替代 macOS 14 实机运行测试。

发布前请确认 Release 资产自洽：GitHub 上当前 `TokenPlanMonitor-<版本>-arm64.dmg` 与 `TokenPlanMonitor-<版本>-win64.zip` 的实际摘要，分别与同目录 `.sha256` 文件内容一致，否则使用者按 README 校验必然失败。macOS 本地构建会一起更新并校验 DMG 和摘要文件。Windows 资产发布后应重新下载 zip 与 `.sha256` 到空目录跑一次 `sha256sum -c`，走一遍使用者的真实路径。

镜像文件名现在由 `token_plan_monitor.__version__` 推导（`scripts/build_macos.py` 与 `scripts/build_windows.py` 同源），`pyproject.toml`、`CFBundleShortVersionString` 与 Windows 构建期生成的 `build/TokenPlanMonitor.manifest` / `file_version_info.txt` 亦从此派生；发新版本请按以下清单同步更新（不要在构建脚本里硬写文件名）：

1. `src/token_plan_monitor/__init__.py`：更新 `__version__`（唯一真源）。
2. `setup_macos.py`：递增 `CFBundleVersion` 构建号。
3. `assets/TokenPlanMonitor.manifest`：同步 `assemblyIdentity` 的 `version="X.Y.Z.0"`（`tests/test_wave6_build.py` 强制校验一致）。
4. `site/src/data/release.json`：更新 `latestTag`、`verifiedAt` 及对应平台的 `tag` / `version` / `assetName` / `download` / `checksum` / `sha256`（由 `cd site && npm run verify:manifest` 校验）。
5. `README.md` 与 `README.en.md`：同步顶部下载表与安装章节的版本链接。
