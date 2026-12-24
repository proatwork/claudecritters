"""Keeps the saved plan limits current, also when no Claude Code session in a terminal reports them."""

import json
import subprocess
import time
from datetime import datetime
from pathlib import Path

REFRESH_SECONDS = 5 * 60
COMMAND_TIMEOUT_SECONDS = 10
CAPTURE = Path(__file__).resolve().parent.parent / "collector" / "capture.sh"
WINDOWS = ("five_hour", "seven_day")
# Asks nothing of the model, so it uses no tokens. It loads no settings, so no hooks run, and saves no session.
USAGE_OPTIONS = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                 "--no-session-persistence", "--strict-mcp-config", "--setting-sources", ""]
USAGE_REQUEST = {"type": "control_request", "request_id": "usage", "request": {"subtype": "get_usage"}}


def read_limits(claude_path):
    """Returns the current limits as the statusline reports them. This request is not documented and may change.

    Raises OSError, SubprocessError, ValueError, KeyError, TypeError or AttributeError.
    """
    result = subprocess.run([claude_path, *USAGE_OPTIONS], input=json.dumps(USAGE_REQUEST) + "\n",
                            capture_output=True, text=True, check=True, timeout=COMMAND_TIMEOUT_SECONDS)
    messages = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
    answer = next((m["response"] for m in messages if m.get("type") == "control_response"), None)
    if answer is None or answer["subtype"] != "success":
        raise ValueError(f"no usage in the answer: {answer}")
    limits = answer["response"]["rate_limits"]
    # A window that has not started has no reset time.
    return {
        name: {
            # The rounded number, as the Claude app shows it. A more precise one can be lower than what is
            # saved already, and capture.sh would take it for an old reading.
            "used_percentage": limits[name]["utilization"],
            "resets_at": round(datetime.fromisoformat(limits[name]["resets_at"]).timestamp()),
        }
        for name in WINDOWS if limits[name] and limits[name]["resets_at"]
    }


def save_limits(limits, data_dir):
    result = subprocess.run(["bash", str(CAPTURE), str(data_dir)], input=json.dumps({"rate_limits": limits}),
                            capture_output=True, text=True, check=True, timeout=COMMAND_TIMEOUT_SECONDS)
    # The script also succeeds when jq is missing or fails, and saves nothing then.
    if result.stderr:
        raise ValueError(result.stderr.strip())


class UsageRefresher:
    def __init__(self, claude_path, data_dir, clock=time.time):
        self._claude_path = claude_path
        self._data_dir = data_dir
        self._clock = clock
        self._last_try = None
        self._was_failing = False

    def refresh_if_due(self):
        """Never raises, so the caller can go on with its other work. After a failure the saved limits stay."""
        # The clock goes on while the Mac sleeps, so this is due right after a long sleep. It can also be set back.
        now = self._clock()
        if self._last_try is not None and 0 <= now - self._last_try < REFRESH_SECONDS:
            return
        self._last_try = now
        try:
            save_limits(read_limits(self._claude_path), self._data_dir)
            self._was_failing = False
        except Exception as error:  # Unexpected output must not stop the caller.
            if not self._was_failing:
                print(f"Cannot refresh the limits: {error!r}", flush=True)
            self._was_failing = True
