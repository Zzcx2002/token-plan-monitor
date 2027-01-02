# 屏上中文术语对照表 / Glossary of On-Screen Chinese

[返回中文 README / Back to Chinese README](../README.md) · [Back to English README](../README.en.md)

应用内界面目前**仅提供中文**（英文界面为后续 `Planned`）。英文 README 与英文官网不会切换应用内语言。下表按用途对照 `v0.5.0` 双端原生应用中出现的中文标签与英文含义。

## 通用标签 / General Labels

| 屏上中文 (On screen) | English |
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
| 套餐 / 按量 / 偏好 / Agent 监控 | Plans / Metered / Preferences / Agent monitoring |

## `v0.5.0` 核心功能与平台载体术语 / v0.5.0 Feature & Carrier Labels

| 屏上中文 (On screen) | English |
| --- | --- |
| 概览 / Token 统计 | Overview / Token statistics |
| Bento 看板 / 经典单列 | Bento v2 dashboard / Classic single-column view |
| Agent 接入 | Agent hookup (9-CLI hookup: `claude`, `codex`, `hermes`, `openclaw`, `opencode`, `kimi_code`, `zcode`, `minimax_code`, `qwen_code`) |
| 鉴权预检 / 脱敏 Diff | Auth preflight probe / Redacted diff preview |
| 恢复 Claude 默认 / 恢复 OpenAI 默认 | Restore Claude default (3-way restore) / Restore OpenAI default |
| macOS 灵动岛 | macOS Dynamic Island (canonical term for the native macOS floating status panel / notch integration) |
| Windows 悬浮胶囊 | Windows Floating Pill (canonical term for the always-dark floating status capsule on Windows) |
| 远程 | Remote (indigo capsule for cross-host Orca dispatches read from local SQLite structural columns; zero SSH or network probes) |
| Bot | Bot (active/waiting parent Orca Bot badge; silent Bots remain hidden) |
| 检查更新（`11+3+7` 手动更新检查） | Manual update check (`11` VerifiedPublic + `3` Deferred + `7` LocalOnly; zero startup/idle requests) |
| Hermes / OpenClaw | Hermes / OpenClaw (built-in local Agent monitors and Hookup targets; Hermes reads `state.db` counts only and never touches `.env`) |
| dsh | dsh (plain JSON `session_projcache` local log source; `.zstd` deferred) |
| 输入 / 输出 / 缓存读 / 命中率 | Input / Output / Cache read / Hit rate (D-28 3-category Token view only; reasoning noted inline under Output) |
| 推理 | Reasoning (shown inline under Output in the 3-category Token view) |
| 缓存 | Cached (offline snapshot retained) |
| 重置待确认 | Reset pending (unconfirmed window rollover) |
| 已保存 / 清除密钥 | Saved / Clear key |
| 重新检测 | Re-check (e.g. after quitting ZCode before writing `provider_config.json`) |
| 异常 / 待审批 / 等待中 / 已完成 | Error / Awaiting approval / Waiting / Completed (`D-62` Scheme B 4-mode vector status icons) |
| E-Glass 图标 | `E-Glass` app icon (`D-64f`, Clear/Light and Deep/Dark dual-tone glass design) |
| 档位桶（Entry / Standard / Top） | Canonical plan tier buckets (`18` aliases mapped into `Entry`, `Standard`, `Top`) |

## 常见菜单短语 / Common Menu Phrases

| 屏上中文 (On screen) | English |
| --- | --- |
| 记录不足，持续使用后可预测 | Not enough samples yet to estimate; predictions appear after more use |
| 近期无消耗 | No recent consumption |
| 预计 / 约 | Estimated / Approximately |
| 仍要打开 / 仍要运行 | Open Anyway / Run anyway |
| 更多信息 | More info |
| 隐私与安全性 | Privacy & Security |
| 用量详情 | Usage details |
| 最近成功更新 | Last successful update |
| 开机自启 / 启动时运行 | Launch at login / Start on system startup (Windows: off by default, opt-in; macOS: Planned Login Item) |

更多使用说明见 [使用指南](user-guide.md)，凭据与卸载路径见 [数据位置与彻底卸载](data-and-uninstall.md)，CLI 配置写入见 [CLI 接入说明](cli-hookup.md)。
