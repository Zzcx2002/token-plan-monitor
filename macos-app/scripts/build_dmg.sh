#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.cargo/bin:$PATH"
export MACOSX_DEPLOYMENT_TARGET=14.0
export CARGO_INCREMENTAL=0

OUT_DIR="/tmp/tpm_m2_dmg"

while [ "$#" -gt 0 ]; do
  case "$1" in
    --out-dir)
      [ "$#" -ge 2 ] || { echo "Missing value for --out-dir" >&2; exit 1; }
      OUT_DIR="$2"
      shift 2
      ;;
    --out-dir=*)
      OUT_DIR="${1#*=}"
      shift
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MACOS_APP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$MACOS_APP_DIR/.." && pwd)"

APP_VERSION="$(python3 - "$REPO_ROOT/rust/Cargo.toml" <<'PYEOF'
import re
import sys
from pathlib import Path

cargo_path = Path(sys.argv[1])
if not cargo_path.is_file():
    raise SystemExit(f"Missing {cargo_path}")
in_section = False
version = None
for raw in cargo_path.read_text(encoding="utf-8").splitlines():
    line = raw.strip()
    m_sec = re.match(r"^\[([^\]]+)\]\s*(?:#.*)?$", line)
    if m_sec:
        in_section = m_sec.group(1).strip() == "workspace.package"
        continue
    if in_section:
        m_ver = re.match(r'^version\s*=\s*"([^"]+)"\s*(?:#.*)?$', line)
        if m_ver:
            version = m_ver.group(1).strip()
            break
if not version or not re.fullmatch(r"\d+\.\d+\.\d+", version):
    raise SystemExit(f"Invalid [workspace.package] version in {cargo_path}: {version!r}")
print(version)
PYEOF
)"

# Fail-closed output path validation (refuse /Applications, ~/Applications, and repo interior).
OUT_DIR="$(python3 - "$OUT_DIR" "$REPO_ROOT" "$HOME" <<'PYEOF'
import os
import sys
from pathlib import Path

raw_out, repo_root, home = sys.argv[1], sys.argv[2], sys.argv[3]
if not raw_out or not raw_out.strip():
    raise SystemExit("Output directory must not be empty")

def resolve_real_candidate(p: str) -> Path:
    exp = os.path.abspath(os.path.expanduser(p))
    cur = Path(exp)
    suffix = []
    while not cur.exists() and cur != cur.parent:
        suffix.append(cur.name)
        cur = cur.parent
    real = cur.resolve()
    for part in reversed(suffix):
        real = real / part
    return real

out_path = resolve_real_candidate(raw_out)
repo_real = Path(repo_root).resolve()
sys_apps = Path("/Applications").resolve()
user_apps = resolve_real_candidate(os.path.join(home, "Applications"))

def is_same_or_under(target: Path, root: Path) -> bool:
    return target == root or root in target.parents

if is_same_or_under(out_path, sys_apps):
    raise SystemExit(f"Refusing /Applications output dir: {out_path}")
if is_same_or_under(out_path, user_apps):
    raise SystemExit(f"Refusing ~/Applications output dir: {out_path}")
if is_same_or_under(out_path, repo_real):
    raise SystemExit(f"Refusing in-repo output dir: {out_path}")

print(str(out_path))
PYEOF
)"

export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-/tmp/tpm_m2_target}"
export SWIFT_SCRATCH_PATH="${SWIFT_SCRATCH_PATH:-$CARGO_TARGET_DIR/swift-build}"

