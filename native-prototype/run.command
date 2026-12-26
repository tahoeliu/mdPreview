#!/bin/bash
set -euo pipefail
SOURCE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$SOURCE")"
SESSION="$(mktemp -d /tmp/mdpreview-native-ui.XXXXXX)"
APP="$SESSION/mdPreview Native.app"
cleanup() {
  /System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -u "$APP" >/dev/null 2>&1 || true
  rm -rf "$SESSION"
}
trap cleanup EXIT INT TERM
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/vendor"
touch "$SESSION/.metadata_never_index"
cp "$SOURCE/body.html" "$APP/Contents/Resources/body.html"
cp "$ROOT/vendor/marked.min.js" "$ROOT/vendor/purify.min.js" "$APP/Contents/Resources/vendor/"
cp -R "$ROOT/vendor/katex" "$APP/Contents/Resources/vendor/"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd"><plist version="1.0"><dict><key>CFBundleExecutable</key><string>mdPreviewNative</string><key>CFBundleIdentifier</key><string>local.mdpreview.nativeprototype</string><key>CFBundleName</key><string>mdPreview Native</string><key>CFBundlePackageType</key><string>APPL</string><key>NSHighResolutionCapable</key><true/><key>NSPrincipalClass</key><string>NSApplication</string></dict></plist>
PLIST
swiftc -swift-version 5 -framework Cocoa -framework WebKit "$SOURCE/main.swift" -o "$APP/Contents/MacOS/mdPreviewNative"
codesign --force --sign - "$APP" >/dev/null 2>&1
"$APP/Contents/MacOS/mdPreviewNative" "$@"
