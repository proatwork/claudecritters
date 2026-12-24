"""Tracks open Claude Code conversations and which ones need the user."""

import json
import subprocess
import threading
import time
from pathlib import Path

POLL_SECONDS = 5
COMMAND_TIMEOUT_SECONDS = 10
# A finished conversation stops asking for attention after this long.
FINISHED_SECONDS = 30 * 60

WAITING = "waiting"
FINISHED = "finished"
WORKING = "working"
IDLE = "idle"


def list_sessions(claude_path):
    """Returns the active sessions reported by Claude Code. Raises OSError, SubprocessError or ValueError."""
    result = subprocess.run([claude_path, "agents", "--json"], stdin=subprocess.DEVNULL, capture_output=True,
                            text=True, check=True, timeout=COMMAND_TIMEOUT_SECONDS)
    return json.loads(result.stdout)


class ConversationTracker:
    """Turns session snapshots into states.

    Claude Code reports only the current status, so "finished" is worked out here
    from a session going idle after this tracker saw it working or waiting.
    """

    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._conversations = {}
        self._pids = {}
        self._available = False

    def update(self, sessions):
        now = int(self._clock())
        with self._lock:
            self._conversations = {
                session["sessionId"]: self._track(session, now) for session in sessions if "sessionId" in session
            }
            self._pids = {session["sessionId"]: session.get("pid") for session in sessions if "sessionId" in session}
            self._available = True

    def mark_seen(self, session_id):
        """A finished conversation that the user has seen needs no more attention."""
        with self._lock:
            conversation = self._conversations.get(session_id)
            if conversation and conversation["state"] == FINISHED:
                self._conversations[session_id] = {**conversation, "state": IDLE, "since": int(self._clock())}

    def mark_unavailable(self):
        with self._lock:
            self._available = False

    def snapshot(self):
        """Returns the conversations, or None when Claude Code could not be asked."""
        with self._lock:
            return list(self._conversations.values()) if self._available else None

    def pids(self):
        """Returns the process of each conversation."""
        with self._lock:
            return dict(self._pids)

    def _track(self, session, now):
        previous = self._conversations.get(session["sessionId"])
        # A background session can be blocked on the user without a "waiting" status.
        status = "waiting" if session.get("state") == "blocked" else session.get("status")
        state = self._state(status, previous, now)
        same_state = previous is not None and previous["state"] == state
        folder = Path(session.get("cwd", "")).name
        return {
            "id": session["sessionId"],
            "name": session.get("name") or folder,
            "folder": folder,
            "state": state,
            "reason": session.get("waitingFor") if state == WAITING else None,
            "since": previous["since"] if same_state else now,
        }

    @staticmethod
    def _state(status, previous, now):
        if status == "waiting":
            return WAITING
        if status == "busy":
            return WORKING
        if previous is None or previous["state"] == IDLE:
            return IDLE
        if previous["state"] == FINISHED and now - previous["since"] >= FINISHED_SECONDS:
            return IDLE
        return FINISHED


def never_seen(session_id, since):
    return False


def poll_once(tracker, claude_path, is_seen=never_seen):
    """Updates the tracker. Returns the error if that failed, else None."""
    try:
        tracker.update(list_sessions(claude_path))
        for conversation in tracker.snapshot():
            if conversation["state"] == FINISHED and is_seen(conversation["id"], conversation["since"]):
                tracker.mark_seen(conversation["id"])
        return None
    except Exception as error:  # Unexpected output must not stop polling and leave old data up.
        tracker.mark_unavailable()
        return error


def poll_forever(tracker, claude_path, refresh_usage, is_seen=never_seen):
    """Calls refresh_usage() between two polls. It runs Claude Code, which would be listed as a conversation meanwhile."""
    was_failing = False
    while True:
        error = poll_once(tracker, claude_path, is_seen)
        if error and not was_failing:
            print(f"Cannot list conversations: {error!r}", flush=True)
        was_failing = error is not None
        started = time.monotonic()
        refresh_usage()
        # The polls stay evenly spaced, because permissions.py counts on that to tell that a prompt was answered.
        time.sleep(max(0, POLL_SECONDS - (time.monotonic() - started)))
