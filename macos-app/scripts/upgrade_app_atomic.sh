#!/usr/bin/env bash
# Opt-in atomic upgrade & rollback helper for TokenPlanMonitor.app.
# Never invoked by CI or scripts/precheck.sh. Never touches Keychain or user app data.
set -euo pipefail

SOURCE=""
TARGET=""
CONFIRM_INSTALL=0

usage() {
  cat <<'EOF'
Usage: upgrade_app_atomic.sh --source <.app|.dmg> --target <path/to/App.app> --confirm-install
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --source)
      [ "$#" -ge 2 ] || { echo "Missing value for --source" >&2; exit 1; }
      SOURCE="$2"
      shift 2
      ;;
    --source=*)
      SOURCE="${1#*=}"
      shift
      ;;
    --target)
      [ "$#" -ge 2 ] || { echo "Missing value for --target" >&2; exit 1; }
      TARGET="$2"
      shift 2
      ;;
    --target=*)
      TARGET="${1#*=}"
      shift
      ;;
    --confirm-install)
      CONFIRM_INSTALL=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      usage >&2
      exit 1
      ;;
  esac
done

if [ -z "$SOURCE" ] || [ -z "$TARGET" ] || [ "$CONFIRM_INSTALL" -ne 1 ]; then
  echo "Refusing upgrade: --source, --target, and --confirm-install are all required." >&2
  usage >&2
  exit 1
fi

if [ ! -e "$SOURCE" ]; then
  echo "Source does not exist: $SOURCE" >&2
  exit 1
fi

case "$TARGET" in
  *.app) ;;
  *)
    echo "Target must end with .app: $TARGET" >&2
    exit 1
    ;;
esac

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

RESOLVED="$(python3 - "$SOURCE" "$TARGET" <<'PYEOF'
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

src = resolve_real(sys.argv[1])
dst_abs = os.path.abspath(os.path.expanduser(sys.argv[2]))
dst = resolve_real(sys.argv[2])
if not dst.parent.is_dir():
    raise SystemExit(f"Target parent directory does not exist: {dst.parent}")
if src == dst:
    raise SystemExit(f"Source and target must differ: {src}")
print(f"{src}\n{dst}\n{dst_abs}")
PYEOF
)"
SOURCE_REAL="$(printf '%s\n' "$RESOLVED" | sed -n '1p')"
TARGET_REAL="$(printf '%s\n' "$RESOLVED" | sed -n '2p')"
TARGET_ABS="$(printf '%s\n' "$RESOLVED" | sed -n '3p')"

TMP_WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/tpm_upgrade.XXXXXX")"
TMP_WORK_DIR="$(python3 -c 'import sys; from pathlib import Path; print(Path(sys.argv[1]).resolve())' "$TMP_WORK_DIR")"
MOUNT_POINT=""
STAGE_PARENT=""
BACKUP_PATH=""
SWAPPED_BACKUP=0
SWAPPED_NEW=0

cleanup() {
  if [ -n "$MOUNT_POINT" ]; then
    local mp_real
    mp_real="$(python3 -c 'import sys; from pathlib import Path; print(Path(sys.argv[1]).resolve())' "$MOUNT_POINT" 2>/dev/null || printf '%s' "$MOUNT_POINT")"
    if mount | grep -Fq " on $mp_real " || mount | grep -Fq " on $MOUNT_POINT "; then
      hdiutil detach "$mp_real" -quiet >/dev/null 2>&1 || hdiutil detach "$mp_real" -force -quiet >/dev/null 2>&1 || true
    fi
  fi
  if [ -n "$STAGE_PARENT" ] && [ -d "$STAGE_PARENT" ]; then
    rm -rf "$STAGE_PARENT" || true
  fi
  if [ -n "$TMP_WORK_DIR" ] && [ -d "$TMP_WORK_DIR" ]; then
    rm -rf "$TMP_WORK_DIR" || true
  fi
}
trap cleanup EXIT INT TERM

rollback_swap() {
  echo "ROLLBACK_TRIGGERED target=$TARGET_REAL" >&2
  if [ "$SWAPPED_NEW" -eq 1 ] && [ -e "$TARGET_REAL" ]; then
    rm -rf "$TARGET_REAL" || true
  fi
  if [ "$SWAPPED_BACKUP" -eq 1 ] && [ -n "$BACKUP_PATH" ] && [ -e "$BACKUP_PATH" ]; then
    if mv "$BACKUP_PATH" "$TARGET_REAL"; then
      echo "ROLLBACK_RESTORED target=$TARGET_REAL from=$BACKUP_PATH" >&2
    else
      echo "ROLLBACK_FAILED target=$TARGET_REAL from=$BACKUP_PATH" >&2
    fi
  fi
}

