#![forbid(unsafe_code)]

//! macOS `.app/Contents/Info.plist` version reader delegating XML extraction
//! to the OS-agnostic, unit-tested `crate::agent::version_cmp::parse_info_plist_xml`.

use std::path::Path;

use crate::agent::version_cmp::{parse_info_plist_xml, BundlePlistVersion};
use crate::atomic_io::{is_unsafe_path, read_file_bounded};

const MAX_INFO_PLIST_BYTES: u64 = 256 * 1024;

/// Read `<app_bundle>/Contents/Info.plist` safely and extract version metadata.
pub fn read_app_bundle_version(app_bundle: &Path) -> Option<BundlePlistVersion> {
    if is_unsafe_path(app_bundle) {
        return None;
    }
    let plist_path = app_bundle.join("Contents").join("Info.plist");
    if !plist_path.is_file() || is_unsafe_path(&plist_path) {
        return None;
    }
    let raw = read_file_bounded(&plist_path, MAX_INFO_PLIST_BYTES).ok()?;
    let text = std::str::from_utf8(&raw).ok()?;
    let parsed = parse_info_plist_xml(text);
    if parsed.short_version.is_none()
        && parsed.bundle_version.is_none()
        && parsed.bundle_id.is_none()
    {
        None
    } else {
        Some(parsed)
    }
}
