"""Serves Claude plan limits and open conversations to the phone app, and passes its answers to Claude Code."""

import argparse
import base64
import hmac
import json
import math
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from activity import (current_activity, current_excerpt, current_excerpt_time, finished_step, last_message_time,
                      running_subagents)
from certificate import can_serve, fingerprint, new_certificate, tls_context
from chats import ChatTracker, poll_chats_forever
from conversations import IDLE, WORKING, ConversationTracker, poll_forever
from demo import demo_activity, demo_excerpt, demo_excerpt_time, demo_open, demo_subagents, play_forever
from opener import open_chat, open_conversation
from pairing import MAX_CODE_BYTES, Pairing, is_pin, new_pin
from permissions import DECIDE_KEY, HOOK_KEY, VIEW_KEY, PermissionDesk, derive_key, sign_open, sign_receipt
from seen import is_seen
from usage import UsageRefresher

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 4870
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
LIMITS_FILE_NAME = "limits.json"
ACCESS_CODE_FILE_NAME = "access-code"
PIN_FILE_NAME = "pin"
CERTIFICATE_FILE_NAME = "certificate.pem"
# Written by the Mac app while its slider moves, see Server.swift.
BRIGHTNESS_FILE_NAME = "brightness"
# The phone follows the light in the room. This makes it dimmer (down to -1) or brighter (up to 1) than that.
DEFAULT_BRIGHTNESS = 0.0
MAX_BRIGHTNESS = 1.0
# Long enough that it cannot be guessed from the keys and signatures sent over the network.
ACCESS_CODE_BYTES = 10
ACCESS_CODE_LENGTH = 16
VIEW_KEY_HEADER = "X-View-Key"
HOOK_KEY_HEADER = "X-Hook-Key"
DASHBOARD_PATH = "/dashboard"
PERMISSIONS_PATH = "/permissions"
DECISIONS_PATH = "/decisions"
PAIR_PATH = "/pair"
OPEN_PATH = "/open"
LOOPBACK_ADDRESS = "127.0.0.1"
# The first byte of every TLS connection. No HTTP request starts with it.
TLS_HANDSHAKE = b"\x16"
MAX_BODY_BYTES = 64 * 1024
CLIENT_TIMEOUT_SECONDS = 10
# An idle conversation is no longer shown when its last message is older than this. The Mac app passes its own setting.
DEFAULT_HIDE_IDLE_DAYS = 2
SECONDS_PER_DAY = 24 * 60 * 60
DEFAULT_CLAUDE_PATH = Path.home() / ".local" / "bin" / "claude"
DEFAULT_SHELL = "/bin/zsh"
SHELL_TIMEOUT_SECONDS = 10


def shell_path():
    """Returns the PATH of the user's terminal. An app that is not started from there gets a much shorter one."""
    try:
        # Interactive, because that is where installers such as nvm add themselves. In its own session, so that
        # the shell cannot take over the terminal the server may run in.
        # Into a file, because a program that the shell leaves running would keep a pipe open.
        with tempfile.TemporaryFile("w+", errors="replace") as output:
            subprocess.run([os.environ.get("SHELL", DEFAULT_SHELL), "-lic", "/usr/bin/env"],
                           stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
                           timeout=SHELL_TIMEOUT_SECONDS, start_new_session=True)
            output.seek(0)
            lines = output.read().splitlines()
    except (OSError, subprocess.SubprocessError):
        return None
    paths = [line[len("PATH="):] for line in lines if line.startswith("PATH=")]
    return paths[-1] if paths else None


def add_folder_to_path(command):
    """Some installs of Claude Code need node, which is in the same folder then."""
    os.environ["PATH"] = os.pathsep.join([os.environ.get("PATH", os.defpath), str(Path(command).parent)])


def find_claude(default=DEFAULT_CLAUDE_PATH):
    """Returns the path to the claude command, or the default one when it is nowhere to be found."""
    found = shutil.which("claude") or shutil.which(str(default))
    if found:
        return found
    path = shell_path()
    found = shutil.which("claude", path=path) if path else None
    if found:
        # Some installs of Claude Code need other commands from there, such as node.
        os.environ["PATH"] = path
        return found
    print("Cannot find Claude Code. Install it, then restart the server", flush=True)
    return str(default)


