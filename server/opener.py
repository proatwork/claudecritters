"""Brings a conversation to the front on this Mac.

The Claude app's link and session files are not documented and may change. Then only the app itself is opened.
"""

import json
import re
import subprocess
from pathlib import Path

OPEN = "/usr/bin/open"
PS = "/bin/ps"
COMMAND_TIMEOUT_SECONDS = 5
DESKTOP_SESSIONS_DIR = Path.home() / "Library" / "Application Support" / "Claude" / "claude-code-sessions"
# Claude's own Dock menu uses this link. "claude://resume" would take over a session that runs in a terminal.
DESKTOP_LINK = "claude://code/continue?session="
DESKTOP_ID = re.compile(r"local_[A-Za-z0-9-]{1,64}")
# This one is documented: support.claude.com/en/articles/14729294-open-claude-desktop-with-a-link
CHAT_LINK = "claude://claude.ai/chat/"
# Not documented. The app itself uses this address for its projects.
PROJECT_LINK = "claude://claude.ai/code/project/"
PROJECT_ID = re.compile(r"chan_[A-Za-z0-9]{1,64}")
CHAT_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
APP_PATH = re.compile(r"(/.+?\.app)/")


def open_conversation(session_id, pid, sessions_dir=DESKTOP_SESSIONS_DIR, run=subprocess.run):
    """Returns whether something was opened."""
    try:
        desktop_id = find_desktop_id(session_id, sessions_dir)
        if desktop_id:
            command = [OPEN, DESKTOP_LINK + desktop_id]
        else:
            app = find_app(pid, run)
            if app is None:
                return False
            command = [OPEN, "-a", app]
        return run(command, stdin=subprocess.DEVNULL, timeout=COMMAND_TIMEOUT_SECONDS).returncode == 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def open_chat(chat_id, run=subprocess.run):
    """Returns whether the regular chat or project was opened."""
    if CHAT_ID.fullmatch(chat_id):
        link = CHAT_LINK + chat_id
    elif PROJECT_ID.fullmatch(chat_id):
        link = PROJECT_LINK + chat_id
    else:
        return False
    try:
        return run([OPEN, link], stdin=subprocess.DEVNULL, timeout=COMMAND_TIMEOUT_SECONDS).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find_desktop_id(session_id, sessions_dir):
    """Returns the Claude app's own id for the session, or None when it runs somewhere else."""
    for path in sessions_dir.glob("*/*/local_*.json"):
        try:
            content = path.read_bytes()
            # There are hundreds of large files, so only the likely ones are parsed.
            if session_id.encode() not in content:
                continue
            record = json.loads(content)
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("cliSessionId") == session_id and DESKTOP_ID.fullmatch(path.stem):
            return path.stem
    return None


def find_app(pid, run):
    """Returns the outermost app that the process runs in, such as the terminal."""
    app = None
    while isinstance(pid, int) and pid > 1:
        result = run([PS, "-o", "ppid=,comm=", "-p", str(pid)], stdin=subprocess.DEVNULL, capture_output=True,
                     text=True, timeout=COMMAND_TIMEOUT_SECONDS)
        parent, _, command = result.stdout.strip().partition(" ")
        if not parent:
            break
        match = APP_PATH.match(command.strip())
        app = match.group(1) if match else app
        pid = int(parent)
    return app
