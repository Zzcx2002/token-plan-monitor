#![forbid(unsafe_code)]

use serde_json::{Map, Value};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ParsedHookEvent {
    pub phase: String,
    pub detail: String,
    pub session_id: String,
    pub is_subagent: bool,
    pub parent_session_id: Option<String>,
    pub subagent_id: Option<String>,
    pub subagent_type: String,
    pub session_id_missing: bool,
}

fn parse_hook_json_object(raw_stdin: &str) -> (Map<String, Value>, bool) {
    let trimmed = raw_stdin.trim();
    if trimmed.is_empty() {
        return (Map::new(), false);
    }
    match serde_json::from_str::<Value>(trimmed) {
        Ok(Value::Object(map)) => (map, false),
        Ok(_) => (Map::new(), false),
        Err(_) => (Map::new(), true),
    }
}

pub fn parse_claude_hook(raw_stdin: &str, event_override: Option<&str>) -> ParsedHookEvent {
    let (obj, had_parse_error) = parse_hook_json_object(raw_stdin);
    let event = first_str(&[
        event_override,
        obj.get("hook_event_name").and_then(Value::as_str),
    ]);
    let tool_name = sanitize_detail(
        obj.get("tool_name").and_then(Value::as_str).unwrap_or(""),
        28,
    );
    let clean_sid = sanitize_id(
        obj.get("session_id").and_then(Value::as_str).unwrap_or(""),
        64,
    );
    let session_id_missing = had_parse_error && clean_sid.is_empty();
    let session_id = if clean_sid.is_empty() {
        "default".to_string()
    } else {
        clean_sid
    };
    let sub_id = sanitize_id(
        obj.get("agent_id").and_then(Value::as_str).unwrap_or(""),
        64,
    );
    let sub_type = sanitize_detail(
        obj.get("agent_type").and_then(Value::as_str).unwrap_or(""),
        28,
    );

    if matches!(event.as_str(), "SubagentStart" | "SubagentStop") {
        let fallback_sub = if !sub_id.is_empty() {
            sub_id
        } else {
            let alt = first_str(&[
                obj.get("subagent_id").and_then(Value::as_str),
                obj.get("tool_use_id").and_then(Value::as_str),
                obj.get("agent_type").and_then(Value::as_str),
            ]);
            let clean = sanitize_id(&alt, 64);
            if clean.is_empty() {
                "subagent".to_string()
            } else {
                clean
            }
        };
        let (phase, detail) = if event == "SubagentStart" {
            let d = if sub_type.is_empty() {
                "子代理启动".to_string()
            } else {
                format!("启动 {sub_type}")
            };
            ("running".to_string(), d)
        } else {
            ("completed".to_string(), "子代理已完成".to_string())
        };
        return ParsedHookEvent {
            phase,
            detail,
            parent_session_id: Some(session_id.clone()),
            session_id,
            is_subagent: true,
            subagent_id: Some(fallback_sub),
            subagent_type: sub_type,
            session_id_missing,
        };
    }

    let (phase, detail) = match event.as_str() {
        "UserPromptSubmit" => ("running", "思考中".to_string()),
        "PreToolUse" => (
            "running",
            if tool_name.is_empty() {
                "执行工具".to_string()
            } else {
                format!("执行 {tool_name}")
            },
        ),
        "PostToolUse" | "PostToolUseFailure" => (
            "running",
            if tool_name.is_empty() {
                "处理结果".to_string()
            } else {
                format!("处理 {tool_name} 结果")
            },
        ),
        "PermissionRequest" => (
            "waiting_approval",
            if tool_name.is_empty() {
                "等待审批".to_string()
            } else {
                format!("等待审批 · {tool_name}")
            },
        ),
        "Notification" => {
            let notif = obj
                .get("notification_type")
                .and_then(Value::as_str)
                .map(str::trim)
                .unwrap_or("");
            match notif {
                "permission_prompt" => ("waiting_approval", "等待审批".to_string()),
                "idle_prompt" => ("idle", "等待中".to_string()),
                _ => ("running", "运行中".to_string()),
            }
        }
        "Stop" | "TaskCompleted" => ("completed", "任务已完成".to_string()),
        "SessionEnd" => ("remove", String::new()),
        _ => (
            "running",
            if tool_name.is_empty() {
                "运行中".to_string()
            } else {
                format!("执行 {tool_name}")
            },
        ),
    };

    let is_sub = !sub_id.is_empty();
    ParsedHookEvent {
        phase: phase.to_string(),
        detail,
        parent_session_id: if is_sub {
            Some(session_id.clone())
        } else {
            None
        },
        session_id,
        is_subagent: is_sub,
        subagent_id: if is_sub { Some(sub_id) } else { None },
        subagent_type: sub_type,
        session_id_missing,
    }
}

