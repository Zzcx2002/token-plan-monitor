#!/usr/bin/env bash
# Thin POSIX wrapper for unified precheck (SSOT: scripts/precheck_policy.json + precheck_eval.py).
set -euo pipefail

BASE_REF="origin/main"
MODE="fast"
WAVE_SCOPE=""
EXTRA_BLACKLIST=""
RECEIPT_PATH=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --base|--base-ref)
      [ "$#" -ge 2 ] || { echo "Missing value for $1" >&2; exit 1; }
      BASE_REF="$2"
      shift 2
      ;;
    --base=*|--base-ref=*)
      BASE_REF="${1#*=}"
      shift
      ;;
    --mode)
      [ "$#" -ge 2 ] || { echo "Missing value for --mode" >&2; exit 1; }
      MODE="$(printf '%s' "$2" | tr '[:upper:]' '[:lower:]')"
      shift 2
      ;;
    --mode=*)
      MODE="$(printf '%s' "${1#*=}" | tr '[:upper:]' '[:lower:]')"
      shift
      ;;
    --wave-scope)
      [ "$#" -ge 2 ] || { echo "Missing value for --wave-scope" >&2; exit 1; }
      WAVE_SCOPE="$(printf '%s' "$2" | tr '[:upper:]' '[:lower:]')"
      shift 2
      ;;
    --wave-scope=*)
      WAVE_SCOPE="$(printf '%s' "${1#*=}" | tr '[:upper:]' '[:lower:]')"
      shift
      ;;
    --blacklist)
      [ "$#" -ge 2 ] || { echo "Missing value for --blacklist" >&2; exit 1; }
      EXTRA_BLACKLIST="$2"
      shift 2
      ;;
    --blacklist=*)
      EXTRA_BLACKLIST="${1#*=}"
      shift
      ;;
    --receipt|--out-json)
      [ "$#" -ge 2 ] || { echo "Missing value for $1" >&2; exit 1; }
      RECEIPT_PATH="$2"
      shift 2
      ;;
    --receipt=*|--out-json=*)
      RECEIPT_PATH="${1#*=}"
      shift
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

if [ "$MODE" = "quick" ]; then
  MODE="fast"
fi
if [ "$MODE" != "fast" ] && [ "$MODE" != "full" ]; then
  echo "Invalid --mode '$MODE' (expected 'fast' or 'full')" >&2
  exit 1
fi

REPO_ROOT="$(git rev-parse --show-toplevel)"
RUST_DIR="$REPO_ROOT/rust"
POLICY_PATH="$REPO_ROOT/scripts/precheck_policy.json"
EVAL_SCRIPT="$REPO_ROOT/scripts/precheck_eval.py"
BASE_SHA="$(git -C "$REPO_ROOT" rev-parse --verify "${BASE_REF}^{commit}")"
HEAD_SHA="$(git -C "$REPO_ROOT" rev-parse HEAD)"

resolve_python() {
  if [ -x "$REPO_ROOT/.venv/bin/python" ]; then
    printf '%s\n' "$REPO_ROOT/.venv/bin/python"
    return
  fi
  local common_dir
  if common_dir="$(git -C "$REPO_ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"; then
    local common_parent
    common_parent="$(dirname "$common_dir")"
    if [ -x "$common_parent/.venv/bin/python" ]; then
      printf '%s\n' "$common_parent/.venv/bin/python"
      return
    fi
  fi
  if [ -n "${TPM_PYTHON:-}" ] && [ -x "$TPM_PYTHON" ]; then
    printf '%s\n' "$TPM_PYTHON"
    return
  fi
  printf '%s\n' "python3"
}

PY_EXE="$(resolve_python)"
if [ -z "$WAVE_SCOPE" ]; then
  WAVE_SCOPE="$("$PY_EXE" -c "import json,sys; print(json.load(open(sys.argv[1], encoding='utf-8'))['default_wave_scope'])" "$POLICY_PATH")"
fi
if [ -z "$RECEIPT_PATH" ]; then
  RECEIPT_PATH="${CARGO_TARGET_DIR:-$RUST_DIR/target}/precheck_receipt.json"
fi

export TZ="${TZ:-UTC}"
export TPM_TEST_NO_ACTIVATE=1
export TPM_NO_TRAY=1

