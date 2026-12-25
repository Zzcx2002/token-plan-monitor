//! Native Win32 modal confirmation dialog (`MessageBoxW`, lazily loaded — zero static imports)
//! plus pure spec builders for all 7 exact titles/bodies in `win32_ui_parity_spec.md` §4.4 F.

use std::sync::OnceLock;

use super::dynload::{load_lib, load_sym, Hwnd};
use super::to_wide_nul;

const MB_OKCANCEL: u32 = 0x0000_0001;
const MB_ICONWARNING: u32 = 0x0000_0030;
const MB_ICONQUESTION: u32 = 0x0000_0020;
const MB_DEFBUTTON2: u32 = 0x0000_0100;
const MB_SETFOREGROUND: u32 = 0x0001_0000;
const IDOK: i32 = 1;

type MessageBoxWFn = unsafe extern "system" fn(Hwnd, *const u16, *const u16, u32) -> i32;

static MESSAGE_BOX_W: OnceLock<Option<MessageBoxWFn>> = OnceLock::new();

fn message_box_w() -> Option<MessageBoxWFn> {
    *MESSAGE_BOX_W.get_or_init(|| {
        let m = load_lib("user32.dll")?;
        // SAFETY: Exact Win32 `MessageBoxW` export signature.
        unsafe { load_sym::<MessageBoxWFn>(m, b"MessageBoxW\0") }
    })
}

/// Pure confirmation dialog specification matching `win32_ui_parity_spec.md` §4.4 F.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConfirmDialogSpec {
    pub title: String,
    pub body: String,
    pub warning: bool,
}

/// Show a native Win32 modal confirmation dialog (`OK` / `Cancel`). Returns `true` if accepted.
pub fn confirm_modal(owner: Hwnd, spec: &ConfirmDialogSpec) -> bool {
    if super::window::no_activate_test_mode() || cfg!(test) {
        return false;
    }
    let Some(msg_box) = message_box_w() else {
        return false;
    };
    let title_w = to_wide_nul(&spec.title);
    let body_w = to_wide_nul(&spec.body);
    let icon = if spec.warning {
        MB_ICONWARNING
    } else {
        MB_ICONQUESTION
    };
    let flags = MB_OKCANCEL | icon | MB_DEFBUTTON2 | MB_SETFOREGROUND;
    // SAFETY: `owner` is valid or null; `body_w` and `title_w` are NUL-terminated UTF-16.
    unsafe { msg_box(owner, body_w.as_ptr(), title_w.as_ptr(), flags) == IDOK }
}

/// #1 — Write Claude Code configuration (`settings.json`).
#[inline(never)]
pub fn spec_confirm_claude_write(config_path: &str, changes: &[String]) -> ConfirmDialogSpec {
    let mut body = crate::render::layout_kit::concat2("目标文件：", config_path);
    for c in changes {
        body.push('\n');
        body.push_str(c);
    }
    ConfirmDialogSpec {
        title: "写入 Claude Code 配置？".to_string(),
        body,
        warning: false,
    }
}

/// #2 — Write Codex configuration (`config.toml`).
#[cfg(test)]
#[inline(never)]
pub fn spec_confirm_codex_write(
    config_path: &str,
    reuse_note: Option<&str>,
    changes: &[String],
) -> ConfirmDialogSpec {
    let mut body = crate::render::layout_kit::concat2("目标文件：", config_path);
    if let Some(note) = reuse_note.filter(|s| !s.trim().is_empty()) {
        body.push('\n');
        body.push_str(note);
    }
    for c in changes {
        body.push('\n');
        body.push_str(c);
    }
    ConfirmDialogSpec {
        title: "写入 Codex 配置？".to_string(),
        body,
        warning: false,
    }
}

/// #3 — Restore Codex OpenAI default (`config.toml`).
#[cfg(test)]
#[inline(never)]
pub fn spec_confirm_codex_restore(config_path: &str) -> ConfirmDialogSpec {
    ConfirmDialogSpec {
        title: "恢复 Codex OpenAI 默认？".to_string(),
        body: crate::render::layout_kit::concat3(
            "目标文件：",
            config_path,
            "\n移除顶层 model_provider = ...\n保留所有 [model_providers.*]、notify 与 ~/.codex/auth.json",
        ),
        warning: true,
    }
}

/// #4 — Write Hermes / OpenClaw configuration.
#[cfg(test)]
#[inline(never)]
pub fn spec_confirm_hookup_write(
    display_name: &str,
    config_path: &str,
    non_official_https: bool,
    changes: &[String],
) -> ConfirmDialogSpec {
    let mut body = crate::render::layout_kit::concat2("目标文件：", config_path);
    if non_official_https {
        body.push_str("\n注意：当前 Base URL 为非官方 HTTPS 域名，请确认地址可信后再写入！");
    }
    for c in changes {
        body.push('\n');
        body.push_str(c);
    }
    ConfirmDialogSpec {
        title: crate::render::layout_kit::concat3("写入 ", display_name, " 配置？"),
        body,
        warning: non_official_https,
    }
}

