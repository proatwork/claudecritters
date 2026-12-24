"""Holds the permission prompts Claude Code is waiting on, so the phone can answer them.

The access code itself never travels over the network. The phone signs each answer with a key made
from it, over exactly the text it showed, so an answer cannot be forged, reused or moved to another command.
"""

import hashlib
import hmac
import json
import secrets
import threading
import time
import unicodedata
from pathlib import Path

from conversations import POLL_SECONDS, WAITING, WORKING

ALLOW = "allow"
DENY = "deny"
# The hook asks for the answer every second. When it stops, the prompt was answered on the Mac.
HOOK_POLL_SECONDS = 1
HOOK_GONE_SECONDS = 5
# One poll of the tracker can be from just before the prompt, so it takes longer than that to be sure.
NOT_WAITING_SECONDS = POLL_SECONDS + 1
# Until its next poll after an answer, the tracker still reports the conversation as waiting.
ANSWER_SETTLES_SECONDS = POLL_SECONDS + 2
REQUEST_ID_BYTES = 16
MAX_TEXT_LENGTH = 4000
# These need more than yes or no, so they can only be answered on the Mac.
UNSUPPORTED_TOOLS = {"AskUserQuestion", "ExitPlanMode"}

VIEW_KEY = "claudeboard view"
HOOK_KEY = "claudeboard hook"
DECIDE_KEY = "claudeboard decide"
RECEIPT = "taken"
OPEN = "open"

# Letters and symbols that are drawn as blank space.
BLANK_CHARACTERS = set("\u115f\u1160\u2800\u3164\uffa0")
RIGHT_TO_LEFT = {"R", "AL", "AN"}


def derive_key(access_code, purpose):
    return hmac.new(access_code.encode(), purpose.encode(), hashlib.sha256).hexdigest()


def sign_decision(decide_key, request_id, decision, folder, text):
    message = "\0".join((request_id, decision, folder, text))
    return hmac.new(decide_key.encode(), message.encode(), hashlib.sha256).hexdigest()


def sign_receipt(decide_key, request_id, decision):
    """Proves to the phone that its answer was taken, so nobody else on the network can claim that."""
    return hmac.new(decide_key.encode(), "\0".join((RECEIPT, request_id, decision)).encode(), hashlib.sha256).hexdigest()


def sign_open(decide_key, conversation_id, nonce):
    """The nonce is different for each tap, so a recorded one cannot be used again."""
    return hmac.new(decide_key.encode(), "\0".join((OPEN, conversation_id, nonce)).encode(), hashlib.sha256).hexdigest()


def is_plain(character):
    if character.isascii():
        return character.isprintable() or character == "\n"
    return (character.isprintable() and character not in BLANK_CHARACTERS
            and not unicodedata.category(character).startswith("M")
            and unicodedata.bidirectional(character) not in RIGHT_TO_LEFT)


def visible(text):
    """Escapes characters that are invisible or reorder text, so they cannot disguise a command."""
    return "".join(c if is_plain(c) else c.encode("unicode_escape").decode() for c in text)


def describe(tool_name, tool_input):
    """Returns everything the user would be approving. Only Claude's own description of a command is left out."""
    details = dict(tool_input)
    lines = []
    if tool_name == "Bash":
        lines.append(str(details.pop("command", "")))
        details.pop("description", None)
    else:
        lines.append(tool_name)
    for name, value in details.items():
        lines.append(f"{name}: {value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}")
    return visible("\n".join(lines))


