#!/usr/bin/env bash
# Builds mac/build/ClaudeCritters.app, a menu bar app that runs its own copy of server/server.py.
# Also zips it, to send to somebody else.
set -euo pipefail

mac_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
project_dir="$(dirname "$mac_dir")"
app="$mac_dir/build/ClaudeCritters.app"
zip="$mac_dir/build/ClaudeCritters.zip"
# The first version with jq, which collector/capture.sh needs.
min_macos="15.0"
architectures=(arm64 x86_64)

rm -rf "$app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
# Made from AppIcon.svg.
cp "$mac_dir/AppIcon.icns" "$app/Contents/Resources/"
# In the same places as in the project, because the server looks for the collector next to its own folder.
mkdir "$app/Contents/Resources/server" "$app/Contents/Resources/collector"
for file in "$project_dir"/server/*.py; do
  [[ "$(basename "$file")" == test_* ]] || cp "$file" "$app/Contents/Resources/server/"
done
cp "$project_dir/collector/capture.sh" "$app/Contents/Resources/collector/"

thin_dir="$(mktemp -d)"
trap 'rm -rf "$thin_dir"' EXIT
for architecture in "${architectures[@]}"; do
  swiftc -O -swift-version 5 -parse-as-library -target "$architecture-apple-macosx$min_macos" \
    "$mac_dir"/*.swift -o "$thin_dir/$architecture"
done
lipo -create "$thin_dir"/* -output "$app/Contents/MacOS/ClaudeCritters"

plist="$app/Contents/Info.plist"
plutil -create xml1 "$plist"
# Still the first name, because macOS keeps the settings under it.
plutil -insert CFBundleIdentifier -string dev.claudeboard.server "$plist"
plutil -insert CFBundleName -string ClaudeCritters "$plist"
plutil -insert CFBundleExecutable -string ClaudeCritters "$plist"
plutil -insert CFBundleIconFile -string AppIcon "$plist"
plutil -insert CFBundlePackageType -string APPL "$plist"
plutil -insert CFBundleShortVersionString -string 1.0 "$plist"
plutil -insert CFBundleVersion -string 1 "$plist"
plutil -insert LSMinimumSystemVersion -string "$min_macos" "$plist"
plutil -insert LSUIElement -bool true "$plist"
codesign --force --sign - "$app"
rm -f "$zip"
ditto -c -k --keepParent "$app" "$zip"
echo "Built $app and $zip"