# Wipe stale SwiftPM scratch cache when .repo_root stamp mismatches (or is missing with build.db).
ensure_swift_scratch_stamp() {
  local scratch_raw="$1"
  local repo_raw="$2"
  local cargo_raw="$3"
  local scratch_real repo_real cargo_real
  read -r scratch_real repo_real cargo_real <<EOF
$(python3 - "$scratch_raw" "$repo_raw" "$cargo_raw" <<'PYEOF'
import os
import sys
from pathlib import Path

def resolve_real(p: str) -> Path:
    exp = os.path.abspath(os.path.expanduser(p))
    cur = Path(exp)
    suffix = []
    while not cur.exists() and cur != cur.parent:
        suffix.append(cur.name)
        cur = cur.parent
    real = cur.resolve()
    for part in reversed(suffix):
        real = real / part
    return real

scratch = resolve_real(sys.argv[1])
repo = resolve_real(sys.argv[2])
cargo = resolve_real(sys.argv[3])
if scratch == Path("/") or scratch == cargo or scratch == repo or scratch in cargo.parents or scratch in repo.parents:
    raise SystemExit(f"Refusing unsafe SWIFT_SCRATCH_PATH: {scratch} (repo={repo}, cargo={cargo})")
print(scratch, repo, cargo)
PYEOF
)
EOF
  local stamp_file="$scratch_real/.repo_root"
  local need_wipe=0
  if [ -f "$stamp_file" ]; then
    local prev_root
    prev_root="$(cat "$stamp_file")"
    if [ "$prev_root" != "$repo_real" ]; then
      need_wipe=1
    fi
  elif [ -e "$scratch_real/build.db" ]; then
    need_wipe=1
  fi
  if [ "$need_wipe" -eq 1 ]; then
    echo "SWIFT_SCRATCH_WIPE=1 reason=repo_root_mismatch path=$scratch_real"
    rm -rf "$scratch_real"
  fi
  mkdir -p "$scratch_real"
  printf '%s\n' "$repo_real" > "$stamp_file"
}

ensure_swift_scratch_stamp "$SWIFT_SCRATCH_PATH" "$REPO_ROOT" "$CARGO_TARGET_DIR"

STAGING_DIR="$(mktemp -d "${TMPDIR:-/tmp}/tpm_dmg_stage.XXXXXX")"
trap 'rm -rf "$STAGING_DIR"' EXIT

STAGING_APP="$STAGING_DIR/TokenPlanMonitor.app"

# 1) Reuse authoritative .app assembly script.
"$SCRIPT_DIR/build_dev_app.sh" "$STAGING_APP"

BIN_PATH="$STAGING_APP/Contents/MacOS/TokenPlanMonitor"
if [ ! -x "$BIN_PATH" ]; then
  echo "Missing executable: $BIN_PATH" >&2
  exit 1
fi

# 1b) Fail-closed Info.plist version and bundle ID check.
python3 - "$STAGING_APP/Contents/Info.plist" "$APP_VERSION" <<'PYEOF'
import plistlib
import sys
from pathlib import Path

plist_path = Path(sys.argv[1])
expected_ver = sys.argv[2]
with plist_path.open("rb") as fh:
    data = plistlib.load(fh)
got_ver = data.get("CFBundleShortVersionString")
got_id = data.get("CFBundleIdentifier")
if got_ver != expected_ver:
    raise SystemExit(f"CFBundleShortVersionString mismatch: got {got_ver!r}, expected {expected_ver!r}")
if got_id != "com.zzcx2002.tokenplanmonitor":
    raise SystemExit(f"CFBundleIdentifier mismatch: got {got_id!r}")
print(f"PLIST_OK version={got_ver} bundle_id={got_id}")
PYEOF

# 2) Fail-closed verification: 48/48 brand PNG SHA-256 match vs repo assets/brand_icons/.
python3 - "$REPO_ROOT/assets/brand_icons" "$STAGING_APP/Contents/Resources/brand_icons" <<'PYEOF'
import hashlib
import sys
from pathlib import Path

src = Path(sys.argv[1])
dst = Path(sys.argv[2])
src_pngs = sorted(p.name for p in src.glob("*.png"))
dst_pngs = sorted(p.name for p in dst.glob("*.png"))
if len(src_pngs) != 48:
    raise SystemExit(f"Expected 48 source brand PNGs, found {len(src_pngs)}")
if src_pngs != dst_pngs:
    raise SystemExit(f"Bundled PNG set mismatch: src={len(src_pngs)} dst={len(dst_pngs)}")
