#!/usr/bin/env bash
# Reads Claude Code statusline JSON on stdin and saves only the plan limits.
# The server sends its own readings here too, in the same form, see server/usage.py.
# Usage: capture.sh [data_dir]
set -euo pipefail

data_dir="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/data}"
limits_file="$data_dir/limits.json"
mkdir -p "$data_dir"

tmp=$(mktemp "$data_dir/.limits.XXXXXX")
trap 'rm -f "$tmp"' EXIT

saved=$(jq -c '.windows // {}' "$limits_file" 2>/dev/null || true)
[ -n "$saved" ] || saved='{}'

# Usage only grows until a window resets, so a reading with an earlier reset, or
# the same reset and a lower percentage, comes from an idle session: ignore it.
# Compared as shown, in whole percents, because not every source is equally precise.
# jq -e fails when there are no limits in the input, which keeps the saved file.
if jq -e --argjson saved "$saved" '
  def is_stale($old):
    $old != null and
    ([.resets_at, (.used_percentage | round)] < [$old.resets_at, ($old.used_percentage | round)]);
  (.rate_limits // {})
  | {five_hour, seven_day}
  | with_entries(select(.value.used_percentage != null and .value.resets_at != null))
  | select(length > 0)
  | with_entries(
      .key as $key
      | .value |= if is_stale($saved[$key]) then $saved[$key]
                  else {used_percentage, resets_at, captured_at: (now | floor)} end)
  | {windows: ($saved + .)}
' >"$tmp"; then
  mv "$tmp" "$limits_file"
fi
