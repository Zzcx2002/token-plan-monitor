#!/bin/bash
set -euo pipefail

export PATH="$HOME/.cargo/bin:$PATH"
export MACOSX_DEPLOYMENT_TARGET=14.0

APP_OUT="${1:-/tmp/tpm_m1_preview/TokenPlanMonitor.app}"

# Never touch the installed application or install location.
case "$APP_OUT" in
  /Applications|/Applications/*)
    echo "Refusing to write to /Applications: $APP_OUT" >&2
    exit 1
    ;;
esac
case "$APP_OUT" in
  "$HOME"/Applications/*|"$HOME"/Applications)
    echo "Refusing to write to user Applications: $APP_OUT" >&2
    exit 1
    ;;
esac
case "$APP_OUT" in
  *.app) ;;
  *)
    echo "Output path must end with .app: $APP_OUT" >&2
    exit 1
    ;;
esac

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

# 1) Build aarch64-apple-darwin static libtpm_ffi.a with deployment target 14.0.
(cd "$REPO_ROOT/rust" && cargo build --release -p tpm-ffi --locked --target aarch64-apple-darwin)
TARGET_ROOT="${CARGO_TARGET_DIR:-$REPO_ROOT/rust/target}"
LIB_FFI="$TARGET_ROOT/aarch64-apple-darwin/release/libtpm_ffi.a"
if [ ! -f "$LIB_FFI" ]; then
  echo "Missing $LIB_FFI" >&2
  exit 1
fi

# 2) Build SwiftPM release binary for macOS 14.0.
if [ -n "${SWIFT_SCRATCH_PATH:-}" ]; then
  (cd "$MACOS_APP_DIR" && MACOSX_DEPLOYMENT_TARGET=14.0 swift build -c release --scratch-path "$SWIFT_SCRATCH_PATH")
  BIN_DIR="$(cd "$MACOS_APP_DIR" && swift build -c release --scratch-path "$SWIFT_SCRATCH_PATH" --show-bin-path)"
else
  (cd "$MACOS_APP_DIR" && MACOSX_DEPLOYMENT_TARGET=14.0 swift build -c release)
  BIN_DIR="$(cd "$MACOS_APP_DIR" && swift build -c release --show-bin-path)"
fi
BIN_PATH="$BIN_DIR/TokenPlanMonitor"
if [ ! -x "$BIN_PATH" ]; then
  echo "Missing SwiftPM binary $BIN_PATH" >&2
  exit 1
fi

# 3) Assemble the .app bundle.
rm -rf "$APP_OUT"
mkdir -p \
  "$APP_OUT/Contents/MacOS" \
  "$APP_OUT/Contents/Resources/brand_icons" \
  "$APP_OUT/Contents/Resources/app_icons" \
  "$APP_OUT/Contents/Resources/icon_composer"
cp "$BIN_PATH" "$APP_OUT/Contents/MacOS/TokenPlanMonitor"
chmod +x "$APP_OUT/Contents/MacOS/TokenPlanMonitor"

cat > "$APP_OUT/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>zh_CN</string>
  <key>CFBundleDisplayName</key>
  <string>Token Plan Monitor</string>
  <key>CFBundleExecutable</key>
  <string>TokenPlanMonitor</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>com.zzcx2002.tokenplanmonitor</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>TokenPlanMonitor</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${APP_VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${APP_VERSION}</string>
  <key>LSMinimumSystemVersion</key>
  <string>14.0</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSPrincipalClass</key>
  <string>NSApplication</string>
</dict>
</plist>
PLIST

# 4) Bundle pre-generated E-Glass AppIcon.icns (zero actool dependency), with sips+iconutil fallback.
PREGEN_ICNS="$MACOS_APP_DIR/Resources/AppIcon.icns"
if [ -f "$PREGEN_ICNS" ]; then
  cp "$PREGEN_ICNS" "$APP_OUT/Contents/Resources/AppIcon.icns"
  echo "APP_ICON_SOURCE=pregen-icns"
else
  ICONSET="$(mktemp -d)/AppIcon.iconset"
  mkdir -p "$ICONSET"
  OPTICAL_SVG="$REPO_ROOT/assets/brand/app_icon_optical_16.svg"
  MASTER_SVG="$REPO_ROOT/assets/brand/app_icon_master.svg"
  MASTER_PNG="$REPO_ROOT/assets/brand/app_icon_1024.png"
  sips -s format png -z 16 16 "$OPTICAL_SVG" --out "$ICONSET/icon_16x16.png" >/dev/null
  sips -s format png -z 32 32 "$OPTICAL_SVG" --out "$ICONSET/icon_16x16@2x.png" >/dev/null
  cp "$ICONSET/icon_16x16@2x.png" "$ICONSET/icon_32x32.png"
  sips -s format png -z 64 64 "$MASTER_SVG" --out "$ICONSET/icon_32x32@2x.png" >/dev/null
  sips -s format png -z 128 128 "$MASTER_SVG" --out "$ICONSET/icon_128x128.png" >/dev/null
  sips -z 256 256 "$MASTER_PNG" --out "$ICONSET/icon_128x128@2x.png" >/dev/null
  cp "$ICONSET/icon_128x128@2x.png" "$ICONSET/icon_256x256.png"
  sips -z 512 512 "$MASTER_PNG" --out "$ICONSET/icon_256x256@2x.png" >/dev/null
  cp "$ICONSET/icon_256x256@2x.png" "$ICONSET/icon_512x512.png"
  cp "$MASTER_PNG" "$ICONSET/icon_512x512@2x.png"
  iconutil -c icns "$ICONSET" -o "$APP_OUT/Contents/Resources/AppIcon.icns"
  rm -rf "$(dirname "$ICONSET")"
  echo "APP_ICON_SOURCE=iconutil-fallback"
fi

# 4b) Bundle E-Glass runtime app_icons PNGs and Icon Composer 3-layer SVG templates.
APP_ICON_COUNT=0
for png in "$MACOS_APP_DIR"/Resources/app_icons/*.png; do
  [ -f "$png" ] || continue
  cp "$png" "$APP_OUT/Contents/Resources/app_icons/"
  APP_ICON_COUNT=$((APP_ICON_COUNT + 1))
done
if [ "$APP_ICON_COUNT" -eq 0 ]; then
  echo "Expected runtime app_icons PNGs in $MACOS_APP_DIR/Resources/app_icons" >&2
  exit 1
fi

COMPOSER_COUNT=0
for svg in "$MACOS_APP_DIR"/Resources/icon_composer/*.svg; do
  [ -f "$svg" ] || continue
  cp "$svg" "$APP_OUT/Contents/Resources/icon_composer/"
  COMPOSER_COUNT=$((COMPOSER_COUNT + 1))
done
if [ "$COMPOSER_COUNT" -ne 7 ]; then
  echo "Expected 7 Icon Composer SVGs, bundled $COMPOSER_COUNT" >&2
  exit 1
fi

# 5) Bundle all 48 brand PNGs (read-only copy), mock JSON, and notices.
BRAND_COUNT=0
for png in "$REPO_ROOT"/assets/brand_icons/*.png; do
  cp "$png" "$APP_OUT/Contents/Resources/brand_icons/"
  BRAND_COUNT=$((BRAND_COUNT + 1))
done
if [ "$BRAND_COUNT" -ne 48 ]; then
  echo "Expected 48 brand PNGs, bundled $BRAND_COUNT" >&2
  exit 1
fi
cp "$REPO_ROOT/THIRD_PARTY_NOTICES.md" "$APP_OUT/Contents/Resources/THIRD_PARTY_NOTICES.md"

# 6) Ad-hoc sign and strictly verify.
codesign --force --deep --sign - "$APP_OUT"
codesign --verify --deep --strict "$APP_OUT"
echo "APP_VERSION=$APP_VERSION"
echo "BUILT_APP=$APP_OUT"
echo "BUNDLED_BRAND_PNGS=$BRAND_COUNT"
echo "BUNDLED_APP_ICONS=$APP_ICON_COUNT"
echo "BUNDLED_ICON_COMPOSER_SVGS=$COMPOSER_COUNT"