for name in src_pngs:
    s_hash = hashlib.sha256((src / name).read_bytes()).hexdigest()
    d_hash = hashlib.sha256((dst / name).read_bytes()).hexdigest()
    if s_hash != d_hash:
        raise SystemExit(f"SHA-256 mismatch for {name}: {s_hash} != {d_hash}")
print("BRAND_ICONS_SHA256_OK=48/48")
PYEOF

# 3) Fail-closed lipo arm64 check.
ARCHS="$(lipo -archs "$BIN_PATH")"
if [ "$ARCHS" != "arm64" ]; then
  echo "Expected arm64 binary, got: $ARCHS" >&2
  exit 1
fi
echo "LIPO_INFO=$(lipo -info "$BIN_PATH")"

# 4) Fail-closed otool -L check (zero /Users/, /opt/homebrew/, /usr/local/ dylibs).
BAD_DYLIBS="$(otool -L "$BIN_PATH" | tail -n +2 | grep -E '/Users/|/opt/homebrew/|/usr/local/' || true)"
if [ -n "$BAD_DYLIBS" ]; then
  echo "Forbidden non-system dylib dependency detected:" >&2
  echo "$BAD_DYLIBS" >&2
  exit 1
fi
echo "OTOOL_SYSTEM_ONLY=OK"

# 5) Fail-closed vtool -show-build minos 14.0 check.
VTOOL_OUT="$(vtool -show-build "$BIN_PATH")"
if ! printf '%s\n' "$VTOOL_OUT" | grep -q 'minos 14\.0'; then
  echo "Expected minos 14.0 in vtool -show-build output:" >&2
  echo "$VTOOL_OUT" >&2
  exit 1
fi
echo "VTOOL_MINOS=14.0"

# 6) Ad-hoc sign and strictly verify.
codesign --force --deep --sign - "$STAGING_APP"
codesign --verify --deep --strict "$STAGING_APP"
echo "CODESIGN_STRICT=OK"

# 7) Stage /Applications symlink and build compressed UDZO DMG atomically.
# D1-P2-02: capability-probe diskutil image (macOS 26/27) and fall back to hdiutil (macos-15).
ln -s /Applications "$STAGING_DIR/Applications"
mkdir -p "$OUT_DIR"
DMG_NAME="TokenPlanMonitor-${APP_VERSION}-arm64.dmg"
DMG_TMP="$OUT_DIR/TokenPlanMonitor-${APP_VERSION}-arm64.tmp.dmg"
DMG_OUT="$OUT_DIR/${DMG_NAME}"
SHA_TMP="$OUT_DIR/${DMG_NAME}.sha256.tmp"
SHA_OUT="$OUT_DIR/${DMG_NAME}.sha256"

rm -f "$DMG_TMP" "$SHA_TMP"
DMG_BUILT=0
if diskutil image create --help >/dev/null 2>&1; then
  if diskutil image create from --format UDZO --volumeName "Token Plan Monitor" "$STAGING_DIR" "$DMG_TMP" >/dev/null 2>&1; then
    echo "DMG_TOOL=diskutil-image"
    DMG_BUILT=1
  elif diskutil image create from "$STAGING_DIR" --format UDZO "$DMG_TMP" >/dev/null 2>&1; then
    echo "DMG_TOOL=diskutil-image"
    DMG_BUILT=1
  else
    rm -f "$DMG_TMP"
  fi
fi
if [ "$DMG_BUILT" -ne 1 ]; then
  echo "DMG_TOOL=hdiutil"
  hdiutil create -volname "Token Plan Monitor" -srcfolder "$STAGING_DIR" -ov -format UDZO "$DMG_TMP"
fi
mv -f "$DMG_TMP" "$DMG_OUT"
(cd "$OUT_DIR" && shasum -a 256 "${DMG_NAME}" > "${DMG_NAME}.sha256.tmp" && mv -f "${DMG_NAME}.sha256.tmp" "${DMG_NAME}.sha256")

echo "APP_VERSION=$APP_VERSION"
echo "BUILT_DMG=$DMG_OUT"
echo "BUILT_DMG_SHA256=$(cat "$SHA_OUT")"
