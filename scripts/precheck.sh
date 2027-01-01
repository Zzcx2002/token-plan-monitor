#!/usr/bin/env bash
set -euo pipefail

BASE_REF="origin/main"
MODE="fast"
WAVE_SCOPE="macos-m2"
EXTRA_BLACKLIST=""
RECEIPT_PATH=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --base)
      [ "$#" -ge 2 ] || { echo "Missing value for --base" >&2; exit 1; }
      BASE_REF="$2"
      shift 2
      ;;
    --base=*)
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
    --receipt)
      [ "$#" -ge 2 ] || { echo "Missing value for --receipt" >&2; exit 1; }
      RECEIPT_PATH="$2"
      shift 2
      ;;
    --receipt=*)
      RECEIPT_PATH="${1#*=}"
      shift
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

if [ "$MODE" != "fast" ] && [ "$MODE" != "full" ]; then
  echo "Invalid --mode '$MODE' (expected 'fast' or 'full')" >&2
  exit 1
fi
case "$WAVE_SCOPE" in
  macos-m2|win|strict|dual-h1) ;;
  *)
    echo "Invalid --wave-scope '$WAVE_SCOPE' (expected 'macos-m2', 'win', 'strict', or 'dual-h1')" >&2
    exit 1
    ;;
esac

REPO_ROOT="$(git rev-parse --show-toplevel)"
RUST_DIR="$REPO_ROOT/rust"
BASE_SHA="$(git -C "$REPO_ROOT" rev-parse --verify "${BASE_REF}^{commit}")"
HEAD_SHA="$(git -C "$REPO_ROOT" rev-parse HEAD)"

if [ -z "$RECEIPT_PATH" ]; then
  if [ -n "${CARGO_TARGET_DIR:-}" ]; then
    RECEIPT_PATH="$CARGO_TARGET_DIR/precheck_receipt.json"
  else
    RECEIPT_PATH="$REPO_ROOT/rust/target/precheck_receipt.json"
  fi
fi

export TPM_TEST_NO_ACTIVATE=1
export TPM_NO_TRAY=1

# Permanent Wave R12A protected blacklist rules.
BLACKLIST_RULES=(
  "rust/Cargo.toml"
  "rust/Cargo.lock"
  "rust/.cargo/config.toml"
  "rust/crates/tpm-core/Cargo.toml"
  "rust/crates/tpm-win/Cargo.toml"
  "rust/crates/tpm-ffi/Cargo.toml"
  "rust/crates/tpm-core/src/vault/slots.rs"
  "rust/crates/tpm-core/src/ledger/ddl.rs"
  "rust/crates/tpm-core/src/agent/grouping_format.rs"
  "rust/crates/tpm-core/src/agent/grouping.rs"
  "rust/crates/tpm-core/src/presentation/agent_labels.rs"
  "rust/crates/tpm-oracle/**"
  "rust/scripts/verify_release_gates.ps1"
  "site/**"
  "README*.md"
  "docs/**"
  "src/**"
  "assets/brand_icons/**"
  "assets/design-tokens.json"
  "assets/app.*"
  ".github/workflows/pages.yml"
  ".github/workflows/release.yml"
)

case "$WAVE_SCOPE" in
  macos-m2)
    BLACKLIST_RULES+=("rust/crates/tpm-core/src/schema/config.rs" "rust/crates/tpm-core/src/vault/slots_hookup.rs" "rust/crates/tpm-win/**")
    ;;
  win)
    BLACKLIST_RULES+=("rust/crates/tpm-core/src/schema/config.rs" "rust/crates/tpm-core/src/vault/slots_hookup.rs" "macos-app/**")
    ;;
  strict)
    BLACKLIST_RULES+=("rust/crates/tpm-core/src/schema/config.rs" "rust/crates/tpm-core/src/vault/slots_hookup.rs" "macos-app/**" "rust/crates/tpm-win/**")
    ;;
  dual-h1)
    BLACKLIST_RULES+=("assets/**")
    ;;
esac

EXTRA_BLACKLIST_LINES=""
if [ -n "$EXTRA_BLACKLIST" ]; then
  if [ -f "$EXTRA_BLACKLIST" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      line="${line%$'\r'}"
      case "$line" in
        ""|\#*) continue ;;
        *)
          BLACKLIST_RULES+=("$line")
          EXTRA_BLACKLIST_LINES="${EXTRA_BLACKLIST_LINES}${line}"$'\n'
          ;;
      esac
    done < "$EXTRA_BLACKLIST"
  else
    IFS=',' read -r -a extra_parts <<< "$EXTRA_BLACKLIST"
    for p in "${extra_parts[@]}"; do
      if [ -n "$p" ]; then
        BLACKLIST_RULES+=("$p")
        EXTRA_BLACKLIST_LINES="${EXTRA_BLACKLIST_LINES}${p}"$'\n'
      fi
    done
  fi