# 1) Resolve source .app (direct .app directory or read-only mounted .dmg).
SRC_APP=""
if [ -d "$SOURCE_REAL" ] && [[ "$SOURCE_REAL" == *.app ]]; then
  SRC_APP="$SOURCE_REAL"
elif [ -f "$SOURCE_REAL" ] && [[ "$SOURCE_REAL" == *.dmg ]]; then
  MOUNT_POINT="$TMP_WORK_DIR/mnt"
  mkdir -p "$MOUNT_POINT"
  hdiutil attach "$SOURCE_REAL" -nobrowse -readonly -mountpoint "$MOUNT_POINT" >/dev/null
  if [ -d "$MOUNT_POINT/TokenPlanMonitor.app" ]; then
    SRC_APP="$MOUNT_POINT/TokenPlanMonitor.app"
  else
    MATCH_COUNT=0
    FOUND_APP=""
    for candidate in "$MOUNT_POINT"/*.app; do
      [ -d "$candidate" ] || continue
      FOUND_APP="$candidate"
      MATCH_COUNT=$((MATCH_COUNT + 1))
    done
    if [ "$MATCH_COUNT" -ne 1 ]; then
      echo "Expected exactly 1 .app bundle in DMG, found $MATCH_COUNT" >&2
      exit 1
    fi
    SRC_APP="$FOUND_APP"
  fi
else
  echo "Source must be an existing .app directory or .dmg file: $SOURCE_REAL" >&2
  exit 1
fi

# 2) Pre-flight verification BEFORE touching target or quitting any process.
codesign --verify --deep --strict "$SRC_APP"
echo "PREFLIGHT_CODESIGN=OK"

PLIST_INFO="$(python3 - "$SRC_APP/Contents/Info.plist" "$SRC_APP/Contents/MacOS" <<'PYEOF'
import os
import plistlib
import sys
from pathlib import Path

plist_path = Path(sys.argv[1])
macos_dir = Path(sys.argv[2])
if not plist_path.is_file():
    raise SystemExit(f"Missing Info.plist: {plist_path}")
with plist_path.open("rb") as fh:
    data = plistlib.load(fh)
bundle_id = data.get("CFBundleIdentifier")
if bundle_id != "com.zzcx2002.tokenplanmonitor":
    raise SystemExit(f"CFBundleIdentifier mismatch: got {bundle_id!r}, expected 'com.zzcx2002.tokenplanmonitor'")
exec_name = data.get("CFBundleExecutable")
if not isinstance(exec_name, str) or not exec_name:
    raise SystemExit(f"Invalid CFBundleExecutable: {exec_name!r}")
bin_path = macos_dir / exec_name
if not bin_path.is_file() or not os.access(bin_path, os.X_OK):
    raise SystemExit(f"Missing or non-executable binary: {bin_path}")
ver = str(data.get("CFBundleShortVersionString") or "").strip()
if not ver:
    raise SystemExit("Missing CFBundleShortVersionString")
print(f"{bin_path}\n{ver}")
PYEOF
)"
SRC_BIN="$(printf '%s\n' "$PLIST_INFO" | sed -n '1p')"
NEW_VER="$(printf '%s\n' "$PLIST_INFO" | sed -n '2p')"
echo "PREFLIGHT_PLIST=OK bundle_id=com.zzcx2002.tokenplanmonitor version=$NEW_VER"

ARCHS="$(lipo -archs "$SRC_BIN")"
if [ "$ARCHS" != "arm64" ]; then
  echo "Expected arm64 binary, got: $ARCHS" >&2
  exit 1
fi
echo "PREFLIGHT_ARCH=arm64"

python3 - "$SRC_BIN" <<'PYEOF'
import subprocess
import sys

out = subprocess.check_output(["otool", "-L", sys.argv[1]], text=True)
lines = [ln.strip() for ln in out.splitlines()[1:] if ln.strip()]
if not lines:
    raise SystemExit("otool -L returned no dependencies")
bad = []
for ln in lines:
    dep = ln.split(" (compatibility version", 1)[0].strip()
    if not (dep.startswith("/System/Library/") or dep.startswith("/usr/lib/")):
        bad.append(dep)
if bad:
    raise SystemExit(f"Non-system dylib dependency detected: {bad}")
print("PREFLIGHT_OTOOL=SYSTEM_ONLY")
PYEOF

VTOOL_OUT="$(vtool -show-build "$SRC_BIN")"
if ! printf '%s\n' "$VTOOL_OUT" | grep -Eq '\bminos 14\.0\b'; then
  echo "Expected minos 14.0 in vtool -show-build output:" >&2
  echo "$VTOOL_OUT" >&2
  exit 1
fi
echo "PREFLIGHT_MINOS=14.0"

python3 - "$SRC_APP/Contents/Resources/brand_icons" "$REPO_ROOT/assets/brand_icons" <<'PYEOF'
import hashlib
import sys
from pathlib import Path

dst = Path(sys.argv[1])
src = Path(sys.argv[2])
if not dst.is_dir():
    raise SystemExit(f"Missing bundled brand_icons directory: {dst}")
dst_pngs = sorted(p.name for p in dst.glob("*.png"))
if len(dst_pngs) != 48:
    raise SystemExit(f"Expected 48 bundled brand PNGs, found {len(dst_pngs)}")
if src.is_dir():
    src_pngs = sorted(p.name for p in src.glob("*.png"))
    if src_pngs != dst_pngs:
        raise SystemExit(f"Bundled PNG set mismatch vs repo: src={len(src_pngs)} dst={len(dst_pngs)}")
    for name in src_pngs:
        sh = hashlib.sha256((src / name).read_bytes()).hexdigest()
        dh = hashlib.sha256((dst / name).read_bytes()).hexdigest()
        if sh != dh:
            raise SystemExit(f"SHA-256 mismatch for {name}: {sh} != {dh}")
    print("PREFLIGHT_BRAND_ICONS=48/48_SHA256_OK")
else:
    print("PREFLIGHT_BRAND_ICONS=48/48_COUNT_OK")
PYEOF

# 3) Gracefully quit only processes whose executable resides inside TARGET (<= 5s timeout).
python3 - "$TARGET_REAL" "$TARGET_ABS" <<'PYEOF'
import os
import signal
import subprocess
import sys
import time

target_real = os.path.normpath(sys.argv[1])
target_abs = os.path.normpath(sys.argv[2])
prefixes = (target_real + "/", target_abs + "/")
self_pids = {os.getpid(), os.getppid()}

def matching_pids() -> list[int]:
    out = subprocess.check_output(["ps", "-axo", "pid=,comm="], text=True)
    found: list[int] = []
    for raw in out.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) < 2:
            continue
        pid_s, comm = parts
        try:
            pid = int(pid_s)
        except ValueError:
            continue
        if pid in self_pids:
            continue
        comm_real = os.path.realpath(comm) if comm.startswith("/") else comm
        if any(comm.startswith(p) or comm_real.startswith(p) for p in prefixes):
            found.append(pid)
    return found

pids = matching_pids()
for pid in pids:
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass

deadline = time.monotonic() + 5.0
while pids and time.monotonic() < deadline:
    time.sleep(0.2)
    pids = matching_pids()

if pids:
    raise SystemExit(f"Target app process(es) did not exit within 5s: {pids}")
PYEOF

# 4) Stage on the same filesystem, swap atomically, verify post-swap, and roll back on failure.
TARGET_PARENT="$(dirname "$TARGET_REAL")"
STAGE_PARENT="$(mktemp -d "$TARGET_PARENT/.TokenPlanMonitor.stage.XXXXXX")"
STAGE_APP="$STAGE_PARENT/TokenPlanMonitor.app"
ditto "$SRC_APP" "$STAGE_APP"
codesign --verify --deep --strict "$STAGE_APP"

if [ -e "$TARGET_REAL" ]; then
  PREV_VER="$(python3 - "$TARGET_REAL/Contents/Info.plist" <<'PYEOF'
import plistlib
import re
import sys
from pathlib import Path

p = Path(sys.argv[1])
if not p.is_file():
    print("unknown")
    raise SystemExit(0)
try:
    with p.open("rb") as fh:
        data = plistlib.load(fh)
    raw = str(data.get("CFBundleShortVersionString") or "unknown").strip()
except Exception:
    raw = "unknown"
clean = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-") or "unknown"
print(clean)
PYEOF
)"
  BACKUP_PATH="${TARGET_REAL}.prev.${PREV_VER}.bak"
  if [ -e "$BACKUP_PATH" ]; then
    mv "$BACKUP_PATH" "${BACKUP_PATH}.$(date +%Y%m%d%H%M%S)"
  fi
  mv "$TARGET_REAL" "$BACKUP_PATH"
  SWAPPED_BACKUP=1
fi

if ! mv "$STAGE_APP" "$TARGET_REAL"; then
  rollback_swap
  exit 1
fi
SWAPPED_NEW=1

post_swap_verify() {
  if [ "${TPM_UPGRADE_TEST_INJECT_POST_SWAP_FAIL:-0}" = "1" ]; then
    echo "Injected post-swap verification failure" >&2
    return 1
  fi
  codesign --verify --deep --strict "$TARGET_REAL"
}

if ! post_swap_verify; then
  rollback_swap
  exit 1
fi

echo "UPGRADE_OK=1"
echo "TARGET=$TARGET_REAL"
echo "NEW_VERSION=$NEW_VER"
echo "PREV_BACKUP=${BACKUP_PATH:-none}"