# Wipe stale scratch or pytest cache when .repo_root stamp mismatches (never touches CARGO_TARGET_DIR).
sync_repo_root_cache_stamp() {
  local cache_raw="$1"
  local only_if_exists="${2:-0}"
  local cargo_raw="${CARGO_TARGET_DIR:-$RUST_DIR/target}"
  local cache_real repo_real resolved_pair
  resolved_pair="$("$PY_EXE" - "$cache_raw" "$REPO_ROOT" "$cargo_raw" <<'PYEOF'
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

cache = resolve_real(sys.argv[1])
repo = resolve_real(sys.argv[2])
cargo = resolve_real(sys.argv[3])
home = Path(os.path.expanduser("~")).resolve()
def overlaps(a: Path, b: Path) -> bool:
    return a == b or a in b.parents or b in a.parents
if cache == Path("/") or cache == home or cache == repo or cache in repo.parents or overlaps(cache, cargo):
    raise SystemExit(f"Refusing unsafe cache path: {cache} (repo={repo}, cargo={cargo})")
print(cache, repo)
PYEOF
)" || return 1
  [ -n "$resolved_pair" ] || return 1
  read -r cache_real repo_real <<< "$resolved_pair"
  [ -n "$cache_real" ] && [ -n "$repo_real" ] || return 1
  if [ "$only_if_exists" = "1" ] && [ ! -d "$cache_real" ]; then
    return
  fi
  local stamp_file="$cache_real/.repo_root"
  local need_wipe=0
  if [ -d "$cache_real" ]; then
    if [ -f "$stamp_file" ]; then
      local prev_root
      prev_root="$(cat "$stamp_file")"
      if [ "$prev_root" != "$repo_real" ]; then
        need_wipe=1
      fi
    else
      need_wipe=1
    fi
  fi
  if [ "$need_wipe" -eq 1 ]; then
    echo "CACHE_STAMP_WIPE=1 path=$cache_real"
    rm -rf "$cache_real"
  fi
  mkdir -p "$cache_real"
  printf '%s\n' "$repo_real" > "$stamp_file"
}

SWIFT_SCRATCH_DIR="${TPM_SWIFT_SCRATCH:-${TMPDIR:-/tmp}/tpm_precheck_swift_build}"
PRECHECK_SCRATCH_DIR="${TPM_PRECHECK_SCRATCH:-${TMPDIR:-/tmp}/tpm-precheck-scratch}"
sync_repo_root_cache_stamp "$PRECHECK_SCRATCH_DIR" 0
sync_repo_root_cache_stamp "$REPO_ROOT/.pytest_cache" 1
if [ "$(uname -s)" = "Darwin" ]; then
  sync_repo_root_cache_stamp "$SWIFT_SCRATCH_DIR" 0
fi

TMP_GATES="$(mktemp)"
trap 'rm -f "$TMP_GATES"' EXIT

# Gate 1: cargo fmt + clippy (+ swift test on Darwin when macos-app changed)
FMT_PASSED=false
CLIPPY_PASSED=false
SWIFT_PASSED=true
FMT_DETAIL=""
OS_NAME="$(uname -s)"
if [ -f "$RUST_DIR/Cargo.toml" ]; then
  if (cd "$RUST_DIR" && cargo fmt --all -- --check); then
    FMT_PASSED=true
  else
    FMT_DETAIL="cargo fmt failed"
  fi
  if [ "$OS_NAME" = "Darwin" ]; then
    if (cd "$RUST_DIR" && cargo clippy -p tpm-core -p tpm-ffi --all-targets --locked -- -D warnings); then
      CLIPPY_PASSED=true
    else
      FMT_DETAIL="${FMT_DETAIL:+$FMT_DETAIL; }cargo clippy failed"
    fi
    if git -C "$REPO_ROOT" -c core.quotepath=false diff --name-only "$BASE_SHA...HEAD" | grep -q '^macos-app/' && [ -d "$REPO_ROOT/macos-app" ]; then
      if ! (cd "$REPO_ROOT/macos-app" && swift test --scratch-path "$SWIFT_SCRATCH_DIR"); then
        SWIFT_PASSED=false
        FMT_DETAIL="${FMT_DETAIL:+$FMT_DETAIL; }swift test failed"
      fi
    fi
  else
    if (cd "$RUST_DIR" && cargo clippy --workspace --all-targets --locked -- -D warnings); then
      CLIPPY_PASSED=true
    else
      FMT_DETAIL="${FMT_DETAIL:+$FMT_DETAIL; }cargo clippy failed"
    fi
  fi
else
  FMT_DETAIL="Missing rust/Cargo.toml"
fi

G1_PASSED=false
if [ "$FMT_PASSED" = true ] && [ "$CLIPPY_PASSED" = true ] && [ "$SWIFT_PASSED" = true ]; then
  G1_PASSED=true
fi