fi

# Collect changed files and fail-closed --name-status records from <base>...HEAD, working tree, index, and untracked.
CHANGED_TMP="$(mktemp)"
UNTRACKED_TMP="$(mktemp)"
STATUS_TMP="$(mktemp)"
PORCELAIN_TMP="$(mktemp)"
DIFF_FILE="$(mktemp)"
trap 'rm -f "$CHANGED_TMP" "$UNTRACKED_TMP" "$STATUS_TMP" "$PORCELAIN_TMP" "$DIFF_FILE"' EXIT
git -C "$REPO_ROOT" -c core.quotepath=false ls-files --others --exclude-standard | sed 's|\\|/|g' | awk 'NF' | sort -u > "$UNTRACKED_TMP"
git -C "$REPO_ROOT" -c core.quotepath=false status --porcelain -uall > "$PORCELAIN_TMP"
{
  git -C "$REPO_ROOT" -c core.quotepath=false diff -M -C -C --name-status "$BASE_SHA...HEAD"
  git -C "$REPO_ROOT" -c core.quotepath=false diff -M -C -C --name-status
  git -C "$REPO_ROOT" -c core.quotepath=false diff -M -C -C --cached --name-status
} > "$STATUS_TMP"
{
  git -C "$REPO_ROOT" -c core.quotepath=false diff --name-only "$BASE_SHA...HEAD"
  git -C "$REPO_ROOT" -c core.quotepath=false diff --name-only
  git -C "$REPO_ROOT" -c core.quotepath=false diff --cached --name-only
  cat "$UNTRACKED_TMP"
} | sed 's|\\|/|g' | awk 'NF' | sort -u > "$CHANGED_TMP"

# Gate 1: cargo fmt + clippy (+ swift test when macos-app changed on macOS)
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
    if grep -q '^macos-app/' "$CHANGED_TMP" && [ -d "$REPO_ROOT/macos-app" ]; then
      if ! (cd "$REPO_ROOT/macos-app" && swift test); then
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

# Gate 2: Dual-tier LOC scan (via python3 for exact JSON and cross-platform consistency)
RULES_JOINED="$(printf '%s\n' "${BLACKLIST_RULES[@]}")"
{
  git -C "$REPO_ROOT" diff -U0 "$BASE_SHA...HEAD"
  git -C "$REPO_ROOT" diff -U0
  git -C "$REPO_ROOT" diff --cached -U0
} > "$DIFF_FILE"

# Gate 5: Oracle unit tests + full-mode oracle_diff.py --all (184/184 0 diff)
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
        if OD_OUT="$(python3 "$REPO_ROOT/scripts/oracle_diff.py" --all --oracle-bin "$ORACLE_BIN" 2>&1)"; then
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

# Gate 6: release-win check (skipped in fast mode or non-PowerShell shells)
REL_PASSED=true
REL_STATUS="skipped"
REL_BYTES=0
BINARY_SHA=""
REL_DETAIL="skipped in fast mode"
if [ "$MODE" = "full" ]; then
  REL_DETAIL="release-win check requires Windows PowerShell host (run scripts/precheck.ps1 --mode full)"
fi

# Finalize Gates 2/3/4, canonical receipt, and receipt_sha256 using python3.
python3 - "$REPO_ROOT" "$BASE_REF" "$BASE_SHA" "$HEAD_SHA" "$MODE" "$WAVE_SCOPE" "$RECEIPT_PATH" \
  "$CHANGED_TMP" "$UNTRACKED_TMP" "$STATUS_TMP" "$PORCELAIN_TMP" "$DIFF_FILE" "$RULES_JOINED" "$EXTRA_BLACKLIST_LINES" \
  "$G1_PASSED" "$FMT_PASSED" "$CLIPPY_PASSED" "$FMT_DETAIL" \
  "$ORACLE_PASSED" "$ORACLE_COUNT" "$ORACLE_FIXTURES" "$ORACLE_DIFFS" "$ORACLE_DETAIL" \
  "$REL_PASSED" "$REL_STATUS" "$REL_BYTES" "$REL_DETAIL" "$BINARY_SHA" <<'PYEOF'
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

(
    repo_root_s, base_ref, base_sha, head_sha, mode, wave_scope, receipt_path_s,
    changed_file, untracked_file, status_file, porcelain_file, diff_file, rules_raw, extra_rules_raw,
    g1_ok, fmt_ok, clippy_ok, fmt_detail,
    oracle_ok, oracle_count, oracle_fixtures, oracle_diffs, oracle_detail,
    rel_ok, rel_status, rel_bytes, rel_detail, binary_sha,
) = sys.argv[1:]