def load_secret(path, is_usable, create):
    """Returns the saved secret, creating one readable only by the user when there is no usable one."""
    try:
        secret = path.read_text().strip()
        if is_usable(secret):
            return secret
        print(f"Replacing {path}: what it held cannot be used", flush=True)
    except FileNotFoundError:
        pass
    secret = create()
    path.parent.mkdir(parents=True, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        os.fchmod(file.fileno(), 0o600)  # The file may have been there already, readable by others.
        file.write(secret + "\n")
    return secret


def load_access_code(path, is_exposed=False):
    """Shorter codes are from before the phone could answer prompts. They were sent over the network, so they go."""
    return load_secret(path, lambda code: not is_exposed and ACCESS_CODE_LENGTH <= len(code.encode()) <= MAX_CODE_BYTES,
                       lambda: base64.b32encode(secrets.token_bytes(ACCESS_CODE_BYTES)).decode().lower())


def load_pin(path):
    return load_secret(path, is_pin, new_pin)


def load_certificate(path):
    return load_secret(path, lambda _: can_serve(path), new_certificate)


def load_brightness(path):
    """A setting that cannot be used must not keep the phone from showing the dashboard."""
    try:
        brightness = float(path.read_text())
    except (OSError, ValueError):
        return DEFAULT_BRIGHTNESS
    if not math.isfinite(brightness):
        return DEFAULT_BRIGHTNESS
    return max(-MAX_BRIGHTNESS, min(MAX_BRIGHTNESS, brightness))


def is_usable(body, types):
    """Checks the type of each field. Lone surrogates are refused, because such text cannot be signed or shown."""
    if not isinstance(body, dict) or not all(isinstance(body.get(name), kind) for name, kind in types.items()):
        return False
    try:
        json.dumps(body, ensure_ascii=False).encode()
    except UnicodeEncodeError:
        return False
    return True


class DashboardServer(ThreadingHTTPServer):
    """Speaks HTTPS to the network. Only this Mac may use plain HTTP, which the hook does on the same port."""

    def __init__(self, address, handler, tls):
        super().__init__(address, handler)
        self._tls = tls

    def finish_request(self, request, client_address):
        """Runs in the connection's own thread, so a slow handshake keeps nobody else waiting."""
        request.settimeout(CLIENT_TIMEOUT_SECONDS)
        try:
            is_local = client_address[0] == LOOPBACK_ADDRESS
            if is_local and request.recv(1, socket.MSG_PEEK) != TLS_HANDSHAKE:
                secure = None
            else:
                secure = self._tls.wrap_socket(request, server_side=True)
        except OSError as error:
            print(f"No secure connection with {client_address[0]}: {error}", flush=True)
            return
        if secure is None:
            super().finish_request(request, client_address)
            return
        with secure:
            super().finish_request(secure, client_address)


def make_handler(limits_file, tracker, desk, pairing, access_code, accept_hooks=True, activity_of=current_activity,
                 excerpt_of=current_excerpt, excerpt_time_of=current_excerpt_time, subagents_of=running_subagents,
                 open_on_mac=open_conversation, chats=None, open_chat_on_mac=open_chat, last_message_of=last_message_time,
                 hide_idle_days=DEFAULT_HIDE_IDLE_DAYS, brightness_file=None):
    chats = chats or ChatTracker()
    view_key = derive_key(access_code, VIEW_KEY)
    hook_key = derive_key(access_code, HOOK_KEY)
    decide_key = derive_key(access_code, DECIDE_KEY)
    used_nonces = set()
    nonce_lock = threading.Lock()

    class DashboardHandler(BaseHTTPRequestHandler):
        timeout = CLIENT_TIMEOUT_SECONDS

        def do_GET(self):
            if self.path.startswith(PERMISSIONS_PATH + "/"):
                self.send_decision(self.path[len(PERMISSIONS_PATH) + 1:])
                return
            if not self.has_key(VIEW_KEY_HEADER, view_key):
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "wrong access code"})
                return
            if self.path != DASHBOARD_PATH:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
                return
            try:
                windows = json.loads(limits_file.read_text())["windows"]
            except FileNotFoundError:
                # Nothing captured yet is a normal first-run state, not a failure.
                windows = {}
            except (OSError, ValueError, KeyError) as error:
                self.log_error("cannot read %s: %s", limits_file, error)
                self.send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "limits file unreadable"})
                return
            conversations = tracker.snapshot()
            desk.drop_answered(conversations)
            if conversations is not None:
                conversations = [
                    {**c, **self.work_of(c["id"])} if c["state"] == WORKING else c
                    for c in desk.add_to(conversations) if not self.is_long_idle(c)
                ] + chats.snapshot()
            brightness = load_brightness(brightness_file) if brightness_file else DEFAULT_BRIGHTNESS
            self.send_json(HTTPStatus.OK, {"windows": windows, "conversations": conversations,
                                           "brightness": brightness})

        def is_long_idle(self, conversation):
            if conversation["state"] != IDLE or hide_idle_days <= 0:
                return False
            last_message = last_message_of(conversation["id"])
            return last_message is not None and time.time() - last_message > hide_idle_days * SECONDS_PER_DAY

        def work_of(self, session_id):
            return {
                "activity": activity_of(session_id),
                "excerpt": excerpt_of(session_id),
                "excerpt_at": excerpt_time_of(session_id),
                "subagents": subagents_of(session_id),
            }

        def do_POST(self):
            if self.path == PERMISSIONS_PATH:
                self.add_request()
            elif self.path == DECISIONS_PATH:
                self.take_decision()
            elif self.path == PAIR_PATH:
                self.pair()
            elif self.path == OPEN_PATH:
                self.open_conversation()
            else:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

        def pair(self):
            body = self.read_body(public=str)
            if body is None:
                return
            if not pairing.take_try():
                self.send_json(HTTPStatus.TOO_MANY_REQUESTS, {"error": "too many tries, restart the server"})
                return
            try:
                self.send_json(HTTPStatus.OK, pairing.answer(int(body["public"], 16)))
            except ValueError:
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "bad request"})

        def add_request(self):
            if not self.is_hook():
                return
            body = self.read_body(session_id=str, cwd=str, tool_name=str, tool_input=dict)
            if body is None:
                return
            request_id = desk.ask(body["session_id"], body["cwd"], body["tool_name"], body["tool_input"])
            if request_id is None:
                self.send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "can only be answered on the Mac"})
                return
            self.send_json(HTTPStatus.OK, {"id": request_id})

        def send_decision(self, request_id):
            if not self.is_hook():
                return
            desk.drop_answered(tracker.snapshot())
            is_open, decision = desk.poll(request_id)
            if not is_open:
                self.send_json(HTTPStatus.NOT_FOUND, {"error": "no such request"})
                return
            self.send_json(HTTPStatus.OK, {"decision": decision})

        def take_decision(self):
            """The signature is the phone's proof, so no other key is needed."""
            body = self.read_body(id=str, decision=str, signature=str)
            if body is None:
                return
            if not desk.decide(decide_key, body["id"], body["decision"], body["signature"]):
                self.send_json(HTTPStatus.CONFLICT, {"error": "wrong signature, or no longer waiting"})
                return
            self.send_json(HTTPStatus.OK, {"receipt": sign_receipt(decide_key, body["id"], body["decision"])})

        def open_conversation(self):
            body = self.read_body(id=str, nonce=str, signature=str)
            if body is None:
                return
            expected = sign_open(decide_key, body["id"], body["nonce"])
            # With separators inside, a signature made for something else could fit.
            is_plain = "\0" not in body["id"] + body["nonce"]
            is_signed = is_plain and hmac.compare_digest(expected.encode(), body["signature"].encode())
            with nonce_lock:
                is_new = is_signed and body["nonce"] not in used_nonces
                if is_new:
                    used_nonces.add(body["nonce"])
            if not is_new:
                self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "wrong signature, or used before"})
                return
            if not self.open_by_id(body["id"]):
                self.send_json(HTTPStatus.CONFLICT, {"error": "cannot open this conversation"})
                return
            self.send_json(HTTPStatus.OK, {})

        def open_by_id(self, conversation_id):
            pids = tracker.pids()
            if conversation_id in pids:
                return open_on_mac(conversation_id, pids[conversation_id])
            return any(chat["id"] == conversation_id for chat in chats.snapshot()) and open_chat_on_mac(conversation_id)

        def is_hook(self):
            """Answers the request itself when it does not come from the hook on this Mac."""
            if accept_hooks and self.client_address[0] == LOOPBACK_ADDRESS and self.has_key(HOOK_KEY_HEADER, hook_key):
                return True
            self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "only for the hook on this Mac"})
            return False

        def has_key(self, header, key):
            return hmac.compare_digest(self.headers.get(header, "").encode(), key.encode())

        def read_body(self, **types):
            """Returns the JSON body, or answers the request itself and returns None when it is not usable."""
            try:
                length = int(self.headers.get("Content-Length", ""))
                body = json.loads(self.rfile.read(length)) if 0 < length <= MAX_BODY_BYTES else None
            except (ValueError, RecursionError):
                body = None
            if not is_usable(body, types):
                self.close_connection = True
                self.send_json(HTTPStatus.BAD_REQUEST, {"error": "bad request"})
                return None
            return body

        def send_json(self, status, payload):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_request(self, code="-", size="-"):
            """The phone polls every few seconds, so successful requests are not logged."""
            if code != HTTPStatus.OK:
                super().log_request(code, size)

    return DashboardHandler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--claude", help="path to the claude command, found by itself when left out")
    parser.add_argument("--hide-idle-days", type=int, default=DEFAULT_HIDE_IDLE_DAYS,
                        help="hide idle conversations without a message for this many days, 0 to never hide them")
    parser.add_argument("--demo", action="store_true",
                        help="serve made-up conversations and limits instead of the real ones")
    parser.add_argument("--stop-with-parent", action="store_true",
                        help="stop when standard input closes, used by the Mac app")
    args = parser.parse_args()
    if args.stop_with_parent:
        threading.Thread(target=stop_when_input_closes, daemon=True).start()

    # Before the certificate, the view key made from the code went over the network for anybody to read and use.
    is_exposed = not (args.data_dir / CERTIFICATE_FILE_NAME).exists()
    access_code = load_access_code(args.data_dir / ACCESS_CODE_FILE_NAME, is_exposed)
    if args.demo:
        # Kept away from the data directory, so the real limits are never overwritten.
        # A plain kill would skip the cleanup of the temporary directory.
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
        with tempfile.TemporaryDirectory() as demo_dir:
            limits_file = Path(demo_dir) / LIMITS_FILE_NAME
            serve(args, access_code, limits_file, lambda *trackers: play_forever(*trackers, limits_file))
    else:
        claude_path = args.claude or find_claude()
        add_folder_to_path(claude_path)
        usage = UsageRefresher(claude_path, args.data_dir)
        serve(args, access_code, args.data_dir / LIMITS_FILE_NAME,
              lambda tracker, desk, chats: poll_forever(tracker, claude_path, usage.refresh_if_due, is_seen))


