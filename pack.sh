#!/usr/bin/env bash
# Builds both apps and packs them with their source and the manual into build/ClaudeCritters-share.zip, to send to somebody else.
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
build_dir="$project_dir/build"
zip="$build_dir/ClaudeCritters-share.zip"
# These are also the files for a release on GitHub. MANUAL.md uses the same names.
mac_zip="$build_dir/ClaudeCritters-mac.zip"
apk="$build_dir/ClaudeCritters-android.apk"
# Only what is listed here is packed, so the PIN and keys in data/ and the real conversations in screenshots/ stay out.
sources=(server collector mac android art .gitignore pack.sh MANUAL.md README.md LICENSE)

"$project_dir/mac/build.sh"
(cd "$project_dir/android" && ./gradlew assembleRelease)

staging_dir="$(mktemp -d)"
trap 'rm -rf "$staging_dir"' EXIT
package="$staging_dir/ClaudeCritters"
mkdir -p "$package/source" "$build_dir"

cp "$project_dir/MANUAL.md" "$package/"
# Still zipped, so that no other tool can break the app's signature on the way.
cp "$project_dir/mac/build/ClaudeCritters.zip" "$mac_zip"
cp "$project_dir/android/app/build/outputs/apk/release/app-release.apk" "$apk"
cp "$mac_zip" "$apk" "$package/"
for source in "${sources[@]}"; do
  rsync -a --exclude build/ --exclude .gradle/ --exclude .kotlin/ --exclude .idea/ --exclude __pycache__/ \
    --exclude local.properties --exclude .DS_Store "$project_dir/$source" "$package/source/"
done

rm -f "$zip"
ditto -c -k --norsrc --keepParent "$package" "$zip"
echo "Packed $zip"