repo_root = Path(repo_root_s)
rules = [r.strip().replace("\\", "/") for r in rules_raw.splitlines() if r.strip() and not r.strip().startswith("#")]
extra_rules = [r.strip().replace("\\", "/") for r in extra_rules_raw.splitlines() if r.strip() and not r.strip().startswith("#")]

# Gate 2: LOC scan
over_600 = []
over_2000 = []
rust_over_600 = 0
swift_over_600 = 0
scanned_rust = 0
scanned_swift = 0

crates_dir = repo_root / "rust" / "crates"
if crates_dir.is_dir():
    for p in sorted(crates_dir.rglob("*.rs")):
        scanned_rust += 1
        cnt = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
        rel = p.relative_to(repo_root).as_posix()
        if cnt > 2000:
            rust_over_600 += 1
            over_2000.append({"path": rel, "lines": cnt})
        elif cnt > 600:
            rust_over_600 += 1
            over_600.append({"path": rel, "lines": cnt})

swift_dir = repo_root / "macos-app" / "Sources"
if swift_dir.is_dir():
    for p in sorted(swift_dir.rglob("*.swift")):
        scanned_swift += 1
        cnt = len(p.read_text(encoding="utf-8", errors="replace").splitlines())
        rel = p.relative_to(repo_root).as_posix()
        if cnt > 2000:
            swift_over_600 += 1
            over_2000.append({"path": rel, "lines": cnt})
        elif cnt > 600:
            swift_over_600 += 1
            over_600.append({"path": rel, "lines": cnt})

total_over_600 = rust_over_600 + swift_over_600
loc_ok = (total_over_600 <= 3) and (len(over_2000) == 0)

# Gate 3: Blacklist 0 diff
def strip_dot_slash(s: str) -> str:
    while s.startswith("./"):
        s = s[2:]
    return s

def matches_rule_list(rel: str, rule_list: list[str]) -> bool:
    norm = strip_dot_slash(rel.replace("\\", "/"))
    for r in rule_list:
        rr = strip_dot_slash(r)
        if rr.endswith("/**"):
            if norm.lower().startswith(rr[:-2].lower()):
                return True
        elif rr.endswith("/"):
            if norm.lower().startswith(rr.lower()):
                return True
        elif "*" in rr or "?" in rr:
            if fnmatch.fnmatch(norm.lower(), rr.lower()):
                return True
        elif norm.lower() == rr.lower():
            return True
    return False

status_map: dict[str, list[str]] = {}
changed_set: set[str] = set()

def record_status(raw_path: str, code: str) -> None:
    norm = strip_dot_slash(raw_path.strip().strip('"').replace("\\", "/"))
    if not norm:
        return
    changed_set.add(norm)
    status_map.setdefault(norm, []).append(code)

for ln in Path(status_file).read_text(encoding="utf-8", errors="replace").splitlines():
    if not ln.strip():
        continue
    cols = ln.split("\t")
    if len(cols) < 2:
        continue
    st = cols[0].strip()
    if st.startswith("R") and len(cols) >= 3:
        record_status(cols[1], st)
        record_status(cols[2], st)
    elif st.startswith("C") and len(cols) >= 3:
        record_status(cols[2], st)
    else:
        record_status(cols[1], st)

for ln in Path(porcelain_file).read_text(encoding="utf-8", errors="replace").splitlines():
    if len(ln) < 4:
        continue
    xy = ln[:2]
    rest = ln[3:].strip()
    if xy == "??":
        record_status(rest, "??")
    elif " -> " in rest:
        for side in rest.split(" -> "):
            record_status(side, xy.strip())
    else:
        record_status(rest, xy.strip())

for ln in Path(changed_file).read_text(encoding="utf-8", errors="replace").splitlines():
    s = strip_dot_slash(ln.strip().replace("\\", "/"))
    if s:
        changed_set.add(s)