class PermissionDesk:
    def __init__(self, clock=time.time, timer=time.monotonic, finished_step=lambda *step: None):
        self._finished_step = finished_step
        self._clock = clock
        # Not the clock, which can jump and drop a prompt that is still open.
        self._timer = timer
        self._lock = threading.Lock()
        self._requests = {}
        self._answered_at = {}

    def ask(self, session_id, cwd, tool_name, tool_input):
        """Returns the id of the new request, or None when it can only be answered on the Mac."""
        if tool_name in UNSUPPORTED_TOOLS:
            return None
        text = describe(tool_name, tool_input)
        if len(text) > MAX_TEXT_LENGTH:
            return None
        now = self._timer()
        # The same step can have been done before. Only a new result means that this prompt was answered.
        earlier_step = self._finished_step(session_id, tool_name, tool_input)
        request_id = secrets.token_hex(REQUEST_ID_BYTES)
        with self._lock:
            self._drop_abandoned(now)
            self._requests[request_id] = {
                "session_id": session_id,
                "step": (session_id, tool_name, tool_input),
                "earlier_step": earlier_step,
                "seen_waiting": False,
                "last_waiting": now,
                "folder": visible(Path(cwd).name),
                "text": text,
                "since": int(self._clock()),
                "last_poll": now,
                "decision": None,
            }
        return request_id

    def drop_answered(self, conversations):
        """Drops requests that were answered on the Mac. The desktop app does not stop the hook when that happens.

        The conversations are None when Claude Code could not be asked, which says nothing about who is waiting.
        """
        now = self._timer()
        waiting = {c["id"] for c in conversations or [] if c["state"] == WAITING}
        with self._lock:
            requests = [(key, request) for key, request in self._requests.items() if not request["decision"]]
        for request_id, request in requests:
            if request["session_id"] in waiting:
                request["seen_waiting"], request["last_waiting"] = True, now
            elif conversations is None:
                request["last_waiting"] = now
            stopped_waiting = request["seen_waiting"] and now - request["last_waiting"] >= NOT_WAITING_SECONDS
            # Not every kind of session reports that it is waiting, so the transcript counts too.
            if stopped_waiting or self._finished_step(*request["step"]) not in (None, request["earlier_step"]):
                with self._lock:
                    # The phone can have answered since the check above.
                    if not request["decision"]:
                        self._requests.pop(request_id, None)

    def poll(self, request_id):
        """Returns (still open, decision). A decision is handed over once."""
        now = self._timer()
        with self._lock:
            self._drop_abandoned(now)
            request = self._requests.get(request_id)
            if request is None:
                return False, None
            request["last_poll"] = now
            if request["decision"]:
                del self._requests[request_id]
            return True, request["decision"]

    def withdraw(self, request_id):
        with self._lock:
            self._requests.pop(request_id, None)

    def decide(self, decide_key, request_id, decision, signature):
        """Records the phone's answer. Returns False unless it is signed for this open, unanswered request."""
        if decision not in (ALLOW, DENY):
            return False
        now = self._timer()
        with self._lock:
            self._drop_abandoned(now)
            request = self._requests.get(request_id)
            if request is None or request["decision"]:
                return False
            expected = sign_decision(decide_key, request_id, decision, request["folder"], request["text"])
            if not hmac.compare_digest(expected.encode(), signature.encode()):
                return False
            request["decision"] = decision
            self._answered_at[request["session_id"]] = now
            return True

    def add_to(self, conversations):
        """Returns the conversations with the oldest unanswered request of each, marked as waiting."""
        now = self._timer()
        with self._lock:
            self._drop_abandoned(now)
            settling = {key for key, at in self._answered_at.items() if now - at < ANSWER_SETTLES_SECONDS}
            oldest = {}
            for request_id, request in self._requests.items():
                if not request["decision"]:
                    oldest.setdefault(request["session_id"], (request_id, request))
        return [self._current(c, oldest.get(c["id"]), c["id"] in settling) for c in conversations]

    def _current(self, conversation, request, is_settling):
        if request:
            return self._with_request(conversation, *request)
        if is_settling and conversation["state"] == WAITING:
            return {**conversation, "state": WORKING, "reason": None}
        return conversation

    @staticmethod
    def _with_request(conversation, request_id, request):
        return {
            **conversation,
            "state": WAITING,
            "reason": "permission prompt",
            "since": request["since"],
            "permission": {"id": request_id, "folder": request["folder"], "text": request["text"]},
        }

    def _drop_abandoned(self, now):
        self._requests = {
            key: request for key, request in self._requests.items() if now - request["last_poll"] < HOOK_GONE_SECONDS
        }
