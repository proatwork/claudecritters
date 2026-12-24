"""Works out which regular Claude chats and projects need the user, from what the Claude app has stored."""

import re
import struct
import threading
import time
from datetime import datetime, timezone

from claude_cache import ChatFile
from conversations import FINISHED, POLL_SECONDS, WORKING

FOLDER = "Claude chat"
PROJECT_FOLDER = "Claude project"
# Tells the phone to draw a chat and not a Claude Code session. Talking to a project is a chat too.
KIND = "chat"
UNNAMED = "New chat"
# The app updates the file all the time. An old one is from before it was closed, and may be wrong by now.
FRESH_SECONDS = 10 * 60
# A reply nobody has read stops asking for attention after this long.
UNREAD_SECONDS = 24 * 60 * 60
# The app can miss the end of a reply, so a chat does not stay working forever.
WORKING_SECONDS = 10 * 60
# Being in the chat when the reply ends gives both times almost the same value.
READ_MARGIN_SECONDS = 2
# The app gives a prompt that was just sent a time in milliseconds. Times from claude.ai are more precise,
# and also change when a chat is only renamed.
SENT_FROM_APP = re.compile(r".*:\d\d\.\d{1,3}Z")
TIME = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.\d+)?(?:Z|\+00:00)")


def seconds(text):
    """Returns the Unix time of a time from claude.ai in whole seconds, or 0 when there is none."""
    match = TIME.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        return 0
    try:
        return int(datetime.strptime(match.group(1), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp())
    except ValueError:  # Such as month 13. One bad record must not hide the others.
        return 0


class ChatTracker:
    def __init__(self, clock=time.time):
        self._clock = clock
        self._lock = threading.Lock()
        self._sent = {}
        self._conversations = []

    def update(self, chats, projects=()):
        """Takes every copy of every chat and project that the app has. The copies are not all equally new."""
        now = int(self._clock())
        copies = {}
        for chat in chats:
            if isinstance(chat["uuid"], str):
                copies.setdefault(chat["uuid"], []).append(chat)
        conversations = [self._conversation(chat_id, group, now) for chat_id, group in copies.items()]
        project_copies = {}
        for project in projects:
            if isinstance(project["id"], str):
                project_copies.setdefault(project["id"], []).append(project)
        conversations += [self._project(project_id, group, now) for project_id, group in project_copies.items()]
        with self._lock:
            self._conversations = [c for c in conversations if c]

    def snapshot(self):
        """Returns the chats that are working, and chats and projects with something unread."""
        with self._lock:
            return list(self._conversations)

    def _conversation(self, chat_id, copies, now):
        if any(chat.get("is_archived") for chat in copies):
            return None
        settled = max(seconds(chat.get("last_settled_at")) for chat in copies)
        read = max(seconds(chat.get("last_read_at")) for chat in copies)
        for chat in copies:
            if isinstance(chat["updated_at"], str) and SENT_FROM_APP.fullmatch(chat["updated_at"]):
                # Remembered, because the app puts the old time back while Claude is still writing.
                self._sent[chat_id] = max(self._sent.get(chat_id, 0), seconds(chat["updated_at"]))
        sent = self._sent.get(chat_id, 0)
        if sent > settled and now - sent < WORKING_SECONDS:
            state, since = WORKING, sent
        elif settled - read > READ_MARGIN_SECONDS and now - settled < UNREAD_SECONDS:
            state, since = FINISHED, settled
        else:
            return None
        newest = max(copies, key=lambda chat: seconds(chat["updated_at"]))
        return conversation(chat_id, newest["name"], FOLDER, state, since)

    @staticmethod
    def _project(project_id, copies, now):
        """The app does not store whether a project is working, only whether it has a message nobody has read."""
        if any(project.get("archived_at") or project.get("disabled_at") for project in copies):
            return None
        since = max(seconds(project["last_message_at"]) for project in copies)
        newest = [project for project in copies if seconds(project["last_message_at"]) == since]
        # Reading changes only the flag, so of equally new copies the one that was read is right.
        if not all(project["has_unread"] is True for project in newest) or now - since >= UNREAD_SECONDS:
            return None
        return conversation(project_id, newest[0]["name"], PROJECT_FOLDER, FINISHED, since)


def conversation(conversation_id, name, folder, state, since):
    """Returns what ConversationTracker returns for a Claude Code session."""
    return {
        "id": conversation_id,
        "name": (name.strip() if isinstance(name, str) else "") or UNNAMED,
        "folder": folder,
        "kind": KIND,
        "state": state,
        "reason": None,
        "since": since,
    }


def poll_chats_once(tracker, chat_file, clock=time.time):
    """Updates the tracker. Returns the error if that failed, else None."""
    try:
        records, written_at = chat_file.read()
        tracker.update(*records if clock() - written_at < FRESH_SECONDS else ([], []))
        return None
    except (OSError, ValueError, KeyError, TypeError, IndexError, RecursionError, struct.error) as error:
        tracker.update([])
        return error


def poll_chats_forever(tracker):
    chat_file = ChatFile()
    was_failing = False
    while True:
        error = poll_chats_once(tracker, chat_file)
        if error and not was_failing:
            print(f"Cannot read chats of the Claude app: {error!r}", flush=True)
        was_failing = error is not None
        time.sleep(POLL_SECONDS)