def exists_in_base(rel: str) -> bool:
    rc = subprocess.call(
        ["git", "-C", str(repo_root), "cat-file", "-e", f"{base_sha}:{rel}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return rc == 0

changed_files = sorted(changed_set)
blacklist_hits = []
exempted_brand_icons = []
for cf in changed_files:
    if not matches_rule_list(cf, rules):
        continue
    blacklist_hits.append(cf)

changed_pngs = [cf for cf in changed_files if cf.lower().endswith(".png")]
bl_ok = len(blacklist_hits) == 0
if bl_ok:
    bl_detail = f"0 blacklist hits (wave_scope={wave_scope})"
else:
    bl_detail = f"Blacklist touched: {', '.join(blacklist_hits)}"

# Gate 4: Banned-term scan (dynamic codepoints; zero banned literals in script)
def is_scan_target(rel: str) -> bool:
    norm = strip_dot_slash(rel.replace("\\", "/"))
    if norm.startswith("scripts/precheck.") or norm.startswith("tests/") or "/tests/" in norm:
        return False
    if norm.startswith("rust/crates/tpm-win/src/") and norm.endswith(".rs"):
        leaf = os.path.basename(norm)
        if leaf == "tests.rs" or leaf.endswith("_tests.rs") or leaf.endswith("_test.rs"):
            return False
        return True
    if norm.startswith("macos-app/Sources/") and norm.endswith(".swift"):
        return True
    if norm.startswith("site/src/"):
        return True
    if fnmatch.fnmatch(os.path.basename(norm), "README*.md") and "/" not in norm:
        return True
    return False

pat_arrow = re.escape(chr(0x2192))
pat_fourth = re.escape(chr(0x7F13) + chr(0x5B58) + chr(0x5199))
pat_oc = r"\b" + chr(0x4F) + chr(0x43) + r"\b"
banned_re = re.compile(f"({pat_arrow}|{pat_fourth}|{pat_oc})")

banned_hits = []
cur_file = ""
for ln in Path(diff_file).read_text(encoding="utf-8", errors="replace").splitlines():
    if ln.startswith("+++ b/"):
        cur_file = ln[6:].strip()
    elif ln.startswith("+++ /dev/null"):
        cur_file = ""
    elif ln.startswith("+") and not ln.startswith("+++") and cur_file and is_scan_target(cur_file):
        text = ln[1:]
        if not text.lstrip().startswith("//") and banned_re.search(text):
            banned_hits.append(f"{cur_file}: {text[:80]}")

for cf in Path(untracked_file).read_text(encoding="utf-8").splitlines():
    cf = cf.strip()
    if cf and is_scan_target(cf):
        p = repo_root / cf
        if p.is_file():
            for text in p.read_text(encoding="utf-8", errors="replace").splitlines():
                if not text.lstrip().startswith("//") and banned_re.search(text):
                    banned_hits.append(f"{cf}: {text[:80]}")

banned_ok = len(banned_hits) == 0

gates = {
    "fmt_clippy": {
        "passed": g1_ok == "true",
        "fmt_passed": fmt_ok == "true",
        "clippy_passed": clippy_ok == "true",
        "detail": fmt_detail,
    },
    "loc": {
        "passed": loc_ok,
        "total_over_600": total_over_600,
        "over_2000_count": len(over_2000),
        "detail": f"total_over_600={total_over_600} (<=3), over_2000={len(over_2000)}",
    },
    "blacklist": {
        "passed": bl_ok,
        "wave_scope": wave_scope,
        "changed_count": len(changed_files),
        "hits": blacklist_hits,
        "exempted_brand_icons": exempted_brand_icons,
        "detail": bl_detail,
    },
    "banned_terms": {
        "passed": banned_ok,
        "hits": banned_hits[:20],
        "detail": "0 banned-term hits" if banned_ok else f"Found {len(banned_hits)} banned-term hit(s)",
    },
    "oracle": {
        "passed": oracle_ok == "true",
        "passed_count": int(oracle_fixtures) if mode == "full" else int(oracle_count),
        "unit_tests_passed": int(oracle_count),
        "oracle_fixtures": int(oracle_fixtures),
        "oracle_diffs": int(oracle_diffs),
        "detail": oracle_detail,
    },
    "release_win": {
        "passed": rel_ok == "true",
        "status": rel_status,
        "bytes": int(rel_bytes),
        "detail": rel_detail,
    },
}

overall_passed = all(g["passed"] for g in gates.values())
receipt = {
    "base_ref": base_ref,
    "base_sha": base_sha,
    "head_sha": head_sha,
    "mode": mode,
    "wave_scope": wave_scope,
    "overall_passed": overall_passed,
    "gates": gates,
    "loc": {
        "scanned_rust": scanned_rust,
        "scanned_swift": scanned_swift,
        "rust_over_600": rust_over_600,
        "swift_over_600": swift_over_600,
        "total_over_600": total_over_600,
        "over_2000_count": len(over_2000),
        "over_600": over_600,
        "over_2000": over_2000,
    },
    "changed_pngs": changed_pngs,
    "exempted_brand_icons": exempted_brand_icons,
    "binary_sha256": binary_sha if binary_sha else None,
}
canonical = json.dumps(receipt, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
receipt_sha256 = hashlib.sha256(canonical).hexdigest()
receipt["receipt_sha256"] = receipt_sha256

out_path = Path(receipt_path_s)
out_path.parent.mkdir(parents=True, exist_ok=True)
out_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"PRECHECK overall_passed={str(overall_passed).lower()} mode={mode} wave_scope={wave_scope} exempted_brand_icons={len(exempted_brand_icons)} receipt={out_path} receipt_sha256={receipt_sha256}")
sys.exit(0 if overall_passed else 1)
PYEOF