/// #5 — Restore Hermes / OpenClaw default.
#[cfg(test)]
#[inline(never)]
pub fn spec_confirm_hookup_restore(display_name: &str, config_path: &str) -> ConfirmDialogSpec {
    ConfirmDialogSpec {
        title: crate::render::layout_kit::concat3("恢复 ", display_name, " 默认？"),
        body: crate::render::layout_kit::concat3(
            "目标文件：",
            config_path,
            "\n仅移除 Token Plan Monitor 写入的 tpm-* 托管配置，保留其他用户设置与 OAuth 凭据。",
        ),
        warning: true,
    }
}

/// #6 — Fetch online model catalog from a third-party / custom origin.
#[inline(never)]
pub fn spec_confirm_fetch_models(cli_id: &str, provider: &str, origin: &str) -> ConfirmDialogSpec {
    if cli_id == "claude" {
        let mut body =
            crate::render::layout_kit::concat3("获取在线模型会将", provider, "的推理 Key 发送至 ");
        body.push_str(origin);
        body.push('。');
        ConfirmDialogSpec {
            title: "向自定义地址发送推理 Key？".to_string(),
            body,
            warning: true,
        }
    } else {
        ConfirmDialogSpec {
            title: "向第三方接口获取模型？".to_string(),
            body: crate::render::layout_kit::concat3(
                "获取在线模型将携带 API Key 访问 ",
                origin,
                " 获取可用模型列表。",
            ),
            warning: true,
        }
    }
}

/// Confirmation dialog for deleting a plan account and clearing its vault credentials.
#[inline(never)]
pub fn spec_confirm_delete_plan_account(provider: &str, label: &str) -> ConfirmDialogSpec {
    let display = if label.trim().is_empty() {
        provider
    } else {
        label
    };
    let mut body = crate::render::layout_kit::concat3("确定要移除账号「", display, "」（");
    body.push_str(provider);
    body.push_str("）并清理其在 Windows 凭据管理器中的凭据吗？");
    ConfirmDialogSpec {
        title: "删除套餐账号？".to_string(),
        body,
        warning: true,
    }
}

/// #7 — Install Claude Code Hook (reuses Claude write confirmation contract).
pub fn spec_confirm_claude_hook_install(
    settings_path: &str,
    hook_commands: &[String],
) -> ConfirmDialogSpec {
    spec_confirm_claude_write(settings_path, hook_commands)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn all_seven_confirm_dialogs_match_frozen_spec() {
        let d1 = spec_confirm_claude_write(
            "C:\\cfg\\settings.json",
            &["ANTHROPIC_BASE_URL=...".to_string()],
        );
        assert_eq!(d1.title, "写入 Claude Code 配置？");
        assert!(d1.body.contains("settings.json"));

        let d2 = spec_confirm_codex_write(
            "C:\\codex\\config.toml",
            Some("复用监控 Key"),
            &["model=gpt-5".to_string()],
        );
        assert_eq!(d2.title, "写入 Codex 配置？");
        assert!(d2.body.starts_with("目标文件：C:\\codex\\config.toml"));

        let d3 = spec_confirm_codex_restore("C:\\codex\\config.toml");
        assert_eq!(d3.title, "恢复 Codex OpenAI 默认？");
        assert!(d3.body.contains("移除顶层 model_provider = ..."));
        assert!(d3
            .body
            .contains("保留所有 [model_providers.*]、notify 与 ~/.codex/auth.json"));

        let d4 = spec_confirm_hookup_write(
            "Hermes",
            "C:\\h\\config.yaml",
            true,
            &["base_url=...".to_string()],
        );
        assert_eq!(d4.title, "写入 Hermes 配置？");
        assert!(d4.warning);
        assert!(d4.body.contains("非官方 HTTPS 域名"));

        let d5 = spec_confirm_hookup_restore("OpenClaw", "C:\\oc\\config.json");
        assert_eq!(d5.title, "恢复 OpenClaw 默认？");
        assert!(d5.body.contains("tpm-*"));
        assert!(d5.body.contains("OAuth"));

        let d6a = spec_confirm_fetch_models("claude", "MiMo", "https://custom.example");
        assert_eq!(d6a.title, "向自定义地址发送推理 Key？");
        assert!(d6a.body.contains("MiMo") && d6a.body.contains("https://custom.example"));

        let d6b = spec_confirm_fetch_models("codex", "Custom", "https://third.example");
        assert_eq!(d6b.title, "向第三方接口获取模型？");
        assert!(d6b.body.contains("https://third.example"));

        let d7 = spec_confirm_claude_hook_install(
            "C:\\cfg\\settings.json",
            &["hook: agent-hook".to_string()],
        );
        assert_eq!(d7.title, "写入 Claude Code 配置？");
        assert!(d7.body.contains("agent-hook"));
    }
}
