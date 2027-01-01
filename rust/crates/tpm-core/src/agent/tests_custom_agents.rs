use std::collections::BTreeMap;

use serde_json::json;

use super::custom_reconcile::{reconcile_custom_agents_csv, reconcile_incoming_custom_agents};
use super::CustomAgentSpec;

#[test]
fn reconcile_custom_agents_preserves_slug_label_and_extra() {
    let existing = vec![CustomAgentSpec {
        agent_id: "custom:aider".to_string(),
        label: "Aider Pro".to_string(),
        pattern: "aider".to_string(),
        extra: BTreeMap::from([("note".to_string(), json!("keep-me"))]),
    }];

    // CSV reconcile preserves existing custom:aider, label, and extra; new token gets custom:<slug>.
    let csv_out = reconcile_custom_agents_csv(&existing, "aider, mybot");
    assert_eq!(csv_out.len(), 2);
    assert_eq!(csv_out[0].agent_id, "custom:aider");
    assert_eq!(csv_out[0].label, "Aider Pro");
    assert_eq!(csv_out[0].extra.get("note"), Some(&json!("keep-me")));
    assert_eq!(csv_out[1].agent_id, "custom:mybot");

    // Positional incoming IDs (custom_0, custom_1) are normalized to preserved/minted custom:<slug>.
    let incoming = vec![
        CustomAgentSpec {
            agent_id: "custom_0".to_string(),
            label: "aider".to_string(),
            pattern: "aider".to_string(),
            extra: BTreeMap::new(),
        },
        CustomAgentSpec {
            agent_id: "custom_1".to_string(),
            label: "NewBot".to_string(),
            pattern: "newbot".to_string(),
            extra: BTreeMap::new(),
        },
    ];
    let out = reconcile_incoming_custom_agents(&existing, incoming);
    assert_eq!(out.len(), 2);
    assert_eq!(out[0].agent_id, "custom:aider");
    assert_eq!(out[0].label, "Aider Pro");
    assert_eq!(out[0].extra.get("note"), Some(&json!("keep-me")));
    assert_eq!(out[1].agent_id, "custom:newbot");
    assert_eq!(out[1].label, "NewBot");
}