pub fn parse_antigravity_hook(raw_stdin: &str, event_override: Option<&str>) -> ParsedHookEvent {
    let (obj, had_parse_error) = parse_hook_json_object(raw_stdin);
    let event = first_str(&[
        event_override,
        obj.get("hookEventName").and_then(Value::as_str),
        obj.get("hook_event_name").and_then(Value::as_str),
    ]);
    let raw_sid = first_str(&[
        obj.get("conversationId").and_then(Value::as_str),
        obj.get("session_id").and_then(Value::as_str),
        obj.get("sessionId").and_then(Value::as_str),
    ]);
    let clean_sid = sanitize_id(&raw_sid, 64);
    let session_id_missing = had_parse_error && clean_sid.is_empty();
    let session_id = if clean_sid.is_empty() {
        "default".to_string()
    } else {
        clean_sid
    };
    let raw_tool = obj
        .get("toolCall")
        .and_then(Value::as_object)
        .and_then(|m| m.get("name"))
        .and_then(Value::as_str)
        .or_else(|| obj.get("tool_name").and_then(Value::as_str))
        .or_else(|| obj.get("toolName").and_then(Value::as_str))
        .unwrap_or("");
    let tool_name = sanitize_detail(raw_tool, 28);

    let (phase, detail) = match event.as_str() {
        "PreInvocation" | "PostInvocation" | "PostToolUse" => ("running", "思考中".to_string()),
        "PreToolUse" => (
            "running",
            if tool_name.is_empty() {
                "执行工具".to_string()
            } else {
                format!("执行 {tool_name}")
            },
        ),
        "Stop" => ("completed", "回合已完成".to_string()),
        _ => (
            "running",
            if tool_name.is_empty() {
                "运行中".to_string()
            } else {
                format!("执行 {tool_name}")
            },
        ),
    };

    let raw_parent = first_str(&[
        obj.get("parentConversationId").and_then(Value::as_str),
        obj.get("parent_conversation_id").and_then(Value::as_str),
        obj.get("parentSessionId").and_then(Value::as_str),
        obj.get("parent_session_id").and_then(Value::as_str),
    ]);
    let parent_sid = {
        let s = sanitize_id(&raw_parent, 64);
        if s.is_empty() {
            None
        } else {
            Some(s)
        }
    };
    let explicit_sub = obj.get("isSubagent").and_then(Value::as_bool) == Some(true)
        || obj.get("is_subagent").and_then(Value::as_bool) == Some(true);
    let is_sub = parent_sid.is_some() || explicit_sub;
    let sub_type = sanitize_detail(
        &first_str(&[
            obj.get("subagentType").and_then(Value::as_str),
            obj.get("subagent_type").and_then(Value::as_str),
            obj.get("role").and_then(Value::as_str),
        ]),
        28,
    );
    let sub_id = if is_sub {
        let raw_sub = first_str(&[
            obj.get("subagentId").and_then(Value::as_str),
            obj.get("subagent_id").and_then(Value::as_str),
        ]);
        let s = sanitize_id(&raw_sub, 64);
        Some(if s.is_empty() { session_id.clone() } else { s })
    } else {
        None
    };

    ParsedHookEvent {
        phase: phase.to_string(),
        detail,
        session_id,
        is_subagent: is_sub,
        parent_session_id: parent_sid,
        subagent_id: sub_id,
        subagent_type: sub_type,
        session_id_missing,
    }
}

pub fn parse_codex_hook(raw_arg: &str, event_override: Option<&str>) -> ParsedHookEvent {
    let (obj, had_parse_error) = parse_hook_json_object(raw_arg);
    let event = first_str(&[event_override, obj.get("type").and_then(Value::as_str)]);
    let raw_sid = first_str(&[
        obj.get("thread-id").and_then(Value::as_str),
        obj.get("session_id").and_then(Value::as_str),
    ]);
    let clean_sid = sanitize_id(&raw_sid, 64);
    let session_id = if clean_sid.is_empty() {
        "codex".to_string()
    } else {
        clean_sid
    };
    let (phase, detail) = if event == "agent-turn-complete" {
        ("completed", "回合已完成")
    } else {
        ("running", "运行中")
    };
    ParsedHookEvent {
        phase: phase.to_string(),
        detail: detail.to_string(),
        session_id,
        is_subagent: false,
        parent_session_id: None,
        subagent_id: None,
        subagent_type: String::new(),
        session_id_missing: had_parse_error && raw_sid.is_empty(),
    }
}

/// Parse Qwen Code hook events (`PreToolUse`, `PostToolUse`, `UserPromptSubmit`, `PermissionRequest`, `SessionStart`, `Stop`).
pub fn parse_qwen_hook(raw_stdin: &str, event_override: Option<&str>) -> ParsedHookEvent {
    parse_claude_hook(raw_stdin, event_override)
}

