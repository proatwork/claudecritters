"""Works out whether the user has seen a finished conversation in the Claude app on this Mac.

The app's session files and log are not documented and may change. Then nothing counts as seen, and the phone keeps
showing that the conversation is done.
"""

import mmap
import re
import subprocess
import time
from pathlib import Path

from opener import COMMAND_TIMEOUT_SECONDS, DESKTOP_SESSIONS_DIR, find_desktop_id

LSAPPINFO = "/usr/bin/lsappinfo"
IOREG = "/usr/sbin/ioreg"
CLAUDE_BUNDLE_ID = "com.anthropic.claudefordesktop"
LOGS_DIR = Path.home() / "Library" / "Logs" / "Claude"
# The app starts a new log when this one is full, and renames the old one.
LOG_NAMES = ("main.log", "main1.log")
# The app writes this when another conversation is opened, with "null" when none is.
OPENED_MARK = b"[CCD] LocalSessions.setFocusedSession: sessionId="
OPENED_ID = re.compile(rb"[\w-]+")
MAX_ID_BYTES = 100
IDLE_TIME = re.compile(r'"HIDIdleTime" = (\d+)')
NANOSECONDS = 1_000_000_000


def is_seen(session_id, since, sessions_dir=DESKTOP_SESSIONS_DIR, logs_dir=LOGS_DIR, run=subprocess.run,
            clock=time.time):
    """Returns whether the user has the conversation in front of them, and it finished at this time.

    The user may have walked away from it, so it takes a key press or mouse movement after the end. The time at which
    the app says it was last focused is no use, because that also changes when nobody looks.
    """
    try:
        if not is_claude_in_front(run) or clock() - idle_seconds(run) <= since:
            return False
        desktop_id = find_desktop_id(session_id, sessions_dir)
        return desktop_id is not None and desktop_id == open_desktop_id(logs_dir)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def is_claude_in_front(run):
    front = output_of([LSAPPINFO, "front"], run).strip()
    return f'"{CLAUDE_BUNDLE_ID}"' in output_of([LSAPPINFO, "info", "-only", "bundleid", front], run)


def idle_seconds(run):
    """Returns how long ago the keyboard or mouse was last used."""
    match = IDLE_TIME.search(output_of([IOREG, "-c", "IOHIDSystem", "-r", "-d", "1"], run))
    if match is None:
        raise ValueError("no idle time")
    return int(match.group(1)) / NANOSECONDS


def output_of(command, run):
    return run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=True,
               timeout=COMMAND_TIMEOUT_SECONDS).stdout


def open_desktop_id(logs_dir):
    """Returns the app's id for the conversation it shows, or None when it shows something else or that is not known."""
    for name in LOG_NAMES:
        try:
            with open(logs_dir / name, "rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as log:
                at = log.rfind(OPENED_MARK)
                if at < 0:
                    continue
                start = at + len(OPENED_MARK)
                match = OPENED_ID.match(log[start:start + MAX_ID_BYTES])
                return match.group().decode() if match else None
        except (FileNotFoundError, ValueError):  # An empty file cannot be mapped.
            continue
    return None