# Gate 5: tpm-oracle unit tests + full-mode oracle_diff.py --all
ORACLE_PASSED=false
ORACLE_COUNT=0
ORACLE_FIXTURES=0
ORACLE_DIFFS=0
ORACLE_DETAIL=""
if [ -f "$RUST_DIR/crates/tpm-oracle/Cargo.toml" ]; then
  if ORACLE_OUT="$(cd "$RUST_DIR" && cargo test -p tpm-oracle --locked 2>&1)"; then
    ORACLE_COUNT="$(printf '%s\n' "$ORACLE_OUT" | awk '/test result: ok\./ { s += $4 } END { print s + 0 }')"
    if [ "$MODE" = "full" ]; then
      if OB_OUT="$(cd "$RUST_DIR" && cargo build --release -p tpm-oracle --locked 2>&1)"; then
        TARGET_BASE="${CARGO_TARGET_DIR:-$RUST_DIR/target}"
        ORACLE_BIN="$TARGET_BASE/release/tpm-oracle"
        if [ ! -f "$ORACLE_BIN" ] && [ -f "$TARGET_BASE/release/tpm-oracle.exe" ]; then
          ORACLE_BIN="$TARGET_BASE/release/tpm-oracle.exe"
        fi
        if OD_OUT="$("$PY_EXE" "$REPO_ROOT/scripts/oracle_diff.py" --all --oracle-bin "$ORACLE_BIN" 2>&1)"; then
          ORACLE_FIXTURES="$(printf '%s\n' "$OD_OUT" | awk '/TOTAL:/ { print $2 + 0 }' | tail -n 1)"
          ORACLE_DIFFS="$(printf '%s\n' "$OD_OUT" | awk '/TOTAL:/ { print $4 + 0 }' | tail -n 1)"
          if [ "${ORACLE_FIXTURES:-0}" -ge 184 ] && [ "${ORACLE_DIFFS:-1}" -eq 0 ]; then
            ORACLE_PASSED=true
            ORACLE_DETAIL="unit=${ORACLE_COUNT} passed; oracle_diff=${ORACLE_FIXTURES}/${ORACLE_FIXTURES} ${ORACLE_DIFFS} diff"
          else
            ORACLE_DETAIL="oracle_diff mismatch: fixtures=${ORACLE_FIXTURES:-0}, diff=${ORACLE_DIFFS:-1}"
          fi
        else
          ORACLE_DETAIL="$(printf '%s\n' "$OD_OUT" | tail -n 10 | tr '\n' ' ')"
        fi
      else
        ORACLE_DETAIL="$(printf '%s\n' "$OB_OUT" | tail -n 15 | tr '\n' ' ')"
      fi
    else
      ORACLE_PASSED=true
      ORACLE_DETAIL="unit=${ORACLE_COUNT} passed (oracle_diff runs in full mode)"
    fi
  else
    ORACLE_DETAIL="$(printf '%s\n' "$ORACLE_OUT" | tail -n 15 | tr '\n' ' ')"
  fi
else
  ORACLE_DETAIL="Missing rust/crates/tpm-oracle/Cargo.toml"
fi

# Gate 6: honestly skipped on non-Windows hosts in full mode (never fake passed=true).
REL_STATUS="skipped"
REL_DETAIL="skipped in fast mode"
if [ "$MODE" = "full" ]; then
  REL_STATUS="skipped_non_win_host"
  REL_DETAIL="release-win gate skipped on non-Windows host (run scripts/precheck.ps1 -Mode full on Windows)"
fi

"$PY_EXE" - "$TMP_GATES" "$G1_PASSED" "$FMT_PASSED" "$CLIPPY_PASSED" "$FMT_DETAIL" \
  "$ORACLE_PASSED" "$ORACLE_COUNT" "$ORACLE_FIXTURES" "$ORACLE_DIFFS" "$ORACLE_DETAIL" \
  "$MODE" "$REL_STATUS" "$REL_DETAIL" <<'PYEOF'
import json
import sys
from pathlib import Path

(
    out_path, g1_ok, fmt_ok, clippy_ok, fmt_detail,
    or_ok, or_cnt, or_fix, or_diff, or_detail,
    mode, rel_status, rel_detail,
) = sys.argv[1:]

payload = {
    "fmt_clippy": {
        "passed": g1_ok == "true",
        "fmt_passed": fmt_ok == "true",
        "clippy_passed": clippy_ok == "true",
        "detail": fmt_detail,
    },
    "oracle": {
        "passed": or_ok == "true",
        "passed_count": int(or_fix) if mode == "full" else int(or_cnt),
        "unit_tests_passed": int(or_cnt),
        "oracle_fixtures": int(or_fix),
        "oracle_diffs": int(or_diff),
        "detail": or_detail,
    },
    "release_win": {
        "passed": None,
        "status": rel_status,
        "bytes": 0,
        "detail": rel_detail,
    },
}
Path(out_path).write_text(json.dumps(payload), encoding="utf-8")
PYEOF

exec "$PY_EXE" "$EVAL_SCRIPT" \
  --repo-root "$REPO_ROOT" \
  --policy "$POLICY_PATH" \
  --base-ref "$BASE_REF" \
  --base-sha "$BASE_SHA" \
  --head-sha "$HEAD_SHA" \
  --mode "$MODE" \
  --wave-scope "$WAVE_SCOPE" \
  --extra-blacklist "$EXTRA_BLACKLIST" \
  --receipt "$RECEIPT_PATH" \
  --gates-in "$TMP_GATES"