/// Parse Gemini CLI hook events (`BeforeModel`, `AfterModel`, `BeforeTool`, `AfterTool`, `AfterAgent`, `Notification`).
/// Callers invoking `run_hook_cli` MUST always emit valid JSON (`{}\n`) to stdout.
pub fn parse_gemini_hook(raw_stdin: &str, event_override: Option<&str>) -> ParsedHookEvent {
    let (obj, had_parse_error) = parse_hook_json_object(raw_stdin);
    let event = first_str(&[
        event_override,
        obj.get("hook_event_name").and_then(Value::as_str),
        obj.get("hookEventName").and_then(Value::as_str),
    ]);
    let raw_sid = first_str(&[
        obj.get("session_id").and_then(Value::as_str),
        obj.get("sessionId").and_then(Value::as_str),
    ]);
    let clean_sid = sanitize_id(&raw_sid, 64);
    let session_id_missing = had_parse_error && clean_sid.is_empty();
    let session_id = if clean_sid.is_empty() {
        "gemini".to_string()
    } else {
        clean_sid
    };
    let tool_name = sanitize_detail(
        &first_str(&[
            obj.get("tool_name").and_then(Value::as_str),
            obj.get("toolName").and_then(Value::as_str),
        ]),
        28,
    );
    let (phase, detail) = match event.as_str() {
        "BeforeModel" | "AfterModel" | "AfterTool" => ("running", "思考中".to_string()),
        "BeforeTool" => (
            "running",
            if tool_name.is_empty() {
                "执行工具".to_string()
            } else {
                format!("执行 {tool_name}")
            },
        ),
        "Notification" | "PermissionRequest" => ("waiting_approval", "等待审批".to_string()),
        "AfterAgent" | "Stop" => ("completed", "回合已完成".to_string()),
        "SessionEnd" => ("remove", String::new()),
        _ => ("running", "运行中".to_string()),
    };
    ParsedHookEvent {
        phase: phase.to_string(),
        detail,
        session_id,
        is_subagent: false,
        parent_session_id: None,
        subagent_id: None,
        subagent_type: String::new(),
        session_id_missing,
    }
}

/// Parse GitHub Copilot CLI hook events (`userPromptSubmitted`, `preToolUse`, `postToolUse`, `sessionEnd`, permission prompts).
pub fn parse_copilot_hook(raw_stdin: &str, event_override: Option<&str>) -> ParsedHookEvent {
    let (obj, had_parse_error) = parse_hook_json_object(raw_stdin);
    let event = first_str(&[
        event_override,
        obj.get("hook_event_name").and_then(Value::as_str),
        obj.get("hookEventName").and_then(Value::as_str),
        obj.get("event").and_then(Value::as_str),
        obj.get("type").and_then(Value::as_str),
    ]);
    let raw_sid = first_str(&[
        obj.get("sessionId").and_then(Value::as_str),
        obj.get("session_id").and_then(Value::as_str),
    ]);
    let clean_sid = sanitize_id(&raw_sid, 64);
    let session_id_missing = had_parse_error && clean_sid.is_empty();
    let session_id = if clean_sid.is_empty() {
        "copilot".to_string()
    } else {
        clean_sid
    };
    let tool_name = sanitize_detail(
        &first_str(&[
            obj.get("toolName").and_then(Value::as_str),
            obj.get("tool_name").and_then(Value::as_str),
        ]),
        28,
    );
    let (phase, detail) = match event.as_str() {
        "preToolUse" | "PreToolUse" | "tool.execution_start" => (
            "running",
            if tool_name.is_empty() {
                "执行工具".to_string()
            } else {
                format!("执行 {tool_name}")
            },
        ),
        "postToolUse" | "PostToolUse" | "userPromptSubmitted" | "assistant.turn_start" => {
            ("running", "思考中".to_string())
        }
        "permissionRequest" | "PermissionRequest" | "permission_request" => {
            ("waiting_approval", "等待审批".to_string())
        }
        "sessionEnd" | "Stop" | "session.task_complete" | "session.shutdown" => {
            ("completed", "回合已完成".to_string())
        }
        _ => ("running", "运行中".to_string()),
    };
    ParsedHookEvent {
        phase: phase.to_string(),
        detail,
        session_id,
        is_subagent: false,
        parent_session_id: None,
        subagent_id: None,
        subagent_type: String::new(),
        session_id_missing,
    }
}

pub(crate) fn first_str(candidates: &[Option<&str>]) -> String {
    for c in candidates.iter().flatten() {
        let t = c.trim();
        if !t.is_empty() {
            return t.to_string();
        }
    }
    String::new()
}

pub(crate) fn sanitize_id(text: &str, max_len: usize) -> String {
    let replaced: String = text
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .collect();
    let collapsed = replaced.split_whitespace().collect::<Vec<_>>().join(" ");
    collapsed
        .chars()
        .take(max_len)
        .collect::<String>()
        .trim_end()
        .to_string()
}

pub(crate) fn sanitize_detail(text: &str, max_len: usize) -> String {
    let replaced: String = text
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .collect();
    let collapsed = replaced.split_whitespace().collect::<Vec<_>>().join(" ");
    let chars: Vec<char> = collapsed.chars().collect();
    if chars.len() > max_len {
        let head: String = chars[..max_len.saturating_sub(1).max(1)].iter().collect();
        format!("{}…", head.trim_end())
    } else {
        collapsed
    }
}