def stop_when_input_closes():
    # Not through sys.stdin, whose lock would make Python crash when it exits meanwhile.
    while os.read(sys.stdin.fileno(), 1024):
        pass
    os.kill(os.getpid(), signal.SIGTERM)


def serve(args, access_code, limits_file, update_forever):
    """Serves the dashboard while update_forever(tracker, desk, chats) keeps the conversations current."""
    tracker = ConversationTracker()
    desk = PermissionDesk(finished_step=finished_step)
    certificate_file = args.data_dir / CERTIFICATE_FILE_NAME
    certificate = load_certificate(certificate_file)
    pairing = Pairing(load_pin(args.data_dir / PIN_FILE_NAME), access_code, fingerprint(certificate))
    chats = ChatTracker()
    if not args.demo:
        threading.Thread(target=poll_chats_forever, args=(chats,), daemon=True).start()
    # A real prompt must not turn up among the made-up ones.
    handler = make_handler(limits_file, tracker, desk, pairing, access_code, accept_hooks=not args.demo,
                           activity_of=demo_activity if args.demo else current_activity,
                           excerpt_of=demo_excerpt if args.demo else current_excerpt,
                           excerpt_time_of=demo_excerpt_time if args.demo else current_excerpt_time,
                           subagents_of=demo_subagents if args.demo else running_subagents,
                           open_on_mac=demo_open if args.demo else open_conversation, chats=chats,
                           open_chat_on_mac=demo_open if args.demo else open_chat,
                           hide_idle_days=args.hide_idle_days,
                           brightness_file=args.data_dir / BRIGHTNESS_FILE_NAME)
    server = DashboardServer((args.host, args.port), handler, tls_context(certificate_file))
    threading.Thread(target=update_forever, args=(tracker, desk, chats), daemon=True).start()
    mode = "demo data on " if args.demo else ""
    print(f"Serving {mode}https://{args.host}:{args.port}{DASHBOARD_PATH}, "
          f"PIN for the phone in {args.data_dir / PIN_FILE_NAME} (restart after changing it)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
